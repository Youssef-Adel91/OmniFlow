"""POST /api/v1/webhooks/sms/{connection_id} — inbound SMS from the provider (form-encoded). The office's own auth token signs it, so the signature is checked against THAT office's token
(the connection id in the path only selects whose token). Off (404) unless FEATURE_SMS_CHANNEL. A bad signature answers 401 and nothing is stored."""
from __future__ import annotations

import uuid
from urllib.parse import parse_qsl

import structlog
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import Response

from src.channel_adapters import inbound
from src.channel_adapters.sms import service
from src.channel_adapters.sms.adapter import SmsAdapter
from src.shared.core.config import get_settings
from src.shared.services import inbox

logger = structlog.get_logger(__name__)
router = APIRouter(prefix="/webhooks/sms", tags=["SMS Webhook"])
_EMPTY_TWIML = '<?xml version="1.0" encoding="UTF-8"?><Response/>'


@router.post("/{connection_id}", summary="Inbound SMS webhook")
async def receive_sms(connection_id: uuid.UUID, request: Request, background: BackgroundTasks) -> Response:
    if not get_settings().feature_sms_channel:
        raise HTTPException(status_code=404, detail="not found")
    found = await service.connection_for_webhook(connection_id)
    raw = await request.body()
    if not found or not SmsAdapter(found[1], webhook_url=service.webhook_url(connection_id)).verify(dict(request.headers), raw):
        logger.warning("sms_webhook_rejected")
        raise HTTPException(status_code=401, detail="invalid signature")
    tenant_id = found[0]
    events = SmsAdapter().parse(dict(parse_qsl(raw.decode("utf-8", "replace"), keep_blank_values=True)), tenant_id)
    ids = await inbound.accept_or_503(tenant_id, events, str(connection_id), raw)          # committed BEFORE the 200
    if ids:
        background.add_task(inbox.process_many, ids)
    return Response(_EMPTY_TWIML, media_type="application/xml")
