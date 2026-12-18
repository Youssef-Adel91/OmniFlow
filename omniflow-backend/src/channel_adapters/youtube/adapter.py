"""
YouTube comments adapter (Data API v3). Comments only: YouTube has no DMs, so there is no inbound conversation and no webhook: new comments are POLLED
(`poller.py`) and answered in public through the shared CommentHandler (same "no price in a public comment" rule as Instagram / Facebook).

Quota (default 10,000 units/day per Google project, reset midnight Pacific; source: developers.google.com/youtube/v3/determine_quota_cost, localized copies, unverified in English):
commentThreads.list ~1 unit, comments.insert / setModerationStatus ~50. `QuotaGuard` refuses a call that would pass the daily budget instead of letting Google answer 403.
Never log the access token or the request URL. Mock-tested only: NOT tried against the real YouTube API.
"""
from __future__ import annotations

import uuid
from typing import Any, Mapping

import httpx
import structlog

from src.channel_adapters.base import ChannelSendError
from src.channel_adapters.comments import CommentCaps

logger = structlog.get_logger(__name__)

_API = "https://www.googleapis.com/youtube/v3"
COST_LIST, COST_WRITE = 1, 50                      # quota units
YOUTUBE_COMMENTS = CommentCaps(receives=True, replies_public=True, hides=True, max_public_len=10000)


class QuotaExhausted(Exception):
    """The project's daily YouTube quota is spent (ours or Google's 403 quotaExceeded). Retry after the reset, never in a loop."""


class CommentsDisabled(Exception):
    """The video has comments turned off: skip it."""


class YouTubeAdapter:
    name = "youtube"

    def __init__(self, *, client: httpx.AsyncClient | None = None, **_ignored) -> None:      # extra kwargs: the registry builds every adapter the same way
        self._client = client

    # no webhook and no DMs: the contract methods exist but are inert (comments arrive through the poller)
    def verify(self, headers: Mapping[str, str], raw_body: bytes) -> bool:
        return False

    def parse(self, payload: dict[str, Any], tenant_id: uuid.UUID) -> list:
        return []

    async def send_text(self, token: str, to: str, text: str) -> str | None:
        raise ChannelSendError("youtube has no direct messages")

    # ── comments ─────────────────────────────────────────────────────────────────────────────────────────────
    async def list_threads(self, token: str, channel_id: str, *, page_token: str | None = None, max_results: int = 50) -> dict[str, Any]:
        params = {"part": "snippet", "allThreadsRelatedToChannelId": channel_id, "order": "time", "maxResults": max_results}
        if page_token:
            params["pageToken"] = page_token
        return await self._call("GET", "commentThreads", token, params=params)

    async def reply_to_comment(self, token: str, comment_id: str, text: str) -> str | None:
        body = {"snippet": {"parentId": comment_id, "textOriginal": text[:10000]}}
        res = await self._call("POST", "comments", token, params={"part": "snippet"}, json=body)
        return res.get("id")

    async def hide_comment(self, token: str, comment_id: str) -> None:
        """YouTube's 'hide' = reject (removed from the public thread; the channel owner can still see it in YouTube Studio)."""
        await self._call("POST", "comments/setModerationStatus", token, params={"id": comment_id, "moderationStatus": "rejected"})

    async def _call(self, method: str, path: str, token: str, *, params: dict | None = None, json: dict | None = None) -> dict[str, Any]:
        own = self._client is None
        client = self._client or httpx.AsyncClient(timeout=15.0)
        try:
            r = await client.request(method, f"{_API}/{path}", params=params, json=json, headers={"Authorization": f"Bearer {token}"})
        except httpx.HTTPError as exc:
            raise ChannelSendError(f"youtube: network error ({type(exc).__name__})") from None   # no URL / token in the message
        finally:
            if own:
                await client.aclose()
        if r.status_code in (200, 204):
            return r.json() if r.content else {}
        try:
            err = (r.json().get("error") or {})
        except ValueError:
            err = {}
        reasons = {e.get("reason") for e in err.get("errors", []) if isinstance(e, dict)}
        logger.warning("youtube_call_failed", status=r.status_code, reasons=sorted(x for x in reasons if x))
        if r.status_code == 401:
            raise ChannelSendError("youtube: token rejected", auth=True)
        if r.status_code == 403 and reasons & {"quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded"}:
            raise QuotaExhausted()
        if r.status_code == 403 and "commentsDisabled" in reasons:
            raise CommentsDisabled()
        raise ChannelSendError(f"youtube: {r.status_code} {str(err.get('message', ''))[:120]}")
