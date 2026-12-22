"""X channel (flag OFF by default), mocks + a real PostgreSQL for the cost cap: DM parse, send/fetch error mapping without leaking the token, the hard monthly cap (atomic, refuses BEFORE the
platform call, resets next month, gives back on failure), the first-run watermark, card hiding, cap endpoint rules, dispatcher routing. Nothing here ran against real X."""
import os
import unittest
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx

import tests  # noqa: F401
from src.channel_adapters import cost_cap, outbound
from src.channel_adapters.base import ChannelSendError
from src.channel_adapters.x import service
from src.channel_adapters.x.adapter import XAdapter, XAuthError
from src.gateway.routers import channel_connect as cc
from src.shared.core.enums import Channel

T = uuid.uuid4()
TOKEN = "x-access-SECRET"
DMS = {"data": [
    {"id": "30", "event_type": "MessageCreate", "text": "رد", "sender_id": "me", "dm_conversation_id": "c1", "created_at": "2026-12-18T10:00:00.000Z"},       # our own message
    {"id": "20", "event_type": "MessageCreate", "text": "أبغى شقة", "sender_id": "u1", "dm_conversation_id": "c1", "created_at": "2026-12-18T09:00:00.000Z"},
    {"id": "10", "event_type": "MessageCreate", "text": "hi", "sender_id": "u1", "dm_conversation_id": "c1", "created_at": "2026-12-18T08:00:00.000Z"},
    {"id": "11", "event_type": "ParticipantsJoin", "sender_id": "u1"}]}


def cfg(**kw):
    return SimpleNamespace(**{**dict(x_api_base="https://x.example", x_dm_send_cost_halalas=20, feature_x_channel=True, x_client_id="cid", x_client_secret="csec", x_scopes="dm.read", public_base_url="https://a.example"), **kw})


def client(status, body):
    return httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(status, json=body)))


class AdapterTests(unittest.IsolatedAsyncioTestCase):
    def test_parse_drops_own_and_non_text_and_orders_oldest_first(self):
        ev = XAdapter().parse(DMS, T, own_id="me")
        self.assertEqual([(e.platform_message_id, e.text_content, e.channel) for e in ev], [("x:10", "hi", Channel.X), ("x:20", "أبغى شقة", Channel.X)])
        self.assertEqual(XAdapter().parse({"nonsense": 1}, T), [])
        self.assertFalse(XAdapter().verify({}, b"{}"))                       # polled channel: no webhook is ever trusted

    async def test_send_and_fetch_errors_never_leak_the_token(self):
        with patch("src.channel_adapters.x.adapter.get_settings", lambda: cfg()):
            a = XAdapter()
            self.assertEqual(await a.send_text(TOKEN, "u1", "hi", client=client(201, {"data": {"dm_event_id": "e9"}})), "x:e9")
            for status, auth, retry in ((401, True, False), (403, False, False), (429, False, True), (503, False, True)):
                with self.assertRaises(ChannelSendError) as cm:
                    await a.send_text(TOKEN, "u1", "hi", client=client(status, {}))
                self.assertEqual((cm.exception.auth, cm.exception.retryable), (auth, retry), status)
            with self.assertRaises(XAuthError):
                await a.fetch_dms(TOKEN, client=client(401, {}))
            def boom(r):
                raise httpx.ConnectError("x " + str(r.url))
            with self.assertRaises(ChannelSendError) as cm:
                await a.fetch_dms(TOKEN, client=httpx.AsyncClient(transport=httpx.MockTransport(boom)))
            self.assertTrue(cm.exception.retryable)
            self.assertNotIn(TOKEN, repr(cm.exception) + str(cm.exception.__context__))


