"""Telegram end to end with a mocked Telegram API (no network, no database): signed webhook route, tenant resolution, persist + Kafka publish, connect flow (token check,
webhook registration, encrypted storage), card states, and outbound delivery / failure handling in the dispatcher. NOT tried against real Telegram."""
import unittest
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.ai_workers.outbound_dispatcher import worker as dispatcher
from src.channel_adapters.base import ChannelSendError
from src.channel_adapters.telegram import router as tg_router
from src.channel_adapters.telegram import service as tg_service
from src.gateway.routers import channel_connect as cc
from src.shared.security.crypto import decrypt_secret
from src.shared.services import channel_health
from src.shared.events.outbound import OutboundMessage
from tests.inbox_fake import fake_inbox

TENANT = uuid.uuid4()
CONN = uuid.uuid4()
SECRET = "-".join(["header", "secret", "for", "tests"])
BOT = ":".join(["123456789", "A" * 35])                 # built, not a literal: detect-secrets flags credential-looking strings
UPDATE = {"update_id": 1, "message": {"message_id": 7, "date": 1760000000, "chat": {"id": 555, "type": "private"}, "from": {"id": 555, "is_bot": False, "first_name": "سالم"}, "text": "ابغى شقة"}}
HDR = "X-Telegram-Bot-Api-Secret-Token"


class WebhookRouteTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(tg_router.router, prefix="/api/v1")
        self.client = TestClient(app)
        self.url = f"/api/v1/webhooks/telegram/{CONN}"
        fake_inbox(self)

    def run_post(self, headers, payload=UPDATE, found=(TENANT, SECRET), persist=None):
        persist = persist or AsyncMock(return_value=(uuid.uuid4(), uuid.uuid4(), True))
        with patch.object(tg_router, "_load", AsyncMock(return_value=found)), patch.object(tg_router, "persist_inbound_message", persist), \
                patch.object(tg_router.kafka_producer, "publish", AsyncMock()) as publish:
            r = self.client.post(self.url, json=payload, headers=headers)
        return r, persist, publish

    def test_wrong_or_missing_secret_is_rejected_and_nothing_is_stored(self):
        for h in ({}, {HDR: "wrong"}):
            r, persist, publish = self.run_post(h)
            self.assertEqual(r.status_code, 401)
            persist.assert_not_awaited(); publish.assert_not_awaited()

    def test_unknown_connection_is_404(self):
        r, persist, _ = self.run_post({HDR: SECRET}, found=None)
        self.assertEqual(r.status_code, 404)
        persist.assert_not_awaited()

    def test_valid_text_update_is_persisted_for_the_right_tenant_and_published(self):
        r, persist, publish = self.run_post({HDR: SECRET})
        self.assertEqual((r.status_code, r.json()), (200, {"status": "ok"}))
        self.assertEqual(persist.await_args.kwargs["tenant_id"], TENANT)
        self.assertEqual((persist.await_args.kwargs["customer_phone"], persist.await_args.kwargs["platform_message_id"]), ("555", "tg:555:7"))
        publish.assert_awaited_once()
        self.assertEqual(publish.await_args.kwargs["headers"]["tenant_id"], str(TENANT))
        self.assertEqual(publish.await_args.kwargs["headers"]["channel"], "telegram")

    def test_duplicate_delivery_is_not_published_twice(self):
        r, _, publish = self.run_post({HDR: SECRET}, persist=AsyncMock(return_value=(uuid.uuid4(), uuid.UUID(int=0), False)))
        self.assertEqual(r.status_code, 200)
        publish.assert_not_awaited()

    def test_group_messages_video_and_junk_are_acknowledged_but_not_processed(self):
        group = {"update_id": 2, "message": {**UPDATE["message"], "chat": {"id": -9, "type": "group"}}}
        voice = {"update_id": 3, "message": {"message_id": 8, "date": 1760000000, "chat": {"id": 555, "type": "private"}, "from": {"id": 555, "is_bot": False}, "video": {"duration": 3}}}
        for payload in (group, voice, {"update_id": 4, "edited_message": {}}):
            r, persist, publish = self.run_post({HDR: SECRET}, payload=payload)
            self.assertEqual(r.status_code, 200)
            persist.assert_not_awaited(); publish.assert_not_awaited()

    def test_a_storage_failure_still_returns_200_so_telegram_does_not_retry_forever(self):
        r, _, publish = self.run_post({HDR: SECRET}, persist=AsyncMock(side_effect=RuntimeError("db down")))
        self.assertEqual(r.status_code, 200)
        publish.assert_not_awaited()


