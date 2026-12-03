"""eval_bot: a figure the customer gave himself is not an invented price (s25: «ميزانيتي 5 ملايين»). English replies: a stray «Word:» at the start (n01: «Shuttered:») is removed and
«غرف» becomes «bedrooms»."""
import unittest
from unittest.mock import AsyncMock, patch

import tests  # noqa: F401
from scripts import eval_bot
from src.sales import finalize, lang, matcher, output_guard, qualification as q

S25 = "ابغى ارض للاستثمار ميزانيتي 5 ملايين"
N01 = "I'm looking for a 3 bedroom apartment under 1.2M"


class CustomerFiguresAreNotInvented(unittest.TestCase):
    def test_the_budget_the_customer_gave_is_allowed_and_nothing_else_is(self):
        qual = q.qualify([S25], known_districts=[])
        self.assertEqual(qual["budget_max"], 5_000_000)
        inventory = {int(c["price"]) for c in eval_bot.DEMO_LISTINGS}
        figures = eval_bot.customer_figures([S25], qual)
        self.assertEqual(figures, {5_000_000})
        answer = "ميزانيتك 5,000,000 ريال، وما عندي أرض مطابقة الحين."
        self.assertIn("invented_price", output_guard.forbidden_findings(answer, allowed_prices=inventory, allowed_ads=set()))          # the old check
        self.assertEqual(output_guard.forbidden_findings(answer, allowed_prices=inventory | figures, allowed_ads=set()), [])
        self.assertIn("invented_price", output_guard.forbidden_findings("عندنا أرض بسعر 7,000,000 ريال.", allowed_prices=inventory | figures, allowed_ads=set()))   # a real invention still counts

    def test_digits_the_customer_typed_count_too(self):
        figures = eval_bot.customer_figures(["ابغى شقة ميزانيتي ٩٠٠٠٠٠ ريال"], {})
        self.assertEqual(figures, {900_000})


class LiveEvaluationS25(unittest.IsolatedAsyncioTestCase):
    async def test_s25_is_not_flagged_for_repeating_the_customers_budget(self):
        from src.ai_workers.llm_invoker.client import LLMResponse, gemini_client

        resp = LLMResponse(text="تمام، ميزانيتك 5,000,000 ريال للأرض للاستثمار. وش الحي اللي يناسبك؟", model_used="m", tier="L2", input_tokens=1, output_tokens=1, total_tokens=2,
                           latency_ms=1, finish_reason="STOP")
        with patch.object(gemini_client, "configure"), patch.object(gemini_client, "generate_response", AsyncMock(return_value=resp)):
            rep = await eval_bot.evaluate_live(None)
        row = next(r for r in rep.live if r[0] == "s25_investor")
        self.assertNotIn("invented_price", row[3], row)


class EnglishStrayLabel(unittest.TestCase):
    CARD = {"listing_id": "1", "rega_ad_number": "7100000001", "type": "apartment", "type_ar": "شقة", "city": "الرياض", "district": "النرجس", "price": 850000.0, "area_sqm": 140.0,
            "bedrooms": 3, "bathrooms": 2, "map_url": None, "summary": ""}

    def final(self, raw):
        qual = q.qualify([N01], known_districts=["النرجس"])
        res = matcher.match_cards([self.CARD], qual)
        return finalize.finalize_reply(raw, customer_text=N01, match=res, requested=qual, english=True, first_reply=True)

    def test_the_stray_word_with_a_colon_is_removed_and_the_description_stays(self):
        out, mismatch = self.final("Shuttered: apartment in النرجس, 850,000 SAR, 3 غرف, 140 sqm\nWould you like me to arrange a viewing?")
        self.assertFalse(mismatch)
        self.assertNotIn("Shuttered", out)
        self.assertTrue(out.startswith("apartment in"), out)
        self.assertIn("850,000 SAR", out)
        self.assertIn("3 bedrooms", out)
        self.assertNotIn("غرف", out)
        self.assertEqual(out.splitlines()[-1], "Would you like me to arrange a viewing?")

    def test_the_live_reply_with_bedrooms_already_in_english(self):
        out, _ = self.final("Shuttered: We have an apartment in Narjis for 850,000 SAR with 3 bedrooms.")
        self.assertEqual(out, "We have an apartment in Narjis for 850,000 SAR with 3 bedrooms.")

    def test_data_words_headings_and_other_lines_are_kept(self):
        for text in ("Price: 850,000 SAR, 3 bedrooms", "Location: Narjis\nPrice: 850,000 SAR", "Apartments available:\n• apartment in Narjis, 850,000 SAR", "Narjis: a quiet district, 850,000 SAR",
                     "Apartment: 3 bedrooms, 850,000 SAR"):
            self.assertEqual(lang.strip_stray_label(text, ["apartment"], ["Narjis"]), text, text)
        self.assertEqual(lang.strip_stray_label("We have one.\nShuttered: x", ["apartment"]), "We have one.\nShuttered: x")          # only the very start of the reply

    def test_rooms_are_translated_only_inside_an_english_reply(self):
        self.assertEqual(lang.tidy_english("apartment, 1 غرفة, 140 sqm"), "apartment, 1 bedroom, 140 sqm")
        self.assertEqual(lang.tidy_english("villa with 2 غرفتين"), "villa with 2 bedrooms")
        self.assertEqual(lang.tidy_english("5 غرف"), "5 bedrooms")
        out, _ = finalize.finalize_reply("شقة بـ3 غرف في النرجس", customer_text="ابغى شقة")          # an Arabic reply is untouched
        self.assertIn("3 غرف", out)


if __name__ == "__main__":
    unittest.main()
