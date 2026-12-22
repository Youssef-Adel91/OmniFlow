"""
POST /api/v1/webhooks/telegram/{connection_id} — Telegram Bot API updates.

Same pipeline as WhatsApp: authenticate (secret header, constant time, fail closed) → normalise → inbox (committed) → 200 → persist → Kafka. Tenant resolution: the opaque connection id in the URL
selects the office's stored secret; the URL alone proves nothing (the header must match). Telegram retries any non-2xx: after authentication the only non-200 is 503 when the message could not be stored.
Private-chat text, voice notes and photos are stored and published; a voice/photo is kept as a reference `tgfile:<file_id>` (like WhatsApp's `waid:`), never downloaded here (see media.py).
Video/document updates are acknowledged and logged but not processed.
"""
from __future__ import annotations

import json
import uuid
from typing import Any

import structlog
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from sqlalchemy import select

from src.channel_adapters.telegram.adapter import TelegramAdapter
from src.shared.core.config import get_settings
from src.shared.core.enums import Channel, MessageType
from src.shared.db.models import TelegramConnection
from src.shared.db.persistence import persist_inbound_message
from src.shared.db.session import get_system_session
from src.shared.events.canonical import CanonicalInboundEvent
from src.shared.kafka.producer import kafka_producer
from src.shared.security.crypto import decrypt_secret
from src.shared.services import inbox

logger = structlog.get_logger(__name__)
router = APIRouter(prefix="/webhooks/telegram", tags=["Telegram Webhook"])
_SUPPORTED = (MessageType.TEXT, MessageType.AUDIO, MessageType.IMAGE)


async def _load(connection_id: uuid.UUID) -> tuple[uuid.UUID, str] | None:
    async with get_system_session() as session:
        row = await session.scalar(select(TelegramConnection).where(TelegramConnection.connection_id == connection_id))
        if row is None:
            return None
        return row.tenant_id, decrypt_secret(row.webhook_secret_enc) or ""


@router.post("/{connection_id}", summary="Telegram bot webhook")
async def receive_telegram_update(connection_id: uuid.UUID, request: Request, background: BackgroundTasks) -> dict[str, str]:
    found = await _load(connection_id)
    if found is None:
        raise HTTPException(status_code=404, detail="not found")
    tenant_id, secret = found
    adapter = TelegramAdapter(secret)
    raw = await request.body()
    if not adapter.verify(dict(request.headers), raw):
        logger.warning("telegram_webhook_rejected", connection_id=str(connection_id))
        raise HTTPException(status_code=401, detail="invalid secret token")
    try:
        payload: Any = json.loads(raw)
    except json.JSONDecodeError:
        return {"status": "ok"}
    if not isinstance(payload, dict):
        return {"status": "ok"}
    try:
        events = adapter.parse(payload, tenant_id)
    except Exception as exc:  # noqa: BLE001 — never let a weird update make Telegram retry forever
        logger.error("telegram_parse_error", exc_type=type(exc).__name__)
        return {"status": "ok"}
    items = [inbox.Item(tenant_id, str(Channel.TELEGRAM.value), str(connection_id), e.platform_message_id, "telegram", payload, raw, e.platform_user_id)
             for e in events if e.message_type in _SUPPORTED]
    for event in events:
        if event.message_type not in _SUPPORTED:
            logger.info("telegram_media_not_supported", message_type=str(event.message_type))
    try:
        ids = await inbox.accept(items)                                  # committed BEFORE the 200; Telegram retries a 503
    except Exception as exc:  # noqa: BLE001
        logger.error("inbox_write_failed", exc_type=type(exc).__name__)
        raise HTTPException(status_code=503, detail="temporarily unavailable") from exc
    if ids:
        background.add_task(inbox.process_many, ids)
    return {"status": "ok"}


async def replay(payload: dict[str, Any]) -> None:
    await _process(TelegramAdapter(""), payload, inbox.current().tenant_id)        # the secret is only used to verify, already done


async def _process(adapter: TelegramAdapter, payload: dict[str, Any], tenant_id: uuid.UUID) -> None:
    events = adapter.parse(payload, tenant_id)
    for event in events:
        try:
            if event.message_type not in _SUPPORTED:
                continue
            conversation_id, message_id, _new = await persist_inbound_message(
                tenant_id=tenant_id, customer_phone=event.platform_user_id, customer_display_name=event.customer_display_name, channel=event.channel,
                platform_conversation_id=event.platform_conversation_id, platform_message_id=event.platform_message_id,
                message_type=event.message_type, text_content=event.text_content, s3_media_url=event.media_url)
            if message_id == uuid.UUID(int=0) and not inbox.is_retry():
                logger.info("telegram_duplicate_delivery_skipped", platform_message_id=event.platform_message_id)
                continue
            event = inbox.stamp(event)
            await kafka_producer.publish(
                topic=get_settings().kafka_topic_messages_incoming, event=event, key=CanonicalInboundEvent.kafka_key(tenant_id, event.platform_user_id),
                headers={"channel": Channel.TELEGRAM, "tenant_id": str(tenant_id), "event_version": event.event_version, "conversation_id": str(conversation_id) if conversation_id else ""})
            logger.info("telegram_message_published", event_id=str(event.event_id), conversation_id=str(conversation_id))
        except Exception as exc:  # noqa: BLE001
            inbox.failed(exc)
            logger.error("telegram_message_processing_error", exc_type=type(exc).__name__)