class SendCapTests(unittest.IsolatedAsyncioTestCase):
    """send() with the cap mocked: reserve BEFORE the call, release on failure, nothing sent when refused."""
    async def test_order_and_refund(self):
        calls = []
        async def reserve(model, tid, cost, label): calls.append(("reserve", cost))
        async def release(model, tid, cost): calls.append(("release", cost))
        ok = AsyncMock(return_value="x:1")
        with patch.object(service.cost_cap, "reserve", reserve), patch.object(service.cost_cap, "release", release), patch.object(service, "get_settings", lambda: cfg()), patch.object(XAdapter, "send_text", ok):
            self.assertEqual(await service.send(T, TOKEN, "u1", "hi"), "x:1")
            self.assertEqual(calls, [("reserve", 20)])
            ok.side_effect = ChannelSendError("no", retryable=True)
            with self.assertRaises(ChannelSendError):
                await service.send(T, TOKEN, "u1", "hi")
            self.assertEqual(calls[1:], [("reserve", 20), ("release", 20)])
        async def refuse(*a): raise cost_cap.CapReached("X")
        ok2 = AsyncMock()
        with patch.object(service.cost_cap, "reserve", refuse), patch.object(service, "get_settings", lambda: cfg()), patch.object(XAdapter, "send_text", ok2):
            with self.assertRaises(cost_cap.CapReached):
                await service.send(T, TOKEN, "u1", "hi")
            ok2.assert_not_awaited()                                         # the platform was never called


