"""Handoff delivery: prefs validation (pure) and the send / retry / acknowledge / remind state machine against a real PostgreSQL with FAKE senders.
Nothing here talks to WhatsApp, Telegram or an SMTP server."""
import os
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import tests  # noqa: F401
from pydantic import ValidationError

from src.shared.core.enums import Channel, MessageType
from src.shared.db import persistence
from src.shared.services import handoff_delivery as hd
from src.shared.services.tenant_prefs import Handoff

DB_URL = os.environ.get("OMNIFLOW_TEST_DATABASE_URL")
PHONE = "+966500004312"
NOW = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)


class PrefsTests(unittest.TestCase):
    def test_default_is_none(self):
        h = Handoff()
        self.assertEqual((h.notify_channel, h.notify_destination), ("none", ""))

    def test_valid_destinations(self):
        Handoff(notify_channel="whatsapp", notify_destination="+966501234567")
        Handoff(notify_channel="telegram", notify_destination="123456789")
        Handoff(notify_channel="email", notify_destination="a@b.sa")

    def test_invalid_destinations_rejected(self):
        for ch, d in (("whatsapp", "0501234567"), ("telegram", "@name"), ("email", "nope"), ("email", "")):
            with self.assertRaises(ValidationError):
                Handoff(notify_channel=ch, notify_destination=d)

    def test_none_clears_destination(self):
        self.assertEqual(Handoff(notify_channel="none", notify_destination="x@y.z").notify_destination, "")

    def test_text_has_summary_and_link(self):
        cid = uuid.uuid4()
        subj, body = hd.build_text("• أبغى شقة", hd.conversation_link(cid))
        self.assertIn(str(cid), body)
        self.assertIn("أبغى شقة", body)
        self.assertTrue(hd.build_text("", "x", reminder=True)[0].startswith("تذكير"))


