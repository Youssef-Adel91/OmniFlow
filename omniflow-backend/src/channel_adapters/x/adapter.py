"""
X (Twitter) DMs. POLLED (X's push API is an enterprise product), so `verify` is always False: there is no webhook. Confirmed from X's docs: send = `POST /2/dm_conversations/with/:participant_id/messages`
(JSON {"text"}, Bearer user token, scope dm.write), read = `GET /2/dm_events` (scope dm.read), `GET /2/users/me`. NOT confirmed: the OAuth 2.0 token endpoint URL + `offline.access` (service.py), the
exact price per call (settings, placeholders), and whether a given recipient may be DMed (X only lets an account DM users who allow it: a 403 is a permanent per-recipient refusal, not a bad token).
Comments / mentions are NOT built. Never log the token or the request URL. Mock-tested only.
"""
from __future__ import annotations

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
_TEXT_LIMIT = 10000
_FIELDS = "id,event_type,text,sender_id,dm_conversation_id,created_at"


class XAuthError(Exception):
    """The platform refused the token (401)."""


def _ts(s: Any) -> datetime:
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return datetime.now(tz=timezone.utc)


class XAdapter:
    name = "x"

    def __init__(self, webhook_secret: str | None = None) -> None:
        pass

    def verify(self, headers: Mapping[str, str], raw_body: bytes) -> bool:
        return False                                              # polled: nothing is ever accepted from the outside

    def parse(self, payload: dict[str, Any], tenant_id: uuid.UUID, own_id: str = "") -> list[CanonicalInboundEvent]:
        """One `dm_events` response ({"data": [...]}) -> events, oldest first. Own messages and non-text events are dropped."""
        out: list[CanonicalInboundEvent] = []
        for e in (payload.get("data") or []) if isinstance(payload, dict) else []:
            if not isinstance(e, dict) or e.get("event_type") != "MessageCreate":
                continue
            sender, text, eid = e.get("sender_id"), e.get("text"), e.get("id")
            if not sender or not eid or str(sender) == own_id or not isinstance(text, str) or not text.strip():
                continue
            out.append(CanonicalInboundEvent(tenant_id=tenant_id, channel=Channel.X, platform_message_id=f"x:{eid}", platform_conversation_id=str(e.get("dm_conversation_id") or sender),
                                             platform_user_id=str(sender), event_timestamp=_ts(e.get("created_at")), message_type=MessageType.TEXT, text_content=text))
        out.reverse()                                             # X lists newest first
        return out

    async def _call(self, method: str, path: str, token: str, *, client: httpx.AsyncClient | None, **kw) -> httpx.Response:
        own, net = client is None, False
        client = client or httpx.AsyncClient(timeout=15.0)
        try:
            r = await client.request(method, f"{get_settings().x_api_base.rstrip('/')}{path}", headers={"Authorization": f"Bearer {token}"}, **kw)
        except httpx.HTTPError:
            net = True
        finally:
            if own:
                await client.aclose()
        if net:
            raise ChannelSendError("x: network error", retryable=True)       # raised outside the except: no URL in __context__
        return r

    async def me(self, token: str, *, client: httpx.AsyncClient | None = None) -> tuple[str, str | None]:
        r = await self._call("GET", "/2/users/me", token, client=client)
        body = r.json() if r.status_code == 200 else {}
        d = body.get("data") or {}
        if not d.get("id"):
            raise ChannelSendError(f"x: users/me {r.status_code}", auth=r.status_code in (401, 403))
        return str(d["id"]), d.get("username")

    async def fetch_dms(self, token: str, *, client: httpx.AsyncClient | None = None) -> dict[str, Any]:
        """The newest 50 DM events (ponytail: one page per poll; more than 50 between two polls loses the oldest. Upgrade: follow meta.next_token while ids > watermark)."""
        r = await self._call("GET", "/2/dm_events", token, client=client, params={"max_results": 50, "event_types": "MessageCreate", "dm_event.fields": _FIELDS})
        if r.status_code == 401:
            raise XAuthError()
        if r.status_code != 200:
            raise ChannelSendError(f"x: dm_events {r.status_code}", retryable=r.status_code == 429 or r.status_code >= 500)
        return r.json()

    async def send_text(self, token: str, to: str, text: str, *, client: httpx.AsyncClient | None = None) -> str | None:
        r = await self._call("POST", f"/2/dm_conversations/with/{to}/messages", token, client=client, json={"text": text[:_TEXT_LIMIT]})
        if r.status_code in (200, 201):
            return f"x:{(r.json().get('data') or {}).get('dm_event_id', '')}"
        logger.warning("x_send_failed", status=r.status_code)
        raise ChannelSendError(f"x: send refused ({r.status_code})", auth=r.status_code == 401, retryable=r.status_code == 429 or r.status_code >= 500)
