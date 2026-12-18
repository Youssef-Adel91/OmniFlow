"""YouTube connect flow, token handling, shared quota and decision mapping. Mocks only (httpx.MockTransport, in-memory Redis): never tried against real Google."""
import json
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import structlog
from fastapi import HTTPException

import tests  # noqa: F401  (test environment)
from src.channel_adapters.youtube import oauth, service
from src.channel_adapters.youtube.poller import OfficeShareExhausted, QuotaGuard
from src.channel_adapters.youtube.adapter import QuotaExhausted
from src.gateway.routers import channel_connect
from src.shared.services.billing import quotas

SECRET_ID, SECRET_VAL = "client-id-xyz.apps.googleusercontent.com", "GOCSPX-super-secret-value"
REFRESH, ACCESS = "1//refresh-token-SECRET", "ya29.access-token-SECRET"
A, B = uuid.uuid4(), uuid.uuid4()


class FakeRedis:
    def __init__(self): self.d = {}
    async def get_raw(self, k): return self.d.get(k)
    async def set_raw(self, k, v, *, ttl=None): self.d[k] = v
    async def delete_raw(self, k): self.d.pop(k, None)
    async def getdel_raw(self, k): return self.d.pop(k, None)


def cfg(**kw):
    base = dict(google_oauth_client_id=SECRET_ID, google_oauth_client_secret=SECRET_VAL, public_base_url="https://app.example.com", field_encryption_key="k" * 32)
    return SimpleNamespace(**{**base, **kw})


def mock_client(fn):
    return httpx.AsyncClient(transport=httpx.MockTransport(fn))


class StateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.r = FakeRedis()
        for p in (patch.object(oauth, "redis_mgr", self.r), patch.object(oauth, "get_settings", lambda: cfg())):
            p.start(); self.addCleanup(p.stop)

    async def test_state_roundtrip_is_bound_to_the_tenant_and_single_use(self):
        st = await oauth.new_state(A)
        self.assertEqual(await oauth.consume_state(st), A)
        self.assertIsNone(await oauth.consume_state(st))                      # replay

    async def test_return_path_travels_with_the_state_and_only_plain_relative_paths_survive(self):
        st = await oauth.new_state(A, "/en/settings")
        self.assertEqual(await oauth.consume_state_ctx(st), (A, "/en/settings"))
        for bad in ("https://evil.example/x", "//evil.example", "/\\evil.example", "/ar/settings?x=1", "/ar/../x", "javascript:alert(1)", "/ar/set tings", "/%2f%2fevil", "ar/settings", "", None, "/" + "a" * 300):
            st = await oauth.new_state(A, bad)
            self.assertEqual(await oauth.consume_state_ctx(st), (A, oauth.DEFAULT_RETURN), bad)
        # a value planted straight into Redis is re-validated on the way out
        self.r.d["yt_oauth_state:n1"] = json.dumps({"tenant_id": str(A), "next": "//evil.example"})
        self.assertEqual(await oauth.consume_state_ctx(f"n1.{oauth._sign('n1')}"), (A, oauth.DEFAULT_RETURN))

    async def test_callback_redirects_back_to_the_starting_page_and_never_off_site(self):
        base = "https://app.example.com"
        for asked, expect in (("/en/settings", f"{base}/en/settings?youtube=denied"), ("https://evil.example", f"{base}/ar/settings?youtube=denied")):
            st = await oauth.new_state(A, asked)
            with patch.object(channel_connect, "get_settings", lambda: cfg()):
                resp = await channel_connect.youtube_callback(code=None, state=st, error="access_denied")
            self.assertEqual((resp.status_code, resp.headers["location"]), (303, expect))
        with patch.object(channel_connect, "get_settings", lambda: cfg()):
            self.assertEqual((await channel_connect.youtube_callback(code="c", state="forged.x", error=None)).headers["location"], f"{base}/ar/settings?youtube=error_state")

    async def test_tampered_or_forged_state_is_rejected_and_does_not_burn_the_real_one(self):
        st = await oauth.new_state(A)
        nonce, sig = st.rsplit(".", 1)
        for bad in (f"{nonce}.{'0' * len(sig)}", f"{nonce}x.{sig}", nonce, "", None, "a.b.c", f"{await oauth.new_state(B)}".replace(".", "-")):
            self.assertIsNone(await oauth.consume_state(bad), bad)
        self.assertEqual(await oauth.consume_state(st), A)                    # still valid for its owner after the failed attempts

    async def test_state_signed_with_another_key_is_rejected(self):
        st = await oauth.new_state(A)
        with patch.object(oauth, "get_settings", lambda: cfg(field_encryption_key="other" * 8)):
            self.assertIsNone(await oauth.consume_state(st))

    async def test_authorize_url_offline_scope_redirect_and_no_secret(self):
        url = oauth.authorize_url("S.t")
        q = httpx.URL(url).params
        self.assertEqual(q["access_type"], "offline")
        self.assertEqual(q["scope"], "https://www.googleapis.com/auth/youtube.force-ssl")
        self.assertEqual(q["redirect_uri"], "https://app.example.com/api/v1/channels/youtube/callback")
        self.assertEqual((q["state"], q["client_id"]), ("S.t", SECRET_ID))
        self.assertNotIn(SECRET_VAL, url)


class NotConfiguredTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_env_vars_give_a_clear_error_never_a_crash(self):
        for conf in (cfg(google_oauth_client_id=""), cfg(google_oauth_client_secret=""), cfg(google_oauth_client_id="", google_oauth_client_secret="")):
            with patch.object(oauth, "get_settings", lambda c=conf: c):
                self.assertFalse(oauth.configured())
                with self.assertRaises(oauth.YouTubeOAuthError) as cm:
                    oauth.authorize_url("s")
                self.assertEqual(cm.exception.code, "NOT_CONFIGURED")
                with patch.object(channel_connect, "quotas", AsyncMock()):
                    admin = SimpleNamespace(role=channel_connect.TenantUserRole.ADMIN, tenant_id=A)
                    with self.assertRaises(HTTPException) as h:
                        await channel_connect.youtube_start(admin, AsyncMock())
                    self.assertEqual((h.exception.status_code, h.exception.detail["code"]), (503, "NOT_CONFIGURED"))

    async def test_missing_public_url_is_a_clear_error(self):
        with patch.object(oauth, "get_settings", lambda: cfg(public_base_url="")), self.assertRaises(oauth.YouTubeOAuthError) as cm:
            oauth.authorize_url("s")
        self.assertEqual(cm.exception.code, "NO_PUBLIC_URL")

    def cards(self, conf, youtube=None):
        t = SimpleNamespace(instagram_page_id=None, instagram_page_access_token=None, instagram_account_id=None, whatsapp_phone_number_id=None,
                            whatsapp_display_phone_number=None, instagram_username=None, facebook_page_name=None)
        with patch.object(channel_connect.yt_oauth, "get_settings", lambda: conf):
            return channel_connect.build_cards(t, failing={}, open_requests={}, youtube=youtube)

    async def test_card_is_hidden_without_google_oauth_config_but_shown_when_configured_or_already_linked(self):
        self.assertNotIn("youtube", [c["channel"] for c in self.cards(cfg(google_oauth_client_id=""))])
        self.assertNotIn("youtube", [c["channel"] for c in self.cards(cfg(google_oauth_client_secret=""))])
        shown = next(c for c in self.cards(cfg()) if c["channel"] == "youtube")
        self.assertEqual((shown["state"], shown["self_service"]), ("not_connected", True))
        linked = SimpleNamespace(status="active", channel_title="قناتي")
        kept = next(c for c in self.cards(cfg(google_oauth_client_id=""), youtube=linked) if c["channel"] == "youtube")    # can still disconnect
        self.assertEqual(kept["state"], "connected")

    async def test_start_is_admin_only(self):
        with self.assertRaises(HTTPException) as h:
            await channel_connect.youtube_start(SimpleNamespace(role="viewer", tenant_id=A), AsyncMock())
        self.assertEqual(h.exception.status_code, 403)


class TokenHandlingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        for p in (patch.object(oauth, "get_settings", lambda: cfg()),):
            p.start(); self.addCleanup(p.stop)

    async def test_code_exchange_needs_a_refresh_token_and_errors_carry_no_secret(self):
        ok = mock_client(lambda r: httpx.Response(200, json={"access_token": ACCESS, "refresh_token": REFRESH, "expires_in": 3600}))
        t = await oauth.exchange_code("CODE", client=ok)
        self.assertEqual((t["refresh_token"], t["access_token"]), (REFRESH, ACCESS))
        for resp, code in ((httpx.Response(200, json={"access_token": ACCESS}), "NO_REFRESH_TOKEN"), (httpx.Response(400, json={"error": "invalid_grant", "error_description": SECRET_VAL}), "GOOGLE_REFUSED")):
            with structlog.testing.capture_logs() as logs, self.assertRaises(oauth.YouTubeOAuthError) as cm:
                await oauth.exchange_code("CODE", client=mock_client(lambda r, x=resp: x))
            self.assertEqual(cm.exception.code, code)
            blob = repr(logs) + cm.exception.message
            for secret in (SECRET_VAL, SECRET_ID, ACCESS, "CODE"):
                self.assertNotIn(secret, blob)

    async def test_network_error_message_has_no_url_or_secret(self):
        def boom(r): raise httpx.ConnectError("failed " + str(r.url))
        with self.assertRaises(oauth.YouTubeOAuthError) as cm:
            await oauth.refresh(REFRESH, client=mock_client(boom))
        self.assertEqual(cm.exception.code, "UNREACHABLE")
        self.assertNotIn(REFRESH, cm.exception.message)

    async def test_invalid_grant_means_revoked(self):
        with self.assertRaises(oauth.TokenRevoked):
            await oauth.refresh(REFRESH, client=mock_client(lambda r: httpx.Response(400, json={"error": "invalid_grant"})))
        out = await oauth.refresh(REFRESH, client=mock_client(lambda r: httpx.Response(200, json={"access_token": "n", "expires_in": 3600})))
        self.assertEqual(out["access_token"], "n")

    async def test_revoked_refresh_token_flips_to_needs_renewal_once_and_alerts(self):
        row = SimpleNamespace(tenant_id=A, status="active", refresh_token_enc="E", access_token_enc=None, access_expires_at=None)
        with patch.object(service, "decrypt_secret", return_value=REFRESH), patch.object(service.oauth, "refresh", AsyncMock(side_effect=oauth.TokenRevoked())), \
             patch.object(service.channel_health, "mark_auth_failed", AsyncMock()) as alert:
            self.assertIsNone(await service.access_token(row))
        self.assertEqual(row.status, "needs_renewal")
        alert.assert_awaited_once()
        self.assertNotIn(REFRESH, repr(alert.await_args))                    # the alert carries no token

    async def test_transient_failure_does_not_flip_the_connection(self):
        row = SimpleNamespace(tenant_id=A, status="active", refresh_token_enc="E", access_token_enc=None, access_expires_at=None)
        with patch.object(service, "decrypt_secret", return_value=REFRESH), patch.object(service.oauth, "refresh", AsyncMock(side_effect=oauth.YouTubeOAuthError("UNREACHABLE", "x"))):
            self.assertIsNone(await service.access_token(row))
        self.assertEqual(row.status, "active")

    async def test_fresh_access_token_is_reused_and_expiring_one_refreshed_and_stored_encrypted(self):
        row = SimpleNamespace(tenant_id=A, status="active", refresh_token_enc="R", access_token_enc="ENC", access_expires_at=datetime.now(timezone.utc) + timedelta(minutes=30))
        with patch.object(service, "decrypt_secret", side_effect=lambda v: ACCESS if v == "ENC" else REFRESH), patch.object(service.oauth, "refresh", AsyncMock()) as rf:
            self.assertEqual(await service.access_token(row), ACCESS)
            rf.assert_not_awaited()
            row.access_expires_at = datetime.now(timezone.utc) + timedelta(seconds=30)
            rf.return_value = {"access_token": "NEW", "expires_at": datetime.now(timezone.utc) + timedelta(hours=1)}
            self.assertEqual(await service.access_token(row), "NEW")
        self.assertNotIn("NEW", row.access_token_enc)                        # stored encrypted, not plain

    async def test_connect_stores_tokens_encrypted_and_the_card_never_exposes_them(self):
        added = []
        session = SimpleNamespace(scalar=AsyncMock(return_value=None), add=added.append, flush=AsyncMock())
        sysdb = AsyncMock(); sysdb.scalar = AsyncMock(return_value=None)
        class Ctx:
            async def __aenter__(s): return sysdb
            async def __aexit__(s, *a): return False
        tokens = {"access_token": ACCESS, "refresh_token": REFRESH, "expires_at": datetime.now(timezone.utc) + timedelta(hours=1)}
        with patch.object(service.oauth, "exchange_code", AsyncMock(return_value=tokens)), patch.object(service.oauth, "my_channel", AsyncMock(return_value=("UC1", "قناة المكتب"))), \
             patch.object(service, "get_system_session", lambda: Ctx()), patch.object(service.channel_health, "clear", AsyncMock()), \
             patch("src.shared.security.crypto.get_settings", lambda: cfg()):
            row = await service.connect_from_code(session, A, "CODE")
        self.assertNotIn(REFRESH, row.refresh_token_enc)
        self.assertNotIn(ACCESS, row.access_token_enc)
        card = next(c for c in channel_connect.build_cards(SimpleNamespace(instagram_page_id=None, instagram_page_access_token=None, instagram_account_id=None, whatsapp_phone_number_id=None,
                                                                          whatsapp_display_phone_number=None, instagram_username=None, facebook_page_name=None),
                                                        failing={}, open_requests={}, youtube=row) if c["channel"] == "youtube")
        blob = json.dumps(card, ensure_ascii=False)
        for secret in (REFRESH, ACCESS, row.refresh_token_enc, row.access_token_enc):
            self.assertNotIn(secret, blob)
        self.assertEqual((card["state"], card["name"]), ("connected", "قناة المكتب"))
        row.status = "needs_renewal"
        card = next(c for c in channel_connect.build_cards(SimpleNamespace(instagram_page_id=None, instagram_page_access_token=None, instagram_account_id=None, whatsapp_phone_number_id=None,
                                                                          whatsapp_display_phone_number=None, instagram_username=None, facebook_page_name=None),
                                                        failing={}, open_requests={}, youtube=row) if c["channel"] == "youtube")
        self.assertEqual(card["state"], "needs_renewal")

    async def test_channel_already_linked_to_another_office_is_refused_and_revoked(self):
        sysdb = AsyncMock(); sysdb.scalar = AsyncMock(return_value=B)
        class Ctx:
            async def __aenter__(s): return sysdb
            async def __aexit__(s, *a): return False
        tokens = {"access_token": ACCESS, "refresh_token": REFRESH, "expires_at": datetime.now(timezone.utc)}
        with patch.object(service.oauth, "exchange_code", AsyncMock(return_value=tokens)), patch.object(service.oauth, "my_channel", AsyncMock(return_value=("UC1", "x"))), \
             patch.object(service, "get_system_session", lambda: Ctx()), patch.object(service.oauth, "revoke", AsyncMock(return_value=True)) as rv, \
             self.assertRaises(oauth.YouTubeOAuthError) as cm:
            await service.connect_from_code(SimpleNamespace(), A, "CODE")
        self.assertEqual(cm.exception.code, "CHANNEL_TAKEN")
        rv.assert_awaited_once()

    async def test_disconnect_deletes_credentials_even_when_google_revoke_fails(self):
        row = SimpleNamespace(refresh_token_enc="E")
        session = SimpleNamespace(scalar=AsyncMock(return_value=row), delete=AsyncMock(), flush=AsyncMock())
        with patch.object(service, "decrypt_secret", return_value=REFRESH), patch.object(service.oauth, "revoke", AsyncMock(return_value=False)) as rv, \
             patch.object(service.channel_health, "clear", AsyncMock()):
            self.assertTrue(await service.disconnect(session, A))
        rv.assert_awaited_once_with(REFRESH)
        session.delete.assert_awaited_once_with(row)
        session.scalar = AsyncMock(return_value=None)
        self.assertFalse(await service.disconnect(session, A))


