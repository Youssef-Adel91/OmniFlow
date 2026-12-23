"""Phase 4 privacy: per-conversation export/delete (audited), office retention settings + the cleanup job (dry-run vs real), consent-notice defaults."""
import os
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import tests  # noqa: F401
from pydantic import ValidationError

from src.shared.core.enums import Channel, MessageType
from src.shared.db import persistence
from src.shared.services import privacy, retention
from src.shared.services import tenant_prefs as tp

DB_URL = os.environ.get("OMNIFLOW_TEST_DATABASE_URL")
NOW = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)


class PrefsTests(unittest.TestCase):
    def test_defaults_keep_everything_and_notice_is_off(self):
        p = tp.Privacy()
        self.assertEqual((p.conversation_retention_days, p.media_retention_days, p.consent_notice_enabled), (0, 0, False))
        self.assertIn("حذف", p.consent_notice_text)

    def test_short_periods_rejected(self):
        for k in ("conversation_retention_days", "media_retention_days"):
            with self.assertRaises(ValidationError):
                tp.Privacy(**{k: 3})
            self.assertEqual(getattr(tp.Privacy(**{k: 30}), k), 30)

    def test_section_registered(self):
        self.assertIn("privacy", tp.SECTIONS)
        self.assertEqual(tp.with_defaults("privacy", None)["conversation_retention_days"], 0)


