"""TikTok channel (flag OFF by default), mocks only: webhook signature + replay window, parse, send errors, OAuth start/state/callback, card hiding, token refresh handling,
dispatcher routing. The Business Messaging payload/endpoint shapes are UNVERIFIED (see adapter.py); nothing here ran against real TikTok."""
import hashlib
import hmac
import json
import time
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import tests  # noqa: F401
from src.channel_adapters import inbound, oauth2, oauth_connection, outbound
from src.channel_adapters.base import ChannelSendError
from src.channel_adapters.tiktok import router as tt_router
from src.channel_adapters.tiktok import service
from src.channel_adapters.tiktok.adapter import TikTokAdapter
from src.gateway.routers import channel_connect as cc
from src.shared.core.enums import Channel
from tests.inbox_fake import fake_inbox

SECRET = "-".join(["tiktok", "client", "secret", "for", "tests"])
KEY = "ck-test-key"
T = uuid.uuid4()
REFRESH, ACCESS = "tt-refresh-SECRET", "tt-access-SECRET"


def cfg(**kw):
    base = dict(google_oauth_client_id="", google_oauth_client_secret="", feature_tiktok_channel=True, tiktok_client_key=KEY, tiktok_client_secret=SECRET, tiktok_scopes="user.info.basic", tiktok_api_base="https://tt.example",
                public_base_url="https://app.example.com", field_encryption_key="k" * 32, kafka_topic_messages_incoming="t")
    return SimpleNamespace(**{**base, **kw})


def sign(body: bytes, t=None, secret=SECRET):
    t = int(time.time()) if t is None else t
    return f"t={t},s=" + hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()


EVENT = {"event": "im_receive_msg", "content": {"conversation_id": "c1", "message_id": "m1", "from_user_id": "u1", "to_user_id": "acct1", "text": "ابغى شقة", "create_time": 1760000000}}


class AdapterTests(unittest.IsolatedAsyncioTestCase):
    def test_signature_replay_and_missing_secret(self):
        body = json.dumps(EVENT).encode()
        a = TikTokAdapter(SECRET)
        self.assertTrue(a.verify({"TikTok-Signature": sign(body)}, body))
        self.assertFalse(a.verify({"TikTok-Signature": sign(body, secret="other")}, body))
        self.assertFalse(a.verify({"TikTok-Signature": sign(body)}, body + b" "))                 # body tampered
        self.assertFalse(a.verify({"TikTok-Signature": sign(body, t=int(time.time()) - 3600)}, body))   # replayed an hour later
        for bad in ({}, {"TikTok-Signature": ""}, {"TikTok-Signature": "t=abc,s=x"}, {"TikTok-Signature": "garbage"}):
            self.assertFalse(a.verify(bad, body))
        self.assertFalse(TikTokAdapter(None).verify({"TikTok-Signature": sign(body)}, body))     # not configured: nothing is trusted

    def test_parse(self):
        ev = TikTokAdapter(SECRET).parse(EVENT, T)
        self.assertEqual((len(ev), ev[0].channel, ev[0].platform_message_id, ev[0].text_content), (1, Channel.TIKTOK, "tt:u1:m1", "ابغى شقة"))
        for junk in ({}, {"event": "follow"}, {"event": "im_receive_msg", "content": {"text": "x"}}, {"event": "message", "content": {**EVENT["content"], "from_self": True}}, "x", None):
            self.assertEqual(TikTokAdapter(SECRET).parse(junk, T), [])

    async def test_send_ok_and_errors_never_leak_the_token(self):
        def client(status, body):
            return httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(status, json=body)))
        with patch("src.channel_adapters.tiktok.adapter.get_settings", lambda: cfg()):
            a = TikTokAdapter()
            self.assertEqual(await a.send_text(ACCESS, "u1", "hi", client=client(200, {"code": 0, "data": {"message_id": "x9"}})), "tt:u1:x9")
            for status, auth, retry in ((401, True, False), (429, False, True), (503, False, True), (400, False, False)):
                with self.assertRaises(ChannelSendError) as cm:
                    await a.send_text(ACCESS, "u1", "hi", client=client(status, {"code": 1, "message": "no"}))
                self.assertEqual((cm.exception.auth, cm.exception.retryable), (auth, retry), status)
            def boom(r):
                raise httpx.ConnectError("x " + str(r.url))
            with self.assertRaises(ChannelSendError) as cm:
                await a.send_text(ACCESS, "u1", "hi", client=httpx.AsyncClient(transport=httpx.MockTransport(boom)))
            self.assertTrue(cm.exception.retryable)
            self.assertNotIn(ACCESS, repr(cm.exception) + str(cm.exception.__context__))


