"""Critical findings of the live test on main 840334443: contact card vs the first answer, a staff request that got no reply, layout/typos, «غيرها» after a booking,
«بكره» in Asia/Riyadh, and the carried-over fixes (multilingual default, customer budget in the price guard, ad number on a different district, rate-limit fallback,
Windows scripts)."""
import asyncio
import sys
import unittest
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import mock
from unittest.mock import AsyncMock, MagicMock, patch

import tests  # noqa: F401
from src.sales import booking, intents, matcher, output_guard, phrasing, qualification as q
from src.shared.core.enums import Channel, MessageType
from src.shared.events.canonical import CanonicalInboundEvent
from src.shared.events.routing import RoutingDecision

TENANT = uuid.uuid4()


def make_event(text="ابغى شقة", channel=Channel.WHATSAPP, **kw):
    return CanonicalInboundEvent(tenant_id=TENANT, channel=channel, platform_message_id=f"wamid.{uuid.uuid4().hex[:8]}", platform_conversation_id="966500000911", platform_user_id="966500000911",
                                 message_type=MessageType.TEXT, text_content=text, **kw)


# ══ 2. the contact card never replaces the answer ═══════════════════════════════════════════════════════════════════
class ContactCard(unittest.IsolatedAsyncioTestCase):
    def test_there_is_no_vcard_confirmation_rule_any_more(self):
        from src.ai_workers.semantic_router.classifier import SemanticClassifier
        c = SemanticClassifier.__new__(SemanticClassifier)
        for word in ("تم", "حفظت", "ok", "done", "1"):
            res = c._classify_l0(word)
            self.assertTrue(res is None or "VCard" not in res.reasoning, word)

    def test_off_by_default_for_every_office(self):
        from src.shared.services.tenant_prefs import AiBehavior
        self.assertFalse(AiBehavior().contact_card_enabled)
        self.assertFalse(AiBehavior().voice_replies_enabled)

    def test_reminders_that_ask_for_a_keyword_are_off(self):
        from src.shared.core.config import get_settings
        self.assertFalse(get_settings().feature_vcard_reminders)

    def worker(self):
        from src.ai_workers.llm_invoker.worker import LLMInvokerWorker
        w = LLMInvokerWorker()
        w._outbound_producer = MagicMock(publish=AsyncMock())
        return w

    async def run_card(self, *, enabled=True, state="STATE_NEW", replied=True, channel=Channel.WHATSAPP, flag=True):
        from src.shared.core.config import get_settings
        w = self.worker()
        ev = make_event(channel=channel)
        decision = RoutingDecision(event=ev, tenant_id=TENANT, session_state={"vcard_state": state})
        if replied:
            w._replied_events.add(ev.event_id)
        prefs = {"ai_behavior": {"contact_card_enabled": enabled}}
        with patch("src.shared.services.tenant_prefs.get_prefs", AsyncMock(return_value=prefs)), patch.object(get_settings(), "feature_vcard_gatekeeper", flag):
            await w._maybe_send_contact_card(SimpleNamespace(value=decision.to_kafka_bytes()))
        return w

    async def test_the_card_follows_the_real_reply_only_when_the_office_opted_in(self):
        w = await self.run_card()
        self.assertEqual(w._outbound_producer.publish.await_count, 1)
        sent = w._outbound_producer.publish.await_args.kwargs
        self.assertEqual(sent["event"].target_tier, "VCARD")
        self.assertEqual(sent["event"].route_reason, "contact_card_after_reply")

    async def test_no_card_without_opt_in_without_a_reply_for_old_customers_or_other_channels(self):
        for kw in ({"enabled": False}, {"replied": False}, {"state": "STATE_VCARD_SENT"}, {"state": "STATE_CONTACT_SAVED_VERIFIED"}, {"channel": Channel.INSTAGRAM}, {"flag": False}):
            w = await self.run_card(**kw)
            self.assertEqual(w._outbound_producer.publish.await_count, 0, kw)

    async def test_a_failure_of_the_card_never_fails_the_customers_message(self):
        w = self.worker()
        w._outbound_producer = MagicMock(publish=AsyncMock(side_effect=RuntimeError("kafka down")))
        ev = make_event()
        w._replied_events.add(ev.event_id)
        with patch("src.shared.services.tenant_prefs.get_prefs", AsyncMock(return_value={"ai_behavior": {"contact_card_enabled": True}})):
            await w._maybe_send_contact_card(SimpleNamespace(value=RoutingDecision(event=ev, tenant_id=TENANT).to_kafka_bytes()))     # no exception

    async def test_the_router_never_routes_the_first_message_to_the_card_even_with_the_flag_on(self):
        from src.ai_workers.semantic_router import worker as mod
        w = mod.SemanticRouterWorker()
        ev = make_event("كم سعر الفيلا؟", vcard_state="STATE_NEW")
        prefs = {"handoff": {"keywords": [], "auto_escalate": False}}
        with patch.object(mod.settings, "feature_vcard_gatekeeper", True), patch("src.shared.services.tenant_prefs.get_prefs", AsyncMock(return_value=prefs)), \
                patch.object(mod.redis_mgr, "get_conversation_history", AsyncMock(return_value=[])):
            d = await w._make_routing_decision(ev, TENANT, {"vcard_state": "STATE_NEW"})
        self.assertNotEqual(d.target_tier, "VCARD")

    async def test_the_cards_message_id_differs_from_the_real_replys_so_idempotency_cannot_drop_one(self):
        from src.ai_workers.vcard_gatekeeper import worker as mod
        w = mod.VCardGatekeeperWorker()
        w._outbound_producer = MagicMock(publish=AsyncMock())
        ev = make_event()
        from tests.test_workers_smoke import fake_session
        with patch("src.shared.db.session.get_tenant_session", fake_session), patch.object(mod.redis_mgr, "patch_session_state", AsyncMock()):
            await w.process_message(SimpleNamespace(value=RoutingDecision(event=ev, tenant_id=TENANT, customer_id=uuid.uuid4()).to_kafka_bytes()))
        out = w._outbound_producer.publish.await_args.kwargs["event"]
        self.assertNotEqual(out.source_event_id, ev.event_id)
        self.assertEqual(out.message_type, "vcard")

    async def test_a_second_card_is_never_sent(self):
        from src.ai_workers.vcard_gatekeeper import worker as mod
        w = mod.VCardGatekeeperWorker()
        w._outbound_producer = MagicMock(publish=AsyncMock())
        decision = RoutingDecision(event=make_event(vcard_state="STATE_VCARD_SENT"), tenant_id=TENANT, customer_id=uuid.uuid4(), session_state={"vcard_state": "STATE_VCARD_SENT"})
        await w.process_message(SimpleNamespace(value=decision.to_kafka_bytes()))
        self.assertEqual(w._outbound_producer.publish.await_count, 0)


