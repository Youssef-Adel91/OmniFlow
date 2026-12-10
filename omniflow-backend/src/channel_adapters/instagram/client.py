"""
channel_adapters/instagram/client.py — Meta Graph API Async Sender

Sends outbound replies via the Meta Graph API (v19.0+) for:
  - Facebook Messenger (send to /me/messages)
  - Instagram Direct Messages (send to /me/messages with messaging_type)

The same endpoint handles both channels — the recipient ID determines routing.

Meta Graph API endpoint:
    POST https://graph.facebook.com/{version}/me/messages
         ?access_token={PAGE_ACCESS_TOKEN}

Rate limits (Meta, 2024):
    - 250 API calls per hour per page (standard access)
    - 200 messages per user per 24h (standard messaging)

References: Meta Messenger Platform docs, SRS §6 — Instagram/Facebook Adapter
"""
from __future__ import annotations

import asyncio
from typing import Any, Final
from dataclasses import dataclass

import httpx
import structlog
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
    before_sleep_log,
)

from src.shared.core.config import get_settings

logger = structlog.get_logger(__name__)
settings = get_settings()

# ── Meta Graph API constants ──────────────────────────────────────────────────
_GRAPH_BASE: Final[str] = "https://graph.facebook.com"
_API_VERSION: Final[str] = settings.meta_graph_api_version   # e.g. "v19.0"
_MESSAGES_PATH: Final[str] = "me/messages"
_TIMEOUT_SECONDS: Final[float] = 15.0
_MAX_RETRIES: Final[int] = 3
_RETRY_STATUSES: Final[frozenset[int]] = frozenset({429, 500, 502, 503, 504})


# Graph API error codes that mean "this access token no longer works": 190 = expired/invalid/revoked, 102 = session invalid,
# 463/467 = expired / invalid session (older sub-codes some endpoints still return).
TOKEN_ERROR_CODES: Final[frozenset[int]] = frozenset({190, 102, 463, 467})


# ── Typed exceptions ──────────────────────────────────────────────────────────

class MetaAPIError(Exception):
    """Base exception for Meta Graph API errors."""

    retryable = True

    def __init__(self, message: str, status_code: int = 0, error_code: int = 0, *, error_subcode: int = 0, error_type: str = "", fbtrace_id: str = "") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.error_subcode = error_subcode
        self.error_type = error_type
        self.fbtrace_id = fbtrace_id


class MetaRateLimitError(MetaAPIError):
    """429 Too Many Requests — back off and retry."""


class MetaAuthError(MetaAPIError):
    """401/403 or Graph error 190 — token expired or revoked. Do not retry."""
    retryable = False


class MetaInvalidRecipientError(MetaAPIError):
    """400 with invalid PSID/IGSID. Do not retry."""


# ── Send result ───────────────────────────────────────────────────────────────

@dataclass
class MetaSendResult:
    """Successful send response from Meta Graph API."""
    recipient_id: str    # PSID (Messenger) or IGSID (Instagram)
    message_id: str      # Platform message ID (mid.xxx)


# ── HTTP Client ───────────────────────────────────────────────────────────────

async def send_message(recipient_id: str, text: str, *, access_token: str | None = None) -> MetaSendResult:
    """
    Send a plain-text reply to a Messenger or Instagram DM thread.

    Args:
        recipient_id: The PSID (Facebook) or IGSID (Instagram) of the recipient.
        text:         The text message to send (max 2000 chars for Messenger,
                      1000 chars for Instagram DMs).
        access_token: The tenant's own Page access token. Real per-tenant
                      credentials must be resolved by the caller (see
                      outbound_dispatcher's `_resolve_instagram_credentials`)
                      -- falling back to the single global
                      `settings.meta_instagram_page_access_token` here would
                      mean one Page token serving every tenant in a
                      multi-tenant product. The global setting remains only
                      as a local-development convenience when omitted.

    Returns:
        MetaSendResult with the platform's message ID.

    Raises:
        MetaAuthError: If the PAGE_ACCESS_TOKEN is invalid / expired.
        MetaInvalidRecipientError: If the recipient_id is not valid.
        MetaAPIError: For any other non-retryable API error.

    Notes:
        - Retries 3× on transient 5xx / 429 errors with exponential backoff.
    """
    access_token = access_token or settings.meta_instagram_page_access_token
    url = f"{settings.graph_base_url}/{_API_VERSION}/{_MESSAGES_PATH}"
    payload: dict[str, Any] = {
        "messaging_type": "RESPONSE",
        "recipient": {"id": recipient_id},
        "message": {"text": text},
    }

    try:
        async for attempt in AsyncRetrying(
            stop=stop_after_attempt(_MAX_RETRIES),
            wait=wait_exponential(multiplier=1, min=1, max=10),
            retry=retry_if_exception_type(MetaRateLimitError),
            before_sleep=before_sleep_log(logger, "WARNING"),  # type: ignore[arg-type]
            reraise=True,
        ):
            with attempt:
                result = await _do_send(url, access_token, payload)
    except MetaRateLimitError:
        # Exhausted all retries — propagate
        raise

    return result