@unittest.skipUnless(DB_URL, "needs OMNIFLOW_TEST_DATABASE_URL")
class PrivacyDbTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from sqlalchemy import text
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        self.text = text
        self.engine = create_async_engine(DB_URL)
        self.Admin = async_sessionmaker(self.engine, expire_on_commit=False)
        self.T, self.U = uuid.uuid4(), uuid.uuid4()
        async with self.Admin() as s:
            for t, nm in ((self.T, "P"), (self.U, "Other")):
                await s.execute(text("INSERT INTO tenants (tenant_id,business_name,fal_license_number,subscription_tier,status,max_ai_conversations,onboarding_status,created_at,updated_at) "
                                     "VALUES (:t,:n,:f,'economic','active',100,'completed',now(),now())"), {"t": t, "n": nm, "f": f"FAL-{t.hex[:8]}"})
            await s.commit()
        for p in (patch("src.shared.db.session.AsyncSessionFactory", self.Admin), patch.object(persistence, "_publish_sse", AsyncMock()),
                  patch("src.shared.redis_client.redis_mgr.clear_conversation_history", AsyncMock())):
            p.start(); self.addCleanup(p.stop)
        self.C = await self.conv(self.T, "+966500004313", "wamid.p1", "ابغى شقة")
        self.C2 = await self.conv(self.T, "+966500004314", "wamid.p2", "رسالة قديمة", media="waid:xyz", old_days=100)
        self.CO = await self.conv(self.U, "+966500004315", "wamid.p3", "مكتب آخر", old_days=100)

    async def conv(self, tenant, phone, wamid, body, media=None, old_days=0):
        await persistence.persist_inbound_message(tenant_id=tenant, customer_phone=phone, customer_display_name="عميل", channel=Channel.WHATSAPP, platform_conversation_id=phone,
                                                  platform_message_id=wamid, message_type=MessageType.TEXT, text_content=body, s3_media_url=media)
        async with self.Admin() as s:
            cid = (await s.execute(self.text("SELECT conversation_id FROM conversations WHERE tenant_id=:t AND platform_conversation_id=:p"), {"t": tenant, "p": phone})).scalar_one()
            if old_days:
                await s.execute(self.text("UPDATE conversations SET last_message_at = now() - make_interval(days => :d) WHERE conversation_id=:c"), {"d": old_days, "c": cid})
                await s.execute(self.text("UPDATE messages SET created_at = now() - make_interval(days => :d) WHERE conversation_id=:c"), {"d": old_days, "c": cid})
            await s.commit()
        return cid

    async def asyncTearDown(self):
        async with self.Admin() as s:
            for stmt in ("DELETE FROM audit_logs WHERE tenant_id IN (:t,:u)", "DELETE FROM tenant_preferences WHERE tenant_id IN (:t,:u)",
                         "DELETE FROM messages WHERE conversation_id IN (SELECT conversation_id FROM conversations WHERE tenant_id IN (:t,:u))",
                         "DELETE FROM conversations WHERE tenant_id IN (:t,:u)", "DELETE FROM customers WHERE tenant_id IN (:t,:u)", "DELETE FROM tenants WHERE tenant_id IN (:t,:u)"):
                await s.execute(self.text(stmt), {"t": self.T, "u": self.U})
            await s.commit()
        await self.engine.dispose()

    async def texts(self, cid):
        async with self.Admin() as s:
            return [tuple(r) for r in (await s.execute(self.text("SELECT text_content, s3_media_url FROM messages WHERE conversation_id=:c"), {"c": cid})).all()]

    async def audit(self, action):
        async with self.Admin() as s:
            return (await s.execute(self.text("SELECT count(*) FROM audit_logs WHERE tenant_id=:t AND action=:a"), {"t": self.T, "a": action})).scalar_one()

    async def test_export_conversation_has_messages_and_is_audited(self):
        async with self.Admin() as s:
            out = await privacy.export_conversation(s, self.T, self.C, None)
            await s.commit()
        self.assertEqual([m["text"] for m in out["messages"]], ["ابغى شقة"])
        self.assertEqual(await self.audit("privacy.export_conversation"), 1)

    async def test_other_tenants_conversation_is_not_found(self):
        async with self.Admin() as s:
            with self.assertRaises(privacy.PrivacyError) as cm:
                await privacy.export_conversation(s, self.T, self.CO, None)
            self.assertEqual(cm.exception.http, 404)

    async def test_delete_conversation_wipes_content_and_audits(self):
        async with self.Admin() as s:
            self.assertEqual((await privacy.delete_conversation(s, self.T, self.C, None, "طلب العميل"))["messages_wiped"], 1)
            await s.commit()
        self.assertEqual(await self.texts(self.C), [(None, None)])
        self.assertEqual(await self.texts(self.CO), [("مكتب آخر", None)])
        self.assertEqual(await self.audit("privacy.delete_conversation"), 1)

    async def set_prefs(self, **kw):
        import json
        async with self.Admin() as s:
            await s.execute(self.text("INSERT INTO tenant_preferences (tenant_id, privacy) VALUES (:t, CAST(:p AS jsonb)) ON CONFLICT (tenant_id) DO UPDATE SET privacy=EXCLUDED.privacy"),
                            {"t": self.T, "p": json.dumps(kw)})
            await s.commit()

    async def run_job(self, dry):
        async with self.Admin() as s:
            rep = retention.TenantReport(str(self.T), dry)
            await retention.office_retention(s, self.T, datetime.now(timezone.utc), dry, rep, 100)
            await s.commit()
        return rep

    async def test_default_prefs_delete_nothing(self):
        rep = await self.run_job(False)
        self.assertEqual((rep.office_conversations, rep.office_media), (0, 0))
        self.assertEqual(await self.texts(self.C2), [("رسالة قديمة", "waid:xyz")])

    async def test_dry_run_reports_but_keeps(self):
        await self.set_prefs(conversation_retention_days=30, media_retention_days=30)
        rep = await self.run_job(True)
        self.assertEqual((rep.office_conversations, rep.office_media), (1, 1))
        self.assertEqual(await self.texts(self.C2), [("رسالة قديمة", "waid:xyz")])

    async def test_real_run_wipes_only_old_conversations_of_this_office(self):
        await self.set_prefs(conversation_retention_days=30)
        rep = await self.run_job(False)
        self.assertEqual(rep.office_conversations, 1)
        self.assertEqual(await self.texts(self.C2), [(None, None)])
        self.assertEqual(await self.texts(self.C), [("ابغى شقة", None)])             # recent: kept
        self.assertEqual(await self.texts(self.CO), [("مكتب آخر", None)])            # other office: its own (default) rules
        self.assertEqual((await self.run_job(False)).office_conversations, 0)         # idempotent

    async def test_media_only_retention_keeps_text(self):
        await self.set_prefs(media_retention_days=30)
        rep = await self.run_job(False)
        self.assertEqual(rep.office_media, 1)
        self.assertEqual(await self.texts(self.C2), [("رسالة قديمة", None)])


if __name__ == "__main__":
    unittest.main()
