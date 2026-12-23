"""POST /api/v1/webhooks/tiktok — TikTok Business Messaging events (UNVERIFIED shape, see adapter.py). One app = one webhook URL for all offices, so the signature (client secret, with
a replay window) is checked FIRST and the office is found from the business account id in the payload. Off unless FEATURE_TIKTOK_CHANNEL: a closed flag answers 404."""
from __future__ import annotations

import json
from typing import Any

import structlog
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request

from src.channel_adapters import inbound
from src.channel_adapters.tiktok import service
from src.channel_adapters.tiktok.adapter import TikTokAdapter
from src.shared.core.config import get_settings
from src.shared.services import inbox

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
    if not isinstance(payload, dict):
        return {"status": "ok"}
    c = payload.get("content") if isinstance(payload.get("content"), dict) else {}
    account = c.get("to_user_id") or payload.get("user_openid")             # UNVERIFIED field: the business account the message was sent to
    try:
        tenant_id = await service.tenant_for_account(str(account)) if account else None
    except Exception as exc:  # noqa: BLE001 - nothing stored yet: let TikTok retry
        logger.error("inbox_write_failed", exc_type=type(exc).__name__)
        raise HTTPException(status_code=503, detail="temporarily unavailable") from exc
    if tenant_id is None:
        logger.info("tiktok_event_for_unknown_account")
        return {"status": "ok"}
    try:
        events = adapter.parse(payload, tenant_id)
    except Exception as exc:  # noqa: BLE001
        logger.error("tiktok_parse_error", exc_type=type(exc).__name__)
        return {"status": "ok"}
    ids = await inbound.accept_or_503(tenant_id, events, str(account), raw)             # committed BEFORE the 200
    if ids:
        background.add_task(inbox.process_many, ids)
    return {"status": "ok"}
