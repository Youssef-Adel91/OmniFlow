"""Media pipeline against a real PostgreSQL: the transcript is stored on the message (marked transcribed), the default retention drops the file reference, and the per-office
media counters are persisted to usage_counters by the flush job. Skipped when OMNIFLOW_TEST_DATABASE_URL is not set."""
import os
import unittest
import uuid
from unittest.mock import AsyncMock, patch

import tests  # noqa: F401
from src.shared.core.enums import Channel, MessageType
from src.shared.db import persistence
from src.shared.events.canonical import CanonicalInboundEvent
from src.shared.services.billing import usage
from src.shared.services.media import pipeline

DB_URL = os.environ.get("OMNIFLOW_TEST_DATABASE_URL")
PHONE = "+966500004311"


@unittest.skipUnless(DB_URL, "needs OMNIFLOW_TEST_DATABASE_URL")
class MediaDbTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from sqlalchemy import text
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        self.text = text
        self.engine = create_async_engine(DB_URL)
        self.Admin = async_sessionmaker(self.engine, expire_on_commit=False)
        self.T = uuid.uuid4()
        async with self.Admin() as s:
            await s.execute(text("INSERT INTO tenants (tenant_id,business_name,fal_license_number,subscription_tier,status,max_ai_conversations,onboarding_status,created_at,updated_at) "
                                 "VALUES (:t,'M','FAL-M','economic','active',100,'completed',now(),now())"), {"t": self.T})
            await s.commit()
        for p in (patch("src.shared.db.session.AsyncSessionFactory", self.Admin), patch.object(persistence, "_publish_sse", AsyncMock())):
            p.start(); self.addCleanup(p.stop)

    async def asyncTearDown(self):
        async with self.Admin() as s:
            for stmt in ("DELETE FROM usage_counters WHERE tenant_id=:t", "DELETE FROM messages WHERE conversation_id IN (SELECT conversation_id FROM conversations WHERE tenant_id=:t)",
                         "DELETE FROM conversations WHERE tenant_id=:t", "DELETE FROM customers WHERE tenant_id=:t", "DELETE FROM tenants WHERE tenant_id=:t"):
                await s.execute(self.text(stmt), {"t": self.T})
            await s.commit()
        await self.engine.dispose()

    async def stored_audio(self, wamid):
        await persistence.persist_inbound_message(tenant_id=self.T, customer_phone=PHONE, customer_display_name="عميل", channel=Channel.WHATSAPP, platform_conversation_id=PHONE,
                                                  platform_message_id=wamid, message_type=MessageType.AUDIO, text_content=None, s3_media_url="waid:abc123")
        return CanonicalInboundEvent(tenant_id=self.T, channel=Channel.WHATSAPP, platform_message_id=wamid, platform_conversation_id=PHONE, platform_user_id=PHONE, message_type=MessageType.AUDIO)

    async def row(self, wamid):
        async with self.Admin() as s:
            return dict((await s.execute(self.text("SELECT text_content, transcribed, s3_media_url, message_type FROM messages WHERE platform_message_id=:m"), {"m": wamid})).one()._mapping)

    async def test_default_retention_keeps_only_the_text(self):
        ev = await self.stored_audio("wamid.m1")
        self.assertTrue(await pipeline._store_transcript(self.T, ev, "ابغى شقة", "delete_after_processing"))
        r = await self.row("wamid.m1")
        self.assertEqual((r["text_content"], r["transcribed"], r["s3_media_url"]), ("ابغى شقة", True, None))
        self.assertEqual(str(r["message_type"]).lower().split(".")[-1], "audio")        # still shown as a voice note

    async def test_keep_retention_keeps_the_reference(self):
        ev = await self.stored_audio("wamid.m2")
        await pipeline._store_transcript(self.T, ev, "نص", "keep_7_days")
        self.assertEqual((await self.row("wamid.m2"))["s3_media_url"], "waid:abc123")

    async def test_store_for_an_unknown_message_reports_false_without_raising(self):
        ev = CanonicalInboundEvent(tenant_id=self.T, channel=Channel.WHATSAPP, platform_message_id="wamid.none", platform_conversation_id=PHONE, platform_user_id=PHONE, message_type=MessageType.AUDIO)
        self.assertFalse(await pipeline._store_transcript(self.T, ev, "x", "delete_after_processing"))

    async def test_media_counters_are_flushed_and_never_go_backwards(self):
        period = usage.period_of()
        counters = {f"media:{self.T}:{period}:sec": 95, f"media:{self.T}:{period}:img": 3, "media:garbage": 1}
        async with self.Admin() as s:
            with patch.object(usage.redis_mgr, "scan_counters", AsyncMock(return_value=counters)):
                self.assertEqual(await usage.flush_media(s), 2)
                await s.commit()
            counters[f"media:{self.T}:{period}:sec"] = 40          # Redis lost its counter: the stored value must not decrease
            with patch.object(usage.redis_mgr, "scan_counters", AsyncMock(return_value=counters)):
                await usage.flush_media(s)
                await s.commit()
            row = (await s.execute(self.text("SELECT media_seconds, image_calls FROM usage_counters WHERE tenant_id=:t AND period=:p"), {"t": self.T, "p": period})).one()
        self.assertEqual(tuple(row), (95, 3))


if __name__ == "__main__":
    unittest.main()
