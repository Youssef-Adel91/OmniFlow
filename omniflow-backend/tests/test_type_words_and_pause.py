"""normalize_type_words matches whole words only («العارض» must not become «العأرض»); a customer who is only thinking gets no question from the model (price stays)."""
import unittest
from unittest.mock import AsyncMock, patch

import tests  # noqa: F401
from src.sales import hook, lang, matcher, phrasing, qualification as q

try:
    from tests import test_credits as _credits           # the module, not its classes: importing the classes would make the loader run them here a second time
    HAVE_DB = True
except Exception:                                                                                         # pragma: no cover
    _credits = None
    HAVE_DB = False


class TypeWords(unittest.TestCase):
    def test_district_and_other_words_that_contain_a_type_noun_are_left_alone(self):
        for text in ("حي العارض", "ابغى شقة في حي العارض", "معارض", "معارض السيارات", "مكتبة", "المحلي", "محللين", "عمارتنا", "استوديوهات"):
            self.assertEqual(phrasing.normalize_type_words(text), text, text)

    def test_the_noun_itself_is_written_plain_with_or_without_marks(self):
        self.assertEqual(phrasing.normalize_type_words("أَرْض"), "أرض")
        self.assertEqual(phrasing.normalize_type_words("شقّة"), "شقة")
        self.assertEqual(phrasing.normalize_type_words("ارض"), "أرض")
        self.assertEqual(phrasing.normalize_type_words("فِيلا ومكتب"), "فيلا ومكتب")
        self.assertEqual(phrasing.normalize_type_words("الأَرْض"), "الأرض")                  # with the definite article (the existing behaviour)
        self.assertEqual(phrasing.normalize_type_words("للأَرْض وشقّة"), "للأرض وشقة")         # «و» + the noun is the noun with a conjunction: cleaned too (existing behaviour)
        self.assertEqual(phrasing.normalize_type_words("والأَرْض"), "والأرض")
        self.assertEqual(phrasing.normalize_type_words("عندنا أَرْض وشقّة في العارض"), "عندنا أرض وشقة في العارض")

    def test_every_core_is_whole_word_only(self):
        for core in phrasing._TYPE_CORES:
            for glued in (f"م{core}", f"{core}ي", f"ال{core}ي", f"مع{core}", f"ال{core}ات"):
                self.assertEqual(phrasing.normalize_type_words(glued), glued, glued)
            self.assertEqual(phrasing.normalize_type_words(f"ال{core}"), f"ال{core}", core)
        for word in ("العارض", "المعارض", "العارضة", "عارض", "الأرضية", "بمعارض"):
            self.assertEqual(phrasing.normalize_type_words(word), word, word)

    def test_the_full_polish_keeps_the_district(self):
        out = phrasing.polish("عندنا ارض في حي العارض بسعر 900,000 ريال.", customer_text="ابغى ارض في العارض")
        self.assertIn("حي العارض", out)
        self.assertNotIn("العأرض", out)
        self.assertIn("أرض في حي", out)