class Usage:
    def __init__(self): self.u = {}
    async def used(self, d, t=None): return self.u.get((d, t), 0)
    async def add(self, d, n, t=None): self.u[(d, t)] = self.u.get((d, t), 0) + n


class SharedQuotaTests(unittest.IsolatedAsyncioTestCase):
    clock = staticmethod(lambda: datetime(2026, 12, 18, 12, tzinfo=timezone.utc))

    def guard(self, usage, tenant, share, limit=1000, reserve=100):
        return QuotaGuard(usage, limit, reserve, self.clock, tenant=tenant, share=share)

    async def test_one_office_cannot_starve_the_other_and_global_exhaustion_stops_everybody(self):
        u = Usage()
        share = (1000 - 100) // 2                                           # 450 each
        a, b = self.guard(u, "A", share), self.guard(u, "B", share)
        for _ in range(9):
            await a.spend(50)                                               # A uses its 450
        with self.assertRaises(OfficeShareExhausted):
            await a.spend(1)
        await b.spend(50)                                                   # B is untouched by A's exhaustion
        self.assertEqual(u.u[("2026-12-18", None)], 500)                    # ONE global counter across both offices
        for _ in range(8):
            await b.spend(50)                                               # B reaches 450 → global 900 = budget
        with self.assertRaises(QuotaExhausted) as cm:
            await b.spend(1)
        self.assertFalse(isinstance(cm.exception, OfficeShareExhausted))   # global stop is the polite "everybody stops" signal
        c = self.guard(u, "C", 450)
        with self.assertRaises(QuotaExhausted):                             # a third office is stopped too: the project quota is gone
            await c.spend(1)

    async def test_quota_resets_on_the_next_pacific_day(self):
        u = Usage()
        g = self.guard(u, "A", 100, limit=200, reserve=100)
        await g.spend(100)
        with self.assertRaises(QuotaExhausted):
            await g.spend(1)
        g.clock = lambda: datetime(2026, 12, 19, 9, tzinfo=timezone.utc)
        await g.spend(100)


