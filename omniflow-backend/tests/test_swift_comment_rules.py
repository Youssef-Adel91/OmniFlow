"""Facebook / Instagram comment rules (Swift Home round 2): a pure compliment gets only a short public line, the public line rotates between 5+ wordings (never the same one twice
in a row under a post), prices are stripped from the private reply AFTER the model wrote it, and an abusive comment is hidden + audited + reported to the team with no public reply."""
import random
import re
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import tests  # noqa: F401
from src.ai_workers.outbound_dispatcher import worker as dispatcher
from src.channel_adapters.instagram import comment_actions, comment_moderation as mod, comment_policy
from src.shared.db.models import AuditLog
from src.shared.services import notifications, tenant_prefs
from tests.test_comment_replies import IngestionTestCase
from tests.test_instagram_webhook import feed_comment_payload

FIGURES = re.compile(r"[0-9٠-٩۰-۹]|ريال|SAR|ر\.?\s?س|\$", re.I)


class PraiseTests(unittest.TestCase):
    def test_pure_compliments(self):
        for t in ("ما شاء الله، خدمة ممتازة وتعامل راقي 👏", "شكراً لكم", "رائع جداً", "Great service, thank you!", "الله يعطيكم العافية"):
            self.assertTrue(mod.is_pure_praise(t), t)

    def test_a_compliment_with_a_question_a_request_a_number_or_a_but_is_answered_normally(self):
        for t in ("خدمة ممتازة، كم السعر؟", "ممتاز، ابغى معلومات", "رائع! تواصلوا معي", "ممتاز لكن بطيئين", "خدمة ممتازة 5 نجوم", "great, how much is it?", "هل الخدمة ممتازة؟", "كم سعر الفحص الميداني؟"):
            self.assertFalse(mod.is_pure_praise(t), t)

    def test_insults_and_neutral_text_are_not_praise(self):
        for t in ("انتم نصابين", "هل تقدمون الفحص الميداني؟", "الفحص الميداني"):
            self.assertFalse(mod.is_pure_praise(t), t)


class PraiseDecisionTests(IngestionTestCase):
    def begin(self):
        self.start(mode="public_and_private")
        self.template = AsyncMock(return_value="تم")
        p = patch.object(comment_actions, "post_public_template", self.template)
        p.start()
        self.addCleanup(p.stop)

    async def test_praise_gets_the_public_line_only_and_the_post_id_is_passed_for_rotation(self):
        self.begin()
        payload = feed_comment_payload(comment_id="7_1", text="ما شاء الله خدمة ممتازة")
        payload["entry"][0]["changes"][0]["value"]["post_id"] = "7_post"
        await self.post(payload)
        self.assertEqual(self.events(), [])
        self.template.assert_awaited_once()
        self.assertEqual(self.template.await_args.kwargs["post_id"], "7_post")

    async def test_praise_in_private_dm_mode_also_gets_only_a_public_line(self):
        self.start(mode="private_dm")
        t = AsyncMock(return_value="تم")
        with patch.object(comment_actions, "post_public_template", t):
            await self.post(feed_comment_payload(comment_id="7_2", text="رائع جداً"))
        self.assertEqual((self.events(), t.await_count), ([], 1))


class VariantTests(unittest.TestCase):
    def test_at_least_five_variants_each_greeting_by_name_and_without_figures(self):
        self.assertGreaterEqual(len(mod.PUBLIC_VARIANTS), 5)
        self.assertEqual(len(set(mod.PUBLIC_VARIANTS)), len(mod.PUBLIC_VARIANTS))
        for v in mod.PUBLIC_VARIANTS:
            self.assertIn("{name}", v)
            self.assertNotRegex(v, r"[0-9٠-٩]")

    def test_never_the_same_variant_twice_in_a_row_and_all_variants_get_used(self):
        rng, last, seen = random.Random(7), None, set()
        for _ in range(300):
            text, idx = mod.pick_public_variant("سارة محمد", last, rng)
            self.assertNotEqual(idx, last)
            self.assertIn("سارة", text)
            self.assertNotIn("محمد", text)
            self.assertNotIn("{name}", text)
            seen.add(idx)
            last = idx
        self.assertEqual(seen, set(range(len(mod.PUBLIC_VARIANTS))))

    def test_a_missing_name_leaves_no_double_space(self):
        text, _ = mod.pick_public_variant(None, None, random.Random(1))
        self.assertNotIn("  ", text)

    def test_only_the_default_template_rotates(self):
        self.assertTrue(mod.is_default_public_template(tenant_prefs.DEFAULT_PUBLIC_TEMPLATE))
        self.assertTrue(mod.is_default_public_template(mod.PUBLIC_VARIANTS[3]))
        self.assertFalse(mod.is_default_public_template("أهلاً {name}، نص المكتب الخاص"))


class RotationUnderAPostTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store: dict[str, str] = {}
        self.posted: list[str] = []

        async def get_raw(k):
            return self.store.get(k)

        async def set_raw(k, v, ttl=None):
            self.store[k] = v

        async def send(*, comment_id, text, access_token):
            self.posted.append(text)
            return {"id": "x"}

        self.patches = [patch.object(comment_actions.redis_mgr, "get_raw", get_raw), patch.object(comment_actions.redis_mgr, "set_raw", set_raw),
                        patch.object(comment_actions, "page_access_token", AsyncMock(return_value="t")),
                        patch.object(comment_actions.meta_client, "send_comment_reply", send),
                        patch.object(comment_actions.channel_health, "note_success", AsyncMock())]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def prefs(self, template):
        return patch.object(comment_actions.tenant_prefs, "get_prefs", AsyncMock(return_value={"social_comments": {"public_template": template}}))

    async def test_forty_comments_under_one_post_never_repeat_the_previous_wording(self):
        tid = uuid.uuid4()
        with self.prefs(tenant_prefs.DEFAULT_PUBLIC_TEMPLATE):
            for i in range(40):
                await comment_actions.post_public_template(tid, platform="facebook", comment_id=f"c{i}", sender_name="سارة", post_id="P1")
        self.assertEqual(len(self.posted), 40)
        self.assertTrue(all(a != b for a, b in zip(self.posted, self.posted[1:])))
        self.assertGreaterEqual(len(set(self.posted)), 5)
        self.assertTrue(all(t.startswith(("أهلاً", "حيّاك", "شكر", "مرحباً", "نشكرك")) and "سارة" in t for t in self.posted))

    async def test_a_tenant_written_template_is_posted_verbatim_every_time(self):
        with self.prefs("أهلاً {name}، يسعدنا خدمتك"):
            for i in range(3):
                await comment_actions.post_public_template(uuid.uuid4(), platform="facebook", comment_id=f"c{i}", sender_name="خالد", post_id="P")
        self.assertEqual(set(self.posted), {"أهلاً خالد، يسعدنا خدمتك"})


FAKE_LLM = {
    "ar": "أهلاً بك 🌟. الفحص الميداني بسعر 850,000 ريال شامل. نرتّب لك الموعد على الخاص",
    "en": "Hello! The field inspection costs SAR 1,200 or $320 in total. We can book a visit this week.",
    "hindi_digits": "أهلاً بك. السعر ٨٥٠٠٠ ر.س للخدمة. ويمكن الدفع على ٣ دفعات ١٢٠٠ ريال. تواصل معنا",
    "persian_digits": "الفحص بـ ۱۲۰۰ ريال فقط. نخدمك بكل سرور",
    "currency_only": "الخدمة تكلّف عدة آلاف من الريالات أو 5 دولارات. بانتظارك",
}


class PrivateFilterTests(unittest.IsolatedAsyncioTestCase):
    async def run_filter(self, text, allow=False):
        msg = SimpleNamespace(text=text, tenant_id=uuid.uuid4())
        sc = {"allow_price_in_private": allow}
        with patch.object(tenant_prefs, "get_prefs", AsyncMock(return_value={"social_comments": sc})):
            return await dispatcher._private_safe_text(msg)

    async def test_fake_llm_outputs_in_arabic_english_and_indic_digits_lose_every_figure(self):
        for name, text in FAKE_LLM.items():
            out = await self.run_filter(text)
            self.assertNotRegex(out, FIGURES, (name, out))
            self.assertEqual(out.count(mod.PRICE_NOTICE), 1, (name, out))
            self.assertNotIn("  ", out)

    async def test_sentences_without_figures_are_kept_as_written(self):
        out = await self.run_filter(FAKE_LLM["ar"])
        self.assertIn("نرتّب لك الموعد على الخاص", out)
        self.assertIn("أهلاً بك 🌟", out)
        out = await self.run_filter(FAKE_LLM["en"])
        self.assertIn("We can book a visit this week.", out)

    async def test_a_text_without_any_figure_is_untouched(self):
        text = "أهلاً بك، حدّثنا عن طلبك. نرتّب لك الفحص الميداني"
        self.assertEqual(await self.run_filter(text), text)

    async def test_with_price_allowed_in_private_the_full_text_is_sent(self):
        self.assertEqual(await self.run_filter(FAKE_LLM["ar"], allow=True), FAKE_LLM["ar"])

    def test_a_decimal_or_thousand_separator_does_not_split_the_sentence(self):
        out, changed = mod.strip_prices("التكلفة 1.5 مليون ريال تقريباً. تواصل معنا")
        self.assertTrue(changed)
        self.assertEqual(out, f"{mod.PRICE_NOTICE}. تواصل معنا")