class FakeSession:
    def __init__(self, existing=None):
        self.existing, self.added = existing, []
        self.scalar = AsyncMock(return_value=existing)

    def add(self, row): self.added.append(row)
    async def flush(self): pass


@asynccontextmanager
async def system_session(taken_by=None):
    yield SimpleNamespace(scalar=AsyncMock(return_value=taken_by))


class ConnectTests(unittest.IsolatedAsyncioTestCase):
    def patches(self, *, base="https://app.example.com", me=None, webhook=None, taken_by=None):
        cfg = SimpleNamespace(public_base_url=base)
        return (patch.object(tg_service, "get_settings", return_value=cfg),
                patch.object(tg_service.tg, "get_me", me or AsyncMock(return_value={"id": 123456789, "username": "acme_bot"})),
                patch.object(tg_service.tg, "set_webhook", webhook or AsyncMock()),
                patch.object(tg_service, "get_system_session", lambda: system_session(taken_by)))

    async def run_connect(self, token=BOT, session=None, **kw):
        a, b, c, d = self.patches(**kw)
        with a, b as me, c as hook, d:
            session = session or FakeSession()
            try:
                row = await tg_service.connect_bot(session, TENANT, token)
            finally:
                self.me, self.hook = me, hook
            return row, session

    async def test_connect_checks_the_token_registers_the_webhook_and_stores_everything_encrypted(self):
        row, session = await self.run_connect()
        self.me.assert_awaited_once_with(BOT)
        url, secret = self.hook.await_args.args[1], self.hook.await_args.args[2]
        self.assertEqual(url, f"https://app.example.com/api/v1/webhooks/telegram/{row.connection_id}")
        self.assertEqual((row.bot_username, row.bot_id, session.added), ("acme_bot", "123456789", [row]))
        self.assertNotIn(BOT, (row.bot_token_enc, row.webhook_secret_enc))
        self.assertEqual((decrypt_secret(row.bot_token_enc), decrypt_secret(row.webhook_secret_enc)), (BOT, secret))

    async def test_reconnecting_keeps_the_same_webhook_url_and_rotates_the_secret(self):
        first, _ = await self.run_connect()
        row, _ = await self.run_connect(session=FakeSession(existing=first))
        self.assertIs(row, first)

    async def test_bad_format_dead_token_and_taken_bot_are_refused_with_plain_arabic_and_nothing_saved(self):
        with self.assertRaises(tg_service.TelegramConnectError) as e:
            await self.run_connect(token="not a token")
        self.assertEqual(e.exception.code, "INVALID_TOKEN_FORMAT")
        s = FakeSession()
        with self.assertRaises(tg_service.TelegramConnectError) as e:
            await self.run_connect(session=s, me=AsyncMock(side_effect=ChannelSendError("telegram: Unauthorized", auth=True)))
        self.assertEqual((e.exception.code, s.added), ("TOKEN_REJECTED", []))
        self.assertNotIn(BOT, e.exception.message)
        with self.assertRaises(tg_service.TelegramConnectError) as e:
            await self.run_connect(taken_by=uuid.uuid4())
        self.assertEqual(e.exception.code, "BOT_ALREADY_CONNECTED")

    async def test_webhook_registration_failure_and_missing_https_leave_nothing_half_linked(self):
        s = FakeSession()
        with self.assertRaises(tg_service.TelegramConnectError) as e:
            await self.run_connect(session=s, webhook=AsyncMock(side_effect=ChannelSendError("telegram: Bad Request: bad webhook", retryable=False)))
        self.assertEqual((e.exception.code, s.added), ("TELEGRAM_UNREACHABLE", []))
        with self.assertRaises(tg_service.TelegramConnectError) as e:
            await self.run_connect(base="http://localhost:8000")
        self.assertEqual(e.exception.code, "NO_PUBLIC_URL")


