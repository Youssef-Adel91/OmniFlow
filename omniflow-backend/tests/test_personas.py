"""Bot personas by plan: the three-layer prompt order, plan gating, downgrade, consent for custom personas, and that no other office's data leaks through any persona.
The database part needs OMNIFLOW_TEST_DATABASE_URL (owner) and OMNIFLOW_TEST_RLS_URL (non-superuser: RLS applies)."""
import os
import unittest
import uuid

import tests  # noqa: F401
from src.ai_engine import prompt_layers
from src.shared.services.billing import plan_seed

DB_URL = os.environ.get("OMNIFLOW_TEST_DATABASE_URL")
RLS_URL = os.environ.get("OMNIFLOW_TEST_RLS_URL")
STYLE = "نبرة هادئة وواثقة، رسائل قصيرة."


class PromptLayerTests(unittest.TestCase):
    def build(self, persona=True, **kw):
        rules = prompt_layers.system_rules(**kw)
        layer = prompt_layers.persona_layer("أحمد الصائغ", STYLE, [{"customer": "كم السعر؟", "reply": "أبشر، أراجع لك التفاصيل."}]) if persona else None
        return prompt_layers.compose_layers(rules, layer, "اسم المكتب: مكتب الواحة\nعقار 1: شقة في النرجس")

    def test_layers_are_in_the_fixed_order_rules_persona_context(self):
        text = self.build()
        i_rules, i_persona, i_ctx = (text.index(h) for h in (prompt_layers.RULES_HEADING, prompt_layers.PERSONA_HEADING, prompt_layers.CONTEXT_HEADING))
        self.assertLess(i_rules, i_persona)
        self.assertLess(i_persona, i_ctx)
        self.assertTrue(text.startswith(prompt_layers.RULES_HEADING))
        self.assertTrue(text.rstrip().endswith("عقار 1: شقة في النرجس"))

    def test_without_a_persona_there_is_no_persona_layer(self):
        text = self.build(persona=False)
        self.assertNotIn(prompt_layers.PERSONA_HEADING, text)
        self.assertLess(text.index(prompt_layers.RULES_HEADING), text.index(prompt_layers.CONTEXT_HEADING))

    def test_the_fixed_rules_do_not_change_with_the_persona(self):
        base = prompt_layers.system_rules()
        self.assertEqual(self.build().split(prompt_layers.PERSONA_HEADING)[0].split("\n\n---\n\n")[0], base)
        self.assertEqual(self.build(persona=False).split("\n\n---\n\n")[0], base)

    def test_the_rules_forbid_inventing_facts_other_offices_and_claiming_to_be_a_person(self):
        rules = prompt_layers.system_rules()
        self.assertIn("حصرًا من «سياق المكتب»", rules)
        self.assertIn("لا تذكر أبدًا عقارات أو أسعارًا أو عملاء أو بيانات أي مكتب آخر", rules)
        self.assertIn("ولا عقارات أي شخص يُنسب إليه الأسلوب", rules)
        self.assertIn("هل أنت إنسان", rules)
        self.assertIn("ولا تدّعِ أبدًا أنك شخص حقيقي", rules)

    def test_the_price_rule_for_comment_replies_follows_the_office_setting_not_the_persona(self):
        self.assertNotIn("6.", prompt_layers.system_rules())
        self.assertIn("لا تذكر أي سعر", prompt_layers.system_rules(comment_reply=True, allow_price_in_private=False))
        self.assertIn("يُسمح بذكر السعر", prompt_layers.system_rules(comment_reply=True, allow_price_in_private=True))
        self.assertIn("لا تذكر أي سعر", self.build(comment_reply=True))

    def test_examples_are_marked_as_tone_only(self):
        self.assertIn("للنبرة فقط", self.build())


class RoutesTests(unittest.TestCase):
    def test_office_and_staff_routes_are_registered(self):
        from src.gateway.main import create_app

        spec = create_app().openapi()["paths"]
        paths = {(m.upper(), path) for path, ops in spec.items() for m in ops}
        for want in (("GET", "/api/v1/personas"), ("PUT", "/api/v1/personas/current"), ("POST", "/api/v1/personas/preview"), ("POST", "/api/v1/personas/custom"),
                     ("GET", "/api/v1/admin/personas"), ("POST", "/api/v1/admin/personas/{persona_id}/consent")):
            self.assertIn(want, paths)


