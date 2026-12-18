"""Channel-connect backend (no network, no database): card states, who may send with which token, the staff "test and connect" flow, and Meta error wording."""
import unittest
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException

from src.ai_workers.outbound_dispatcher import worker as dispatcher
from src.channel_adapters.meta_errors import GraphError
from src.gateway.routers import channel_connect as cc
from src.shared.security.crypto import encrypt_secret
from src.shared.services import meta_whatsapp_check as check
from src.shared.services import whatsapp_credentials as creds

OUR_WABA = "111111111"
OTHER_WABA = "222222222"


def tenant(**kw):
    base = dict(whatsapp_phone_number_id=None, whatsapp_waba_id=None, whatsapp_display_phone_number=None, meta_access_token=None,
                instagram_page_id=None, instagram_page_access_token=None, instagram_account_id=None, instagram_username=None, facebook_page_name=None)
    base.update(kw)
    return SimpleNamespace(**base)


def settings(**kw):
    base = dict(meta_whatsapp_business_account_id=OUR_WABA, meta_system_user_token="SYSTEM-TOKEN", feature_whatsapp_embedded_signup=False,
                meta_app_id="", meta_es_config_id="", meta_app_secret="", meta_oauth_redirect_uri="", support_staff_emails="staff@example.com",
                graph_base_url="https://graph.facebook.com", meta_graph_api_version="v21.0", frontend_url="http://localhost:3000")
    base.update(kw)
    return SimpleNamespace(**base)


class CardStateTests(unittest.TestCase):
    def test_four_states(self):
        s = cc.card_state
        self.assertEqual(s(connected=True, linked=True, failing=False, pending=False), "connected")
        self.assertEqual(s(connected=False, linked=False, failing=False, pending=False), "not_connected")
        self.assertEqual(s(connected=False, linked=False, failing=False, pending=True), "pending")
        self.assertEqual(s(connected=True, linked=True, failing=True, pending=False), "needs_renewal")
        self.assertEqual(s(connected=False, linked=True, failing=False, pending=False), "needs_renewal")

    def test_open_request_beats_renewal_but_not_a_healthy_link(self):
        self.assertEqual(cc.card_state(connected=True, linked=True, failing=True, pending=True), "pending")
        self.assertEqual(cc.card_state(connected=True, linked=True, failing=False, pending=True), "connected")

    def test_cards_for_an_empty_office(self):
        with patch.object(cc, "get_settings", return_value=settings()), patch.object(creds, "get_settings", return_value=settings()):
            cards = cc.build_cards(tenant(), failing={}, open_requests={})
        self.assertEqual([c["channel"] for c in cards], ["whatsapp", "instagram", "messenger", "telegram"])         # Google OAuth not configured: no YouTube card
        self.assertTrue(all(c["state"] == "not_connected" and c["name"] is None for c in cards))

    def test_connected_cards_carry_names(self):
        t = tenant(whatsapp_phone_number_id="999", whatsapp_display_phone_number="+966 50 000 0000", meta_access_token=encrypt_secret("EAAtoken"),
                   instagram_page_id="p1", instagram_page_access_token="x", instagram_account_id="ig1", instagram_username="shop", facebook_page_name="متجر")
        with patch.object(cc, "get_settings", return_value=settings()), patch.object(creds, "get_settings", return_value=settings()):
            wa, ig, ms, *_ = cc.build_cards(t, failing={}, open_requests={})
        self.assertEqual((wa["state"], wa["name"]), ("connected", "+966 50 000 0000"))
        self.assertEqual((ig["state"], ig["name"]), ("connected", "@shop"))
        self.assertEqual((ms["state"], ms["name"]), ("connected", "متجر"))

    def test_channel_health_failure_turns_the_card_to_renewal(self):
        t = tenant(whatsapp_phone_number_id="999", meta_access_token=encrypt_secret("EAAtoken"), instagram_page_id="p1", instagram_page_access_token="x")
        with patch.object(cc, "get_settings", return_value=settings()), patch.object(creds, "get_settings", return_value=settings()):
            wa, _ig, ms, *_ = cc.build_cards(t, failing={"whatsapp": True, "facebook": True}, open_requests={})
        self.assertEqual(wa["state"], "needs_renewal")
        self.assertEqual(ms["state"], "needs_renewal")

    def test_page_without_instagram_account_says_why(self):
        t = tenant(instagram_page_id="p1", instagram_page_access_token="x")
        with patch.object(cc, "get_settings", return_value=settings()), patch.object(creds, "get_settings", return_value=settings()):
            _wa, ig, ms, *_ = cc.build_cards(t, failing={}, open_requests={})
        self.assertEqual(ms["state"], "connected")
        self.assertEqual(ig["state"], "not_connected")
        self.assertIn("إنستجرام", ig["hint"])

    def test_pending_request_is_exposed(self):
        req = SimpleNamespace(request_id=uuid.uuid4(), channel="whatsapp", status="pending", contact_phone="+966500000000", display_name="x", preferred_time="y",
                              notes=None, admin_note=None, created_at=None, completed_at=None)
        with patch.object(cc, "get_settings", return_value=settings()), patch.object(creds, "get_settings", return_value=settings()):
            wa, *_ = cc.build_cards(tenant(), failing={}, open_requests={"whatsapp": req})
        self.assertEqual(wa["state"], "pending")
        self.assertEqual(wa["request"]["request_id"], str(req.request_id))

    def test_self_service_flags_follow_configuration(self):
        full = settings(feature_whatsapp_embedded_signup=True, meta_app_id="1", meta_es_config_id="2", meta_app_secret="s", meta_oauth_redirect_uri="http://x/cb")
        with patch.object(cc, "get_settings", return_value=full):
            self.assertTrue(cc.whatsapp_self_service())
            self.assertTrue(cc.facebook_self_service())
        with patch.object(cc, "get_settings", return_value=settings()):
            self.assertFalse(cc.whatsapp_self_service())
            self.assertFalse(cc.facebook_self_service())