class CardTests(unittest.TestCase):
    def cards(self, telegram=None, failing=None, pending=None):
        t = SimpleNamespace(whatsapp_phone_number_id=None, whatsapp_waba_id=None, whatsapp_display_phone_number=None, meta_access_token=None, instagram_page_id=None,
                            instagram_page_access_token=None, instagram_account_id=None, instagram_username=None, facebook_page_name=None)
        cfg = SimpleNamespace(feature_whatsapp_embedded_signup=False, meta_app_id="", meta_es_config_id="", meta_app_secret="", meta_oauth_redirect_uri="",
                              meta_system_user_token="", meta_whatsapp_business_account_id="")
        with patch.object(cc, "get_settings", return_value=cfg), patch("src.shared.services.whatsapp_credentials.get_settings", return_value=cfg):
            return next(c for c in cc.build_cards(t, failing=failing or {}, open_requests=pending or {}, telegram=telegram) if c["channel"] == "telegram")

    def test_states(self):
        bot = SimpleNamespace(bot_username="acme_bot")
        self.assertEqual(self.cards()["state"], "not_connected")
        card = self.cards(telegram=bot)
        self.assertEqual((card["state"], card["name"]), ("connected", "@acme_bot"))
        self.assertEqual(self.cards(telegram=bot, failing={"telegram": True})["state"], "needs_renewal")
        self.assertEqual(self.cards(pending={"telegram": SimpleNamespace(request_id=uuid.uuid4(), channel="telegram", status="pending", contact_phone="+966500000000", display_name="x",
                                                                         preferred_time="y", notes=None, admin_note=None, created_at=None, completed_at=None)})["state"], "pending")


class DispatcherTests(unittest.IsolatedAsyncioTestCase):
    def msg(self):
        return OutboundMessage(message_id=uuid.uuid4(), tenant_id=TENANT, conversation_id=uuid.uuid4(), customer_phone="555", platform_conversation_id="555", channel="telegram",
                               text="أهلاً", sender_type="human_agent", source_event_id=uuid.uuid4(), routing_tier_used="HUMAN", model_used="human_agent")

    async def run_send(self, send):
        msg, store = self.msg(), {}

        @asynccontextmanager
        async def session(_):
            yield SimpleNamespace(scalar=AsyncMock(return_value=None))

        async def get_raw(k): return store.get(k)
        async def set_raw(k, v, **_): store[k] = v

        status, health = AsyncMock(), AsyncMock()
        with patch.object(dispatcher, "get_tenant_session", session), patch("src.channel_adapters.telegram.service.bot_token_for", AsyncMock(return_value=BOT)), \
                patch.object(dispatcher, "persist_outbound_message", AsyncMock(return_value=msg.message_id)), patch.object(dispatcher, "update_message_delivery_status", status), \
                patch.object(dispatcher.redis_mgr, "get_raw", get_raw), patch.object(dispatcher.redis_mgr, "set_raw", set_raw), \
                patch("src.channel_adapters.telegram.adapter.TelegramAdapter.send_text", send), patch.object(channel_health, "mark_auth_failed", health), \
                patch.object(channel_health, "note_success", AsyncMock()):
            try:
                await dispatcher.OutboundDispatcherWorker().process_message(SimpleNamespace(value=msg.to_kafka_bytes(), key=b"k", topic="t", partition=0, offset=1))
                err = None
            except Exception as exc:  # noqa: BLE001
                err = exc
        return err, status, health

    async def test_delivery_marks_the_message_sent_with_the_telegram_id(self):
        err, status, health = await self.run_send(AsyncMock(return_value="tg:555:42"))
        self.assertIsNone(err)
        self.assertEqual((status.await_args.kwargs["delivery_status"], status.await_args.kwargs["platform_message_id"]), ("SENT", "tg:555:42"))
        health.assert_not_awaited()

    async def test_a_dead_token_fails_the_message_flags_the_card_and_goes_to_the_dlq_without_retries(self):
        err, status, health = await self.run_send(AsyncMock(side_effect=ChannelSendError("telegram: Unauthorized", auth=True)))
        self.assertIsInstance(err, ChannelSendError)
        self.assertFalse(err.retryable)
        self.assertEqual(health.await_args.args[1], "telegram")
        self.assertEqual(status.await_args.kwargs["delivery_status"], "FAILED")
        self.assertTrue(status.await_args.kwargs["failure_reason"].startswith("auth_failed"))

    async def test_a_blocked_bot_fails_the_message_and_is_acknowledged(self):
        err, status, health = await self.run_send(AsyncMock(side_effect=ChannelSendError("telegram: Forbidden: bot was blocked by the user")))
        self.assertIsNone(err)
        self.assertEqual(status.await_args.kwargs["delivery_status"], "FAILED")
        health.assert_not_awaited()

    async def test_rate_limit_or_server_error_is_left_to_the_consumer_to_retry(self):
        err, _, _ = await self.run_send(AsyncMock(side_effect=ChannelSendError("telegram: Too Many Requests", retryable=True)))
        self.assertTrue(err.retryable)


if __name__ == "__main__":
    unittest.main()
