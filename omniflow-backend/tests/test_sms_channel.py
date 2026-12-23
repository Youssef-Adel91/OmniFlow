"""SMS channel (flag OFF by default), mocks + real PostgreSQL for the cap: Twilio-style signature (right token / tampered body / wrong URL / missing), parse, send error mapping without leaking the
token, an EMPTY sender ID cannot send (and reserves nothing), the cap, connect validation, webhook flag/401/200, card contents. Nothing here ran against a real provider."""
import base64
import hashlib
import hmac
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import urlencode

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

import tests  # noqa: F401
from src.channel_adapters import inbound
from src.channel_adapters import cost_cap, outbound
from src.channel_adapters.base import ChannelSendError
from src.channel_adapters.sms import router as sms_router
from src.channel_adapters.sms import service
from src.channel_adapters.sms.adapter import SmsAdapter, signature
from src.gateway.routers import channel_connect as cc
from src.shared.core.enums import Channel
from tests.inbox_fake import fake_inbox

T, CID = uuid.uuid4(), uuid.uuid4()
SID = "AC" + "a" * 32
TOKEN = "sms-auth-token-SECRET"
URL = f"https://app.example.com/api/v1/webhooks/sms/{CID}"
FORM = {"From": "+966500000001", "To": "+966500000009", "Body": "أبغى شقة", "MessageSid": "SM123"}


def cfg(**kw):
    return SimpleNamespace(**{**dict(sms_api_base="https://sms.example", sms_message_cost_halalas=75, feature_sms_channel=True, public_base_url="https://app.example.com", field_encryption_key="k" * 32, kafka_topic_messages_incoming="t"), **kw})


def client(status, body):
    return httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(status, json=body)))


class AdapterTests(unittest.IsolatedAsyncioTestCase):
    def test_signature(self):
        raw = urlencode(FORM).encode()
        good = {"X-Twilio-Signature": signature(TOKEN, URL, FORM)}
        a = SmsAdapter(TOKEN, webhook_url=URL)
        self.assertTrue(a.verify(good, raw))
        self.assertFalse(a.verify(good, raw + b"&x=1"))                                             # a field added
        self.assertFalse(a.verify(good, urlencode({**FORM, "Body": "other"}).encode()))             # body changed
        self.assertFalse(SmsAdapter("another-token", webhook_url=URL).verify(good, raw))
        self.assertFalse(SmsAdapter(TOKEN, webhook_url=URL + "x").verify(good, raw))                # signed for another URL
        self.assertFalse(a.verify({}, raw)); self.assertFalse(SmsAdapter(None, webhook_url=URL).verify(good, raw)); self.assertFalse(SmsAdapter(TOKEN).verify(good, raw))
        # the algorithm itself, written out independently of the helper
        want = base64.b64encode(hmac.new(TOKEN.encode(), (URL + "".join(k + FORM[k] for k in sorted(FORM))).encode(), hashlib.sha1).digest()).decode()
        self.assertEqual(signature(TOKEN, URL, FORM), want)

    def test_parse(self):
        ev = SmsAdapter().parse(FORM, T)
        self.assertEqual((len(ev), ev[0].channel, ev[0].platform_message_id, ev[0].platform_user_id, ev[0].text_content), (1, Channel.SMS, "sms:SM123", "+966500000001", "أبغى شقة"))
        self.assertEqual(SmsAdapter().parse({"From": "+1", "Body": "  "}, T), [])

    async def test_send_and_check_errors_never_leak_the_token(self):
        creds = (SID, TOKEN, "OfficeName")
        with patch("src.channel_adapters.sms.adapter.get_settings", lambda: cfg()):
            a = SmsAdapter()
            self.assertEqual(await a.send_text(creds, "+966500000001", "hi", client=client(201, {"sid": "SM9"})), "sms:SM9")
            for status, code, auth, retry in ((401, 20003, True, False), (400, 21211, False, False), (400, 21610, False, False), (429, 20429, False, True), (503, 0, False, True)):
                with self.assertRaises(ChannelSendError) as cm:
                    await a.send_text(creds, "+966500000001", "hi", client=client(status, {"code": code}))
                self.assertEqual((cm.exception.auth, cm.exception.retryable), (auth, retry), (status, code))
            self.assertEqual(await a.check(SID, TOKEN, client=client(200, {"friendly_name": "Acme"})), "Acme")
            with self.assertRaises(ChannelSendError) as cm:
                await a.check(SID, TOKEN, client=client(401, {}))
            self.assertTrue(cm.exception.auth)
            def boom(r):
                raise httpx.ConnectError("x " + str(r.url))
            with self.assertRaises(ChannelSendError) as cm:
                await a.send_text(creds, "+9665", "hi", client=httpx.AsyncClient(transport=httpx.MockTransport(boom)))
            self.assertTrue(cm.exception.retryable)
            self.assertNotIn(TOKEN, repr(cm.exception) + str(cm.exception.__context__) + str(cm.exception.__cause__))


