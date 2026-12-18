"""Persist + publish the canonical events of a flag-gated channel (TikTok webhook, X poll, SMS webhook). One error-isolated loop, so a bad event never stops the next one."""
from __future__ import annotations

import uuid

import structlog

from src.shared.core.config import get_settings
from src.shared.db.persistence import persist_inbound_message
from src.shared.events.canonical import CanonicalInboundEvent
from src.shared.kafka.producer import kafka_producer

logger = structlog.get_logger(__name__)


async def ingest(tenant_id: uuid.UUID, events: list[CanonicalInboundEvent], label: str) -> int:
    """Returns how many NEW messages were stored (a duplicate platform id is skipped by persist_inbound_message)."""
    n = 0
    for event in events:
        try:
            conversation_id, message_id, _ = await persist_inbound_message(
                tenant_id=tenant_id, customer_phone=event.platform_user_id, customer_display_name=None, channel=event.channel, platform_conversation_id=event.platform_conversation_id,
                platform_message_id=event.platform_message_id, message_type=event.message_type, text_content=event.text_content)
            if message_id == uuid.UUID(int=0):
                continue
            await kafka_producer.publish(topic=get_settings().kafka_topic_messages_incoming, event=event, key=CanonicalInboundEvent.kafka_key(tenant_id, event.platform_user_id),
                                         headers={"channel": event.channel, "tenant_id": str(tenant_id), "event_version": event.event_version, "conversation_id": str(conversation_id) if conversation_id else ""})
            n += 1
        except Exception as exc:  # noqa: BLE001
            logger.error(f"{label}_message_processing_error", exc_type=type(exc).__name__)
    return n