class AbusiveCommentTests(IngestionTestCase):
    async def test_the_webhook_hides_audits_and_alerts_and_never_replies_publicly(self):
        self.start(mode="public_and_private")
        hide, template, audit = AsyncMock(return_value=True), AsyncMock(), AsyncMock()
        for p in (patch.object(comment_actions, "hide_comment_for_tenant", hide), patch.object(comment_actions, "post_public_template", template),
                  patch.object(comment_actions, "audit_and_alert_hidden", audit)):
            p.start()
            self.addCleanup(p.stop)
        await self.post(feed_comment_payload(comment_id="8_1", text="انتم نصابين وحرامية"))
        hide.assert_awaited_once()
        audit.assert_awaited_once()
        kw = audit.await_args.kwargs
        self.assertEqual((kw["comment_id"], kw["reason"], kw["hidden"], kw["platform"]), ("8_1", "abusive", True, "facebook"))
        self.assertEqual((template.await_count, self.events()), (0, []))

    async def test_audit_row_and_team_notification_content(self):
        session = MagicMock()
        session.add = MagicMock()
        cm = MagicMock()
        cm.__aenter__ = AsyncMock(return_value=session)
        cm.__aexit__ = AsyncMock(return_value=False)
        notify = AsyncMock(return_value=2)
        tid = uuid.uuid4()
        with patch.object(comment_actions, "get_tenant_session", return_value=cm), patch.object(notifications, "notify_safe", notify):
            await comment_actions.audit_and_alert_hidden(tid, platform="instagram", comment_id="ig_9", reason="abusive", hidden=True, text="انتم نصابين", sender_name="Omar Ali")
        row = session.add.call_args.args[0]
        self.assertIsInstance(row, AuditLog)
        self.assertEqual((row.tenant_id, row.action, row.entity_type, row.entity_id), (tid, "comment.hidden", "comment", "ig_9"))
        self.assertEqual((row.details["reason"], row.details["platform"], row.details["hidden"]), ("abusive", "instagram", True))
        notify.assert_awaited_once()
        self.assertEqual(notify.await_args.args[2], "comment_hidden")
        self.assertIn("لم نردّ علنًا", notify.await_args.args[4])
        self.assertEqual(notify.await_args.kwargs["dedupe_key"], "comment_hidden:ig_9")

    async def test_a_failed_hide_is_audited_as_a_failure_and_asks_the_team_to_hide_it_by_hand(self):
        session = MagicMock()
        cm = MagicMock()
        cm.__aenter__ = AsyncMock(return_value=session)
        cm.__aexit__ = AsyncMock(return_value=False)
        notify = AsyncMock(return_value=1)
        with patch.object(comment_actions, "get_tenant_session", return_value=cm), patch.object(notifications, "notify_safe", notify):
            await comment_actions.audit_and_alert_hidden(uuid.uuid4(), platform="facebook", comment_id="c1", reason="abusive", hidden=False, text="x", sender_name=None)
        self.assertEqual(session.add.call_args.args[0].action, "comment.hide_failed")
        self.assertIn("يدويًا", notify.await_args.args[4])

    async def test_an_audit_failure_never_breaks_the_webhook(self):
        with patch.object(comment_actions, "get_tenant_session", side_effect=RuntimeError("db down")):
            await comment_actions.audit_and_alert_hidden(uuid.uuid4(), platform="facebook", comment_id="c", reason="abusive", hidden=True, text="x", sender_name=None)

    def test_the_notification_kind_exists(self):
        self.assertIn("comment_hidden", notifications.KINDS)


if __name__ == "__main__":
    unittest.main()
