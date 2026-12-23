"""The flag-gated channels (TikTok webhook, X poll, SMS webhook): `accept` stores their normalised events durably, `ingest` persists + publishes them.
One error-isolated loop, so a bad event never stops the next one."""
from __future__ import annotations

import uuid

import structlog
from fastapi import HTTPException

from src.shared.core.config import get_settings
from src.shared.db.persistence import persist_inbound_message
from src.shared.events.canonical import CanonicalInboundEvent
from src.shared.kafka.producer import kafka_producer
from src.shared.services import inbox

logger = structlog.get_logger(__name__)


async def accept(tenant_id: uuid.UUID, events: list[CanonicalInboundEvent], connection_key: str, raw: bytes | None = None) -> list[uuid.UUID]:
    """Durable write only. Returns the ids of the new inbox rows; raises when they could not be committed."""
    return await inbox.accept([inbox.Item(tenant_id, str(e.channel), connection_key, e.platform_message_id, "canonical", e.model_dump(mode="json"), raw, e.platform_user_id) for e in events])


async def accept_or_503(tenant_id: uuid.UUID, events: list[CanonicalInboundEvent], connection_key: str, raw: bytes) -> list[uuid.UUID]:
    """For a webhook: no durable copy, no 200."""
    try:
        return await accept(tenant_id, events, connection_key, raw)
    except Exception as exc:  # noqa: BLE001
        logger.error("inbox_write_failed", exc_type=type(exc).__name__)
        raise HTTPException(status_code=503, detail="temporarily unavailable") from exc


async def replay(payload: dict) -> None:
    event = CanonicalInboundEvent.model_validate(payload)
    await ingest(event.tenant_id, [event], str(event.channel))


async def ingest(tenant_id: uuid.UUID, events: list[CanonicalInboundEvent], label: str) -> int:
    """Returns how many NEW messages were stored (a duplicate platform id is skipped by persist_inbound_message)."""
    n = 0
    for event in events:
        try:
            conversation_id, message_id, _ = await persist_inbound_message(
                tenant_id=tenant_id, customer_phone=event.platform_user_id, customer_display_name=None, channel=event.channel, platform_conversation_id=event.platform_conversation_id,
                platform_message_id=event.platform_message_id, message_type=event.message_type, text_content=event.text_content)
            if message_id == uuid.UUID(int=0) and not inbox.is_retry():
                continue
            event = inbox.stamp(event)
            await kafka_producer.publish(topic=get_settings().kafka_topic_messages_incoming, event=event, key=CanonicalInboundEvent.kafka_key(tenant_id, event.platform_user_id),
                                         headers={"channel": event.channel, "tenant_id": str(tenant_id), "event_version": event.event_version, "conversation_id": str(conversation_id) if conversation_id else ""})
            n += 1
        except Exception as exc:  # noqa: BLE001
            inbox.failed(exc)
            logger.error(f"{label}_message_processing_error", exc_type=type(exc).__name__)
    return n
