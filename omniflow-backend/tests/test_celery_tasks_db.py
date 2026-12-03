"""Celery periodic tasks against a REAL PostgreSQL (the naive/aware datetime mismatch only shows there).

conversations.last_message_at is TIMESTAMP WITHOUT TIME ZONE (naive UTC) while updated_at/created_at are timestamptz: comparing the naive column with an aware cutoff made
sla_escalation_check (and vip_followup_check) fail on every run with "can't subtract offset-naive and offset-aware datetimes".
"""
from __future__ import annotations

import os
import unittest
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import tests  # noqa: F401  (test environment)
from src.celery_app import tasks

DB_URL = os.environ.get("OMNIFLOW_TEST_DATABASE_URL")


@unittest.skipUnless(DB_URL, "needs OMNIFLOW_TEST_DATABASE_URL (a real PostgreSQL)")
class CeleryTasksOnRealPostgres(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from sqlalchemy import text
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        self.text = text
        self.engine = create_async_engine(DB_URL)
        self.Session = async_sessionmaker(self.engine, expire_on_commit=False)
        self.tenant = uuid.uuid4()
        async with self.Session() as s:
            await s.execute(text(
                "INSERT INTO tenants (tenant_id,business_name,fal_license_number,subscription_tier,status,max_ai_conversations,onboarding_status,created_at,updated_at) "
                "VALUES (:t,'T',:f,'economic','active',100,'completed',now(),now())"), {"t": self.tenant, "f": f"FAL-{self.tenant.hex[:8]}"})
            await s.commit()

        @asynccontextmanager
        async def system_session():          # the owner connection plays the role of the system session
            async with self.Session() as s:
                yield s
                await s.commit()

        p = patch.object(tasks, "get_system_session", system_session)
        p.start()
        self.addCleanup(p.stop)

    async def asyncTearDown(self):
        async with self.Session() as s:
            for stmt in ("DELETE FROM messages WHERE conversation_id IN (SELECT conversation_id FROM conversations WHERE tenant_id=:t)", "DELETE FROM conversations WHERE tenant_id=:t",
                         "DELETE FROM customers WHERE tenant_id=:t", "DELETE FROM property_listings WHERE tenant_id=:t", "DELETE FROM broadcast_campaigns WHERE tenant_id=:t",
                         "DELETE FROM tenants WHERE tenant_id=:t"):
                await s.execute(self.text(stmt), {"t": self.tenant})
            await s.commit()
        await self.engine.dispose()

    async def customer(self, vip=False, phone="+966500000001"):
        cid = uuid.uuid4()
        async with self.Session() as s:
            await s.execute(self.text(
                "INSERT INTO customers (customer_id,tenant_id,unified_phone,phone_e164,source,channel_user_ids,tags,vcard_state,marketing_opt_in,is_vip,is_processing_restricted,created_at,updated_at) "
                "VALUES (:c,:t,:p,:p,'whatsapp',CAST('{}' AS jsonb),CAST('[]' AS jsonb),'STATE_NEW',true,:v,false,now(),now())"), {"c": cid, "t": self.tenant, "p": phone, "v": vip})
            await s.commit()
        return cid

    async def conversation(self, customer, status, last_message_at):
        conv = uuid.uuid4()
        async with self.Session() as s:
            await s.execute(self.text(
                "INSERT INTO conversations (conversation_id,tenant_id,customer_id,channel,status,message_count,ai_reply_epoch,last_message_at,created_at,updated_at) "
                "VALUES (:c,:t,:cu,'whatsapp',:st,1,0,:lm,now(),now())"), {"c": conv, "t": self.tenant, "cu": customer, "st": status, "lm": last_message_at})
            await s.commit()
        return conv

    @staticmethod
    def naive_utc(minutes_ago):
        return (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).replace(tzinfo=None)     # how the app writes last_message_at

    # sla_escalation_check ------------------------------------------------------------------------
    async def test_sla_escalation_check_runs_and_finds_waiting_escalations(self):
        cust = await self.customer()
        late = await self.conversation(cust, "escalated", self.naive_utc(40))      # past both the warning and the manager cutoffs
        fresh = await self.conversation(await self.customer(phone="+966500000002"), "escalated", self.naive_utc(1))
        out = await tasks._sla_escalation_check_async()
        self.assertEqual(out["breaches"], 1)
        self.assertNotIn(str(fresh), str(out))
        self.assertEqual(out["critical"], 1)
        self.assertIsNotNone(late)

    async def test_sla_escalation_check_ignores_a_conversation_a_human_already_answered(self):
        cust = await self.customer()
        conv = await self.conversation(cust, "escalated", self.naive_utc(40))
        async with self.Session() as s:
            await s.execute(self.text("INSERT INTO messages (message_id,conversation_id,sender_type,message_type,text_content,delivery_status,created_at,updated_at) "
                                      "VALUES (:m,:c,'human_agent','text','hi','SENT',now(),now())"), {"m": uuid.uuid4(), "c": conv})
            await s.commit()
        self.assertEqual((await tasks._sla_escalation_check_async())["breaches"], 0)

    # vip_followup_check ---------------------------------------------------------------------------
    async def test_vip_followup_check_runs_with_naive_last_message_column(self):
        vip = await self.customer(vip=True)
        await self.conversation(vip, "ai_active", self.naive_utc(60 * 24 * 10))       # quiet for 10 days
        active = await self.customer(vip=True, phone="+966500000003")
        await self.conversation(active, "ai_active", self.naive_utc(5))               # active a moment ago
        with patch.object(tasks.settings, "feature_vip_broadcast", True):
            out = await tasks._vip_followup_check_async()
        self.assertEqual(out["due"], 1)

    # the rest of the DB-only periodic tasks: they must at least run end to end -------------------
    async def test_rega_reverification_check_runs(self):
        with patch.object(tasks.settings, "feature_rega_verification", True):
            out = await tasks._rega_reverification_check_async()
        self.assertIn("checked_at", out)

    async def test_broadcast_dispatch_check_runs_with_nothing_due(self):
        out = await tasks._broadcast_dispatch_check_async()
        self.assertEqual(out["dispatched"], 0)
