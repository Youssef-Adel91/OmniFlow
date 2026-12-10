"""Round 6 (after #58): structlog's reserved `event`, English customers answered in English, saying HOW an alternative differs, the Hai'a ad number only on request / in the
viewing confirmation, no «أبغى معاينة» when a viewing is booked, services: confirm-and-notify (default) vs hand-over-and-stop, UTF-8 reports and plain «أرض»."""
import io
import os
import tempfile
import unittest
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import tests  # noqa: F401
from src.sales import booking, hook, intents, lang, matcher, output_guard, phrasing, qualification as q
from src.shared.services import tenant_prefs

TENANT = uuid.uuid4()


def card(i, typ, district, price, beds, ad=None):
    return {"listing_id": str(i), "rega_ad_number": ad or f"710000000{i}", "type": typ, "type_ar": matcher.TYPE_AR[typ], "city": "الرياض", "district": district, "price": float(price),
            "area_sqm": None, "bedrooms": beds, "bathrooms": None, "map_url": None, "summary": ""}


# ══ 1. structlog: the real failure ═════════════════════════════════════════════════════════════════════════════════
class StructlogReservesEvent(unittest.TestCase):
    def test_the_bug_is_real_and_the_fix_is_in_place(self):
        import structlog
        with self.assertRaises(TypeError):
            structlog.get_logger("t").info("sent", event="x")                                     # what the invoker did AFTER publishing the reply
        structlog.get_logger("t").info("sent", sales_event="x")
        import inspect
        from src.ai_workers.llm_invoker import worker
        src = inspect.getsource(worker.LLMInvokerWorker._process_message)
        self.assertIn("sales_event=sres.event", src)
        self.assertNotIn("event=sres.event", src.replace("sales_event=sres.event", ""))


# ══ 2. English customers are answered in English ═══════════════════════════════════════════════════════════════════════
class EnglishCustomers(unittest.TestCase):
    ENGLISH = ("I'm looking for a 3 bedroom apartment under 1.2M", "how much is the villa", "Hello, do you have villas in Al Narjis?", "stop messaging me", "can I talk to a human?")
    ARABIC = ("ابغى شقة ٣ غرف تحت مليون", "كم سعر الفيلا؟", "عايز شقة في النرجس", "أريد شقة في الرياض", "ابغى apartment في النرجس", "السلام عليكم")

    def test_detection(self):
        for t in self.ENGLISH:
            self.assertTrue(lang.is_english(t), t)
        for t in self.ARABIC + ("1.2M", "👍", "٣٠٠", ""):
            self.assertFalse(lang.is_english(t), t)                                                # every Arabic dialect, mixed lines and no-letter lines are NOT English

    def test_every_fixed_arabic_reply_has_an_english_version_with_the_same_shape(self):
        for key, ar in intents.REPLIES_AR.items():
            self.assertIn(key, lang.REPLIES_EN, key)
            self.assertFalse(lang.arabic_dominant(lang.REPLIES_EN[key]), key)
            self.assertEqual(lang.REPLIES_EN[key].count("?") > 0, "؟" in ar, key)               # a question stays a question, a statement stays a statement
        self.assertEqual(lang.reply("opt_out", "stop messaging me", intents.REPLIES_AR), lang.REPLIES_EN["opt_out"])
        self.assertEqual(lang.reply("opt_out", "وقف الرسائل", intents.REPLIES_AR), intents.REPLIES_AR["opt_out"])

    def test_the_english_qualification_questions_exist_for_every_field(self):
        self.assertEqual(set(lang.QUESTIONS_EN), set(q.QUESTIONS_AR))
        self.assertTrue(all(v.endswith("?") for v in lang.QUESTIONS_EN.values()))

    def test_the_prompt_tells_the_model_to_answer_in_english_and_uses_the_english_question(self):
        for text in ("I'm looking for a 3 bedroom apartment under 1.2M", "how much is the villa"):
            qual = q.qualify([text])
            res = matcher.match_cards([card(1, "apartment", "Al Narjis", 850_000, 3), card(2, "villa", "Al Narjis", 1_950_000, 5)], {**qual, "district": None}, price_question=True)
            ask = q.next_question(qual, last_text=text)
            addendum = hook.build_addendum(qual, res, ask, last_text=text, first_contact=True)
            self.assertIn("answer in English only", addendum, text)
            if ask:
                self.assertIn(lang.QUESTIONS_EN[ask[0]], addendum, text)

    def test_arabic_dialects_do_not_get_the_english_rule(self):
        for text in self.ARABIC:
            qual = q.qualify([text])
            addendum = hook.build_addendum(qual, matcher.MatchResult(), None, last_text=text, first_contact=True)
            self.assertNotIn("answer in English only", addendum, text)

    def test_english_booking_texts(self):
        slot = datetime(2026, 11, 22, 7, 0, tzinfo=timezone.utc)
        self.assertEqual(booking.format_slot(slot, "Asia/Riyadh", "en"), "Sunday 22 November – 10:00 AM")
        self.assertEqual(booking.format_slot(slot, "Asia/Riyadh"), "الأحد 22 نوفمبر – 10:00 ص")          # Arabic unchanged
        offer = booking.format_offer([slot], "Asia/Riyadh", lang="en")
        self.assertIn("1) Sunday 22 November", offer)
        self.assertNotRegex(offer, "[؀-ۿ]")
        self.assertNotRegex(booking.format_confirmation(slot, "Asia/Riyadh", "Riyadh office", "7100000001", lang="en"), "[؀-ۿ]")

    def test_the_deterministic_inventory_reply_in_english(self):
        res = matcher.match_cards([card(1, "apartment", "النرجس", 850_000, 3)], {"property_type": "apartment", "district": "النرجس", "budget_max": 1_000_000.0})
        text = matcher.render_reply(res, show_ad_number=False, lang="en")
        self.assertIn("apartment in النرجس, 850,000 SAR, 3 bedrooms", text)
        self.assertTrue(text.endswith("Would you like me to arrange a viewing?"))