class CredentialRuleTests(unittest.TestCase):
    def _resolve(self, t, **cfg):
        with patch.object(creds, "get_settings", return_value=settings(**cfg)):
            return creds.resolve(t)

    def test_office_token_wins(self):
        r = self._resolve(tenant(whatsapp_phone_number_id="9", whatsapp_waba_id=OUR_WABA, meta_access_token=encrypt_secret("EAAown")))
        self.assertEqual((r.access_token, r.source), ("EAAown", "tenant"))

    def test_legacy_plaintext_token_still_works(self):
        r = self._resolve(tenant(whatsapp_phone_number_id="9", meta_access_token="EAAplain"))
        self.assertEqual((r.access_token, r.source), ("EAAplain", "tenant"))

    def test_system_token_only_under_our_waba(self):
        ours = self._resolve(tenant(whatsapp_phone_number_id="9", whatsapp_waba_id=OUR_WABA))
        self.assertEqual((ours.access_token, ours.source), ("SYSTEM-TOKEN", "platform"))
        self.assertIsNone(self._resolve(tenant(whatsapp_phone_number_id="9", whatsapp_waba_id=OTHER_WABA)))
        self.assertIsNone(self._resolve(tenant(whatsapp_phone_number_id="9", whatsapp_waba_id=None)))

    def test_no_system_token_configured_means_nothing(self):
        self.assertIsNone(self._resolve(tenant(whatsapp_phone_number_id="9", whatsapp_waba_id=OUR_WABA), meta_system_user_token=""))

    def test_not_connected_without_a_number(self):
        self.assertIsNone(self._resolve(tenant(meta_access_token=encrypt_secret("EAAown"))))
        self.assertIsNone(creds.resolve(None))

    def test_undecryptable_ciphertext_is_never_sent_to_meta(self):
        broken = "gAAAAB" + "x" * 80
        t = tenant(whatsapp_phone_number_id="9", whatsapp_waba_id=OTHER_WABA, meta_access_token=broken)
        with patch.object(creds, "get_settings", return_value=settings()):
            self.assertIsNone(creds.resolve(t))
            self.assertEqual(creds.problem(t), "token_undecryptable")

    def test_problem_codes(self):
        with patch.object(creds, "get_settings", return_value=settings()):
            self.assertEqual(creds.problem(tenant()), "not_connected")
            self.assertEqual(creds.problem(tenant(whatsapp_phone_number_id="9", whatsapp_waba_id=OTHER_WABA)), "no_token")
            self.assertIsNone(creds.problem(tenant(whatsapp_phone_number_id="9", meta_access_token=encrypt_secret("EAAown"))))


