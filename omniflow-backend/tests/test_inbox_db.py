"""Durable inbox (services/inbox.py, migration 0051) against real PostgreSQL with the non-superuser role: a 200 means the message is committed, a crash loses nothing,
a redelivery never publishes twice, a database that cannot store answers 503."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import unittest
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI

import tests  # noqa: F401
from src.channel_adapters import inbound
from src.channel_adapters.instagram import comment_actions, comment_policy
from src.channel_adapters.instagram import router as meta
from src.channel_adapters.telegram import router as tg
from src.channel_adapters.whatsapp import router as wa
from src.shared.core.config import get_settings
from src.shared.core.enums import Channel, MessageType
from src.shared.db import persistence
from src.shared.events.canonical import CanonicalInboundEvent
from src.shared.kafka.producer import kafka_producer
from src.shared.services import inbox

DB_URL = os.environ.get("OMNIFLOW_TEST_DATABASE_URL")
RLS_URL = os.environ.get("OMNIFLOW_TEST_RLS_URL")


@unittest.skipUnless(DB_URL and RLS_URL, "needs OMNIFLOW_TEST_DATABASE_URL + OMNIFLOW_TEST_RLS_URL")
class InboxDbTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from sqlalchemy import text
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        self.text = text
        self.admin_engine, self.app_engine = create_async_engine(DB_URL), create_async_engine(RLS_URL)
        self.T, self.phone_id, self.page_id = uuid.uuid4(), f"PN-{uuid.uuid4().hex[:10]}", str(uuid.uuid4().int)[:15]
        await self.sql("INSERT INTO tenants (tenant_id,business_name,fal_license_number,subscription_tier,status,max_ai_conversations,onboarding_status,whatsapp_phone_number_id,instagram_page_id,created_at,updated_at) "
                       "VALUES (:t,'INBOX',:f,'economic','active',100,'completed',:p,:g,now(),now())", t=self.T, f=f"FAL-{self.T.hex[:10]}", p=self.phone_id, g=self.page_id)
        await self.sql("DELETE FROM inbound_events")               # recover() is global: start from an empty table
        self.publish = AsyncMock()
        for p in (patch("src.shared.db.session.AsyncSessionFactory", async_sessionmaker(self.app_engine, expire_on_commit=False)),
                  patch.object(persistence, "_publish_sse", AsyncMock()), patch.object(kafka_producer, "publish", self.publish)):
            p.start()
            self.addCleanup(p.stop)
        self.app = FastAPI()
        for r in (wa.router, meta.router, tg.router):
            self.app.include_router(r)

    async def asyncTearDown(self):
        await self.sql("DELETE FROM inbound_events")
        await self.admin_engine.dispose()
        await self.app_engine.dispose()

    async def sql(self, statement, **params):
        async with self.admin_engine.begin() as c:
            result = await c.execute(self.text(statement), params)
            return [dict(r) for r in result.mappings()] if result.returns_rows else []

    async def rows(self):
        return await self.sql("SELECT * FROM inbound_events WHERE tenant_id=:t ORDER BY received_at", t=self.T)

    async def messages(self):
        return await self.sql("SELECT m.* FROM messages m JOIN conversations c USING (conversation_id) WHERE c.tenant_id=:t AND m.sender_type='customer'", t=self.T)

    async def age(self, seconds=100_000):
        await self.sql("UPDATE inbound_events SET updated_at = now() - make_interval(secs => :s)", s=seconds)

    def wa_body(self, mid="wamid.A", text="ابغى شقة", phone_id=None):
        return json.dumps({"object": "whatsapp_business_account", "entry": [{"id": "1", "changes": [{"field": "messages", "value": {
            "metadata": {"phone_number_id": phone_id or self.phone_id}, "contacts": [{"wa_id": "966500001111", "profile": {"name": "x"}}],
            "messages": [{"id": mid, "from": "966500001111", "timestamp": "1760000000", "type": "text", "text": {"body": text}}]}}]}]}).encode()

    async def post(self, path, body, secret=None, headers=None):
        secret = secret or get_settings().meta_webhook_hmac_secret
        headers = headers if headers is not None else {"X-Hub-Signature-256": "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://t") as c:
            return await c.post(path, content=body, headers=headers)

    async def post_and_die(self, body):
        """The process is killed right after the 200: the background processing never runs."""
        with patch.object(inbox, "process_many", AsyncMock()):
            return await self.post("/webhooks/whatsapp", body)

    # ── stored before the 200 ────────────────────────────────────────────────
    async def test_the_row_is_committed_when_the_200_is_sent_even_if_nothing_else_ever_runs(self):
        body = self.wa_body()
        self.assertEqual((await self.post_and_die(body)).status_code, 200)
        (row,) = await self.rows()
        self.assertEqual((row["status"], row["channel"], row["connection_key"], row["provider_message_id"], row["payload_sha256"]),
                         ("received", "whatsapp", self.phone_id, "wamid.A", hashlib.sha256(body).hexdigest()))
        self.assertEqual(await self.messages(), [])
        self.publish.assert_not_awaited()

    async def test_the_recovery_job_processes_a_row_that_was_never_processed_and_erases_its_payload(self):
        await self.post_and_die(self.wa_body())
        self.assertEqual((await inbox.recover())["done"], 0)          # not stale yet: the fast path may still be on it
        await self.age()
        self.assertEqual((await inbox.recover())["done"], 1)
        (row,) = await self.rows()
        self.assertEqual((row["status"], row["payload"], row["sender_ref"]), ("done", None, None))
        self.assertEqual((len(await self.messages()), self.publish.await_count), (1, 1))

    # ── a redelivery never replies twice ─────────────────────────────────────
    async def test_a_platform_retry_returns_200_and_publishes_nothing_new(self):
        for _ in range(3):
            self.assertEqual((await self.post("/webhooks/whatsapp", self.wa_body())).status_code, 200)
        self.assertEqual((len(await self.rows()), len(await self.messages()), self.publish.await_count), (1, 1, 1))

    async def test_a_retry_while_the_first_copy_is_still_waiting_adds_nothing(self):
        await self.post_and_die(self.wa_body())
        self.assertEqual((await self.post("/webhooks/whatsapp", self.wa_body())).status_code, 200)
        self.publish.assert_not_awaited()
        await self.age()
        await inbox.recover()
        self.assertEqual(self.publish.await_count, 1)

    async def test_publish_failing_after_persist_is_retried_with_the_same_event_id(self):
        self.publish.side_effect = [RuntimeError("kafka down"), None]
        await self.post("/webhooks/whatsapp", self.wa_body())
        (row,) = await self.rows()
        self.assertEqual((row["status"], row["attempts"], row["last_error"]), ("received", 1, "RuntimeError"))
        await self.age()
        await inbox.recover()
        first, second = [c.kwargs["event"] for c in self.publish.await_args_list]
        self.assertEqual(first.event_id, second.event_id)
        self.assertEqual(((await self.rows())[0]["status"], len(await self.messages())), ("done", 1))

    async def test_a_row_left_in_processing_by_a_killed_process_is_taken_over(self):
        await self.post_and_die(self.wa_body())
        await self.sql("UPDATE inbound_events SET status='processing', attempts=1")
        await self.age()
        self.assertEqual((await inbox.recover())["done"], 1)
        self.assertEqual(self.publish.await_count, 1)

    async def test_two_workers_cannot_take_the_same_row(self):
        await self.post_and_die(self.wa_body())
        (row,) = await self.rows()
        self.assertEqual(await inbox.process(row["id"]), "done")
        self.assertIsNone(await inbox.process(row["id"]))
        self.assertIsNone(await inbox.process(row["id"], recovering=True))

    # ── dead letter, retention, outage ───────────────────────────────────────
    async def test_after_the_retry_limit_the_row_is_dead_lettered_and_counted_and_keeps_its_payload(self):
        self.publish.side_effect = RuntimeError("kafka down")
        with patch.object(get_settings(), "inbox_max_attempts", 3):
            await self.post("/webhooks/whatsapp", self.wa_body())
            for _ in range(2):
                await self.age()
                stats = await inbox.recover()
        (row,) = await self.rows()
        self.assertEqual((row["status"], row["attempts"], stats["dead_now"], stats["dead_total"]), ("dead", 3, 1, 1))
        self.assertIsNotNone(row["payload"])
        await self.age(400 * 86400)
        await inbox.recover()
        self.assertEqual(len(await self.rows()), 1)                    # never deleted automatically

    async def test_a_row_that_kills_the_process_every_time_is_dead_lettered(self):
        await self.post_and_die(self.wa_body())
        await self.sql("UPDATE inbound_events SET status='processing', attempts=8")
        await self.age(10_000_000)
        self.assertEqual((await inbox.recover())["dead_total"], 1)
        self.publish.assert_not_awaited()

    async def test_with_kafka_down_the_job_touches_no_row(self):
        await self.post_and_die(self.wa_body())
        await self.age()
        await inbox.recover(run=False)
        self.assertEqual([(r["status"], r["attempts"]) for r in await self.rows()], [("received", 0)])

    async def test_done_rows_are_purged_after_the_retention_period_only(self):
        await self.post("/webhooks/whatsapp", self.wa_body())
        await self.age(29 * 86400)
        self.assertEqual((await inbox.recover())["purged"], 0)
        await self.age(31 * 86400)
        self.assertEqual((await inbox.recover())["purged"], 1)
        self.assertEqual(await self.rows(), [])

    async def test_the_celery_task_reports_the_dead_letter_gauge(self):
        from src.celery_app import tasks

        @asynccontextmanager
        async def pipeline():
            yield True
        gauge = AsyncMock()
        await self.post_and_die(self.wa_body())
        await self.sql("UPDATE inbound_events SET status='dead'")
        with patch.object(tasks, "_inbound_pipeline", pipeline), patch("src.shared.observability.app_metrics.gauge", gauge), patch("src.shared.observability.app_metrics.stamp", AsyncMock()):
            await tasks._inbox_recovery_async()
        gauge.assert_awaited_once_with("inbox_dead_letters", 1)

    # ── cannot store -> 5xx, never 200 ───────────────────────────────────────
    async def test_a_failed_insert_answers_503_on_every_webhook(self):
        dm = json.dumps({"object": "page", "entry": [{"id": self.page_id, "messaging": [{"sender": {"id": "77"}, "recipient": {"id": self.page_id}, "message": {"mid": "m1", "text": "hi"}}]}]}).encode()
        update = json.dumps({"update_id": 1, "message": {"message_id": 7, "date": 1760000000, "chat": {"id": 5, "type": "private"}, "from": {"id": 5, "is_bot": False}, "text": "hi"}}).encode()
        sms = [CanonicalInboundEvent(tenant_id=self.T, channel=Channel.SMS, platform_message_id="sms:1", platform_conversation_id="+1", platform_user_id="+1", message_type=MessageType.TEXT, text_content="hi")]
        with patch.object(inbox, "_insert", AsyncMock(side_effect=OSError("database is down"))), patch.object(tg, "_load", AsyncMock(return_value=(self.T, "s"))):
            self.assertEqual((await self.post("/webhooks/whatsapp", self.wa_body())).status_code, 503)
            self.assertEqual((await self.post("/webhooks/meta", dm)).status_code, 503)
            self.assertEqual((await self.post(f"/webhooks/telegram/{uuid.uuid4()}", update, headers={"X-Telegram-Bot-Api-Secret-Token": "s"})).status_code, 503)
            with self.assertRaises(Exception) as cm:
                await inbound.accept_or_503(self.T, sms, "c", b"x")
            self.assertEqual(cm.exception.status_code, 503)
        self.publish.assert_not_awaited()

    async def test_a_failed_office_lookup_answers_503_not_a_silent_drop(self):
        @asynccontextmanager
        async def broken():
            raise OSError("database is down")
            yield  # pragma: no cover
        with patch.object(wa, "get_system_session", broken):
            self.assertEqual((await self.post("/webhooks/whatsapp", self.wa_body())).status_code, 503)

    async def test_an_unknown_number_is_acknowledged_and_stores_nothing(self):
        self.assertEqual((await self.post("/webhooks/whatsapp", self.wa_body(phone_id="nobody"))).status_code, 200)
        self.assertEqual(await self.rows(), [])

    async def test_a_bad_signature_stores_nothing(self):
        self.assertEqual((await self.post("/webhooks/whatsapp", self.wa_body(), secret="wrong")).status_code, 403)  # pragma: allowlist secret (a deliberately wrong test value)
        self.assertEqual(await self.rows(), [])

    async def test_a_nul_character_is_stored_without_it_instead_of_failing_for_ever(self):
        self.assertEqual((await self.post("/webhooks/whatsapp", self.wa_body(text="a\u0000b"))).status_code, 200)
        self.assertEqual([m["text_content"] for m in await self.messages()], ["ab"])

    # ── comments: the decision is taken once ─────────────────────────────────
    async def test_a_comment_whose_publish_failed_is_answered_on_retry_without_deciding_again(self):
        body = json.dumps({"object": "page", "entry": [{"id": self.page_id, "changes": [{"field": "feed", "value": {
            "item": "comment", "verb": "add", "comment_id": "1_2", "message": "price?", "from": {"id": "99", "name": "J"}}}]}]}).encode()
        decide = AsyncMock(return_value=comment_policy.Decision("public_reply", "ok"))
        self.publish.side_effect = [RuntimeError("kafka down"), None]
        with patch.object(comment_policy, "enabled", lambda: True), patch.object(comment_policy, "decide", decide), \
                patch.object(comment_actions, "handle_decision", AsyncMock(return_value=True)) as act:
            await self.post("/webhooks/meta", body)
            await self.age()
            await inbox.recover()
        self.assertEqual((decide.await_count, act.await_count, self.publish.await_count), (1, 1, 2))
        self.assertEqual((await self.rows())[0]["status"], "done")

    async def test_erasing_a_customer_removes_their_unprocessed_rows(self):
        await self.post_and_die(self.wa_body())
        async with inbox.get_system_session() as s:
            self.assertEqual(await inbox.forget_sender(s, self.T, {"966500001111"}), 1)
        self.assertEqual(await self.rows(), [])


class RouterDedupTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_republished_message_is_routed_once(self):
        from src.ai_workers.semantic_router.worker import SemanticRouterWorker
        from src.shared.kafka import consumer

        store = {}

        async def get_raw(key):
            return store.get(key)

        async def set_raw(key, value, **_):
            store[key] = value
        worker = SemanticRouterWorker()
        worker.process_message, worker._commit_offset = AsyncMock(), AsyncMock()
        value = json.dumps({"event_id": str(uuid.uuid4())}).encode()
        with patch.object(consumer.redis_mgr, "get_raw", get_raw), patch.object(consumer.redis_mgr, "set_raw", set_raw):
            for offset in (1, 2):
                await worker._handle_record(SimpleNamespace(value=value, key=b"k", topic="in", partition=0, offset=offset))
        self.assertEqual((worker.process_message.await_count, worker._commit_offset.await_count), (1, 2))


if __name__ == "__main__":
    unittest.main()