# ══ 3. the reply says HOW an alternative differs; the ad number only on request ═════════════════════════════════════════
class DifferenceNotice(unittest.TestCase):
    INV = [card(1, "apartment", "النرجس", 850_000, 3), card(2, "apartment", "الياسمين", 620_000, 2), card(3, "villa", "النرجس", 2_400_000, 5)]

    def notice(self, requested, lang_="ar", inv=None):
        res = matcher.match_cards(inv or self.INV, requested)
        return res, matcher.difference_notice(res, requested, lang=lang_)

    def test_other_district(self):
        res, n = self.notice({"property_type": "apartment", "district": "التجمع", "budget_max": 1_000_000.0})
        self.assertEqual(res.tier, 3)
        self.assertEqual(n, "حاليًا ما عندنا شي في التجمع بنفس المواصفات، هذي أقرب الخيارات:")           # the fixed sentence (demo polish), written by the code
        self.assertEqual(self.notice({"property_type": "apartment", "district": "التجمع", "budget_max": 1_000_000.0}, "en")[1], "We don't currently have anything in التجمع with the same specs; these are the closest options:")

    def test_other_number_of_rooms(self):
        res, n = self.notice({"property_type": "apartment", "district": "النرجس", "rooms": 4, "budget_max": 1_000_000.0})
        self.assertEqual(res.tier, 2)
        self.assertEqual(n, "ما لقيت بـ 4 غرف بالضبط، هذا الأقرب.")

    def test_above_the_budget(self):
        res, n = self.notice({"property_type": "apartment", "district": "النرجس", "budget_max": 800_000.0}, inv=[card(1, "apartment", "النرجس", 850_000, 3)])
        self.assertEqual(res.tier, 4)
        self.assertIn("فوق ميزانيتك قليلًا", n)

    def test_other_type(self):
        res = matcher.MatchResult([card(3, "villa", "النرجس", 2_400_000, 5)], 3, "")
        self.assertIn("ما لقيت شقة، هذا فيلا", matcher.difference_notice(res, {"property_type": "apartment", "district": "النرجس"}))

    def test_exactly_what_was_asked_needs_no_notice(self):
        res, n = self.notice({"property_type": "apartment", "district": "النرجس", "rooms": 3, "budget_max": 1_000_000.0})
        self.assertEqual((res.tier, n), (1, ""))

    def test_the_notice_is_added_only_when_the_model_did_not_say_it(self):
        notice = "ما لقيت في التجمع، هذا بديل في حي النرجس."
        self.assertEqual(phrasing.ensure_difference_notice("عندنا شقة بسعر 850,000 ريال.\nتحب أرتب لك معاينة؟", notice).splitlines()[0], notice)
        said = "ما لقيت في التجمع، لكن عندنا بديل في النرجس بسعر 850,000 ريال."
        self.assertEqual(phrasing.ensure_difference_notice(said, notice), said)
        greeted = phrasing.ensure_difference_notice("وعليكم السلام\nعندنا شقة بسعر 850,000 ريال.", notice).splitlines()
        self.assertEqual((greeted[0], greeted[1]), ("وعليكم السلام", notice))                      # after the greeting line
        self.assertEqual(phrasing.ensure_difference_notice("hello", ""), "hello")

    def test_the_ad_number_is_never_unprompted_and_is_in_the_viewing_confirmation(self):
        answer = "عندنا شقة بسعر 850,000 ريال، رقم إعلان الهيئة 7100000001."
        for first in (True, False):
            self.assertNotIn("7100000001", phrasing.polish(answer, customer_text="كم السعر؟", first_reply=first))
            self.assertIn("ad_number_unprompted", phrasing.behaviour_findings(answer, customer_line="كم السعر؟", qual={}, first_contact=first))
        self.assertIn("7100000001", phrasing.polish(answer, customer_text="ما رقم الإعلان؟"))
        slot = datetime(2026, 11, 22, 7, 0, tzinfo=timezone.utc)
        self.assertIn("رقم إعلان الهيئة للعقار: 7100000001", booking.format_confirmation(slot, "Asia/Riyadh", None, "7100000001"))
        self.assertNotIn("رقم إعلان", booking.format_confirmation(slot, "Asia/Riyadh", None, None))