class WebhookTests(unittest.TestCase):
    def post(self, body=None, header=None, flag=True, tenant=T):
        app = FastAPI()
        app.include_router(tt_router.router, prefix="/api/v1")
        raw = json.dumps(body or EVENT).encode()
        persist = AsyncMock(return_value=(uuid.uuid4(), uuid.uuid4(), True))
        fake_inbox(self)
        with patch.object(tt_router, "get_settings", lambda: cfg(feature_tiktok_channel=flag)), patch.object(service, "tenant_for_account", AsyncMock(return_value=tenant)), \
                patch.object(inbound, "persist_inbound_message", persist), patch.object(inbound.kafka_producer, "publish", AsyncMock()) as pub:
            r = TestClient(app).post("/api/v1/webhooks/tiktok", content=raw, headers={"TikTok-Signature": header if header is not None else sign(raw)})
        return r, persist, pub

    def test_flag_off_is_404_bad_signature_401_good_event_is_stored_and_published(self):
        self.assertEqual(self.post(flag=False)[0].status_code, 404)
        r, persist, pub = self.post(header="t=1,s=bad")
        self.assertEqual(r.status_code, 401)
        persist.assert_not_awaited()
        r, persist, pub = self.post()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(persist.await_args.kwargs["tenant_id"], T)
        pub.assert_awaited_once()

    def test_event_for_an_unknown_account_is_dropped(self):
        r, persist, pub = self.post(tenant=None)
        self.assertEqual(r.status_code, 200)
        persist.assert_not_awaited(); pub.assert_not_awaited()


class FakeRedis:
    def __init__(self): self.d = {}
    async def set_raw(self, k, v, *, ttl=None): self.d[k] = v
    async def getdel_raw(self, k): return self.d.pop(k, None)


class OAuthTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.r = FakeRedis()
        for p in (patch.object(oauth2, "redis_mgr", self.r), patch.object(oauth2, "get_settings", lambda: cfg()), patch.object(service, "get_settings", lambda: cfg())):
            p.start(); self.addCleanup(p.stop)

    async def test_start_url_and_single_use_state_with_safe_return_path(self):
        url = await oauth2.start(service.PROVIDER, T, "/en/settings")
        self.assertIn("client_key=" + KEY, url)
        self.assertNotIn(SECRET, url)
        self.assertIn("redirect_uri=https%3A%2F%2Fapp.example.com%2Fapi%2Fv1%2Fchannels%2Ftiktok%2Fcallback", url)
        state = url.split("state=")[1].split("&")[0].replace("%2E", ".")
        self.assertEqual((await oauth2.consume_state(service.PROVIDER, state))[:2], (T, "/en/settings"))
        self.assertIsNone(await oauth2.consume_state(service.PROVIDER, state))                  # single use
        for bad in ("x", "a.b", None, ""):
            self.assertIsNone(await oauth2.consume_state(service.PROVIDER, bad))
        evil = await oauth2.start(service.PROVIDER, T, "https://evil.example")
        self.assertEqual((await oauth2.consume_state(service.PROVIDER, evil.split("state=")[1].split("&")[0]))[1], oauth2.DEFAULT_RETURN)

    async def test_not_configured_is_a_clear_error(self):
        with patch.object(oauth2, "get_settings", lambda: cfg(tiktok_client_secret="")), patch.object(service, "get_settings", lambda: cfg(tiktok_client_secret="")):
            with self.assertRaises(oauth2.OAuthError) as cm:
                await oauth2.start(service.PROVIDER, T)
            self.assertEqual(cm.exception.code, "NOT_CONFIGURED")
            self.assertFalse(service.available())

    async def test_exchange_and_refresh_error_mapping_without_secrets(self):
        ok = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"access_token": "a", "refresh_token": "r", "expires_in": 3600, "open_id": "acct1"})))
        out = await oauth2.exchange_code(service.PROVIDER, "code", None, client=ok)
        self.assertEqual((out["raw"]["open_id"], out["refresh_token"]), ("acct1", "r"))
        no_rt = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"access_token": "a"})))
        with self.assertRaises(oauth2.OAuthError) as cm:
            await oauth2.exchange_code(service.PROVIDER, "code", None, client=no_rt)
        self.assertEqual(cm.exception.code, "NO_REFRESH_TOKEN")
        with self.assertRaises(oauth2.TokenRevoked):
            await oauth2.refresh(service.PROVIDER, REFRESH, client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(400, json={"error": "invalid_grant"}))))
        def boom(r):
            raise httpx.ConnectError("x " + str(r.url) + SECRET)
        with self.assertRaises(oauth2.OAuthError) as cm:
            await oauth2.refresh(service.PROVIDER, REFRESH, client=httpx.AsyncClient(transport=httpx.MockTransport(boom)))
        self.assertEqual(cm.exception.code, "UNREACHABLE")
        self.assertNotIn(SECRET, repr(cm.exception) + str(cm.exception.__context__))

    async def test_revoked_refresh_flips_to_needs_renewal_once_and_transient_does_not(self):
        row = SimpleNamespace(tenant_id=T, status="active", refresh_token_enc="E", access_token_enc=None, access_expires_at=None)
        with patch.object(oauth_connection, "decrypt_secret", return_value=REFRESH), patch.object(oauth_connection.channel_health, "mark_auth_failed", AsyncMock()) as alert:
            with patch.object(oauth2, "refresh", AsyncMock(side_effect=oauth2.OAuthError("UNREACHABLE", "x"))):
                self.assertIsNone(await oauth_connection.usable_token(None, service.PROVIDER, row, "tiktok"))
                self.assertEqual(row.status, "active")
            with patch.object(oauth2, "refresh", AsyncMock(side_effect=oauth2.TokenRevoked())):
                self.assertIsNone(await oauth_connection.usable_token(None, service.PROVIDER, row, "tiktok"))
        self.assertEqual(row.status, "needs_renewal")
        alert.assert_awaited_once()
        self.assertNotIn(REFRESH, repr(alert.await_args))