# ══ 3. «ابغى اتكلم مع موظف» always gets an answer ═══════════════════════════════════════════════════════════════════
class StaffRequestAlwaysAnswered(unittest.IsolatedAsyncioTestCase):
    async def handoff(self, *, text, fallback):
        from src.ai_workers.llm_invoker.worker import LLMInvokerWorker
        w = LLMInvokerWorker()
        w._publish_outbound = AsyncMock()
        decision = RoutingDecision(event=make_event("ابغى اتكلم مع موظف"), tenant_id=TENANT, conversation_id=uuid.uuid4(), target_tier="HUMAN", route_reason="tenant_handoff_keyword:موظف")
        result = SimpleNamespace(applied=True, text=text, agent_id=None)
        with patch("src.shared.services.handoff.perform_handoff", AsyncMock(return_value=result)), patch("src.ai_workers.llm_invoker.worker.redis_mgr.publish_sse", AsyncMock()):
            await w._handoff_to_human(decision, decision.route_reason, MagicMock(), fallback_text=fallback)
        return w

    async def test_when_the_office_has_no_handoff_message_the_fixed_reply_is_sent(self):
        w = await self.handoff(text="", fallback=intents.REPLIES_AR["human_request"])
        self.assertEqual(w._publish_outbound.await_args.kwargs["text"], intents.REPLIES_AR["human_request"])

    async def test_the_offices_own_handoff_message_wins_when_it_exists(self):
        w = await self.handoff(text="سيتواصل معك أحد زملائنا", fallback=intents.REPLIES_AR["human_request"])
        self.assertEqual(w._publish_outbound.await_args.kwargs["text"], "سيتواصل معك أحد زملائنا")

    async def test_other_human_routes_stay_silent(self):
        w = await self.handoff(text="", fallback=None)                                          # human already active / PDPL: nothing is said
        w._publish_outbound.assert_not_awaited()

    async def test_the_invoker_passes_the_fixed_reply_only_for_a_keyword_handoff(self):
        import inspect
        from src.ai_workers.llm_invoker import worker
        src = inspect.getsource(worker.LLMInvokerWorker._process_message)
        self.assertIn('startswith("tenant_handoff_keyword")', src)
        self.assertIn("fallback_text=fallback", src)

    def test_the_staff_request_route_is_deterministic_for_every_phrasing(self):
        for text in ("ابغى اتكلم مع موظف", "ابي اكلم موظف", "عايز اكلم حد", "can I talk to a human?", "اتكلم مع مسؤول"):
            self.assertEqual(intents.route_turn(text), "human_request", text)


