"""
TikTok Business Messaging adapter. **Everything about the Business Messaging API below is UNVERIFIED** (TikTok's own docs could not be opened when this was written;
docs/channel-feasibility.md): the webhook payload shape and the send endpoint are best-effort and isolated here + in `settings.tiktok_api_base`, so correcting them after the
owner gets access is a one-file change. What IS standard: the webhook signature header `TikTok-Signature: t=<unix>,s=<hex hmac-sha256 of "t.body" keyed with the client secret>`
(checked in constant time with a 5 minute replay window) and the OAuth 2.0 login. TikTok only lets a business reply AFTER the user wrote first.
Never log the access token or the request URL. Mock-tested only.
"""
from __future__ import annotations

import hashlib
import hmac
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Mapping

import httpx
import structlog

from src.channel_adapters.base import ChannelSendError
from src.shared.core.config import get_settings
from src.shared.core.enums import Channel, MessageType
from src.shared.events.canonical import CanonicalInboundEvent

logger = structlog.get_logger(__name__)
SIGNATURE_HEADER = "tiktok-signature"
REPLAY_WINDOW_S = 300
_TEXT_LIMIT = 1000


class TikTokAdapter:
    name = "tiktok"

    def __init__(self, client_secret: str | None = None, *, webhook_secret: str | None = None, now=time.time) -> None:
        self._secret, self._now = (client_secret or webhook_secret or "").encode(), now

    def verify(self, headers: Mapping[str, str], raw_body: bytes) -> bool:
        if not self._secret:
            return False                                           # not configured: nothing is trusted
        raw = {k.lower(): v for k, v in headers.items()}.get(SIGNATURE_HEADER, "")
        parts = dict(p.split("=", 1) for p in raw.split(",") if "=" in p)
        try:
            t = int(parts.get("t", ""))
        except ValueError:
            return False
        if abs(self._now() - t) > REPLAY_WINDOW_S:
            return False                                           # replay protection
        want = hmac.new(self._secret, f"{t}.".encode() + raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(want, parts.get("s", ""))

    def parse(self, payload: dict[str, Any], tenant_id: uuid.UUID) -> list[CanonicalInboundEvent]:
        """UNVERIFIED shape: {"event": "...message...", "content": {"conversation_id", "message_id", "from_user_id", "text", "create_time"}}. Anything else -> []."""
        ev = str(payload.get("event", "")).lower() if isinstance(payload, dict) else ""
        if "msg" not in ev and "message" not in ev:
            return []
        c = payload.get("content") if isinstance(payload.get("content"), dict) else {}
        sender, mid, text = c.get("from_user_id"), c.get("message_id"), c.get("text")
        if not sender or not mid or not isinstance(text, str) or not text.strip() or c.get("from_self"):
            return []
        ts = datetime.fromtimestamp(c["create_time"], tz=timezone.utc) if isinstance(c.get("create_time"), (int, float)) else datetime.now(tz=timezone.utc)
        return [CanonicalInboundEvent(tenant_id=tenant_id, channel=Channel.TIKTOK, platform_message_id=f"tt:{sender}:{mid}", platform_conversation_id=str(c.get("conversation_id") or sender),
                                      platform_user_id=str(sender), event_timestamp=ts, message_type=MessageType.TEXT, text_content=text)]

    async def send_text(self, token: str, to: str, text: str, *, client: httpx.AsyncClient | None = None) -> str | None:
        own, net = client is None, False
        client = client or httpx.AsyncClient(timeout=15.0)
        try:
            r = await client.post(f"{get_settings().tiktok_api_base.rstrip('/')}/open_api/v1.3/business/message/send/",       # UNVERIFIED path
                                  json={"recipient": to, "message_type": "TEXT", "text": text[:_TEXT_LIMIT]}, headers={"Access-Token": token})
        except httpx.HTTPError:
            net = True
        finally:
            if own:
                await client.aclose()
        if net:
            raise ChannelSendError("tiktok: network error", retryable=True)
        try:
            body = r.json()
        except ValueError:
            body = {}
        if r.status_code == 200 and body.get("code", 0) in (0, "0", None):
            return f"tt:{to}:{(body.get('data') or {}).get('message_id', '')}"
        logger.warning("tiktok_send_failed", status=r.status_code, code=body.get("code"))
        raise ChannelSendError(f"tiktok: {str(body.get('message') or r.status_code)[:200]}", auth=r.status_code in (401, 403), retryable=r.status_code == 429 or r.status_code >= 500)
