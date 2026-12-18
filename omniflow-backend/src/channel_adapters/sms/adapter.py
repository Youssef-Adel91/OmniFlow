"""
SMS through a Twilio-style provider API. Verified from Twilio's public documentation (not exercised against a real account): the webhook signature `X-Twilio-Signature` =
base64(HMAC-SHA1(auth_token, full URL + every POST field name+value sorted by name)); sending = `POST /2010-04-01/Accounts/{sid}/Messages.json` (form To/From/Body, HTTP Basic sid:token);
account check = `GET /2010-04-01/Accounts/{sid}.json`. NOT verified: the Saudi sender-ID rules and the real per-message price (settings, placeholder). The provider sends no timestamp, so there is no
replay window: a replayed webhook is harmless because the message id (MessageSid) is stored once. Comments do not exist on SMS. Never log the token or the request URL. Mock-tested only.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import uuid
from typing import Any, Mapping
from urllib.parse import parse_qsl

import httpx
import structlog

from src.channel_adapters.base import ChannelSendError
from src.shared.core.config import get_settings
from src.shared.core.enums import Channel, MessageType
from src.shared.events.canonical import CanonicalInboundEvent

logger = structlog.get_logger(__name__)
_TEXT_LIMIT = 1600                       # the provider's maximum
_PERMANENT = {"21211", "21614", "21610", "21408", "21612", "21608"}      # bad / unreachable / unsubscribed recipient, region not enabled: this message can never be sent


def signature(token: str, url: str, params: Mapping[str, str]) -> str:
    data = url + "".join(k + params[k] for k in sorted(params))
    return base64.b64encode(hmac.new(token.encode(), data.encode(), hashlib.sha1).digest()).decode()


class SmsAdapter:
    name = "sms"

    def __init__(self, webhook_secret: str | None = None, *, webhook_url: str = "") -> None:
        self._token, self._url = webhook_secret or "", webhook_url

    def verify(self, headers: Mapping[str, str], raw_body: bytes) -> bool:
        if not self._token or not self._url:
            return False                                           # not configured: nothing is trusted
        got = {k.lower(): v for k, v in headers.items()}.get("x-twilio-signature", "")
        try:
            params = dict(parse_qsl(raw_body.decode("utf-8"), keep_blank_values=True))
        except UnicodeDecodeError:
            return False
        return bool(got) and hmac.compare_digest(signature(self._token, self._url, params), got)

    def parse(self, payload: dict[str, Any], tenant_id: uuid.UUID) -> list[CanonicalInboundEvent]:
        sender, sid, body = payload.get("From"), payload.get("MessageSid") or payload.get("SmsSid"), payload.get("Body")
        if not sender or not sid or not isinstance(body, str) or not body.strip():
            return []
        return [CanonicalInboundEvent(tenant_id=tenant_id, channel=Channel.SMS, platform_message_id=f"sms:{sid}", platform_conversation_id=str(sender), platform_user_id=str(sender),
                                      message_type=MessageType.TEXT, text_content=body)]

    async def _call(self, method: str, path: str, sid: str, token: str, *, client: httpx.AsyncClient | None, **kw) -> httpx.Response:
        own, net = client is None, False
        client = client or httpx.AsyncClient(timeout=15.0)
        try:
            r = await client.request(method, f"{get_settings().sms_api_base.rstrip('/')}/2010-04-01/Accounts/{sid}{path}", auth=(sid, token), **kw)
        except httpx.HTTPError:
            net = True
        finally:
            if own:
                await client.aclose()
        if net:
            raise ChannelSendError("sms: network error", retryable=True)       # outside the except: no URL / credentials in __context__
        return r

    async def check(self, sid: str, token: str, *, client: httpx.AsyncClient | None = None) -> str | None:
        """The provider account's friendly name when the credentials work; raises ChannelSendError(auth=True) when they do not."""
        r = await self._call("GET", ".json", sid, token, client=client)
        if r.status_code != 200:
            raise ChannelSendError(f"sms: account check {r.status_code}", auth=r.status_code in (401, 403), retryable=r.status_code == 429 or r.status_code >= 500)
        return (r.json() or {}).get("friendly_name")

    async def send_text(self, token: str, to: str, text: str, *, client: httpx.AsyncClient | None = None) -> str | None:
        """`token` is the (account sid, auth token, sender) triple the dispatcher resolved. An empty sender cannot send: a clear refusal, not a provider error."""
        sid, auth, sender = token
        if not sender:
            raise ChannelSendError("sms: لم يُضبط اسم المرسل بعد، أضفه من إعدادات القناة.")
        r = await self._call("POST", "/Messages.json", sid, auth, client=client, data={"To": to, "From": sender, "Body": text[:_TEXT_LIMIT]})
        if r.status_code in (200, 201):
            return f"sms:{(r.json() or {}).get('sid', '')}"
        try:
            code = str((r.json() or {}).get("code", ""))
        except ValueError:
            code = ""
        logger.warning("sms_send_failed", status=r.status_code, code=code)
        if code in _PERMANENT:
            raise ChannelSendError(f"sms: recipient refused ({code})")
        raise ChannelSendError(f"sms: send refused ({r.status_code})", auth=r.status_code in (401, 403) or code == "20003", retryable=r.status_code == 429 or r.status_code >= 500)