# ══ 4. layout and typos ═══════════════════════════════════════════════════════════════════════════════════════════════
class QuestionLayout(unittest.TestCase):
    def test_هل_is_never_left_alone_at_the_end_of_a_line(self):
        for raw in ("وعليكم السلام\nهل\nتفكر تدفع كاش ولا بتمويل بنكي؟", "الحمد لله، عندنا خيارات كثيرة هل تفكر تدفع كاش ولا بتمويل بنكي؟"):
            out = phrasing.polish(raw, customer_text="السلام عليكم")
            for line in out.splitlines():
                self.assertNotIn(line.strip(), phrasing._DANGLING, out)                       # no line that is only «هل» / «وش» / «كم» …
            self.assertTrue(out.splitlines()[-1].startswith("هل") or "تفكر تدفع" in out.splitlines()[-1], out)
            self.assertTrue(out.rstrip().endswith("؟"))

    def test_the_cut_never_leaves_a_dangling_word_on_the_first_line(self):
        out = phrasing.separate_question("عندنا شقة جميلة في النرجس وش تفضل تدفع كاش ولا بتمويل بنكي؟")
        for line in out.splitlines():
            self.assertFalse(line.rstrip(" ،").split()[-1] in phrasing._DANGLING, out)

    def test_join_dangling_lines(self):
        self.assertEqual(phrasing.join_dangling_lines("هل\nتفكر تدفع كاش؟"), "هل تفكر تدفع كاش؟")
        self.assertEqual(phrasing.join_dangling_lines("وش\nميزانيتك؟"), "وش ميزانيتك؟")
        self.assertEqual(phrasing.join_dangling_lines("تمام\nهل تحب؟"), "تمام\nهل تحب؟")

    def test_the_typo_في_حاليّ(self):
        for raw in ("ما عندنا في حاليّ شقة بهالمواصفات", "ما عندنا في حالي شقة", "ما في حاليّ"):
            self.assertIn("حاليًا", phrasing.polish(raw, customer_text="x"), raw)
            self.assertNotIn("حاليّ", phrasing.polish(raw, customer_text="x"))

    def test_legitimate_words_are_not_touched(self):
        for ok in ("الوضع الحالي ممتاز", "حالتك مناسبة", "متاح حالياً", "في حالتك"):
            self.assertEqual(phrasing.fix_typos(ok), ok)


