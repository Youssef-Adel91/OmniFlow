"""Critical live findings through the real hook on PostgreSQL/RLS: a staff request is answered as the first or second message, «غيرها» right after a booking asks one question,
and «بكره» means tomorrow in Asia/Riyadh (never a weekend)."""
from datetime import datetime, timezone

from src.sales import booking
from tests.e2e.simulation.harness import SimCase

THURSDAY = datetime(2026, 11, 19, 9, 0, tzinfo=timezone.utc)          # 12:00 in Riyadh; tomorrow is Friday -> the first working day is Sunday 22


class StaffRequest(SimCase):
    async def test_as_the_first_message_it_replies_and_hands_over(self):
        c = await self.customer()
        t = await c.say("ابغى اتكلم مع موظف")
        self.assertEqual((t.source, t.event, t.handoff), ("rule", "human_request", "human_request"))
        self.assertTrue(t.reply)
        self.assertNotIn("؟", t.reply)
        self.assertEqual(await c.status(), "escalated")

    async def test_as_the_second_message_it_replies_and_hands_over(self):
        c = await self.customer()
        first = await c.say("السلام عليكم")
        self.assertEqual(first.source, "model")                                                       # the first message is answered normally
        t = await c.say("ابغى اتكلم مع موظف")
        self.assertEqual((t.source, t.event, t.handoff), ("rule", "human_request", "human_request"))
        self.assertTrue(t.reply)
        self.assertEqual(await c.status(), "escalated")

    async def test_every_phrasing_gets_a_reply(self):
        for text in ("ابي اكلم موظف", "عايز اكلم حد", "can I talk to a human?", "اتكلم مع مسؤول"):
            c = await self.customer()
            t = await c.say(text)
            self.assertEqual((t.event, t.handoff), ("human_request", "human_request"), text)
            self.assertTrue(t.reply, text)

    async def test_the_first_question_of_a_new_customer_is_answered_by_the_normal_path_not_a_card(self):
        c = await self.customer()
        t = await c.say("كم سعر الفيلا؟")
        self.assertEqual((t.source, t.event), ("model", "qualified"))
        self.assertIn("1,950,000", t.reply)                                                           # the price he asked for, from the inventory


class ChangeAfterBooking(SimCase):
    async def booked(self):
        c = await self.customer()
        await c.say("ابغى معاينة")
        done = await c.say("1")
        self.assertEqual(done.event, "booking_done")
        return c

    async def scheduled(self, c):
        return await self.q("SELECT 1 FROM appointments WHERE tenant_id=:t AND customer_id=:c AND status='scheduled'", c=c.customer_id)

    async def test_a_bare_غيرها_after_the_confirmation_asks_one_question_and_does_not_touch_the_booking(self):
        c = await self.booked()
        t = await c.say("غيرها")
        self.assertEqual((t.source, t.event), ("rule", "change_or_listing"))
        self.assertEqual(t.reply, "تقصد تغيّر الموعد ولا تشوف عقار ثاني؟")
        self.assertNotIn("الوحيدة", t.reply)
        self.assertEqual(len(await self.scheduled(c)), 1)

    async def test_answering_the_viewing_opens_the_new_slots_and_moves_it(self):
        c = await self.booked()
        await c.say("غيرها")
        offer = await c.say("الموعد")
        self.assertEqual((offer.source, offer.event), ("rule", "booking_offer"))
        moved = await c.say("1")
        self.assertEqual(moved.event, "booking_done")
        self.assertEqual(len(await self.scheduled(c)), 1)                                             # replaced, not duplicated

    async def test_answering_another_property_goes_to_the_normal_path_and_keeps_the_booking(self):
        c = await self.booked()
        await c.say("غيرها")
        t = await c.say("عقار ثاني")
        self.assertEqual(t.source, "model")
        self.assertEqual(len(await self.scheduled(c)), 1)

    async def test_an_unrelated_message_forgets_the_question(self):
        c = await self.booked()
        await c.say("غيرها")
        await c.say("كم سعر الفيلا؟")
        t = await c.say("الموعد")
        self.assertNotEqual(t.event, "booking_offer")


class TomorrowInRiyadh(SimCase):
    async def test_بكره_on_a_thursday_offers_sunday_not_friday(self):
        c = await self.customer()
        t = await c.say("ابغى اشوفها بكره", now=THURSDAY)
        self.assertEqual((t.source, t.event), ("rule", "booking_offer"))
        self.assertIn("خارج أوقات المعاينة", t.reply)
        self.assertIn("الأحد 22 نوفمبر", t.reply.splitlines()[1])
        slot_lines = "\n".join(t.reply.splitlines()[1:-1])                                         # only the offered slots (the intro explains why Friday is skipped)
        self.assertNotIn("الجمعة", slot_lines)
        self.assertNotIn("السبت", slot_lines)

    async def test_بكره_on_a_wednesday_offers_thursday(self):
        c = await self.customer()
        wed = datetime(2026, 11, 18, 9, 0, tzinfo=timezone.utc)
        t = await c.say("ابغى اشوفها بكره", now=wed)
        self.assertIn("مواعيد بكره", t.reply)
        self.assertIn("الخميس 19 نوفمبر", t.reply)

    async def test_late_utc_evening_is_already_the_next_day_in_riyadh(self):
        c = await self.customer()
        tue_night = datetime(2026, 11, 17, 22, 0, tzinfo=timezone.utc)                              # Wednesday 01:00 in Riyadh -> tomorrow is Thursday 19
        t = await c.say("ابغى اشوفها بكره", now=tue_night)
        self.assertIn("الخميس 19 نوفمبر", t.reply)