class CardTests(unittest.TestCase):
    def cards(self, conf, row=None):
        t = SimpleNamespace(instagram_page_id=None, instagram_page_access_token=None, instagram_account_id=None, whatsapp_phone_number_id=None,
                            whatsapp_display_phone_number=None, instagram_username=None, facebook_page_name=None)
        with patch.object(service, "get_settings", lambda: conf), patch.object(cc.yt_oauth, "get_settings", lambda: conf):
            return cc.build_cards(t, failing={}, open_requests={}, flagged={"tiktok": row} if row else None)

    def test_hidden_while_the_flag_is_off_or_unconfigured_but_a_linked_office_keeps_its_card(self):
        names = lambda cs: [c["channel"] for c in cs]
        self.assertNotIn("tiktok", names(self.cards(cfg(feature_tiktok_channel=False))))
        self.assertNotIn("tiktok", names(self.cards(cfg(tiktok_client_key=""))))
        shown = next(c for c in self.cards(cfg()) if c["channel"] == "tiktok")
        self.assertEqual((shown["state"], shown["self_service"]), ("not_connected", True))
        linked = SimpleNamespace(status="needs_renewal", account_name="حسابنا")
        kept = next(c for c in self.cards(cfg(feature_tiktok_channel=False), row=linked) if c["channel"] == "tiktok")
        self.assertEqual((kept["state"], kept["name"]), ("needs_renewal", "حسابنا"))
        ok = next(c for c in self.cards(cfg(), row=SimpleNamespace(status="active", account_name=None)) if c["channel"] == "tiktok")
        self.assertEqual(ok["state"], "connected")

    def test_start_is_404_while_off_and_admin_only(self):
        import asyncio
        admin = SimpleNamespace(role=cc.TenantUserRole.ADMIN, tenant_id=T)
        with patch.object(service, "get_settings", lambda: cfg(feature_tiktok_channel=False)):
            with self.assertRaises(HTTPException) as h:
                asyncio.run(cc.flagged_start("tiktok", admin, AsyncMock()))
        self.assertEqual(h.exception.status_code, 404)
        with self.assertRaises(HTTPException) as h:
            asyncio.run(cc.flagged_start("tiktok", SimpleNamespace(role="viewer", tenant_id=T), AsyncMock()))
        self.assertEqual(h.exception.status_code, 403)


class DispatcherRoutingTests(unittest.IsolatedAsyncioTestCase):
    async def test_tiktok_is_a_generic_outbound_channel_with_its_own_health_key(self):
        self.assertTrue(outbound.is_generic(Channel.TIKTOK))
        self.assertFalse(outbound.is_generic(Channel.WHATSAPP))
        self.assertEqual(outbound.health_key(Channel.TIKTOK), "tiktok")
        with patch.object(service, "outbound_token", AsyncMock(return_value=ACCESS)):
            self.assertEqual(await outbound.credentials(Channel.TIKTOK, T), ACCESS)
        with patch.object(TikTokAdapter, "send_text", AsyncMock(return_value="tt:u:1")) as s:
            self.assertEqual(await outbound.send(Channel.TIKTOK, T, ACCESS, "u", "hi"), "tt:u:1")
            s.assert_awaited_once_with(ACCESS, "u", "hi")


if __name__ == "__main__":
    unittest.main()