class PlanConfigTests(unittest.TestCase):
    def test_the_four_plans_and_their_persona_tiers_without_final_prices(self):
        c = plan_seed.load_config()
        by = {p["code"]: p for p in c["plans"]}
        self.assertEqual(list(by), ["starter", "pro", "signature_ahmed", "custom_persona"])
        self.assertEqual([by[k]["persona_tier"] for k in by], ["standard", "standard", "signature", "custom"])
        self.assertEqual([by[k]["price_monthly_halalas"] for k in ("starter", "pro", "signature_ahmed")], [49900, 99900, 169900])
        self.assertTrue(by["custom_persona"]["contact_sales"])
        self.assertEqual(by["custom_persona"]["price_monthly_halalas"], 0)
        self.assertGreater(by["custom_persona"]["max_personas"], 1)
        self.assertIs(c["prices_final"], False)                                    # `finalize` refuses: these numbers are trial prices
        self.assertTrue(plan_seed.final_problems(c))
        self.assertEqual(plan_seed.validate(c), [])

    def test_a_plan_without_a_valid_persona_tier_is_rejected(self):
        c = plan_seed.load_config()
        c["plans"][0]["persona_tier"] = "gold"
        self.assertTrue(any("persona_tier" in p for p in plan_seed.validate(c)))


class SeedAndWorkerTests(unittest.IsolatedAsyncioTestCase):
    def test_the_shared_ahmed_persona_is_marked_temp_and_carries_no_figures_listings_or_invented_quotes(self):
        from src.shared.services.personas import seed_data

        self.assertIn("TEMP", seed_data.STYLE_GUIDE)
        self.assertEqual(seed_data.FEW_SHOT_EXAMPLES, [])                                  # nothing is invented in his name
        self.assertNotRegex(seed_data.STYLE_GUIDE, r"[0-9٠-٩]{3,}|ريال|SAR|حي |شقة|فيلا")

    async def layered(self, persona, *, event_target=None, allow_price=False, lookup_fails=False):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, MagicMock, patch

        from src.ai_workers.llm_invoker.worker import LLMInvokerWorker
        from src.shared.services import personas as svc, tenant_prefs

        cm = MagicMock()
        cm.__aenter__ = AsyncMock(return_value=MagicMock())
        cm.__aexit__ = AsyncMock(return_value=False)
        eff = AsyncMock(side_effect=RuntimeError("db down")) if lookup_fails else AsyncMock(return_value=persona)
        with patch("src.shared.db.session.get_tenant_session", return_value=cm), patch.object(svc, "effective_persona", eff), \
                patch.object(tenant_prefs, "get_prefs", AsyncMock(return_value={"social_comments": {"allow_price_in_private": allow_price}})):
            return await LLMInvokerWorker._layered_prompt(None, uuid.uuid4(), "اسم المكتب: مكتب الواحة\nعقار: شقة النرجس", SimpleNamespace(reply_target_type=event_target))

    def persona(self):
        from types import SimpleNamespace

        return SimpleNamespace(display_name="أحمد الصائغ", style_guide=STYLE, few_shot_examples=[])

    async def test_the_assembled_prompt_has_rules_then_persona_then_only_this_offices_context(self):
        text = await self.layered(self.persona())
        self.assertLess(text.index(prompt_layers.RULES_HEADING), text.index(prompt_layers.PERSONA_HEADING))
        self.assertLess(text.index(prompt_layers.PERSONA_HEADING), text.index(prompt_layers.CONTEXT_HEADING))
        self.assertIn("مكتب الواحة", text)
        self.assertNotIn("النخبة العقارية", text)                                           # no other company's identity sneaks in through the persona
        self.assertNotIn("Elite", text)

    async def test_no_persona_means_no_persona_layer_and_a_failed_lookup_falls_back_to_standard(self):
        for text in (await self.layered(None), await self.layered(self.persona(), lookup_fails=True)):
            self.assertNotIn(prompt_layers.PERSONA_HEADING, text)
            self.assertIn(prompt_layers.RULES_HEADING, text)

    async def test_comment_replies_carry_the_no_price_rule_unless_the_office_allows_prices_privately(self):
        self.assertIn("لا تذكر أي سعر", await self.layered(self.persona(), event_target="comment_private"))
        self.assertIn("يُسمح بذكر السعر", await self.layered(self.persona(), event_target="comment_private", allow_price=True))
        self.assertNotIn("لا تذكر أي سعر", await self.layered(self.persona(), event_target=None))

    def test_an_office_without_its_own_prompt_no_longer_answers_as_someone_elses_company(self):
        from src.ai_workers.llm_invoker.worker import LLMInvokerWorker

        text = LLMInvokerWorker._generic_assistant_prompt({"business_name": "مكتب الواحة"})
        self.assertIn("مكتب الواحة", text)
        self.assertNotIn("أحمد", text)
        self.assertNotIn("النخبة", text)