# ══ 4. a booked viewing: no «أبغى معاينة» ═════════════════════════════════════════════════════════════════════════════
class BookedViewingNoBookingPrompt(unittest.TestCase):
    def test_after_the_clarifying_question_a_viewing_request_shows_the_existing_booking(self):
        for text in ("ابغى اشوفها بكره", "ابغى اشوفها", "ابي اشوفها بكرة"):
            self.assertEqual(intents.route_turn(text, has_appointment=True, pending="change_or_listing"), "booking_existing", text)
        for text in ("ابغى اشوف خيارات ثانية", "عقار ثاني"):
            self.assertEqual(intents.route_turn(text, has_appointment=True, pending="change_or_listing"), "qualify", text)

    def test_the_prompt_forbids_the_phrase_when_a_viewing_is_booked(self):
        qual = q.qualify(["ابغى شقة"])
        with_ap = hook.build_addendum(qual, matcher.MatchResult(), None, last_text="x", has_appointment=True)
        self.assertIn("لدى العميل موعد معاينة محجوز", with_ap)
        self.assertNotIn("وقل له يكتب «أبغى معاينة»", with_ap)
        self.assertIn("وقل له يكتب «أبغى معاينة»", hook.build_addendum(qual, matcher.MatchResult(), None, last_text="x"))

    def test_polish_removes_the_stray_line_and_the_prompt_sentence(self):
        self.assertEqual(phrasing.polish("عندك موعد محجوز.\nأبغى معاينة", customer_text="x"), "عندك موعد محجوز.")
        self.assertEqual(phrasing.polish("عندك موعد محجوز.\nهل تكتب «أبغى معاينة»؟", customer_text="x", has_appointment=True), "عندك موعد محجوز.")
        self.assertIn("أبغى معاينة", phrasing.polish("عجبتك؟ اكتب «أبغى معاينة» وأرتب لك الموعد.", customer_text="x", has_appointment=False))      # no booking yet: the invitation stays

    def test_the_stray_line_is_removed_with_or_without_diacritics_or_the_other_spelling(self):
        for line in ("أبغى معاينة", "«أبغى معاينة»", "ابغى معاينه", "أبْغى معاينة."):
            self.assertEqual(phrasing.strip_booking_prompt(f"تمام\n{line}", has_appointment=False), "تمام", line)


# ══ 5. services the office has not confirmed ═══════════════════════════════════════════════════════════════════════════
class ServiceQuestionMode(unittest.TestCase):
    def test_default_is_confirm_and_notify(self):
        sales = tenant_prefs.with_defaults("sales", None)
        self.assertEqual(sales["service_question_mode"], "confirm_and_notify")
        self.assertEqual(tenant_prefs.Sales(service_question_mode="handoff_and_stop").service_question_mode, "handoff_and_stop")
        with self.assertRaises(Exception):
            tenant_prefs.Sales(service_question_mode="whatever")

    def test_the_notify_reply_leaves_the_customer_with_an_answer_and_does_not_say_he_was_handed_over(self):
        for table in (intents.REPLIES_AR, lang.REPLIES_EN):
            self.assertIn("service_question_notify", table)
        self.assertNotIn("حوّلتك", intents.REPLIES_AR["service_question_notify"])
        self.assertIn("أبلغته", intents.REPLIES_AR["service_question_notify"])
        self.assertIn("حوّلتك", intents.REPLIES_AR["service_question"])                              # the old mode keeps the old wording
        self.assertEqual(phrasing.unverified_service_claims(intents.REPLIES_AR["service_question_notify"], ""), [])

    def test_there_is_a_notification_kind_for_it(self):
        from src.shared.services.notifications import KINDS
        self.assertIn("service_question", KINDS)