class MetaWordingTests(unittest.TestCase):
    def err(self, code=0, status=400, type_=""):
        return GraphError(status=status, code=code, subcode=0, type=type_, fbtrace_id="", message="m")

    def test_reasons(self):
        self.assertEqual(check.explain(self.err(190, 401, "OAuthException"))[0], "token_invalid")
        self.assertEqual(check.explain(self.err(200))[0], "permission_denied")
        self.assertEqual(check.explain(self.err(100))[0], "phone_id_invalid")
        self.assertEqual(check.explain(self.err(0, 404))[0], "phone_id_invalid")
        self.assertEqual(check.explain(self.err(4))[0], "rate_limited")
        self.assertEqual(check.explain(self.err(0, 500))[0], "meta_rejected")

    def test_sentences_are_arabic_and_plain(self):
        for e in (self.err(190, 401, "OAuthException"), self.err(200), self.err(100), self.err(4), self.err(0, 500)):
            text = check.explain(e)[1]
            self.assertRegex(text, r"[؀-ۿ]")
            for banned in ("Token", "WABA", "Phone Number ID", "OAuth"):
                self.assertNotIn(banned, text)


class InspectTests(unittest.IsolatedAsyncioTestCase):
    async def run_inspect(self, handler):
        with patch.object(check, "get_settings", return_value=settings()):
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
                return await check.inspect_phone_number("9999", "EAAsecret", client=c)

    async def test_ok_returns_display_number_and_sends_token_in_header_only(self):
        seen = {}

        def handler(req: httpx.Request):
            seen["url"], seen["auth"] = str(req.url), req.headers.get("authorization")
            return httpx.Response(200, json={"display_phone_number": "+966 50 111 1111", "verified_name": "شركة", "quality_rating": "GREEN"})

        info = await self.run_inspect(handler)
        self.assertEqual((info.display_phone_number, info.verified_name), ("+966 50 111 1111", "شركة"))
        self.assertEqual(seen["auth"], "Bearer EAAsecret")
        self.assertNotIn("EAAsecret", seen["url"])

    async def test_bad_token_is_a_clear_arabic_error_without_the_token(self):
        body = {"error": {"message": "Invalid OAuth access token EAAsecret", "type": "OAuthException", "code": 190}}
        with self.assertRaises(check.WhatsappCheckError) as ctx:
            await self.run_inspect(lambda req: httpx.Response(401, json=body))
        self.assertEqual(ctx.exception.reason, "token_invalid")
        self.assertEqual(ctx.exception.graph_code, 190)
        self.assertNotIn("EAAsecret", ctx.exception.message)

    async def test_network_failure(self):
        def boom(req):
            raise httpx.ConnectError("down")

        with self.assertRaises(check.WhatsappCheckError) as ctx:
            await self.run_inspect(boom)
        self.assertEqual(ctx.exception.reason, "network")

    async def test_number_belongs_to_waba(self):
        handler = lambda req: httpx.Response(200, json={"data": [{"id": "111"}, {"id": "9999"}]})  # noqa: E731
        with patch.object(check, "get_settings", return_value=settings()):
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
                self.assertTrue(await check.number_belongs_to_waba(OUR_WABA, "9999", "t", client=c))
                self.assertFalse(await check.number_belongs_to_waba(OUR_WABA, "5555", "t", client=c))


class DispatcherFailureReasonTests(unittest.TestCase):
    def test_reason_has_status_and_graph_code_but_no_token(self):
        exc = Exception("Invalid OAuth access token EAAB1234567890abcdefghij")
        exc.status_code, exc.error_code = 401, 190
        reason = dispatcher._auth_failure_reason(exc)
        self.assertIn("HTTP 401", reason)
        self.assertIn("Graph code 190", reason)
        self.assertNotIn("EAAB1234567890abcdefghij", reason)  # pragma: allowlist secret (fake test token)
        self.assertLessEqual(len(reason), 500)


class FakeSession:
    """Answers `scalar()` in the order the staff-connect route asks: request, number-taken, tenant."""

    def __init__(self, *answers):
        self.answers, self.added = list(answers), []

    async def scalar(self, _stmt):
        return self.answers.pop(0)

    async def flush(self):
        pass

    def add(self, row):
        self.added.append(row)


class StaffConnectTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.office = tenant()
        self.office.tenant_id = uuid.uuid4()
        self.req = SimpleNamespace(request_id=uuid.uuid4(), tenant_id=self.office.tenant_id, channel="whatsapp", status="pending", contact_phone="+966500000000",
                                   display_name="x", preferred_time="y", notes=None, admin_note=None, created_at=None, completed_at=None, handled_by_email=None)
        self.staff = SimpleNamespace(email="staff@example.com", user_id=uuid.uuid4())
        self.session = FakeSession(self.req, None, self.office)
        self.notified = AsyncMock()
        self.cleared = AsyncMock()

        @asynccontextmanager
        async def sys_session():
            yield self.session

        for p in (patch.object(cc, "get_settings", return_value=settings()), patch.object(cc, "get_system_session", sys_session),
                  patch.object(cc.notifications, "notify_safe", self.notified), patch.object(cc.channel_health, "clear", self.cleared),
                  patch.object(cc.quotas, "guard_channel", AsyncMock())):
            p.start()
            self.addCleanup(p.stop)

    def body(self, **kw):
        return cc.ConnectWhatsappBody(**{"phone_number_id": "99999", "waba_id": OUR_WABA, **kw})

    async def test_our_waba_uses_system_token_after_meta_confirms(self):
        info = check.PhoneInfo("99999", "+966 50 222 2222", "شركة", "GREEN")
        with patch.object(cc.meta_whatsapp_check, "inspect_phone_number", AsyncMock(return_value=info)) as inspect, \
                patch.object(cc.meta_whatsapp_check, "number_belongs_to_waba", AsyncMock(return_value=True)):
            out = await cc.staff_connect_whatsapp(self.body(), self.staff, self.req.request_id)
        self.assertEqual(inspect.await_args.args[1], "SYSTEM-TOKEN")
        self.assertEqual(out["token_source"], "platform")
        self.assertEqual((self.office.whatsapp_phone_number_id, self.office.whatsapp_waba_id), ("99999", OUR_WABA))
        self.assertIsNone(self.office.meta_access_token)
        self.assertEqual(self.office.whatsapp_display_phone_number, "+966 50 222 2222")
        self.assertEqual((self.req.status, self.req.handled_by_email), ("completed", "staff@example.com"))
        self.notified.assert_awaited()
        self.cleared.assert_awaited_with(self.office.tenant_id, "whatsapp")
        self.assertNotIn("SYSTEM-TOKEN", str(out))

    async def test_office_own_token_is_stored_encrypted(self):
        info = check.PhoneInfo("99999", None, None, None)
        with patch.object(cc.meta_whatsapp_check, "inspect_phone_number", AsyncMock(return_value=info)):
            out = await cc.staff_connect_whatsapp(self.body(waba_id=OTHER_WABA, access_token="EAAofficetoken"), self.staff, self.req.request_id)
        self.assertEqual(out["token_source"], "tenant")
        self.assertNotIn("EAAofficetoken", self.office.meta_access_token)
        self.assertEqual(creds._own_token(self.office)[0], "EAAofficetoken")
        self.assertNotIn("EAAofficetoken", str(out))

    async def test_foreign_waba_without_token_is_refused_before_meta(self):
        with patch.object(cc.meta_whatsapp_check, "inspect_phone_number", AsyncMock()) as inspect:
            with self.assertRaises(HTTPException) as ctx:
                await cc.staff_connect_whatsapp(self.body(waba_id=OTHER_WABA), self.staff, self.req.request_id)
        self.assertEqual(ctx.exception.detail["code"], "NO_TOKEN")
        inspect.assert_not_awaited()
        self.assertIsNone(self.office.whatsapp_phone_number_id)

    async def test_meta_refusal_changes_nothing(self):
        failure = check.WhatsappCheckError("token_invalid", "رمز الربط منتهي", graph_code=190)
        with patch.object(cc.meta_whatsapp_check, "inspect_phone_number", AsyncMock(side_effect=failure)):
            with self.assertRaises(HTTPException) as ctx:
                await cc.staff_connect_whatsapp(self.body(access_token="EAAbad"), self.staff, self.req.request_id)
        self.assertEqual((ctx.exception.status_code, ctx.exception.detail["code"]), (422, "token_invalid"))
        self.assertEqual(self.req.status, "pending")
        self.assertIsNone(self.office.whatsapp_phone_number_id)
        self.notified.assert_not_awaited()

    async def test_number_outside_our_waba_is_refused_for_system_token(self):
        info = check.PhoneInfo("99999", None, None, None)
        with patch.object(cc.meta_whatsapp_check, "inspect_phone_number", AsyncMock(return_value=info)), \
                patch.object(cc.meta_whatsapp_check, "number_belongs_to_waba", AsyncMock(return_value=False)):
            with self.assertRaises(HTTPException) as ctx:
                await cc.staff_connect_whatsapp(self.body(), self.staff, self.req.request_id)
        self.assertEqual(ctx.exception.detail["code"], "not_under_our_waba")
        self.assertIsNone(self.office.whatsapp_phone_number_id)

    async def test_number_of_another_office_is_refused(self):
        self.session.answers = [self.req, uuid.uuid4(), self.office]
        with patch.object(cc.meta_whatsapp_check, "inspect_phone_number", AsyncMock(return_value=check.PhoneInfo("99999", None, None, None))):
            with self.assertRaises(HTTPException) as ctx:
                await cc.staff_connect_whatsapp(self.body(access_token="EAAx"), self.staff, self.req.request_id)
        self.assertEqual(ctx.exception.detail["code"], "NUMBER_ALREADY_CONNECTED")
        self.assertIsNone(self.office.whatsapp_phone_number_id)

    async def test_closed_or_wrong_channel_requests_are_refused(self):
        self.req.status = "completed"
        with self.assertRaises(HTTPException) as ctx:
            await cc.staff_connect_whatsapp(self.body(access_token="EAAx"), self.staff, self.req.request_id)
        self.assertEqual(ctx.exception.detail["code"], "NOT_PENDING")
        self.req.status, self.req.channel = "pending", "instagram"
        self.session.answers = [self.req]
        with self.assertRaises(HTTPException) as ctx:
            await cc.staff_connect_whatsapp(self.body(access_token="EAAx"), self.staff, self.req.request_id)
        self.assertEqual(ctx.exception.detail["code"], "WRONG_CHANNEL")

    async def test_close_reject_notifies_the_office(self):
        self.session.answers = [self.req, self.office]
        out = await cc.staff_close_request(cc.CloseRequestBody(status="rejected", note="الرقم غير مفعّل"), self.staff, self.req.request_id)
        self.assertEqual(out["status"], "rejected")
        self.assertEqual(out["admin_note"], "الرقم غير مفعّل")
        self.notified.assert_awaited()

    async def test_close_completed_needs_a_real_link_and_never_for_whatsapp(self):
        self.session.answers = [self.req, self.office]
        with self.assertRaises(HTTPException) as ctx:
            await cc.staff_close_request(cc.CloseRequestBody(status="completed"), self.staff, self.req.request_id)
        self.assertEqual(ctx.exception.detail["code"], "USE_CONNECT")
        self.req.channel = "messenger"
        self.session.answers = [self.req, self.office]
        with self.assertRaises(HTTPException) as ctx:
            await cc.staff_close_request(cc.CloseRequestBody(status="completed"), self.staff, self.req.request_id)
        self.assertEqual(ctx.exception.detail["code"], "NOT_LINKED_YET")


class OfficeRouteGuardTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_the_office_admin_can_request(self):
        from src.shared.core.enums import TenantUserRole

        member = SimpleNamespace(role=next(r for r in TenantUserRole if r != TenantUserRole.ADMIN), tenant_id=uuid.uuid4())
        body = cc.ConnectionRequestBody(channel="whatsapp", contact_phone="+966500000000", display_name="مكتب", preferred_time="صباحًا")
        with self.assertRaises(HTTPException) as ctx:
            await cc.create_connection_request(body, member, FakeSession())
        self.assertEqual(ctx.exception.status_code, 403)

    async def test_invalid_phone_is_a_plain_arabic_422(self):
        from src.shared.core.enums import TenantUserRole

        admin = SimpleNamespace(role=TenantUserRole.ADMIN, tenant_id=uuid.uuid4())
        body = cc.ConnectionRequestBody(channel="whatsapp", contact_phone="abcde", display_name="مكتب", preferred_time="صباحًا")
        with self.assertRaises(HTTPException) as ctx:
            await cc.create_connection_request(body, admin, FakeSession())
        self.assertEqual((ctx.exception.status_code, ctx.exception.detail["code"]), (422, "INVALID_PHONE"))


class StaffGateTests(unittest.IsolatedAsyncioTestCase):
    async def test_non_staff_get_404(self):
        from src.gateway.routers.support import require_staff

        with patch("src.gateway.routers.support.get_settings", return_value=settings()):
            with self.assertRaises(HTTPException) as ctx:
                await require_staff(SimpleNamespace(email="someone@else.com", is_active=True))
            self.assertEqual(ctx.exception.status_code, 404)
            self.assertIsNotNone(await require_staff(SimpleNamespace(email="STAFF@example.com", is_active=True)))


if __name__ == "__main__":
    unittest.main()
