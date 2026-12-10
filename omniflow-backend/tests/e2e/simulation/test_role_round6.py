"""Round 6 through the real hook on PostgreSQL/RLS: English customers, services (notify vs hand over), the booked viewing, the ad number in the confirmation."""
import re
from types import SimpleNamespace

from src.sales import hook, intents, lang
from tests.e2e.simulation.harness import SimCase

ARABIC = re.compile("[؀-ۿ]")


class EnglishCustomers(SimCase):
    async def brief(self, chat, text):
        d = SimpleNamespace(tenant_id=self.tenant, conversation_id=chat.conv_id, customer_id=chat.customer_id, event=SimpleNamespace(text_content=text, channel="whatsapp"))
        res = await hook.before_llm(d, now=self.now)
        await self.record("customer", chat.conv_id, text, self.now)
        return res

    async def test_the_prompt_for_an_english_request_asks_for_english(self):
        for text in ("I'm looking for a 3 bedroom apartment under 1.2M", "how much is the villa"):
            c = await self.customer()
            res = await self.brief(c, text)
            self.assertEqual(res.event, "qualified", text)
            self.assertIn("answer in English only", res.system_addendum, text)

    async def test_an_arabic_customer_never_gets_the_english_rule(self):
        for text in ("ابغى شقة ٣ غرف تحت مليون", "عايز اعرف سعر الفيلا"):
            c = await self.customer()
            res = await self.brief(c, text)
            self.assertNotIn("answer in English only", res.system_addendum, text)

    async def test_fixed_replies_are_english_for_an_english_customer_and_arabic_otherwise(self):
        c = await self.customer()
        t = await c.say("can I talk to a human?")
        self.assertEqual((t.event, t.reply), ("human_request", lang.REPLIES_EN["human_request"]))
        c2 = await self.customer()
        t2 = await c2.say("ابي اكلم موظف")
        self.assertEqual((t2.event, t2.reply), ("human_request", intents.REPLIES_AR["human_request"]))
        c3 = await self.customer()
        t3 = await c3.say("stop")
        self.assertEqual((t3.event, t3.reply), ("opt_out", lang.REPLIES_EN["opt_out"]))

    async def test_booking_in_english(self):
        c = await self.customer()
        t = await c.say("I want to book a viewing")
        self.assertEqual((t.source, t.event), ("rule", "booking_offer"))
        self.assertIsNone(ARABIC.search(t.reply), t.reply)
        self.assertIn("1)", t.reply)
        done = await c.say("1")
        self.assertEqual(done.event, "booking_done")
        self.assertIsNone(ARABIC.search(done.reply), done.reply)
        self.assertIn("Your viewing is booked", done.reply)


class ServicesDefault(SimCase):
    async def test_confirm_notify_and_stay_active(self):
        c = await self.customer()
        t = await c.say("هل يقبل تمويل بنكي؟")
        self.assertEqual((t.source, t.event, t.handoff), ("rule", "service_question_notified", None))
        self.assertEqual(t.reply, intents.REPLIES_AR["service_question_notify"])
        self.assertEqual(await c.status(), "ai_active")                                              # NOT escalated: the assistant keeps answering
        rows = await self.q("SELECT title FROM notifications WHERE tenant_id=:t AND kind='service_question'")
        self.assertGreaterEqual(len(rows), 1)
        nxt = await c.say("ابغى شقة في النرجس")
        self.assertEqual(nxt.source, "model")                                                         # the customer still gets answers

    async def test_the_same_question_twice_notifies_once(self):
        c = await self.customer()
        await c.say("هل يقبل تمويل بنكي؟")
        await c.say("تقدرون ترتبون لي تمويل؟")
        rows = await self.q("SELECT 1 FROM notifications WHERE tenant_id=:t AND kind='service_question'")
        self.assertEqual(len(rows), 1)                                                                # deduped per conversation + service

    async def test_english_service_question(self):
        c = await self.customer()
        t = await c.say("do you offer financing?")
        self.assertEqual((t.event, t.reply), ("service_question_notified", lang.REPLIES_EN["service_question_notify"]))


class ServicesHandoffAndStop(SimCase):
    sales_prefs = {"service_question_mode": "handoff_and_stop"}

    async def test_the_old_behaviour_is_still_available(self):
        c = await self.customer()
        t = await c.say("هل يقبل تمويل بنكي؟")
        self.assertEqual((t.source, t.event, t.handoff), ("rule", "service_question", "service_question"))
        self.assertEqual(t.reply, intents.REPLIES_AR["service_question"])
        self.assertEqual(await c.status(), "escalated")
        self.assertEqual((await c.say("هلا؟")).source, "human")                                       # the assistant is quiet afterwards


class BookedViewing(SimCase):
    async def test_after_the_question_a_viewing_request_shows_the_booking_without_the_booking_prompt(self):
        c = await self.customer()
        await c.say("ابغى معاينة")
        await c.say("1")
        q1 = await c.say("غيرها")
        self.assertEqual(q1.event, "change_or_listing")
        t = await c.say("ابغى اشوفها بكره")
        self.assertEqual((t.source, t.event), ("rule", "booking_existing"))
        self.assertIn("عندك موعد معاينة محجوز", t.reply)
        self.assertNotIn("أبغى معاينة", t.reply)
        self.assertIn("غيّر الموعد", t.reply)

    async def test_the_confirmation_carries_the_ad_number_of_the_property_he_asked_about(self):
        c = await self.customer()
        await c.say("ابغى فيلا في الياسمين")
        await c.say("ابغى معاينة")
        done = await c.say("1")
        self.assertEqual(done.event, "booking_done")
        self.assertIn("رقم إعلان الهيئة للعقار: 7100000002", done.reply)

    async def test_the_confirmation_without_a_known_property_has_no_ad_line(self):
        c = await self.customer()
        await c.say("ابغى معاينة")
        done = await c.say("1")
        self.assertNotIn("رقم إعلان", done.reply)