# ══ 6. reports and plain «أرض» ═════════════════════════════════════════════════════════════════════════════════════════
class ReportAndPlainLand(unittest.TestCase):
    def test_the_report_is_written_as_utf_8_by_python(self):
        from scripts import eval_bot
        rep = eval_bot.Report(mode="live")
        rep.live.append(("s10_out_of_scope", "كم سعر الذهب اليوم؟", "ما عندي معلومة عن الذهب", ["price_dodged"]))
        text = eval_bot.render(rep)
        self.assertIn("s10_out_of_scope", text)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "report.txt")
            eval_bot.write_report(path, text)
            raw = open(path, "rb").read()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))                                           # BOM: PowerShell / Notepad read it as UTF-8
        decoded = raw.decode("utf-8-sig")
        self.assertIn("كم سعر الذهب اليوم؟", decoded)                                               # the Arabic is intact, not mojibake
        self.assertNotIn("Ø", decoded)

    def test_the_title_of_a_scenario_is_printed_next_to_its_id(self):
        from scripts import eval_bot
        sid, desc = next((s[0], s[1]) for s in eval_bot._scenarios())
        self.assertEqual(eval_bot._title(sid), str(desc))
        self.assertEqual(eval_bot._title("no_such"), "")

    def test_the_out_option_exists(self):
        import inspect
        from scripts import eval_bot
        self.assertIn("--out", inspect.getsource(eval_bot.main))

    def test_land_is_written_without_vowel_marks(self):
        for raw, want in (("عندنا أرْض في النرجس", "عندنا أرض في النرجس"), ("الأَرْض مناسبة", "الأرض مناسبة"), ("أرضٌ ثانية", "أرض ثانية"), ("شقّة وفيلّا", "شقة وفيلا")):
            self.assertEqual(phrasing.normalize_type_words(raw), want)
            self.assertEqual(phrasing.polish(raw, customer_text="x"), want)
        self.assertEqual(phrasing.normalize_type_words("أرضية الغرفة"), "أرضية الغرفة")           # other words untouched


try:
    from tests.test_credits import CreditsBase, InvokerQuotaTests
    HAVE_DB = True
except Exception:                                                                                 # pragma: no cover
    CreditsBase = unittest.IsolatedAsyncioTestCase
    InvokerQuotaTests = None
    HAVE_DB = False


