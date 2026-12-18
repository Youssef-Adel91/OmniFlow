"""Outbound side of the flag-gated channels (TikTok, X, SMS) for the dispatcher: resolve the office's credential, send, name the health key. One place, so the dispatcher only has
three small branches. A channel that is not built in this build is simply absent from GENERIC."""
from __future__ import annotations

import uuid
from typing import Any

from src.shared.core.enums import Channel


def _tiktok():
    from src.channel_adapters.tiktok import service
    from src.channel_adapters.tiktok.adapter import TikTokAdapter

    async def send(tenant_id, creds, to, text):
        return await TikTokAdapter().send_text(creds, to, text)
    return service.outbound_token, send, "tiktok"


def _x():
    from src.channel_adapters.x import service

    async def send(tenant_id, creds, to, text):
        return await service.send(tenant_id, creds, to, text)
    return service.outbound_token, send, "x"


def _sms():
    from src.channel_adapters.sms import service

    return service.outbound_creds, service.send, "sms"


GENERIC: dict[Channel, Any] = {Channel.TIKTOK: _tiktok, Channel.X: _x, Channel.SMS: _sms}


def is_generic(channel: Channel) -> bool:
    return channel in GENERIC


def health_key(channel: Channel) -> str:
    return GENERIC[channel]()[2]


async def credentials(channel: Channel, tenant_id: uuid.UUID):
    return await GENERIC[channel]()[0](tenant_id)


async def send(channel: Channel, tenant_id: uuid.UUID, creds, to: str, text: str) -> str | None:
    return await GENERIC[channel]()[1](tenant_id, creds, to, text)
