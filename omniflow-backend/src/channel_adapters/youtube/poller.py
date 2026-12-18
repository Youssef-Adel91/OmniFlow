"""Poll a channel's newest comment threads and answer new ones in public. Storage is injected (`seen`, `usage`) so the Redis/DB wiring stays out of the logic."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable, Protocol

from src.channel_adapters.comments import CommentHandler
from src.channel_adapters.youtube.adapter import COST_LIST, COST_WRITE, CommentsDisabled, QuotaExhausted, YouTubeAdapter


def quota_day(now: datetime) -> str:
    """Google resets at midnight Pacific. ponytail: fixed UTC-8 (ignores DST, off by one hour in summer = we reset a little late, never early)."""
    return (now.astimezone(timezone.utc) - timedelta(hours=8)).strftime("%Y-%m-%d")


class UsageStore(Protocol):
    async def used(self, day: str) -> int: ...
    async def add(self, day: str, units: int) -> None: ...


class SeenStore(Protocol):
    async def seen(self, comment_id: str) -> bool: ...
    async def mark(self, comment_id: str) -> None: ...


class QuotaGuard:
    def __init__(self, usage: UsageStore, daily_limit: int = 10_000, reserve: int = 500, clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        self.usage, self.limit, self.reserve, self.clock = usage, daily_limit, reserve, clock

    async def spend(self, units: int) -> None:
        """Raises QuotaExhausted when the call would cut into the reserve (kept for the owner's own use of the same Google project)."""
        day = quota_day(self.clock())
        if await self.usage.used(day) + units > self.limit - self.reserve:
            raise QuotaExhausted()
        await self.usage.add(day, units)


async def poll_once(*, adapter: YouTubeAdapter, token: str, channel_id: str, guard: QuotaGuard, seen: SeenStore, handler: CommentHandler,
                    generate_reply: Callable[[str], Awaitable[str | None]], on_audit=None) -> dict[str, int]:
    """One pass over the newest page. Own replies and already-handled comments are skipped. Returns counters. QuotaExhausted propagates: the caller stops until tomorrow."""
    stats = {"seen": 0, "replied": 0, "skipped": 0}
    await guard.spend(COST_LIST)
    try:
        page = await adapter.list_threads(token, channel_id)
    except CommentsDisabled:
        return stats
    for item in page.get("items", []):
        top = (item.get("snippet") or {}).get("topLevelComment") or {}
        cid, sn = top.get("id"), top.get("snippet") or {}
        if not cid or await seen.seen(cid):
            continue
        stats["seen"] += 1
        author = (sn.get("authorChannelId") or {}).get("value")
        if author == channel_id or (item.get("snippet") or {}).get("totalReplyCount", 0) > 0:
            await seen.mark(cid)                    # our own comment, or someone already answered: leave it
            stats["skipped"] += 1
            continue
        reply = await generate_reply(sn.get("textOriginal") or sn.get("textDisplay") or "")
        if not reply:
            await seen.mark(cid)
            stats["skipped"] += 1
            continue
        await guard.spend(COST_WRITE)               # before the call: a failed reply still costs quota
        action, _ = await handler.act(token, cid, "public_reply", reply, on_audit=on_audit)
        await seen.mark(cid)
        stats["replied" if action == "public_reply" else "skipped"] += 1
    return stats