@unittest.skipUnless(HAVE_DB, "needs the credits test fixtures (PostgreSQL + Redis)")
class InvokerRound6(CreditsBase):
    make = InvokerQuotaTests.make if InvokerQuotaTests else None
    run_one = InvokerQuotaTests.run_one if InvokerQuotaTests else None

    async def go(self, model_text, *, customer_text, match=None, requested=None, hook_result=None, has_appointment=False, show_ad=False):
        from src.ai_workers.llm_invoker import worker as invoker
        from src.ai_workers.llm_invoker.client import LLMResponse
        from src.shared.core.config import get_settings
        worker, decision = self.make()
        decision.event.text_content = customer_text
        self.llm.return_value = LLMResponse(text=model_text, model_used="gpt-4o-mini", tier="L1", input_tokens=10, output_tokens=5, total_tokens=15, latency_ms=1, finish_reason="STOP")
        res = hook_result or hook.HookResult(system_addendum="عقارات: شقة في حي النرجس، 850,000 ريال", event="qualified", match=match, requested=requested, has_appointment=has_appointment, show_ad_number=show_ad)
        for p in (patch.object(get_settings(), "feature_sales_closing", True), patch.object(hook, "before_llm", AsyncMock(return_value=res)), patch.object(hook, "after_reply", AsyncMock()),
                  patch.object(hook, "mark_replied", AsyncMock()), patch.object(invoker, "get_company_context", AsyncMock(return_value="")),
                  patch.object(invoker.redis_mgr, "get_conversation_history", AsyncMock(return_value=[]))):
            p.start()
            self.addCleanup(p.stop)
        await self.run_one(worker, decision)
        return worker._publish_outbound.await_args.kwargs["text"], worker

    async def test_a_fixed_reply_is_published_and_logged_without_a_typeerror(self):
        worker, decision = self.make()
        res = hook.HookResult(reply="أكيد", event="booking_offer")
        from src.ai_workers.llm_invoker import worker as invoker
        from src.shared.core.config import get_settings
        for p in (patch.object(get_settings(), "feature_sales_closing", True), patch.object(hook, "before_llm", AsyncMock(return_value=res)), patch.object(hook, "after_reply", AsyncMock()),
                  patch.object(hook, "mark_replied", AsyncMock())):
            p.start()
            self.addCleanup(p.stop)
        await self.run_one(worker, decision)                                                       # used to raise TypeError at log.info(..., event=...) AFTER publishing
        worker._publish_outbound.assert_awaited_once()

    async def test_an_arabic_answer_to_an_english_customer_is_replaced_by_an_english_one(self):
        res = matcher.match_cards([card(1, "apartment", "النرجس", 850_000, 3)], {"property_type": "apartment", "district": "النرجس", "budget_max": 1_200_000.0})
        text, _ = await self.go("عندنا شقة في حي النرجس بسعر 850,000 ريال. تحب أرتب لك معاينة؟", customer_text="I'm looking for a 3 bedroom apartment under 1.2M", match=res,
                                requested={"property_type": "apartment", "district": "النرجس", "budget_max": 1_200_000.0})
        self.assertFalse(lang.arabic_dominant(text), text)
        self.assertIn("850,000 SAR", text)

    async def test_an_english_answer_to_an_english_customer_is_left_alone(self):
        text, _ = await self.go("We have an apartment in Al Narjis for 850,000 SAR. Would you like a viewing?", customer_text="how much is the apartment")
        self.assertIn("850,000 SAR", text)
        self.assertNotRegex(text, "[؀-ۿ]")

    async def test_an_arabic_customer_still_gets_arabic(self):
        text, _ = await self.go("عندنا شقة في حي النرجس بسعر 850,000 ريال.", customer_text="كم سعر الشقة؟")
        self.assertIn("شقة في حي النرجس", text)

    async def test_the_difference_is_stated_when_the_model_forgot(self):
        res = matcher.match_cards([card(1, "apartment", "النرجس", 850_000, 3)], {"property_type": "apartment", "district": "التجمع", "budget_max": 1_000_000.0})
        text, _ = await self.go("عندنا شقة في حي النرجس بسعر 850,000 ريال. تحب أرتب لك معاينة؟", customer_text="ابغى شقة في التجمع تحت مليون", match=res,
                                requested={"property_type": "apartment", "district": "التجمع", "budget_max": 1_000_000.0})
        self.assertTrue(text.startswith("حاليًا ما عندنا شي في التجمع بنفس المواصفات، هذي أقرب الخيارات:"), text)
        self.assertIn("شقة في حي النرجس", text)
        self.assertNotRegex(text, r"\d{10}")                                                         # and no ad number

    async def test_no_notice_when_the_model_already_said_it_or_the_match_is_exact(self):
        res = matcher.match_cards([card(1, "apartment", "النرجس", 850_000, 3)], {"property_type": "apartment", "district": "التجمع", "budget_max": 1_000_000.0})
        said = "ما لقيت في التجمع، لكن عندنا بديل في حي النرجس بسعر 850,000 ريال."
        text, _ = await self.go(said, customer_text="ابغى شقة في التجمع", match=res, requested={"property_type": "apartment", "district": "التجمع", "budget_max": 1_000_000.0})
        self.assertEqual(text.count("ما لقيت"), 1)
        exact = matcher.match_cards([card(1, "apartment", "النرجس", 850_000, 3)], {"property_type": "apartment", "district": "النرجس", "budget_max": 1_000_000.0})
        text2, _ = await self.go("عندنا شقة في حي النرجس بسعر 850,000 ريال.", customer_text="ابغى شقة في النرجس", match=exact, requested={"property_type": "apartment", "district": "النرجس"})
        self.assertNotIn("ما لقيت", text2)

    async def test_the_booking_prompt_is_stripped_when_a_viewing_is_booked(self):
        text, _ = await self.go("عندك موعد معاينة محجوز.\nأبغى معاينة\nهل تكتب «أبغى معاينة» لتأكيده؟", customer_text="ابغى اشوفها بكره", has_appointment=True)
        self.assertNotIn("أبغى معاينة", text)

    async def test_land_in_the_models_answer_is_written_plain(self):
        land = hook.HookResult(system_addendum="عقارات: أرض في حي النرجس، 700,000 ريال", event="qualified")
        text, _ = await self.go("عندنا أرْض في النرجس بسعر 700,000 ريال.", customer_text="ابغى ارض في النرجس", hook_result=land)
        self.assertIn("أرض", text)
        self.assertNotIn("أرْض", text)


if __name__ == "__main__":
    unittest.main()
