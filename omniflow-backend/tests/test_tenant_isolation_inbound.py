"""Tenant isolation on the inbound path, against a REAL PostgreSQL over a connection whose role BYPASSES RLS (the development setup: a superuser). RLS cannot protect anything there,
so every lookup must carry an explicit tenant_id. Two tenants share the same customer number: a WhatsApp message to tenant A must only ever touch tenant A's customer and conversation,
and a human takeover in tenant B must not silence tenant A (and the other way round)."""
import os
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import tests  # noqa: F401
from src.shared.core.enums import Channel, MessageType
from src.shared.core.exceptions import NotFoundError
from src.shared.db import persistence
from src.shared.db.repository import ConversationRepository, CustomerRepository
from src.shared.db.session import get_tenant_session
from src.shared.services.conversation_state import load_conversation_state

DB_URL = os.environ.get("OMNIFLOW_TEST_DATABASE_URL")
PHONE = "+966500004304"


@unittest.skipUnless(DB_URL, "needs OMNIFLOW_TEST_DATABASE_URL (a real PostgreSQL; the owner role bypasses RLS)")
class InboundTenantIsolation(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from sqlalchemy import text
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        self.text = text
        self.engine = create_async_engine(DB_URL)
        self.Admin = async_sessionmaker(self.engine, expire_on_commit=False)
        self.A, self.B = uuid.uuid4(), uuid.uuid4()
        async with self.Admin() as s:
            for t, name in ((self.A, "A"), (self.B, "B")):
                await s.execute(text("INSERT INTO tenants (tenant_id,business_name,fal_license_number,subscription_tier,status,max_ai_conversations,onboarding_status,created_at,updated_at) "
                                     "VALUES (:t,:n,:f,'economic','active',100,'completed',now(),now())"), {"t": t, "n": f"T{name}", "f": f"FAL-{t.hex[:8]}"})
            await s.commit()
        for p in (patch("src.shared.db.session.AsyncSessionFactory", self.Admin), patch.object(persistence, "_publish_sse", AsyncMock())):
            p.start()
            self.addCleanup(p.stop)

    async def asyncTearDown(self):
        async with self.Admin() as s:
            for t in (self.A, self.B):
                for stmt in ("DELETE FROM messages WHERE conversation_id IN (SELECT conversation_id FROM conversations WHERE tenant_id=:t)", "DELETE FROM conversations WHERE tenant_id=:t",
                             "DELETE FROM customers WHERE tenant_id=:t", "DELETE FROM tenants WHERE tenant_id=:t"):
                    await s.execute(self.text(stmt), {"t": t})
            await s.commit()
        await self.engine.dispose()

    # helpers ---------------------------------------------------------------------------------
    async def customer(self, tenant, phone=PHONE):
        cid = uuid.uuid4()
        async with self.Admin() as s:
            await s.execute(self.text(
                "INSERT INTO customers (customer_id,tenant_id,unified_phone,phone_e164,source,channel_user_ids,tags,vcard_state,marketing_opt_in,is_vip,is_processing_restricted,created_at,updated_at) "
                "VALUES (:c,:t,:p,:p,'whatsapp',CAST('{}' AS jsonb),CAST('[]' AS jsonb),'STATE_NEW',true,false,false,now(),now())"), {"c": cid, "t": tenant, "p": phone})
            await s.commit()
        return cid

    async def conversation(self, tenant, customer, status="ai_active", wa_id=PHONE):
        conv = uuid.uuid4()
        async with self.Admin() as s:
            await s.execute(self.text(
                "INSERT INTO conversations (conversation_id,tenant_id,customer_id,channel,status,message_count,ai_reply_epoch,platform_conversation_id,created_at,updated_at) "
                "VALUES (:c,:t,:cu,'whatsapp',:st,0,0,:w,now(),now())"), {"c": conv, "t": tenant, "cu": customer, "st": status, "w": wa_id})
            await s.commit()
        return conv

    async def rows(self, sql, **kw):
        async with self.Admin() as s:
            return [dict(r._mapping) for r in await s.execute(self.text(sql), kw)]

    async def inbound(self, tenant, text="ابغى شقة", wamid=None):
        return await persistence.persist_inbound_message(
            tenant_id=tenant, customer_phone=PHONE, customer_display_name="عميل", channel=Channel.WHATSAPP, platform_conversation_id=PHONE,
            platform_message_id=wamid or f"wamid.{uuid.uuid4().hex[:12]}", message_type=MessageType.TEXT, text_content=text)

    async def snapshot(self, tenant):
        cust = await self.rows("SELECT customer_id FROM customers WHERE tenant_id=:t ORDER BY customer_id", t=tenant)
        conv = await self.rows("SELECT conversation_id, status, message_count FROM conversations WHERE tenant_id=:t ORDER BY conversation_id", t=tenant)
        return cust, conv

    # the premise --------------------------------------------------------------------------------
    async def test_this_connection_really_bypasses_rls(self):
        c_a, c_b = await self.customer(self.A), await self.customer(self.B)
        role = (await self.rows("SELECT rolsuper OR rolbypassrls AS bypass FROM pg_roles WHERE rolname = current_user"))[0]["bypass"]
        self.assertTrue(role, "the test role must bypass RLS, otherwise this suite proves nothing")
        async with get_tenant_session(self.A) as s:                     # RLS GUC says tenant A, the role ignores it...
            seen = (await s.execute(self.text("SELECT customer_id FROM customers WHERE unified_phone=:p"), {"p": PHONE})).scalars().all()
        self.assertEqual({c_a, c_b}, set(seen))                         # ...so a raw query sees BOTH tenants

    # the bug: persistence ----------------------------------------------------------------------
    async def test_a_message_to_a_creates_and_uses_a_only_while_b_has_a_human_conversation_with_the_same_number(self):
        cust_b = await self.customer(self.B)
        conv_b = await self.conversation(self.B, cust_b, status="human_active")
        before_b = await self.snapshot(self.B)
        conv_id, msg_id, is_new = await self.inbound(self.A)
        self.assertTrue(is_new)
        conv = (await self.rows("SELECT tenant_id, customer_id, status FROM conversations WHERE conversation_id=:c", c=conv_id))[0]
        self.assertEqual(conv["tenant_id"], self.A)
        self.assertEqual(conv["status"], "ai_active")                                   # B's human takeover did not leak into A
        cust = (await self.rows("SELECT tenant_id FROM customers WHERE customer_id=:c", c=conv["customer_id"]))[0]
        self.assertEqual(cust["tenant_id"], self.A)
        self.assertNotEqual(conv["customer_id"], cust_b)
        self.assertEqual((await self.rows("SELECT conversation_id FROM messages WHERE message_id=:m", m=msg_id))[0]["conversation_id"], conv_id)
        self.assertEqual(await self.rows("SELECT message_id FROM messages WHERE conversation_id=:c", c=conv_b), [])      # nothing landed in B's conversation
        self.assertEqual(await self.snapshot(self.B), before_b)                           # B is untouched
        self.assertEqual(len((await self.snapshot(self.A))[0]), 1)

    async def test_the_reverse_direction(self):
        cust_a = await self.customer(self.A)
        await self.conversation(self.A, cust_a, status="human_active")
        before_a = await self.snapshot(self.A)
        conv_id, msg_id, _ = await self.inbound(self.B)
        conv = (await self.rows("SELECT tenant_id, status FROM conversations WHERE conversation_id=:c", c=conv_id))[0]
        self.assertEqual((conv["tenant_id"], conv["status"]), (self.B, "ai_active"))
        self.assertEqual(await self.snapshot(self.A), before_a)

    async def test_each_tenant_with_its_own_customer_and_conversation_keeps_them_apart(self):
        cust_a, cust_b = await self.customer(self.A), await self.customer(self.B)
        conv_a, conv_b = await self.conversation(self.A, cust_a), await self.conversation(self.B, cust_b, status="human_active")
        got_a, _, new_a = await self.inbound(self.A, "رسالة لـ A")
        self.assertEqual((got_a, new_a), (conv_a, False))
        self.assertEqual((await self.rows("SELECT message_count FROM conversations WHERE conversation_id=:c", c=conv_a))[0]["message_count"], 1)
        self.assertEqual((await self.rows("SELECT message_count, status FROM conversations WHERE conversation_id=:c", c=conv_b))[0], {"message_count": 0, "status": "human_active"})
        got_b, _, new_b = await self.inbound(self.B, "رسالة لـ B")
        self.assertEqual((got_b, new_b), (conv_b, False))
        self.assertEqual((await self.rows("SELECT message_count FROM conversations WHERE conversation_id=:c", c=conv_a))[0]["message_count"], 1)

    # the bug: the router's read of human_agent_active ---------------------------------------------
    async def test_the_human_active_state_is_read_from_the_events_tenant_only(self):
        cust_a, cust_b = await self.customer(self.A), await self.customer(self.B)
        await self.conversation(self.A, cust_a, status="ai_active")
        await self.conversation(self.B, cust_b, status="human_active")
        for _ in range(3):
            state_a = await load_conversation_state(self.A, platform_conversation_id=PHONE, channel="whatsapp")
            state_b = await load_conversation_state(self.B, platform_conversation_id=PHONE, channel="whatsapp")
            self.assertFalse(state_a["is_human_active"])
            self.assertEqual(state_a["customer_id"], str(cust_a))
            self.assertTrue(state_b["is_human_active"])
            self.assertEqual(state_b["customer_id"], str(cust_b))

    async def test_a_tenant_with_no_conversation_does_not_inherit_anothers(self):
        cust_b = await self.customer(self.B)
        conv_b = await self.conversation(self.B, cust_b, status="human_active")
        with self.assertRaises(NotFoundError):
            await load_conversation_state(self.A, platform_conversation_id=PHONE, channel="whatsapp")
        with self.assertRaises(NotFoundError):
            await load_conversation_state(self.A, conv_b)                                 # by id too

    async def test_the_semantic_router_routes_a_by_a_state_even_though_b_is_human_active(self):
        from src.ai_workers.semantic_router import worker as mod
        from src.shared.events.canonical import CanonicalInboundEvent

        cust_a, cust_b = await self.customer(self.A), await self.customer(self.B)
        await self.conversation(self.A, cust_a)
        await self.conversation(self.B, cust_b, status="human_active")
        ev = CanonicalInboundEvent(tenant_id=self.A, channel=Channel.WHATSAPP, platform_message_id=f"wamid.{uuid.uuid4().hex[:8]}", platform_conversation_id=PHONE, platform_user_id=PHONE,
                                   customer_phone=PHONE, message_type=MessageType.TEXT, text_content="ابغى شقة في النرجس")
        w = mod.SemanticRouterWorker()
        w._routing_producer = MagicMock(publish=AsyncMock())
        prefs = {"handoff": {"keywords": [], "auto_escalate": False}}
        with patch("src.shared.services.tenant_prefs.get_prefs", AsyncMock(return_value=prefs)), patch.object(mod.redis_mgr, "get_session_state", AsyncMock(return_value=None)), \
                patch.object(mod.redis_mgr, "get_conversation_history", AsyncMock(return_value=[])), patch.object(mod.redis_mgr, "patch_session_state", AsyncMock()):
            await w.process_message(SimpleNamespace(value=ev.model_dump_json().encode(), key=b"k", topic="t", partition=0, offset=1))
        decision = w._routing_producer.publish.await_args.kwargs["event"]
        self.assertEqual(decision.tenant_id, self.A)
        self.assertFalse(decision.skip_llm)
        self.assertNotEqual(str(decision.target_tier), "HUMAN")
        self.assertNotEqual(decision.route_reason, "human_agent_active")
        self.assertEqual(decision.event.master_customer_id, cust_a)

    # queries are scoped even when RLS is bypassed ---------------------------------------------------
    async def test_repository_lookups_are_scoped_to_the_sessions_tenant_without_rls(self):
        cust_b = await self.customer(self.B)
        conv_b = await self.conversation(self.B, cust_b, status="human_active")
        async with get_tenant_session(self.A) as s:
            customers, convs = CustomerRepository(s), ConversationRepository(s)
            self.assertIsNone(await customers.get_by_identity(PHONE))
            self.assertIsNone(await customers.get_by_identity(PHONE, "whatsapp"))
            self.assertIsNone(await customers.get_by_phone(PHONE))
            self.assertIsNone(await customers.get(cust_b))
            self.assertFalse(await customers.exists(cust_b))
            self.assertEqual((await customers.get_multi())[1], 0)
            self.assertIsNone(await convs.get(conv_b))
            self.assertIsNone(await convs.get_active_for_customer(cust_b))
            self.assertIsNone(await convs.get_with_messages(conv_b))
            self.assertEqual((await convs.get_multi())[1], 0)
        async with get_tenant_session(self.B) as s:                                           # the owner still sees its own rows
            self.assertIsNotNone(await CustomerRepository(s).get_by_identity(PHONE))
            self.assertIsNotNone(await ConversationRepository(s).get(conv_b))

    async def test_get_or_create_never_adopts_another_tenants_row_even_when_given_its_ids(self):
        cust_b = await self.customer(self.B)
        conv_b = await self.conversation(self.B, cust_b)
        async with get_tenant_session(self.A) as s:
            cust, created = await CustomerRepository(s).get_or_create_by_phone(PHONE, self.A, "whatsapp")
            self.assertTrue(created)
            self.assertEqual(cust.tenant_id, self.A)
            conv, conv_created = await ConversationRepository(s).get_or_create_for_platform(tenant_id=self.A, customer_id=cust_b, channel=Channel.WHATSAPP, platform_conversation_id=PHONE)
            self.assertTrue(conv_created)                                                      # B's conversation (customer_id of B, same wa_id) is NOT reused
            self.assertNotEqual(conv.conversation_id, conv_b)

    async def test_a_system_session_is_not_narrowed(self):
        from sqlalchemy import select

        from src.shared.db.models import Customer
        from src.shared.db.session import get_system_session

        cust_a, cust_b = await self.customer(self.A), await self.customer(self.B)
        async with get_system_session() as s:
            self.assertIsNone(s.info.get("tenant_id"))                     # the nil tenant is the system sentinel, not a tenant
            found = {c.customer_id for c in (await s.scalars(select(Customer).where(Customer.unified_phone == PHONE))).all()}
        self.assertEqual(found, {cust_a, cust_b})

    async def test_the_gateway_persists_nothing_when_no_tenant_owns_the_phone_number_id(self):
        from src.channel_adapters.whatsapp import router as wa

        value = {"metadata": {"phone_number_id": "no-such-number"}, "contacts": [{"wa_id": PHONE, "profile": {"name": "x"}}],
                 "messages": [{"from": PHONE.lstrip("+"), "id": f"wamid.{uuid.uuid4().hex[:10]}", "timestamp": "1", "type": "text", "text": {"body": "hi"}}]}
        before = await self.rows("SELECT count(*) AS n FROM customers WHERE unified_phone=:p", p=PHONE)
        with patch.object(wa, "_resolve_tenant_id", AsyncMock(return_value=uuid.UUID(int=0))), patch.object(wa, "persist_inbound_message", AsyncMock()) as persist, patch.object(wa, "kafka_producer", MagicMock(publish=AsyncMock())):
            await wa._process_whatsapp_value(value)
        persist.assert_not_awaited()
        self.assertEqual(await self.rows("SELECT count(*) AS n FROM customers WHERE unified_phone=:p", p=PHONE), before)


if __name__ == "__main__":
    unittest.main()