# ══ 5. «غيرها» after the booking confirmation ═══════════════════════════════════════════════════════════════════════
class ChangeAfterBooking(unittest.TestCase):
    def test_a_bare_change_word_right_after_the_confirmation_asks_one_question(self):
        for text in ("غيرها", "غيره", "غيّر", "غير", "غيرها لو سمحت"):
            self.assertEqual(intents.route_turn(text, has_appointment=True, pending="after_booking"), "change_or_listing", text)
        self.assertEqual(intents.REPLIES_AR["change_or_listing"], "تقصد تغيّر الموعد ولا تشوف عقار ثاني؟")
        self.assertEqual(intents.REPLIES_AR["change_or_listing"].count("؟"), 1)

    def test_the_answer_is_acted_on(self):
        for text in ("الموعد", "غيّر الموعد", "الوقت", "المعاينة"):
            self.assertEqual(intents.route_turn(text, has_appointment=True, pending="change_or_listing"), "booking_reschedule", text)
        for text in ("عقار ثاني", "ابغى اشوف خيارات", "شقة ثانية", "وحدة ثانية"):
            self.assertEqual(intents.route_turn(text, has_appointment=True, pending="change_or_listing"), "qualify", text)

    def test_an_explicit_change_of_the_viewing_needs_no_question(self):
        self.assertEqual(intents.route_turn("غيّر الموعد", has_appointment=True, pending="after_booking"), "booking_reschedule")

    def test_without_the_booking_context_it_is_not_special(self):
        self.assertNotIn(intents.route_turn("غيرها", has_appointment=True), ("change_or_listing", "booking_reschedule"))
        self.assertNotIn(intents.route_turn("غيرها"), ("change_or_listing", "booking_reschedule"))

    def test_the_prompt_never_lets_the_model_call_a_property_the_only_one(self):
        from src.sales import hook
        res = matcher.MatchResult([{"listing_id": "1", "rega_ad_number": "7", "type": "apartment", "type_ar": "شقة", "city": "الرياض", "district": "النرجس", "price": 850000.0, "area_sqm": None,
                                    "bedrooms": 3, "bathrooms": None, "map_url": None, "summary": ""}], 1, "")
        text = hook.build_addendum(q.qualify(["ابغى شقة"]), res, None, last_text="x")
        self.assertIn("لا تصف أي عقار بأنه «الوحيد»", text)
        self.assertNotIn("هي الوحيدة المتاحة", text)

    def test_the_only_claim_is_softened_unless_the_inventory_really_has_one(self):
        raw = "هذه الوحدة الوحيدة المتوفرة حاليًا"
        self.assertEqual(phrasing.polish(raw, customer_text="x"), "هذه الوحدة المتوفرة حاليًا")
        self.assertIn("الوحيدة", phrasing.polish(raw, customer_text="x", only_one_ok=True))


# ══ 6. «بكره» = tomorrow in Asia/Riyadh, never a weekend ═══════════════════════════════════════════════════════════════
class TomorrowInRiyadh(unittest.TestCase):
    CFG = {"viewing_hours": {"days": booking.DEFAULT_VIEWING_DAYS, "timezone": "Asia/Riyadh"}}

    def test_it_is_the_riyadh_calendar_not_utc(self):
        now = datetime(2026, 11, 17, 22, 0, tzinfo=timezone.utc)                 # Tue 22:00 UTC = Wed 01:00 in Riyadh -> «بكره» = Thursday 19
        self.assertEqual(str(booking.tomorrow_target(now)), "2026-11-19")
        now = datetime(2026, 11, 17, 20, 59, tzinfo=timezone.utc)                # Tue 23:59 in Riyadh -> Wednesday 18
        self.assertEqual(str(booking.tomorrow_target(now)), "2026-11-18")

    def test_friday_and_saturday_move_to_the_first_working_day(self):
        thursday = datetime(2026, 11, 19, 9, 0, tzinfo=timezone.utc)             # tomorrow = Friday 20 -> Sunday 22
        self.assertEqual(str(booking.tomorrow_target(thursday)), "2026-11-22")
        friday = datetime(2026, 11, 20, 9, 0, tzinfo=timezone.utc)               # tomorrow = Saturday 21 -> Sunday 22
        self.assertEqual(str(booking.tomorrow_target(friday)), "2026-11-22")
        late_thursday = datetime(2026, 11, 19, 22, 30, tzinfo=timezone.utc)      # already Friday 01:30 in Riyadh: tomorrow = Saturday -> Sunday 22
        self.assertEqual(str(booking.tomorrow_target(late_thursday)), "2026-11-22")

    def test_the_offices_own_closed_days_count(self):
        days = {"sun": [["10:00", "18:00"]], "mon": [], "tue": [["10:00", "18:00"]]}
        sunday = datetime(2026, 11, 22, 9, 0, tzinfo=timezone.utc)               # tomorrow = Monday (closed) -> Tuesday 24
        self.assertEqual(str(booking.tomorrow_target(sunday, "Asia/Riyadh", days)), "2026-11-24")

    def test_slots_start_on_that_day_and_never_on_a_weekend(self):
        now = datetime(2026, 11, 19, 9, 0, tzinfo=timezone.utc)
        slots = booking.generate_slots(now, self.CFG, from_date=booking.tomorrow_target(now))
        local = [s.astimezone(booking._zone("Asia/Riyadh")) for s in slots]
        self.assertTrue(local and str(local[0].date()) == "2026-11-22")
        self.assertTrue(all(s.weekday() not in (4, 5) for s in local))           # python: Fri=4, Sat=5

    def test_the_intro_tells_why_when_tomorrow_is_off(self):
        now = datetime(2026, 11, 19, 9, 0, tzinfo=timezone.utc)
        self.assertIn("خارج أوقات المعاينة", booking.tomorrow_intro(now, "Asia/Riyadh", booking.tomorrow_target(now)))
        wed = datetime(2026, 11, 18, 9, 0, tzinfo=timezone.utc)
        self.assertIn("مواعيد بكره", booking.tomorrow_intro(wed, "Asia/Riyadh", booking.tomorrow_target(wed)))

    def test_choosing_a_slot_by_بكره(self):
        now = datetime(2026, 11, 18, 9, 0, tzinfo=timezone.utc)                  # Wed -> tomorrow = Thursday 19
        slots = booking.generate_slots(now, self.CFG)
        pick = booking.parse_choice("بكره الساعة 10 ص", slots, "Asia/Riyadh", now=now, days_cfg=booking.DEFAULT_VIEWING_DAYS)
        self.assertIsNotNone(pick)
        self.assertEqual(str(slots[pick].astimezone(booking._zone("Asia/Riyadh")).date()), "2026-11-19")

    def test_mentions_tomorrow(self):
        for t in ("ابغى اشوفها بكره", "بكرة", "غداً", "tomorrow please"):
            self.assertTrue(booking.mentions_tomorrow(t), t)
        self.assertFalse(booking.mentions_tomorrow("ابغى معاينة"))