async def _do_send(
    url: str,
    access_token: str,
    payload: dict[str, Any],
) -> MetaSendResult:
    """Execute one HTTP POST to the Meta Graph API."""
    async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as client:
        resp = await client.post(
            url,
            params={"access_token": access_token},
            json=payload,
        )

    if resp.status_code == 200:
        data = resp.json()
        return MetaSendResult(
            recipient_id=data.get("recipient_id", ""),
            message_id=data.get("message_id", ""),
        )

    _raise_for_status(resp)
    # unreachable, but satisfies mypy
    raise MetaAPIError(f"Unexpected response: {resp.status_code}")


def _raise_for_status(resp: httpx.Response) -> None:
    """Map Meta error responses to typed exceptions (and log the Graph error: status, code, subcode, type, fbtrace_id; never the token)."""
    from src.channel_adapters.meta_errors import parse_graph_error

    err = parse_graph_error(resp)
    code, message = err.code, err.message
    extra = {"error_subcode": err.subcode, "error_type": err.type, "fbtrace_id": err.fbtrace_id}
    logger.error("meta_api_error", **err.log_fields())

    if resp.status_code == 429:
        raise MetaRateLimitError(message, status_code=429, error_code=code, **extra)
    # Meta reports an expired / revoked / invalid token as OAuthException code 190 (and 102 = session invalid) with HTTP 400, NOT 401:
    # without this branch it fell through to MetaInvalidRecipientError and the tenant was never told to reconnect.
    if resp.status_code in (401, 403) or code in TOKEN_ERROR_CODES or err.is_token_error():
        raise MetaAuthError(message, status_code=resp.status_code, error_code=code, **extra)
    if resp.status_code == 400:
        raise MetaInvalidRecipientError(message, status_code=400, error_code=code, **extra)

    raise MetaAPIError(message, status_code=resp.status_code, error_code=code, **extra)


async def send_comment_reply(comment_id: str, text: str, *, access_token: str | None = None) -> dict[str, Any]:
    """
    Reply to a public page/feed comment via Graph API.

    Args:
        comment_id: The comment's Graph API object ID (e.g. "123456_789012").
        text:       The reply text to post publicly under the comment.
        access_token: The tenant's own Page access token (see `send_message`).

    Returns:
        Raw JSON dict from Graph API (contains "id" of the new comment).
    """
    return await _post_comment_reply(f"{comment_id}/comments", text, access_token)


async def send_instagram_comment_reply(
    comment_id: str, text: str, *, access_token: str | None = None,
) -> dict[str, Any]:
    """
    Reply to a comment on an Instagram post/reel.

    Different endpoint from Facebook Page comments: the Instagram Graph API
    replies with POST /{ig-comment-id}/replies (requires
    instagram_manage_comments). It only accepts top-level comments, so the
    webhook router never queues replies for comments that have a parent_id.

    Returns:
        Raw JSON dict from Graph API (contains "id" of the new reply).
    """
    return await _post_comment_reply(f"{comment_id}/replies", text, access_token)


async def _post_comment_reply(path: str, text: str, access_token: str | None) -> dict[str, Any]:
    access_token = access_token or settings.meta_instagram_page_access_token
    url = f"{settings.graph_base_url}/{_API_VERSION}/{path}"

    async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as client:
        resp = await client.post(
            url,
            params={"access_token": access_token},
            json={"message": text},
        )

    if resp.status_code == 200:
        return resp.json()

    _raise_for_status(resp)
    return {}  # unreachable


async def send_private_reply(page_id: str, comment_id: str, text: str, *, access_token: str | None = None) -> dict[str, Any]:
    """
    Answer a Facebook/Instagram comment with a PRIVATE message (Messenger Platform "private replies"):
    POST /{page-id}/messages with recipient.comment_id. Meta allows one private reply per comment, within 7 days of the comment.

    Written from Meta's documentation; NOT exercised against live Meta from this repository.
    """
    access_token = access_token or settings.meta_instagram_page_access_token
    url = f"{settings.graph_base_url}/{_API_VERSION}/{page_id}/messages"
    async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as client:
        resp = await client.post(
            url,
            params={"access_token": access_token},
            json={"recipient": {"comment_id": comment_id}, "message": {"text": text}},
        )
    if resp.status_code == 200:
        return resp.json()
    _raise_for_status(resp)
    return {}  # unreachable


async def hide_comment(comment_id: str, *, platform: str, hidden: bool = True, access_token: str | None = None) -> dict[str, Any]:
    """
    Hide (or unhide) a comment under a post. The comment stays visible to its author and their friends, but not to the public.

      Facebook : POST /{comment-id}?is_hidden=true   (pages_manage_engagement)
      Instagram: POST /{ig-comment-id}?hide=true     (instagram_manage_comments)

    Written from Meta's documentation; NOT exercised against live Meta from this repository.
    """
    access_token = access_token or settings.meta_instagram_page_access_token
    param = "hide" if platform == "instagram" else "is_hidden"
    url = f"{settings.graph_base_url}/{_API_VERSION}/{comment_id}"
    async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as client:
        resp = await client.post(url, params={"access_token": access_token, param: "true" if hidden else "false"})
    if resp.status_code == 200:
        return resp.json()
    _raise_for_status(resp)
    return {}  # unreachable
