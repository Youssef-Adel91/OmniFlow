"""
The contract every channel adapter follows (docs/channels.md). WhatsApp / Instagram / Messenger predate it and implement the same three duties inside their routers;
new channels (Telegram) implement this Protocol so that the router, the dispatcher and the tests treat them uniformly:

    verify(headers, raw_body)      -> bool                         authenticate the webhook BEFORE parsing anything (constant-time compare)
    parse(payload, tenant_id)      -> list[CanonicalInboundEvent]  zero or more events; never raises on a payload it does not understand (returns [])
    send_text(token, to, text)     -> str | None                   the platform message id; raises ChannelSendError on a permanent failure

Optional capabilities are separate Protocols below (SupportsMedia, SupportsButtons, SupportsComments): an adapter implements only what its platform offers and
declares it in `registry.py` (`capabilities`). A test fails when a declared capability has no method, or a required method is missing.
Recipe for a new platform: docs/channels-adding-a-platform.md.
"""
from __future__ import annotations

import uuid
from typing import Any, Mapping, Protocol, runtime_checkable

from src.shared.events.canonical import CanonicalInboundEvent


class ChannelSendError(Exception):
    """A send the platform refused for good (bad token, blocked bot, unknown chat) — the caller marks the message FAILED instead of retrying."""

    def __init__(self, message: str, *, auth: bool = False, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable   # True: the platform said "try again" (429 / 5xx) — the dispatcher lets the Kafka consumer retry instead of failing the message
        self.auth = auth          # True: the credential is dead → the channel needs reconnecting (feeds channel_health)


@runtime_checkable
class ChannelAdapter(Protocol):
    name: str

    def verify(self, headers: Mapping[str, str], raw_body: bytes) -> bool: ...

    def parse(self, payload: dict[str, Any], tenant_id: uuid.UUID) -> list[CanonicalInboundEvent]: ...

    async def send_text(self, token: str, to: str, text: str) -> str | None: ...


# ── optional capabilities (declare them in registry.py; tests/test_channel_registry.py checks the declaration matches the methods) ──────────────────────────────

@runtime_checkable
class SupportsMedia(Protocol):
    async def send_media(self, token: str, to: str, media_url: str, *, caption: str | None = None, mime_type: str | None = None) -> str | None: ...


@runtime_checkable
class SupportsButtons(Protocol):
    async def send_buttons(self, token: str, to: str, text: str, buttons: list[dict[str, str]]) -> str | None: ...


@runtime_checkable
class SupportsComments(Protocol):
    async def reply_to_comment(self, token: str, comment_id: str, text: str) -> str | None: ...


@runtime_checkable
class SupportsPrivateReply(Protocol):
    """DM the author of a comment (Meta: one Private Reply per comment inside a short window). Returns the DM's platform id."""
    async def send_private_reply(self, token: str, comment_id: str, text: str) -> str | None: ...


@runtime_checkable
class SupportsHideComment(Protocol):
    async def hide_comment(self, token: str, comment_id: str) -> None: ...


@runtime_checkable
class SupportsDeleteComment(Protocol):
    async def delete_comment(self, token: str, comment_id: str) -> None: ...