# ══ 7. carried-over fixes ═══════════════════════════════════════════════════════════════════════════════════════════
class Carried(unittest.TestCase):
    def test_the_default_embedding_model_is_multilingual_and_its_collections_are_a_new_space(self):
        from src.shared.core.config import LOCAL_EMBEDDING_DIMS, Settings
        s = Settings.model_construct()
        self.assertEqual(Settings.model_fields["embedding_local_model"].default, "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
        self.assertEqual(LOCAL_EMBEDDING_DIMS["sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"], 384)
        self.assertEqual(Settings.model_fields["qdrant_collection_suffix"].default, "_ml")
        from src.shared.qdrant_client import client as qc
        tid = uuid.uuid4()
        self.assertTrue(qc._tenant_collection(tid).endswith("_listings_ml"))
        self.assertTrue(qc.tenant_documents_collection(tid).endswith("_documents_ml"))
        self.assertTrue(qc.shared_knowledge_collection().endswith("_ml"))
        self.assertTrue(qc.semantic_cache_collection().endswith("_ml"))
        del s

    def test_the_customers_own_budget_is_not_an_invented_price(self):
        ok = output_guard.vet_answer("ضمن ميزانيتك 1,000,000 ريال عندنا شقة بـ 850,000 ريال", context="شقة 850,000 ريال", customer_texts=["ابغى شقة تحت مليون"])
        self.assertEqual(ok, [])
        self.assertEqual(output_guard.vet_answer("ميزانيتك 800,000 ريال", context="شقة 850,000 ريال", customer_texts=["بين 700 و800 ألف"]), [])
        self.assertIn("invented_price", output_guard.vet_answer("عندنا فيلا بـ 2,400,000 ريال", context="شقة 850,000 ريال", customer_texts=["ابغى شقة تحت مليون"]))
        self.assertIn("invented_price", output_guard.vet_answer("ميزانيتك 1,000,000 ريال", context="شقة 850,000 ريال", customer_texts=[]))        # nobody said it

    def test_the_ad_number_is_never_given_unprompted_even_for_a_different_district(self):
        """(Round 6 reverses the round-5 tier-3 exception: the number is given ONLY when the customer asks, or in the viewing confirmation.)"""
        ans = "ما لقيت في الملقا، هذا بديل في النرجس، رقم إعلان الهيئة 7100000001"
        self.assertIn("ad_number_unprompted", phrasing.behaviour_findings(ans, customer_line="ابغى شقة في الملقا", qual={}, first_contact=True))
        self.assertIn("ad_number_unprompted", phrasing.behaviour_findings(ans, customer_line="ابغى شقة في الملقا", qual={}, first_contact=False))
        self.assertNotIn("7100000001", phrasing.polish(ans, customer_text="ابغى شقة في الملقا", first_reply=True))
        self.assertNotIn("7100000001", phrasing.polish(ans, customer_text="ابغى شقة في الملقا", first_reply=False))

    def test_the_hook_does_not_show_the_ad_number_unless_asked(self):
        import inspect
        from src.sales import hook
        src = inspect.getsource(hook._before_llm)
        self.assertIn("show_ad_number = phrasing.asks_for_ad_number(text)", src)
        self.assertNotIn("match.tier == 3", src)


class RateLimitFallback(unittest.IsolatedAsyncioTestCase):
    def client(self):
        from src.ai_workers.llm_invoker.client import GeminiLLMClient
        return GeminiLLMClient.__new__(GeminiLLMClient)

    @staticmethod
    def limit_error(retry_after="1"):
        from openai import RateLimitError
        import httpx
        resp = httpx.Response(429, headers={"retry-after": retry_after}, request=httpx.Request("POST", "https://x"))
        return RateLimitError("rate limited", response=resp, body=None)

    async def test_one_wait_and_retry_absorbs_a_short_rate_limit(self):
        calls = []

        async def create(model):
            calls.append(model)
            if len(calls) == 1:
                raise self.limit_error("2")
            return "ok"

        with patch("asyncio.sleep", AsyncMock()) as sleep:
            self.assertEqual(await self.client()._create_with_rate_limit_fallback(create, "m1"), "ok")
        self.assertEqual(calls, ["m1", "m1"])
        self.assertEqual(sleep.await_args.args[0], 2.0)                                          # the provider's Retry-After, capped at 5 s

    async def test_the_wait_is_capped(self):
        self.assertEqual(self.client()._retry_after_seconds(self.limit_error("120")), 5.0)
        self.assertEqual(self.client()._retry_after_seconds(RuntimeError("no response")), 2.0)

    async def test_a_configured_fallback_model_is_used_when_still_limited(self):
        calls = []

        async def create(model):
            calls.append(model)
            if model == "big":
                raise self.limit_error("0")
            return "from-fallback"

        from src.ai_workers.llm_invoker import client as mod
        with patch("asyncio.sleep", AsyncMock()), patch.object(mod.settings, "llm_rate_limit_fallback_model", "small"):
            self.assertEqual(await self.client()._create_with_rate_limit_fallback(create, "big"), "from-fallback")
        self.assertEqual(calls, ["big", "big", "small"])

    async def test_without_a_fallback_model_the_limit_is_raised_after_one_retry(self):
        from openai import RateLimitError

        async def create(model):
            raise self.limit_error("0")

        with patch("asyncio.sleep", AsyncMock()), self.assertRaises(RateLimitError):
            await self.client()._create_with_rate_limit_fallback(create, "m")


class WindowsScripts(unittest.TestCase):
    def test_eval_embeddings_imports_without_the_posix_only_resource_module(self):
        for name in [n for n in sys.modules if n == "scripts.eval_embeddings"]:
            del sys.modules[name]
        with patch.dict(sys.modules, {"resource": None, "psutil": None}):
            import importlib
            mod = importlib.import_module("scripts.eval_embeddings")
            self.assertIsNone(mod.peak_mb())                                                     # no psutil, no resource: «n/a», never a crash
        self.assertNotIn("import resource\n", open(mod.__file__, encoding="utf-8").read().split("def peak_mb")[0])

    def test_force_utf8_lets_arabic_print_on_a_legacy_code_page(self):
        import io
        from scripts import _console
        raw = io.BytesIO()
        stream = io.TextIOWrapper(raw, encoding="cp1252", errors="strict")
        with patch.object(sys, "stdout", stream), patch.object(sys, "stderr", io.TextIOWrapper(io.BytesIO(), encoding="cp1252")):
            with self.assertRaises(UnicodeEncodeError):
                print("شقة في النرجس")                                                           # what a Windows console used to do
                stream.flush()
        raw2 = io.BytesIO()
        stream2 = io.TextIOWrapper(raw2, encoding="cp1252", errors="strict")
        with patch.object(sys, "stdout", stream2), patch.object(sys, "stderr", io.TextIOWrapper(io.BytesIO(), encoding="cp1252")):
            _console.force_utf8()
            print("شقة في النرجس")
            stream2.flush()
        self.assertIn("شقة".encode("utf-8"), raw2.getvalue())

    def test_the_arabic_printing_scripts_call_it(self):
        import pathlib
        scripts = pathlib.Path(__file__).resolve().parents[1] / "scripts"
        for name in ("eval_bot.py", "eval_embeddings.py", "reindex_listings.py", "run_simulation.py", "simulate_whatsapp.py"):
            self.assertIn("force_utf8", (scripts / name).read_text(encoding="utf-8"), name)


if __name__ == "__main__":
    unittest.main()