class PauseHasNoQuestion(unittest.TestCase):
    CUSTOMER = "بفكر بس كم سعر الشقة؟"

    def test_the_closing_question_goes_and_the_price_stays(self):
        for model, want in (("سعر الشقة 850,000 ريال. تحب أرتب لك معاينة؟", "سعر الشقة 850,000 ريال."),
                            ("سعر الشقة 850,000 ريال.\nأبغى تعرف شيء ثاني؟", "سعر الشقة 850,000 ريال."),
                            ("سعر الشقة 850,000 ريال، تحب أرتب لك معاينة؟", "سعر الشقة 850,000 ريال."),
                            ("The apartment is 850,000 SAR. Would you like a viewing?", "The apartment is 850,000 SAR.")):
            out = phrasing.polish(model, customer_text=self.CUSTOMER)
            self.assertEqual(out, want)
            self.assertNotIn("؟", out)
            self.assertNotIn("?", out)

    def test_several_questions_all_go(self):
        out = phrasing.polish("سعر الشقة 850,000 ريال. تحب أرتب معاينة؟ أبغى تعرف شيء ثاني؟ وش ميزانيتك؟", customer_text="بفكر")
        self.assertEqual(out, "سعر الشقة 850,000 ريال.")

    def test_a_reply_that_is_only_a_question_becomes_the_plain_pause_reply(self):
        self.assertEqual(phrasing.polish("أبغى تعرف شيء ثاني؟", customer_text="بفكر"), phrasing.PAUSE_REPLIES_AR[0])
        self.assertTrue(phrasing.polish("Anything else?", customer_text="let me think").startswith("Take your time"))

    def test_a_customer_who_is_not_pausing_still_gets_the_question(self):
        out = phrasing.polish("سعر الشقة 850,000 ريال. تحب أرتب لك معاينة؟", customer_text="كم سعر الشقة؟")
        self.assertTrue(out.endswith("؟"))

    def test_the_live_check_that_failed_is_now_clean(self):
        qual = q.qualify([self.CUSTOMER], known_districts=[])
        out = phrasing.polish("سعر الشقة 850,000 ريال. أبغى تعرف شيء ثاني؟", customer_text=self.CUSTOMER)
        self.assertNotIn("question_after_pause", phrasing.behaviour_findings(out, customer_line=self.CUSTOMER, qual=qual, first_contact=True))
        self.assertIn("question_after_pause", phrasing.behaviour_findings("سعر الشقة 850,000 ريال. أبغى تعرف شيء ثاني؟", customer_line=self.CUSTOMER, qual=qual, first_contact=True))


@unittest.skipUnless(HAVE_DB, "needs the credits test fixtures (PostgreSQL + Redis)")
class PauseThroughTheWorker(_credits.CreditsBase if HAVE_DB else unittest.IsolatedAsyncioTestCase):
    make = _credits.InvokerQuotaTests.make if HAVE_DB else None
    run_one = _credits.InvokerQuotaTests.run_one if HAVE_DB else None

    async def test_w03_price_with_a_pause_reaches_the_customer_without_a_question(self):
        from src.ai_workers.llm_invoker import worker as invoker
        from src.ai_workers.llm_invoker.client import LLMResponse
        from src.shared.core.config import get_settings

        card = {"listing_id": "1", "rega_ad_number": "7100000001", "type": "apartment", "type_ar": "شقة", "city": "الرياض", "district": "النرجس", "price": 850000.0, "area_sqm": 140.0,
                "bedrooms": 3, "bathrooms": None, "map_url": None, "summary": ""}
        text = "بفكر بس كم سعر الشقة؟"
        worker, decision = self.make(tier="L2")
        decision.event.text_content = text
        worker._rag_enabled = False
        self.llm.return_value = LLMResponse(text="سعر الشقة في حي النرجس 850,000 ريال. أبغى تعرف شيء ثاني؟", model_used="gpt-4o-mini", tier="L2", input_tokens=10, output_tokens=5,
                                            total_tokens=15, latency_ms=1, finish_reason="STOP")
        qual = q.qualify([text], known_districts=["النرجس"])
        res = matcher.match_cards([card], qual, price_question=True)
        hres = hook.HookResult(system_addendum=hook.build_addendum(qual, res, None, last_text=text), event="qualified", match=res, requested=qual)
        for p in (patch.object(get_settings(), "feature_sales_closing", True), patch.object(hook, "before_llm", AsyncMock(return_value=hres)), patch.object(hook, "after_reply", AsyncMock()),
                  patch.object(invoker, "get_company_context", AsyncMock(return_value=""))):
            p.start()
            self.addCleanup(p.stop)
        await self.run_one(worker, decision)
        out = worker._publish_outbound.await_args.kwargs["text"]
        self.assertIn("850,000", out)
        self.assertNotIn("؟", out)
        self.assertNotIn("?", out)


if __name__ == "__main__":
    unittest.main()
