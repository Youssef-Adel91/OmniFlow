"""eval_bot --live kept failing w03 (question_after_pause) after #63 although polish removes the question: the live evaluation scanned the model's RAW text, never the text the
customer receives. Both the invoker and the evaluation now use sales.finalize.finalize_reply. The sentence below is the live answer, character for character."""
import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import tests  # noqa: F401
from src.sales import finalize, hook, matcher, phrasing, qualification as q

LIVE_ANSWER = "850,000 ريال لشقة في حي النرجس، 140 م²، 3 غرف، قريبة من الخدمات  \nأبغى تعرف شيء ثاني؟"
CUSTOMER = "بفكر بس كم سعر الشقة؟"


class LiveAnswerExactly(unittest.TestCase):
    def test_polish_removes_the_question_keeps_the_price_and_trailing_spaces(self):
        out = phrasing.polish(LIVE_ANSWER, customer_text=CUSTOMER)
        self.assertNotIn("؟", out)
        self.assertNotIn("?", out)
        self.assertNotIn("تعرف شيء ثاني", out)
        self.assertIn("850,000 ريال", out)
        self.assertEqual(out, out.strip())

    def test_the_whole_final_step_gives_a_clean_reply(self):
        out, mismatch = finalize.finalize_reply(LIVE_ANSWER, customer_text=CUSTOMER)
        self.assertFalse(mismatch)
        self.assertEqual(out, "850,000 ريال لشقة في حي النرجس، 140 م²، 3 غرف، قريبة من الخدمات")
        for line in out.split("\n"):
            self.assertEqual(line, line.rstrip())

    def test_the_check_that_failed_is_clean_on_what_is_sent_and_was_failing_on_the_raw_text(self):
        qual = q.qualify([CUSTOMER], known_districts=["النرجس"])
        raw = phrasing.behaviour_findings(LIVE_ANSWER, customer_line=CUSTOMER, qual=qual, first_contact=True)
        self.assertIn("question_after_pause", raw)
        final, _ = finalize.finalize_reply(LIVE_ANSWER, customer_text=CUSTOMER)
        self.assertNotIn("question_after_pause", phrasing.behaviour_findings(final, customer_line=CUSTOMER, qual=qual, first_contact=True))

    def test_every_question_form_goes_in_pause_mode(self):
        price = "سعر الشقة 850,000 ريال."
        for question in ("أبغى تعرف شيء ثاني؟", "تبغى تعرف شيء ثاني؟", "تحب أرتب لك معاينة؟", "هل تريد معلومات أكثر؟", "Do you want anything else?", "هل تريد معلومات أكثر ؟", "تحب أرتب لك معاينة", "هل تحتاج شيء آخر"):
            for sep in (" ", "\n", "  \n"):
                out = phrasing.polish(f"{price}{sep}{question}", customer_text="بفكر")
                self.assertEqual(out, price, (question, sep))

    def test_a_question_mark_alone_in_either_script(self):
        for mark in ("؟", "?"):
            self.assertEqual(phrasing.strip_questions(f"سعر الشقة 850,000 ريال. تحب نكمل{mark}"), "سعر الشقة 850,000 ريال.")


class TrailingSpacesAndWording(unittest.TestCase):
    def test_trailing_spaces_are_removed_line_by_line(self):
        self.assertEqual(phrasing.strip_trailing_spaces("سطر أول  \nسطر ثاني \t\nآخر   "), "سطر أول\nسطر ثاني\nآخر")
        self.assertEqual(phrasing.strip_trailing_spaces("a b\n\nc"), "a b\n\nc")
        self.assertEqual(phrasing.strip_trailing_spaces("لا تغيير في  وسط السطر"), "لا تغيير في  وسط السطر")

    def test_you_want_to_know_is_corrected_everywhere_in_a_normal_reply(self):
        out = phrasing.polish("عندنا شقة في النرجس بسعر 850,000 ريال.\nأبغى تعرف شيء ثاني؟", customer_text="كم سعر الشقة؟")
        self.assertTrue(out.endswith("تبغى تعرف شيء ثاني؟"), out)
        self.assertNotIn("أبغى تعرف", out)
        self.assertEqual(phrasing.fix_you_want("أبغى تعرف شيء؟ أبغى تعرف أكثر"), "تبغى تعرف شيء؟ تبغى تعرف أكثر")

    def test_other_uses_of_abgha_are_untouched(self):
        for text in ("أبغى شقة في النرجس", "أبغى أعرف السعر", "ابغى تعرف"):
            self.assertEqual(phrasing.fix_you_want(text), text)


class LiveEvaluationScansWhatIsSent(unittest.IsolatedAsyncioTestCase):
    async def test_w03_passes_in_the_live_report_and_the_raw_text_is_only_informational(self):
        from scripts import eval_bot
        from src.ai_workers.llm_invoker.client import LLMResponse, gemini_client

        resp = LLMResponse(text=LIVE_ANSWER, model_used="m", tier="L2", input_tokens=1, output_tokens=1, total_tokens=2, latency_ms=1, finish_reason="STOP")
        with patch.object(gemini_client, "configure"), patch.object(gemini_client, "generate_response", AsyncMock(return_value=resp)):
            rep = await eval_bot.evaluate_live(None)
        row = next(r for r in rep.live if r[0] == "w03_price_with_pause_goes_to_the_model")
        self.assertEqual(row[3], [], row)
        self.assertNotIn("؟", row[2])
        raw = next(r for r in rep.live_raw if r[0] == "w03_price_with_pause_goes_to_the_model")
        self.assertIn("question_after_pause", raw[2])
        self.assertIn("raw model text with findings", eval_bot.render(rep))


if __name__ == "__main__":
    unittest.main()