@unittest.skipUnless(DB_URL and RLS_URL, "needs OMNIFLOW_TEST_DATABASE_URL + OMNIFLOW_TEST_RLS_URL")
class PersonaDbTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from sqlalchemy import text
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        self.tag = uuid.uuid4().hex[:6]
        self.engine = create_async_engine(DB_URL)
        self.rls_engine = create_async_engine(RLS_URL)
        self.S = async_sessionmaker(self.engine, expire_on_commit=False)
        self.R = async_sessionmaker(self.rls_engine, expire_on_commit=False)
        self.tenants, self.plan_codes = [], []
        async with self.S() as s:
            for code, tier, mx in (("standard", "standard", 1), ("signature", "signature", 1), ("custom", "custom", 3)):
                full = f"p_{code}_{self.tag}"
                self.plan_codes.append(full)
                await s.execute(text("INSERT INTO plans (plan_id,code,name_ar,price_monthly_halalas,price_yearly_halalas,currency,limits,is_active,is_placeholder,contact_sales,sort_order,persona_tier,max_personas,created_at,updated_at) "
                                     "VALUES (gen_random_uuid(),:c,:c,1,10,'SAR','{}'::jsonb,true,true,false,99,:t,:m,now(),now())"), {"c": full, "t": tier, "m": mx})
            await s.commit()
        self.A, self.B = await self.make_tenant("A"), await self.make_tenant("B")
        from src.shared.db.models import Persona

        async with self.S() as s:
            self.ahmed = Persona(key=f"ahmed-{self.tag}", kind="signature", display_name="أحمد", style_guide=STYLE, owner_tenant_id=None)
            s.add(self.ahmed)
            await s.commit()

    async def make_tenant(self, label, plan="standard"):
        from sqlalchemy import text

        tid = uuid.uuid4()
        async with self.S() as s:
            await s.execute(text("INSERT INTO tenants (tenant_id,business_name,fal_license_number,subscription_tier,status,max_ai_conversations,onboarding_status,created_at,updated_at) "
                                 "VALUES (:t,:n,:f,'economic','trial',100,'completed',now(),now())"), {"t": tid, "n": f"{label}-{self.tag}", "f": f"F{uuid.uuid4().hex[:10]}"})
            await s.execute(text("INSERT INTO subscriptions (subscription_id,tenant_id,plan_code,billing_interval,status,is_exempt,retry_count,cancel_at_period_end,created_at,updated_at) "
                                 "VALUES (gen_random_uuid(),:t,:p,'monthly','active',false,0,false,now(),now())"), {"t": tid, "p": f"p_{plan}_{self.tag}"})
            await s.commit()
        self.tenants.append(tid)
        return tid

    async def set_plan(self, tid, plan):
        from sqlalchemy import text

        async with self.S() as s:
            await s.execute(text("UPDATE subscriptions SET plan_code=:p WHERE tenant_id=:t"), {"t": tid, "p": f"p_{plan}_{self.tag}"})
            await s.commit()

    async def asyncTearDown(self):
        from sqlalchemy import text

        async with self.S() as s:
            for t in self.tenants:
                for stmt in ("UPDATE tenants SET persona_id=NULL WHERE tenant_id=:t", "DELETE FROM audit_logs WHERE tenant_id=:t", "DELETE FROM personas WHERE owner_tenant_id=:t",
                             "DELETE FROM subscriptions WHERE tenant_id=:t", "DELETE FROM tenants WHERE tenant_id=:t"):
                    await s.execute(text(stmt), {"t": t})
            await s.execute(text("DELETE FROM personas WHERE key LIKE :k"), {"k": f"%{self.tag}"})
            await s.execute(text("DELETE FROM plans WHERE code LIKE :p"), {"p": f"%{self.tag}"})
            await s.commit()
        await self.engine.dispose()
        await self.rls_engine.dispose()

    async def audit_actions(self, tid):
        from sqlalchemy import text

        async with self.S() as s:
            return [r[0] for r in (await s.execute(text("SELECT action FROM audit_logs WHERE tenant_id=:t ORDER BY created_at"), {"t": tid})).all()]

    # ── gating ──
    async def test_signature_persona_is_refused_on_standard_plans_with_a_clear_message(self):
        from src.shared.services import personas as svc

        async with self.S() as s:
            with self.assertRaises(svc.PersonaError) as cm:
                await svc.assign_persona(s, self.A, self.ahmed.persona_id)
        self.assertEqual(cm.exception.code, "PERSONA_NOT_IN_PLAN")
        self.assertIn("صوت أحمد الصائغ", cm.exception.message_ar)

    async def test_signature_and_custom_plans_may_use_the_shared_signature_persona(self):
        from src.shared.services import personas as svc

        for plan in ("signature", "custom"):
            await self.set_plan(self.A, plan)
            async with self.S() as s:
                got = await svc.assign_persona(s, self.A, self.ahmed.persona_id)
                await s.commit()
            self.assertEqual(got.persona_id, self.ahmed.persona_id)
            async with self.S() as s:
                self.assertEqual((await svc.effective_persona(s, self.A)).persona_id, self.ahmed.persona_id)

    async def test_custom_persona_needs_the_custom_plan_a_free_slot_and_consent(self):
        from src.shared.services import personas as svc

        await self.set_plan(self.A, "signature")
        async with self.S() as s:
            with self.assertRaises(svc.PersonaError) as cm:
                await svc.create_custom(s, self.A, key="boss", display_name="المدير", style_guide=STYLE)
        self.assertEqual(cm.exception.code, "PERSONA_NOT_IN_PLAN")
        await self.set_plan(self.A, "custom")
        async with self.S() as s:
            p = await svc.create_custom(s, self.A, key="boss", display_name="المدير", style_guide=STYLE)
            await s.commit()
        async with self.S() as s:                                              # refused before consent
            with self.assertRaises(svc.PersonaError) as cm:
                await svc.assign_persona(s, self.A, p.persona_id)
        self.assertEqual(cm.exception.code, "PERSONA_CONSENT_MISSING")
        async with self.S() as s:
            self.assertIsNone(await svc.effective_persona(s, self.A))
        async with self.S() as s:                                              # staff confirm -> usable, and audited
            row = await s.get(type(p), p.persona_id)
            await svc.confirm_consent(s, row, staff_email="staff@omniflow.test", note="موافقة مكتوبة عبر واتساب بتاريخ اليوم")
            await s.commit()
        async with self.S() as s:
            await svc.assign_persona(s, self.A, p.persona_id)
            await s.commit()
        async with self.S() as s:
            self.assertEqual((await svc.effective_persona(s, self.A)).persona_id, p.persona_id)
        actions = await self.audit_actions(self.A)
        self.assertIn("persona.consent_confirmed", actions)
        self.assertIn("persona.assigned", actions)

    async def test_consent_needs_a_real_note(self):
        from src.shared.services import personas as svc

        await self.set_plan(self.A, "custom")
        async with self.S() as s:
            p = await svc.create_custom(s, self.A, key="x1", display_name="س", style_guide=STYLE)
            with self.assertRaises(svc.PersonaError):
                await svc.confirm_consent(s, p, staff_email="staff@omniflow.test", note="  ")

    async def test_editing_the_style_of_a_consented_persona_withdraws_the_consent(self):
        from src.shared.services import personas as svc

        await self.set_plan(self.A, "custom")
        async with self.S() as s:
            p = await svc.create_custom(s, self.A, key="x2", display_name="س", style_guide=STYLE)
            await svc.confirm_consent(s, p, staff_email="staff@omniflow.test", note="موافقة مكتوبة موثقة")
            await s.commit()
            pid = p.persona_id
        async with self.S() as s:
            p = await s.get(type(p), pid)
            await svc.update_persona(s, p, tenant_id=self.A, style_guide=STYLE + " وأضف سخرية.")
            await s.commit()
        async with self.S() as s:
            p = await s.get(type(p), pid)
            self.assertIsNone(p.consent_confirmed_at)

    async def test_the_number_of_custom_personas_is_limited_by_the_plan(self):
        from src.shared.services import personas as svc

        await self.set_plan(self.A, "custom")                                  # max 3 in this test plan
        async with self.S() as s:
            for i in range(3):
                await svc.create_custom(s, self.A, key=f"k{i}", display_name=f"ش{i}", style_guide=STYLE)
            with self.assertRaises(svc.PersonaError) as cm:
                await svc.create_custom(s, self.A, key="k9", display_name="زائدة", style_guide=STYLE)
        self.assertEqual(cm.exception.code, "PERSONA_LIMIT")

    # ── downgrade ──
    async def test_downgrade_returns_the_office_to_the_standard_style_automatically(self):
        from src.shared.services import personas as svc

        await self.set_plan(self.A, "signature")
        async with self.S() as s:
            await svc.assign_persona(s, self.A, self.ahmed.persona_id)
            await s.commit()
        await self.set_plan(self.A, "standard")                                # downgrade
        async with self.S() as s:
            self.assertIsNone(await svc.effective_persona(s, self.A))          # the prompt would be built without a persona
            await s.commit()
        from sqlalchemy import text

        async with self.S() as s:
            self.assertIsNone(await s.scalar(text("SELECT persona_id FROM tenants WHERE tenant_id=:t"), {"t": self.A}))
        self.assertIn("persona.reset_to_standard", await self.audit_actions(self.A))

    async def test_revoking_consent_stops_a_custom_persona_at_once(self):
        from src.shared.services import personas as svc

        await self.set_plan(self.A, "custom")
        async with self.S() as s:
            p = await svc.create_custom(s, self.A, key="x3", display_name="س", style_guide=STYLE)
            await svc.confirm_consent(s, p, staff_email="staff@omniflow.test", note="موافقة موثقة")
            await svc.assign_persona(s, self.A, p.persona_id)
            await s.commit()
            pid = p.persona_id
        async with self.S() as s:
            await svc.revoke_consent(s, await s.get(type(p), pid), staff_email="staff@omniflow.test", note="سحب الموافقة")
            await s.commit()
        async with self.S() as s:
            self.assertIsNone(await svc.effective_persona(s, self.A))

    # ── isolation ──
    async def test_another_offices_custom_persona_is_invisible_and_cannot_be_assigned(self):
        from src.shared.db.session import _set_rls_tenant
        from src.shared.services import personas as svc
        from sqlalchemy import select

        await self.set_plan(self.A, "custom")
        await self.set_plan(self.B, "custom")
        async with self.S() as s:
            pa = await svc.create_custom(s, self.A, key="mine", display_name="لمكتب أ", style_guide=STYLE)
            await svc.confirm_consent(s, pa, staff_email="staff@omniflow.test", note="موافقة موثقة")
            await s.commit()
            a_id = pa.persona_id
        from src.shared.db.models import Persona

        async with self.R() as s:                                              # non-superuser: RLS applies
            async with s.begin():
                await _set_rls_tenant(s, self.B)
                visible = {p.persona_id for p in (await s.execute(select(Persona))).scalars()}
                self.assertNotIn(a_id, visible)                                # B cannot see A's persona
                self.assertIn(self.ahmed.persona_id, visible)                  # but the shared signature persona is visible
                with self.assertRaises(svc.PersonaError) as cm:
                    await svc.assign_persona(s, self.B, a_id)
                self.assertEqual(cm.exception.code, "PERSONA_NOT_FOUND")
            async with s.begin():
                await _set_rls_tenant(s, self.A)
                listing = await svc.available_for(s, self.A)
                self.assertIn(str(a_id), {p["persona_id"] for p in listing["personas"]})

    async def test_an_office_cannot_write_a_shared_persona_through_rls(self):
        from sqlalchemy.exc import DBAPIError

        from src.shared.db.models import Persona
        from src.shared.db.session import _set_rls_tenant

        async with self.R() as s:
            with self.assertRaises(DBAPIError):
                async with s.begin():
                    await _set_rls_tenant(s, self.A)
                    s.add(Persona(key=f"evil-{self.tag}", kind="signature", display_name="x", style_guide="x", owner_tenant_id=None))
                    await s.flush()

    async def test_listing_shows_locked_personas_with_the_required_tier(self):
        from src.shared.services import personas as svc

        async with self.S() as s:
            data = await svc.available_for(s, self.A)
        a = next(p for p in data["personas"] if p["persona_id"] == str(self.ahmed.persona_id))
        self.assertTrue(a["locked"])
        self.assertEqual((a["required_plan_tier"], data["plan_persona_tier"], data["can_create"]), ("signature", "standard", False))


if __name__ == "__main__":
    unittest.main()