class SendTests(unittest.IsolatedAsyncioTestCase):
    async def test_empty_sender_cannot_send_and_reserves_nothing_cap_before_call_refund_on_failure(self):
        reserve, release = AsyncMock(), AsyncMock()
        sent = AsyncMock(return_value="sms:1")
        with patch.object(service.cost_cap, "reserve", reserve), patch.object(service.cost_cap, "release", release), patch.object(service, "get_settings", lambda: cfg()), patch.object(SmsAdapter, "send_text", sent):
            with self.assertRaises(ChannelSendError):
                await service.send(T, (SID, TOKEN, ""), "+9665", "hi")                 # the sender-ID setting is empty
            reserve.assert_not_awaited(); sent.assert_not_awaited()
            self.assertEqual(await service.send(T, (SID, TOKEN, "Office"), "+9665", "hi"), "sms:1")
            reserve.assert_awaited_once(); self.assertEqual(reserve.await_args.args[2], 75)
            sent.side_effect = ChannelSendError("no", retryable=True)
            with self.assertRaises(ChannelSendError):
                await service.send(T, (SID, TOKEN, "Office"), "+9665", "hi")
            release.assert_awaited_once()
        async def refuse(*a): raise cost_cap.CapReached("SMS")
        sent2 = AsyncMock()
        with patch.object(service.cost_cap, "reserve", refuse), patch.object(service, "get_settings", lambda: cfg()), patch.object(SmsAdapter, "send_text", sent2):
            with self.assertRaises(cost_cap.CapReached):
                await service.send(T, (SID, TOKEN, "Office"), "+9665", "hi")
            sent2.assert_not_awaited()

    def test_sender_validation(self):
        self.assertEqual(service.clean_sender("  Acme  "), "Acme"); self.assertEqual(service.clean_sender("+966500000009"), "+966500000009"); self.assertEqual(service.clean_sender(None), "")
        for bad in ("TooLongSenderName", "a<b", "x;y"):
            with self.assertRaises(service.SmsConnectError):
                service.clean_sender(bad)

    async def test_connect_validates_before_calling_the_provider(self):
        for sid, tok in (("short", TOKEN), (SID, "x")):
            with self.assertRaises(service.SmsConnectError) as cm:
                await service.connect(AsyncMock(), T, sid, tok, None)
            self.assertEqual(cm.exception.code, "BAD_CREDENTIALS")
        with patch.object(SmsAdapter, "check", AsyncMock(side_effect=ChannelSendError("x", auth=True))):
            with self.assertRaises(service.SmsConnectError) as cm:
                await service.connect(AsyncMock(), T, SID, TOKEN, None)
            self.assertEqual(cm.exception.code, "BAD_CREDENTIALS"); self.assertNotIn(TOKEN, cm.exception.message)


class WebhookTests(unittest.TestCase):
    def post(self, form=FORM, flag=True, found=(T, TOKEN), sig=None):
        app = FastAPI()
        app.include_router(sms_router.router, prefix="/api/v1")
        raw = urlencode(form).encode()
        ingest = AsyncMock()
        fake_inbox(self)
        with patch.object(sms_router, "get_settings", lambda: cfg(feature_sms_channel=flag)), patch.object(service, "get_settings", lambda: cfg()), \
                patch.object(service, "connection_for_webhook", AsyncMock(return_value=found)), patch.object(inbound, "ingest", ingest):
            r = TestClient(app).post(f"/api/v1/webhooks/sms/{CID}", content=raw, headers={"Content-Type": "application/x-www-form-urlencoded", "X-Twilio-Signature": sig if sig is not None else signature(TOKEN, URL, form)})
        return r, ingest

    def test_flag_off_404_bad_or_unknown_401_good_is_stored(self):
        self.assertEqual(self.post(flag=False)[0].status_code, 404)
        r, ingest = self.post(sig="bad"); self.assertEqual(r.status_code, 401); ingest.assert_not_awaited()
        r, ingest = self.post(found=None); self.assertEqual(r.status_code, 401); ingest.assert_not_awaited()
        r, ingest = self.post(); self.assertEqual(r.status_code, 200); self.assertIn("<Response/>", r.text)
        self.assertEqual(ingest.await_args.args[0], T); self.assertEqual(ingest.await_args.args[1][0].platform_message_id, "sms:SM123")


class CardTests(unittest.TestCase):
    def test_card_hidden_when_off_shows_sender_webhook_and_cap_when_linked(self):
        t = SimpleNamespace(instagram_page_id=None, instagram_page_access_token=None, instagram_account_id=None, whatsapp_phone_number_id=None, whatsapp_display_phone_number=None, instagram_username=None, facebook_page_name=None)
        with patch.object(service, "get_settings", lambda: cfg(feature_sms_channel=False)):
            self.assertNotIn("sms", [c["channel"] for c in cc.build_cards(t, failing={}, open_requests={}, flagged={})])
            row = SimpleNamespace(connection_id=CID, status="active", account_name="Acme", sender_id="", monthly_cap_halalas=2000, spent_halalas=0, spent_month=None)
            c = [c for c in cc.build_cards(t, failing={}, open_requests={}, flagged={"sms": row}) if c["channel"] == "sms"][0]
        self.assertEqual((c["state"], c["sender_id"], c["cost_cap"]["cap_halalas"]), ("connected", "", 2000))
        self.assertTrue(c["webhook_url"].endswith(f"/api/v1/webhooks/sms/{CID}"))
        self.assertTrue(outbound.is_generic(Channel.SMS)); self.assertEqual(outbound.health_key(Channel.SMS), "sms")


if __name__ == "__main__":
    unittest.main()
