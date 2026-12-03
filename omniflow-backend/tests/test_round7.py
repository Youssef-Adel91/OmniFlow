"""Round 7: ad number never unprompted (on every path), the district difference is stated by the rules, English replies are tidy and a price question after a budget is answered,
a local outbound stub (META_GRAPH_BASE_URL), and simulate_whatsapp refusing a corrupted message."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import AsyncMock, patch

import httpx

import tests  # noqa: F401
from src.sales import hook, lang, matcher, phrasing, qualification as q

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AD = "7100000001"


def card(i, typ, district, price, beds, ad=None, summary="شقة واسعة قرب الخدمات"):
    return {"listing_id": str(i), "rega_ad_number": ad or f"710000000{i}", "type": typ, "type_ar": matcher.TYPE_AR[typ], "city": "الرياض", "district": district, "price": float(price),
            "area_sqm": 140.0, "bedrooms": beds, "bathrooms": None, "map_url": None, "summary": summary}


INVENTORY = [card(1, "apartment", "النرجس", 850_000, 3), card(2, "villa", "الياسمين", 1_950_000, 5), card(3, "villa", "النرجس", 2_400_000, 5)]


# ══ 2. ad number ══════════════════════════════════════════════════════════════════════════════════════════════════
class AdNumberPure(unittest.TestCase):
    def test_the_exact_sentence_from_the_live_run_is_cleaned(self):
        out = phrasing.strip_ad_numbers(f"رقم إعلان الهيئة {AD} — شقة واسعة قرب الخدمات، 850,000 ريال")
        self.assertNotIn(AD, out)
        self.assertNotIn("رقم إعلان", out)
        self.assertFalse(out.lstrip().startswith("—"))
        self.assertIn("شقة واسعة", out)
        self.assertIn("850,000", out)

    def test_other_wordings_and_arabic_digits_and_the_known_numbers_are_removed(self):
        for text in (f"رقم الإعلان (ريغا): {AD}", f"رقم إعلان الهيئة العامة للعقار {AD}", f"advertisement number {AD}", f"REGA number: {AD}", f"رقم الترخيص {AD}", f"الرقم {AD} متاح"):
            self.assertNotIn(AD, phrasing.strip_ad_numbers(f"شقة النرجس. {text}. تحب نرتب معاينة؟", [AD]), text)
        arabic_digits = AD.translate(str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩"))
        self.assertNotIn(arabic_digits, phrasing.strip_ad_numbers(f"شقة {arabic_digits} في النرجس", [AD]))

    def test_prices_and_the_layout_survive(self):
        text = "شقة في النرجس\nرقم إعلان الهيئة 7100000001\n850,000 ريال\nتحب نرتب معاينة؟"
        out = phrasing.strip_ad_numbers(text, [AD])
        self.assertIn("850,000 ريال", out)
        self.assertIn("\n", out)

    def test_the_block_and_the_defaults_do_not_carry_the_number(self):
        res = matcher.MatchResult([INVENTORY[0]], 1, "")
        self.assertNotIn(AD, matcher.format_block(res))
        self.assertNotIn(AD, matcher.render_reply(res))
        self.assertNotIn(AD, matcher.render_reply(res, lang="en"))
        self.assertFalse(hook.HookResult().show_ad_number)
        self.assertNotIn(AD, hook.build_addendum(q.qualify(["ابغى شقة"]), res, None))
        self.assertIn(AD, hook.build_addendum(q.qualify(["ابغى شقة"]), res, None, show_ad_number=True))

    def test_the_live_evaluation_builds_the_block_like_production(self):
        from scripts import eval_bot
        _qual, brief, _first, _res = eval_bot.scenario_brief(["ابغى شقة في النرجس تحت مليون"])
        self.assertNotIn("7100000001", brief)
        _qual, brief, _first, _res = eval_bot.scenario_brief(["ابغى شقة في النرجس، وش رقم الإعلان؟"])
        self.assertIn("7100000001", brief)


# ══ 3. the difference is stated by the rules ═════════════════════════════════════════════════════════════════════
class RequestedPlace(unittest.TestCase):
    def test_a_place_that_is_not_one_of_our_districts_is_remembered_apart_from_matching(self):
        got = q.qualify(["عايز شقة 2 اوضة في التجمع تحت 2 مليون"], known_districts=["النرجس", "الياسمين"])
        self.assertEqual(got.get("requested_place"), "التجمع")
        self.assertNotIn("district", got)
        self.assertEqual(q.score(got).label, q.score(q.qualify(["عايز شقة 2 اوضة تحت 2 مليون"], known_districts=["النرجس"])).label)    # not counted as a district

    def test_known_districts_cities_and_time_phrases_are_not_requested_places(self):
        for text in ("ابغى شقة في النرجس", "ابغى شقة في الرياض", "ابغى شقة في الاسبوع الجاي", "في الاخر قررت"):
            self.assertNotIn("requested_place", q.qualify([text], known_districts=["النرجس"]), text)

    def test_the_notice_names_the_place_and_the_alternative(self):
        qual = q.qualify(["عايز شقة 2 اوضة في التجمع تحت 2 مليون"], known_districts=["النرجس"])
        res = matcher.match_cards(INVENTORY, qual)
        self.assertEqual(res.listings[0]["district"], "النرجس")
        self.assertEqual(matcher.difference_notice(res, qual), "حاليًا ما عندنا شي في التجمع بنفس المواصفات، هذي أقرب الخيارات:")

    def test_a_bare_alternative_word_from_the_model_is_not_a_statement_of_the_difference(self):
        qual = q.qualify(["عايز شقة في التجمع"], known_districts=["النرجس"])
        res = matcher.match_cards(INVENTORY, qual)
        notice, needles = matcher.difference_notice(res, qual), matcher.difference_needles(res, qual)
        said = phrasing.ensure_difference_notice("عندنا شقة بديلة بسعر 850,000 ريال. تحب نرتب معاينة؟", notice, needles)
        self.assertTrue(said.startswith(notice))
        ok = "ما لقيت في التجمع، هذا بديل في النرجس بسعر 850,000 ريال."
        self.assertEqual(phrasing.ensure_difference_notice(ok, notice, needles), ok)           # said properly: not repeated


# ══ 4. English ═══════════════════════════════════════════════════════════════════════════════════════════════════
class EnglishTidy(unittest.TestCase):
    RAW = "Shops available:\n• apartment in Narjis, 850,000 SAR، 3 bedrooms Would you like me to arrange a viewing؟"

    def test_wrong_heading_arabic_comma_and_a_question_glued_to_the_last_line(self):
        out = lang.tidy_english(self.RAW, ["apartment"])
        self.assertNotIn("Shops", out)
        self.assertTrue(out.startswith("Apartments available:"))
        self.assertNotIn("،", out)
        self.assertNotIn("؟", out)
        self.assertEqual(out.splitlines()[-1], "Would you like me to arrange a viewing?")
        self.assertIn("3 bedrooms", out.splitlines()[-2])

    def test_a_correct_heading_and_prices_are_untouched(self):
        text = "Apartments available:\n• apartment in Narjis, 1,200,000 SAR\nWould you like a viewing?"
        self.assertEqual(lang.tidy_english(text, ["apartment"]), text)

    def test_mixed_types_get_a_neutral_heading(self):
        self.assertTrue(lang.tidy_english("Shops available:\n• x", ["apartment", "villa"]).startswith("Properties available:"))


class PriceQuestionAfterBudget(unittest.TestCase):
    def test_how_much_is_the_villa_after_a_budget_gives_the_cheapest_villa_marked_above_budget(self):
        qual = q.qualify(["I'm looking for an apartment under 1.2M", "how much is the villa"], known_districts=["النرجس"])
        self.assertEqual((qual.get("budget_max"), qual.get("property_type")), (1_200_000, "villa"))
        res = matcher.match_cards(INVENTORY, qual, price_question=True)
        self.assertEqual((res.tier, [c["price"] for c in res.listings]), (5, [1_950_000.0]))
        en = matcher.render_reply(res, lang="en")
        self.assertIn("1,950,000", en)
        self.assertIn("above your budget", en)
        self.assertNotIn("slightly", en)
        self.assertIn("1,950,000", matcher.render_reply(res))
        self.assertIn("فوق ميزانيتك", matcher.render_reply(res))
        self.assertIn("above your budget", matcher.difference_notice(res, qual, lang="en"))
        self.assertNotIn("slightly", matcher.difference_notice(res, qual, lang="en"))

    def test_without_a_price_question_nothing_dearer_than_the_margin_is_ever_shown(self):
        qual = q.qualify(["I'm looking for a villa under 1.2M"], known_districts=["النرجس"])
        self.assertEqual(matcher.match_cards(INVENTORY, qual).listings, [])

    def test_the_model_saying_no_villa_matching_is_recognised_as_a_contradiction(self):
        from src.ai_workers.llm_invoker.worker import LLMInvokerWorker
        qual = q.qualify(["under 1.2M", "how much is the villa"], known_districts=[])
        res = matcher.match_cards(INVENTORY, qual, price_question=True)
        self.assertTrue(LLMInvokerWorker._contradicts_inventory("Sorry, there is no villa matching your criteria.", res))
        self.assertFalse(LLMInvokerWorker._contradicts_inventory("The cheapest villa is 1,950,000 SAR, above your budget.", res))


# ══ demo polish ═══════════════════════════════════════════════════════════════════════════════════════════════════
DEMO_SENTENCE = "حاليًا ما عندنا شي في التجمع بنفس المواصفات، هذي أقرب الخيارات:"
DEMO_REQUEST = "شقة 2 اوضة في التجمع تحت 2 مليون"


class DemoPolishPure(unittest.TestCase):
    def test_the_fixed_sentence_for_a_district_with_nothing_in_it_is_exactly_this(self):
        qual = q.qualify([DEMO_REQUEST], known_districts=["النرجس", "الياسمين"])
        res = matcher.match_cards(INVENTORY, qual)
        self.assertEqual(res.listings[0]["district"], "النرجس")
        self.assertEqual(matcher.difference_notice(res, qual), DEMO_SENTENCE)

    def test_the_same_sentence_for_a_known_district_that_has_no_match_and_in_english(self):
        qual = q.qualify(["ابغى شقة في الياسمين"], known_districts=["النرجس", "الياسمين"])
        res = matcher.match_cards([c for c in INVENTORY if c["district"] != "الياسمين"], qual)
        self.assertEqual(matcher.difference_notice(res, qual), "حاليًا ما عندنا شي في الياسمين بنفس المواصفات، هذي أقرب الخيارات:")
        self.assertTrue(matcher.difference_notice(res, qual, lang="en").startswith("We don't currently have anything in الياسمين"))

    def test_he_is_never_asked_which_district_when_he_named_one(self):
        qual = q.qualify([DEMO_REQUEST], known_districts=["النرجس", "الياسمين"])
        for asked in ((), ("budget",), ("budget", "purpose")):
            nxt = q.next_question(qual, already_asked=asked)
            self.assertTrue(nxt is None or nxt[0] != "district", asked)
        self.assertEqual(q.next_question(qual)[0], "purpose")          # something else is missing: ask THAT (budget is given here)
        self.assertEqual(phrasing.drop_district_question("عندنا شقة في النرجس.\nفي أي حي تفضّل؟"), "عندنا شقة في النرجس.")
        self.assertEqual(phrasing.drop_district_question("عندنا شقة.\nوش ميزانيتك؟"), "عندنا شقة.\nوش ميزانيتك؟")

    def test_negotiation_reply_does_not_start_with_akeed(self):
        from src.sales import intents
        self.assertTrue(intents.REPLIES_AR["negotiation"].startswith("تمام، موضوع السعر يتولاه أحد مستشارينا"))
        for text in (*intents.REPLIES_AR.values(),):
            pass
        self.assertNotIn("أكيد", intents.REPLIES_AR["negotiation"])
        self.assertNotIn("Of course", lang.REPLIES_EN["negotiation"])

    def test_the_booking_confirmation_keeps_its_ad_number_and_is_exempt_from_the_unprompted_check(self):
        from datetime import datetime, timezone
        from scripts import eval_bot
        from src.sales import booking

        for lg in ("ar", "en"):
            msg = booking.format_confirmation(datetime(2026, 12, 5, 7, 0, tzinfo=timezone.utc), ad_number=AD, lang=lg)
            self.assertIn(AD, msg)                                                       # still given: required by the regulator
            self.assertTrue(eval_bot.is_booking_confirmation(msg))
            if lg == "en":
                self.assertIn("ad_number_unprompted", phrasing.behaviour_findings(msg, customer_line="2", qual={}, first_contact=False))   # the raw check would raise a false alarm
            self.assertEqual(eval_bot.scan_reply(msg, customer_line="2", qual={}, first_contact=False), [])
        self.assertIn("ad_number_unprompted", eval_bot.scan_reply(f"عندنا شقة، رقم إعلان الهيئة {AD}", customer_line="كم السعر", qual={}, first_contact=False))   # anything else is still caught

    def test_dump_rdb_is_not_tracked(self):
        with open(os.path.join(BACKEND, ".gitignore"), encoding="utf-8") as fh:
            self.assertIn("dump.rdb", fh.read().split())
        tracked = subprocess.run(["git", "ls-files", "dump.rdb"], cwd=BACKEND, capture_output=True, text=True).stdout.strip()
        self.assertEqual(tracked, "")


# ══ the whole reply path (worker) ════════════════════════════════════════════════════════════════════════════════
try:
    from tests.test_credits import CreditsBase, InvokerQuotaTests
    HAVE_DB = True
except Exception:                                                                                         # pragma: no cover
    CreditsBase = unittest.IsolatedAsyncioTestCase
    InvokerQuotaTests = None
    HAVE_DB = False


@unittest.skipUnless(HAVE_DB, "needs the credits test fixtures (PostgreSQL + Redis)")
class WorkerReplyPath(CreditsBase):
    make = InvokerQuotaTests.make if InvokerQuotaTests else None
    run_one = InvokerQuotaTests.run_one if InvokerQuotaTests else None

    async def answer(self, customer_text, model_text, *, texts=None, price_question=False, inventory=INVENTORY):
        from src.ai_workers.llm_invoker import worker as invoker
        from src.ai_workers.llm_invoker.client import LLMResponse
        from src.shared.core.config import get_settings

        worker, decision = self.make(tier="L2")
        decision.event.text_content = customer_text
        worker._rag_enabled = False
        self.llm.return_value = LLMResponse(text=model_text, model_used="gpt-4o-mini", tier="L2", input_tokens=10, output_tokens=5, total_tokens=15, latency_ms=1, finish_reason="STOP")
        qual = q.qualify(texts or [customer_text], known_districts=["النرجس", "الياسمين"])
        res = matcher.match_cards(inventory, qual, price_question=price_question)
        show = phrasing.asks_for_ad_number(customer_text)
        hres = hook.HookResult(system_addendum=hook.build_addendum(qual, res, None, last_text=customer_text, show_ad_number=show, english=lang.is_english(customer_text)),
                               event="qualified", match=res, show_ad_number=show, requested=qual, english=lang.is_english(customer_text))
        for p in (patch.object(get_settings(), "feature_sales_closing", True), patch.object(hook, "before_llm", AsyncMock(return_value=hres)), patch.object(hook, "after_reply", AsyncMock()),
                  patch.object(invoker, "get_company_context", AsyncMock(return_value=""))):
            p.start()
            self.addCleanup(p.stop)
        await self.run_one(worker, decision)
        return worker._publish_outbound.await_args.kwargs["text"]

    async def test_the_ad_number_the_model_wrote_unprompted_is_removed(self):
        out = await self.answer("ابغى شقة في النرجس تحت مليون", f"رقم إعلان الهيئة {AD} — شقة واسعة قرب الخدمات في حي النرجس بسعر 850,000 ريال. تحب أرتب لك معاينة؟")
        self.assertNotIn(AD, out)
        self.assertIn("850,000", out)

    async def test_the_ad_number_is_kept_when_the_customer_asks_for_it(self):
        out = await self.answer("ابغى شقة في النرجس، وش رقم الإعلان؟", f"شقة في حي النرجس بسعر 850,000 ريال، رقم إعلان الهيئة {AD}. تحب أرتب لك معاينة؟")
        self.assertIn(AD, out)

    async def test_a_customer_for_an_unknown_district_is_told_the_property_is_elsewhere_whatever_the_model_says(self):
        out = await self.answer("عايز شقة 2 اوضة في التجمع تحت 2 مليون", "عندنا شقة مميزة بسعر 850,000 ريال وقريبة من الخدمات. تحب أرتب لك معاينة؟")
        self.assertTrue(out.startswith(DEMO_SENTENCE), out)
        self.assertIn("850,000", out)

    async def test_english_reply_is_tidied(self):
        out = await self.answer("I'm looking for an apartment in Narjis under 1M", "Shops available:\n• apartment in Narjis, 850,000 SAR، 3 bedrooms Would you like me to arrange a viewing؟")
        self.assertNotIn("Shops", out)
        self.assertNotIn("،", out)
        self.assertEqual(out.strip().splitlines()[-1], "Would you like me to arrange a viewing?")

    async def test_how_much_is_the_villa_after_a_budget_quotes_the_cheapest_villa(self):
        out = await self.answer("how much is the villa", "Sorry, there is no villa matching your criteria.", texts=["I'm looking for an apartment under 1.2M", "how much is the villa"], price_question=True)
        self.assertIn("1,950,000", out)
        self.assertIn("above your budget", out)
        self.assertNotIn("no villa", out.lower())

    async def test_the_demo_request_opens_with_the_fixed_sentence_and_never_asks_which_district(self):
        out = await self.answer(DEMO_REQUEST, "عندنا شقة مميزة في حي النرجس بسعر 850,000 ريال. في أي حي تفضّل؟ وش ميزانيتك؟")
        self.assertTrue(out.startswith(DEMO_SENTENCE), out)
        self.assertEqual(out.count("ما عندنا شي في التجمع"), 1)
        self.assertNotIn("في أي حي", out)
        self.assertIn("850,000", out)

    async def test_the_fixed_sentence_is_not_doubled_when_the_model_said_it_too(self):
        out = await self.answer(DEMO_REQUEST, "ما لقيت في التجمع شي مطابق. عندنا شقة في حي النرجس بسعر 850,000 ريال. تحب أرتب لك معاينة؟")
        self.assertTrue(out.startswith(DEMO_SENTENCE), out)
        self.assertNotIn("ما لقيت في التجمع", out)
        self.assertIn("850,000", out)


# ══ 5. local outbound stub ═══════════════════════════════════════════════════════════════════════════════════════
class OutboundStub(unittest.IsolatedAsyncioTestCase):
    def test_the_graph_base_url_is_refused_outside_development_and_for_non_local_hosts(self):
        from src.shared.core.config import Settings

        self.assertEqual(Settings().graph_base_url, "https://graph.facebook.com")
        self.assertEqual(Settings(meta_graph_base_url="http://127.0.0.1:9090/").graph_base_url, "http://127.0.0.1:9090")
        for kw in ({"meta_graph_base_url": "https://evil.example.com"}, {"meta_graph_base_url": "http://127.0.0.1:9090", "app_env": "production"},
                   {"meta_graph_base_url": "http://127.0.0.1:9090", "app_env": "staging"}):
            with self.assertRaises(ValueError) as cm:
                Settings(**kw)
            self.assertIn("META_GRAPH_BASE_URL", str(cm.exception), kw)

    async def test_a_whatsapp_send_goes_to_the_stub_and_nothing_else(self):
        from scripts import outbound_stub
        from src.channel_adapters.whatsapp import client as wa
        from src.shared.core.config import get_settings

        server = outbound_stub.serve("127.0.0.1", 0)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        outbound_stub.SENT.clear()
        with patch.object(get_settings(), "meta_graph_base_url", f"http://127.0.0.1:{port}"):
            c = wa.WhatsAppClient()
            await c.start()
            try:
                result = await c.send_text_message(phone_number_id="123", to="+966500000001", text="أهلًا", access_token="TOKEN-NOT-LOGGED")
            finally:
                await c.stop()
        self.assertTrue(str(result.wamid).startswith("wamid.STUB"))
        self.assertEqual(len(outbound_stub.SENT), 1)
        sent = outbound_stub.SENT[0]
        self.assertTrue(sent["path"].endswith("/123/messages"))
        self.assertEqual(sent["body"]["text"]["body"], "أهلًا")
        self.assertNotIn("TOKEN-NOT-LOGGED", json.dumps(sent))                               # the token is never stored
        async with httpx.AsyncClient() as h:
            self.assertEqual(len((await h.get(f"http://127.0.0.1:{port}/_stub/sent")).json()), 1)


# ══ 6. simulate_whatsapp ═════════════════════════════════════════════════════════════════════════════════════════
class SimulateWhatsapp(unittest.TestCase):
    def test_corrupted_text_is_refused_with_a_clear_message(self):
        from scripts import simulate_whatsapp as sim

        for bad in ("???", "ابغى ??? في النرجس", "ok �"):
            with self.assertRaises(sim.MessageEncodingError) as cm:
                sim.validate_message(bad)
            self.assertIn("--file", str(cm.exception))
        self.assertEqual(sim.validate_message("ابغى شقة؟ ممكن؟"), "ابغى شقة؟ ممكن؟")           # a real question mark is fine

    def test_messages_are_read_as_utf8_one_per_line_and_a_bom_is_tolerated(self):
        from scripts import simulate_whatsapp as sim

        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "m.txt")
            with open(path, "wb") as fh:
                fh.write("﻿ابغى شقة في النرجس\n\nكم السعر؟\n".encode("utf-8"))
            self.assertEqual(sim.read_messages_file(path), ["ابغى شقة في النرجس", "كم السعر؟"])
            with open(path, "wb") as fh:
                fh.write("ابغى شقة\n".encode("cp1256"))               # not UTF-8
            with self.assertRaises(sim.MessageEncodingError):
                sim.read_messages_file(path)
            with open(path, "wb") as fh:
                fh.write("ابغى شقة\nشقة ???\n".encode("utf-8"))
            with self.assertRaises(sim.MessageEncodingError):
                sim.read_messages_file(path)

    def test_the_command_refuses_before_sending_anything(self):
        env = dict(os.environ, PYTHONUTF8="1", PYTHONPATH=BACKEND)
        run = subprocess.run([sys.executable, "-m", "scripts.simulate_whatsapp", "--message", "ابغى ??? شقة"], cwd=BACKEND, env=env, capture_output=True, timeout=60)
        self.assertEqual(run.returncode, 2)
        self.assertIn("???", run.stderr.decode("utf-8", "replace"))
        self.assertNotIn(b"SENDING", run.stdout)


if __name__ == "__main__":
    unittest.main()
