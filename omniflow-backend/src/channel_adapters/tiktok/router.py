"""POST /api/v1/webhooks/tiktok — TikTok Business Messaging events (UNVERIFIED shape, see adapter.py). One app = one webhook URL for all offices, so the signature (client secret, with
a replay window) is checked FIRST and the office is found from the business account id in the payload. Off unless FEATURE_TIKTOK_CHANNEL: a closed flag answers 404."""
from __future__ import annotations

import json
import uuid
from typing import Any

import structlog
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request

from src.channel_adapters.tiktok import service
from src.channel_adapters.tiktok.adapter import TikTokAdapter
from src.shared.core.config import get_settings
from src.shared.core.enums import Channel
from src.shared.db.persistence import persist_inbound_message
from src.shared.events.canonical import CanonicalInboundEvent
from src.shared.kafka.producer import kafka_producer

logger = structlog.get_logger(__name__)
router = APIRouter(prefix="/webhooks/tiktok", tags=["TikTok Webhook"])


@router.post("", summary="TikTok Business Messaging webhook")
async def receive_tiktok_event(request: Request, background: BackgroundTasks) -> dict[str, str]:
    cfg = get_settings()
    if not (cfg.feature_tiktok_channel and cfg.tiktok_client_secret):
        raise HTTPException(status_code=404, detail="not found")
    raw = await request.body()
    adapter = TikTokAdapter(cfg.tiktok_client_secret)
    if not adapter.verify(dict(request.headers), raw):
        logger.warning("tiktok_webhook_rejected")
        raise HTTPException(status_code=401, detail="invalid signature")
    try:
        payload: Any = json.loads(raw)
    except json.JSONDecodeError:
        return {"status": "ok"}
    if isinstance(payload, dict):
        background.add_task(_process, adapter, payload)
    return {"status": "ok"}


async def _process(adapter: TikTokAdapter, payload: dict[str, Any]) -> None:
    c = payload.get("content") if isinstance(payload.get("content"), dict) else {}
    account = c.get("to_user_id") or payload.get("user_openid")             # UNVERIFIED field: the business account the message was sent to
    tenant_id = await service.tenant_for_account(str(account)) if account else None
    if tenant_id is None:
        logger.info("tiktok_event_for_unknown_account")
        return
    try:
        events = adapter.parse(payload, tenant_id)
    except Exception as exc:  # noqa: BLE001
        logger.error("tiktok_parse_error", exc_type=type(exc).__name__)
        return
    for event in events:
        try:
            conversation_id, message_id, _ = await persist_inbound_message(
                tenant_id=tenant_id, customer_phone=event.platform_user_id, customer_display_name=None, channel=event.channel, platform_conversation_id=event.platform_conversation_id,
                platform_message_id=event.platform_message_id, message_type=event.message_type, text_content=event.text_content)
            if message_id == uuid.UUID(int=0):
                continue
            await kafka_producer.publish(topic=get_settings().kafka_topic_messages_incoming, event=event, key=CanonicalInboundEvent.kafka_key(tenant_id, event.platform_user_id),
                                         headers={"channel": Channel.TIKTOK, "tenant_id": str(tenant_id), "event_version": event.event_version, "conversation_id": str(conversation_id) if conversation_id else ""})
        except Exception as exc:  # noqa: BLE001
            logger.error("tiktok_message_processing_error", exc_type=type(exc).__name__)