@unittest.skipUnless(os.environ.get("OMNIFLOW_TEST_DATABASE_URL") and os.environ.get("OMNIFLOW_TEST_RLS_URL"), "needs a real PostgreSQL at alembic head (superuser + non-superuser URLs: RLS is the guard)")
class CapOnRealDb(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from sqlalchemy import text
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
        from src.shared.db.models import XConnection
        self.M, self.t, self.text = XConnection, uuid.uuid4(), text
        self.admin, self.app_engine = create_async_engine(os.environ["OMNIFLOW_TEST_DATABASE_URL"]), create_async_engine(os.environ["OMNIFLOW_TEST_RLS_URL"])
        self.App = async_sessionmaker(self.app_engine, expire_on_commit=False)
        self.p = patch("src.shared.db.session.AsyncSessionFactory", self.App); self.p.start()           # the cap runs as the non-superuser app role, through the system session
        async with self.admin.begin() as c:
            await c.execute(text("INSERT INTO tenants (tenant_id,business_name,fal_license_number,subscription_tier,status,max_ai_conversations,onboarding_status,created_at,updated_at) VALUES (:t,'T',:f,'economic','active',100,'completed',now(),now())"),
                            {"t": self.t, "f": f"FAL-{self.t.hex[:8]}"})
            await c.execute(text("INSERT INTO x_connections (tenant_id,account_id,refresh_token_enc) VALUES (:t,:a,'enc')"), {"t": self.t, "a": f"a{self.t.hex[:10]}"})

    async def asyncTearDown(self):
        self.p.stop()
        async with self.admin.begin() as c:
            await c.execute(self.text("DELETE FROM tenants WHERE tenant_id=:t"), {"t": self.t})
        await self.admin.dispose(); await self.app_engine.dispose()

    async def spent(self):
        async with self.admin.begin() as c:
            r = (await c.execute(self.text("SELECT spent_halalas, monthly_cap_halalas FROM x_connections WHERE tenant_id=:t"), {"t": self.t})).one()
            return r[0], r[1]

    async def test_default_cap_is_low_and_enforced_atomically_resets_monthly_and_refunds(self):
        import asyncio
        self.assertEqual(await self.spent(), (0, 2000))                         # low default, never unlimited
        gate = asyncio.Semaphore(10)                                             # 10 at once: truly concurrent, within the connection pool

        async def one():
            async with gate:
                await cost_cap.reserve(self.M, self.t, 20, "X")
        res = await asyncio.gather(*[one() for _ in range(120)], return_exceptions=True)
        ok = [r for r in res if r is None]
        self.assertEqual(len(ok), 100)                                          # 100 x 20 = 2000 fits, the other 20 are refused, no overspend under concurrency
        self.assertTrue(all(isinstance(r, cost_cap.CapReached) for r in res if r is not None))
        self.assertEqual((await self.spent())[0], 2000)
        await cost_cap.release(self.M, self.t, 20)
        await cost_cap.reserve(self.M, self.t, 20, "X")                          # the refund made room for exactly one
        with self.assertRaises(cost_cap.CapReached):
            await cost_cap.reserve(self.M, self.t, 1, "X")
        nxt = datetime(2099, 1, 5, tzinfo=timezone.utc)
        await cost_cap.reserve(self.M, self.t, 20, "X", now=nxt)                 # a new month starts from zero
        self.assertEqual((await self.spent())[0], 20)


class PollTests(unittest.IsolatedAsyncioTestCase):
    def row(self, since=None):
        return SimpleNamespace(tenant_id=T, account_id="me", since_id=since, status="active")

    async def run_poll(self, row):
        class S:
            async def __aenter__(s): return s
            async def __aexit__(s, *a): return False
            async def scalar(s, *a): return row
        ingest = AsyncMock(side_effect=lambda tenant, events, key: [e.platform_message_id for e in events])
        with patch.object(service, "get_system_session", lambda: S()), patch.object(service.oauth_connection, "usable_token", AsyncMock(return_value=TOKEN)), \
                patch.object(XAdapter, "fetch_dms", AsyncMock(return_value=DMS)), patch.object(service.inbound, "accept", ingest), patch.object(service.inbox, "process_many", AsyncMock()):
            return await service._poll_one(T), ingest

    async def test_first_run_only_sets_the_watermark_then_only_newer_dms_are_ingested(self):
        row = self.row()
        n, ingest = await self.run_poll(row)
        self.assertEqual((n, row.since_id), (0, "20")); ingest.assert_not_awaited()          # nothing old is answered
        n, ingest = await self.run_poll(row)
        self.assertEqual(n, 0); self.assertEqual(ingest.await_args.args[1], [])                # same page again: nothing new
        row = self.row(since="10")
        n, ingest = await self.run_poll(row)
        self.assertEqual([e.platform_message_id for e in ingest.await_args.args[1]], ["x:20"]); self.assertEqual(row.since_id, "20")

    async def test_revoked_token_flips_the_row_once(self):
        row = self.row("1")
        class S:
            async def __aenter__(s): return s
            async def __aexit__(s, *a): return False
            async def scalar(s, *a): return row
        mark = AsyncMock()
        with patch.object(service, "get_system_session", lambda: S()), patch.object(service.oauth_connection, "usable_token", AsyncMock(return_value=TOKEN)), \
                patch.object(XAdapter, "fetch_dms", AsyncMock(side_effect=XAuthError())), patch.object(service.oauth_connection, "mark_needs_renewal", mark):
            self.assertEqual(await service._poll_one(T), 0)
        mark.assert_awaited_once()


class CardTests(unittest.TestCase):
    def test_hidden_while_off_card_carries_the_cap_when_linked_and_dispatcher_knows_x(self):
        t = SimpleNamespace(instagram_page_id=None, instagram_page_access_token=None, instagram_account_id=None, whatsapp_phone_number_id=None, whatsapp_display_phone_number=None,
                            instagram_username=None, facebook_page_name=None)
        with patch.object(service, "get_settings", lambda: cfg(feature_x_channel=False)):
            self.assertNotIn("x", [c["channel"] for c in cc.build_cards(t, failing={}, open_requests={}, flagged={})])
        row = SimpleNamespace(status="active", account_name="@office", monthly_cap_halalas=2000, spent_halalas=2000, spent_month=cost_cap.month_key())
        with patch.object(service, "get_settings", lambda: cfg(feature_x_channel=False)):
            c = [c for c in cc.build_cards(t, failing={}, open_requests={}, flagged={"x": row}) if c["channel"] == "x"][0]
        self.assertEqual((c["state"], c["cost_cap"]), ("connected", {"cap_halalas": 2000, "spent_halalas": 2000, "reached": True}))
        self.assertTrue(outbound.is_generic(Channel.X)); self.assertEqual(outbound.health_key(Channel.X), "x")
        old = SimpleNamespace(monthly_cap_halalas=2000, spent_halalas=1999, spent_month="2020-01")
        self.assertEqual(cc.cost_cap_dict(old)["spent_halalas"], 0)               # last month's spend does not count


if __name__ == "__main__":
    unittest.main()