class DeciderTests(unittest.IsolatedAsyncioTestCase):
    async def plan(self, action, text="كم السعر؟"):
        d = SimpleNamespace(action=action, reason="x")
        with patch.object(service.comment_policy, "decide", AsyncMock(return_value=d)) as dec:
            out = await service.make_decider(A, "UCown")("c1", text)
        self.assertEqual(dec.await_args.kwargs["own_ids"], {"UCown"})
        return out

    async def test_mapping(self):
        self.assertIsNone(await self.plan("ignore"))
        self.assertEqual((await self.plan("hide")).action, "hide")
        praise = await self.plan("public_template")
        self.assertEqual((praise.action, praise.lead), ("public_reply", False))
        for a in ("public_reply", "private_dm", "public_and_private"):
            lead = await self.plan(a)
            self.assertTrue(lead.lead)
            self.assertEqual(lead.text, service.LEAD_REPLY)

    def test_lead_reply_has_no_price_and_no_phone_request(self):
        from src.channel_adapters.comments import sanitize
        self.assertEqual(sanitize(service.LEAD_REPLY, public=True), (service.LEAD_REPLY, False))
        for w in ("رقم", "جوال", "هاتف", "واتساب"):
            self.assertNotIn(w, service.LEAD_REPLY)


class PlanLimitTests(unittest.TestCase):
    def test_youtube_is_counted_by_default_and_one_line_makes_it_free(self):
        self.assertNotIn("youtube", quotas.UNCOUNTED_CHANNELS)
        self.assertIn("telegram", quotas.UNCOUNTED_CHANNELS)


if __name__ == "__main__":
    unittest.main()