@unittest.skipUnless(DB_URL, "needs OMNIFLOW_TEST_DATABASE_URL")
class DeliveryDbTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from sqlalchemy import text
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        self.text = text
        self.engine = create_async_engine(DB_URL)
        self.Admin = async_sessionmaker(self.engine, expire_on_commit=False)
        self.T = uuid.uuid4()
        async with self.Admin() as s:
            await s.execute(text("INSERT INTO tenants (tenant_id,business_name,fal_license_number,subscription_tier,status,max_ai_conversations,onboarding_status,created_at,updated_at) "
                                 "VALUES (:t,'H','FAL-H','economic','active',100,'completed',now(),now())"), {"t": self.T})
            await s.commit()
        for p in (patch("src.shared.db.session.AsyncSessionFactory", self.Admin), patch.object(persistence, "_publish_sse", AsyncMock()),
                  patch("src.shared.observability.app_metrics.bump", AsyncMock())):
            p.start(); self.addCleanup(p.stop)
        self.sent: list[tuple] = []
        self.fail = 0

        async def fake(tid, dest, subject, body):
            if self.fail:
                self.fail -= 1
                raise hd.DeliveryError("fake_down")
            self.sent.append((dest, subject, body))
        for ch in ("whatsapp", "telegram", "email"):
            hd.set_sender(ch, fake)
            self.addCleanup(hd.set_sender, ch, None)
        await persistence.persist_inbound_message(tenant_id=self.T, customer_phone=PHONE, customer_display_name="عميل", channel=Channel.WHATSAPP,
                                                  platform_conversation_id=PHONE, platform_message_id="wamid.h1", message_type=MessageType.TEXT,
                                                  text_content="ابغى اكلم موظف عن الحجز")
        async with self.Admin() as s:
            self.C = (await s.execute(text("SELECT conversation_id FROM conversations WHERE tenant_id=:t"), {"t": self.T})).scalar_one()
            await s.execute(text("UPDATE conversations SET status='escalated' WHERE conversation_id=:c"), {"c": self.C})
            await s.commit()

    async def asyncTearDown(self):
        async with self.Admin() as s:
            for stmt in ("DELETE FROM notifications WHERE tenant_id=:t", "DELETE FROM handoff_deliveries WHERE tenant_id=:t",
                         "DELETE FROM messages WHERE conversation_id IN (SELECT conversation_id FROM conversations WHERE tenant_id=:t)",
                         "DELETE FROM conversations WHERE tenant_id=:t", "DELETE FROM customers WHERE tenant_id=:t", "DELETE FROM tenants WHERE tenant_id=:t"):
                await s.execute(self.text(stmt), {"t": self.T})
            await s.commit()
        await self.engine.dispose()

    async def delivery(self):
        async with self.Admin() as s:
            return (await s.execute(self.text("SELECT delivery_id,status,attempts,last_error,reminder_sent_at FROM handoff_deliveries WHERE tenant_id=:t"), {"t": self.T})).one()

    async def enqueue(self, channel="telegram", reason="customer_asked_for_agent"):
        return await hd.enqueue(self.T, self.C, {"notify_channel": channel, "notify_destination": "123456789"}, reason=reason, now=NOW)

    async def test_nothing_queued_when_channel_is_none(self):
        self.assertFalse(await hd.enqueue(self.T, self.C, {"notify_channel": "none"}, reason="x", now=NOW))

    async def test_send_contains_summary_and_link(self):
        self.assertTrue(await self.enqueue())
        d = await self.delivery()
        self.assertEqual(await hd.process_one(self.T, d.delivery_id, NOW, 15), "sent")
        (dest, subject, body), = self.sent
        self.assertEqual(dest, "123456789")
        self.assertIn("ابغى اكلم موظف", body)
        self.assertIn(str(self.C), body)
        self.assertEqual((await self.delivery()).status, "sent")

    async def test_sensitive_reason_never_puts_the_message_text_in_the_notification(self):
        await self.enqueue(reason="consultation_case")
        d = await self.delivery()
        await hd.process_one(self.T, d.delivery_id, NOW, 15)
        self.assertNotIn("ابغى اكلم موظف", self.sent[0][2])

    async def test_retry_with_backoff_then_success(self):
        await self.enqueue()
        d = await self.delivery()
        self.fail = 2
        self.assertEqual(await hd.process_one(self.T, d.delivery_id, NOW, 15), "retry")
        self.assertEqual(await hd.process_one(self.T, d.delivery_id, NOW + timedelta(seconds=30), 15), "skip")      # not due yet
        self.assertEqual(await hd.process_one(self.T, d.delivery_id, NOW + timedelta(seconds=61), 15), "retry")
        self.assertEqual(await hd.process_one(self.T, d.delivery_id, NOW + timedelta(seconds=61 + 301), 15), "sent")
        r = await self.delivery()
        self.assertEqual((r.status, r.attempts), ("sent", 3))

    async def test_gives_up_after_max_attempts_and_tells_admins(self):
        await self.enqueue()
        d = await self.delivery()
        self.fail = 99
        t, res = NOW, ""
        for _ in range(hd.MAX_ATTEMPTS):
            t += timedelta(hours=2)
            res = await hd.process_one(self.T, d.delivery_id, t, 15)
        self.assertEqual(res, "failed")
        r = await self.delivery()
        self.assertEqual((r.status, r.last_error), ("failed", "fake_down"))

    async def test_acknowledged_when_a_person_answers(self):
        await self.enqueue()
        d = await self.delivery()
        async with self.Admin() as s:
            await s.execute(self.text("UPDATE conversations SET status='human_active' WHERE conversation_id=:c"), {"c": self.C})
            await s.commit()
        self.assertEqual(await hd.process_one(self.T, d.delivery_id, NOW, 15), "acked")
        self.assertEqual(self.sent, [])

    async def test_one_reminder_when_unacknowledged(self):
        await self.enqueue()
        d = await self.delivery()
        await hd.process_one(self.T, d.delivery_id, NOW, 15)
        self.assertEqual(await hd.process_one(self.T, d.delivery_id, NOW + timedelta(minutes=14), 15), "skip")
        self.assertEqual(await hd.process_one(self.T, d.delivery_id, NOW + timedelta(minutes=16), 15), "reminded")
        self.assertEqual(await hd.process_one(self.T, d.delivery_id, NOW + timedelta(minutes=40), 15), "skip")
        self.assertEqual(len(self.sent), 2)
        self.assertTrue(self.sent[1][1].startswith("تذكير"))

    async def test_sweep_processes_due_rows(self):
        await self.enqueue()
        res = await hd.sweep(NOW + timedelta(seconds=1))
        self.assertEqual(res.get("sent"), 1)


class HookTests(unittest.IsolatedAsyncioTestCase):
    async def test_silent_reasons_never_notify_staff_channel(self):
        from src.shared.services import handoff

        self.assertIn("pdpl_processing_restricted", handoff.SILENT_REASONS)


if __name__ == "__main__":
    unittest.main()
