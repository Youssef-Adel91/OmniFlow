"""Poll a channel's newest comment threads and answer new ones in public. Storage is injected (`seen`, `usage`) so the Redis/DB wiring stays out of the logic."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable, Protocol

from src.channel_adapters.base import ChannelSendError
from src.channel_adapters.comments import CommentHandler
from src.channel_adapters.youtube.adapter import COST_LIST, COST_WRITE, CommentsDisabled, QuotaExhausted, YouTubeAdapter


def quota_day(now: datetime) -> str:
    """Google resets at midnight Pacific. ponytail: fixed UTC-8 (ignores DST, off by one hour in summer = we reset a little late, never early)."""
    return (now.astimezone(timezone.utc) - timedelta(hours=8)).strftime("%Y-%m-%d")


class UsageStore(Protocol):
    async def used(self, day: str, tenant: str | None = None) -> int: ...
    async def add(self, day: str, units: int, tenant: str | None = None) -> None: ...


class CommentState(Protocol):
    """Per-comment memory so nothing is answered twice. All keys expire; Redis in production (`state.py`), a dict in tests."""
    async def seen(self, cid: str) -> bool: ...
    async def mark(self, cid: str) -> None: ...                       # handled for good
    async def claim(self, cid: str) -> bool: ...                      # True = we may post now (first caller wins)
    async def release(self, cid: str) -> None: ...                    # the post did NOT happen: let a later pass retry
    async def deferred(self, cid: str) -> bool: ...                   # backing off after a failure
    async def fail(self, cid: str) -> int: ...                        # attempts so far (arms the backoff)
    async def pending(self, cid: str) -> dict | None: ...             # the decided reply, kept so a retry does not re-decide
    async def set_pending(self, cid: str, plan: dict) -> None: ...
    async def since(self) -> str | None: ...                          # newest comment time already covered (RFC3339), the watermark between polls
    async def set_since(self, iso: str) -> None: ...


class OfficeShareExhausted(QuotaExhausted):
    """This office used its fair share of the shared Google project quota; other offices may still go on."""


class QuotaGuard:
    """One Google Cloud project = one daily quota shared by ALL offices. `usage` keeps a global counter plus one per office; an office may spend at most `share`
    (the budget split evenly between the connected offices) so a busy channel cannot starve the others. ponytail: check-then-add is not atomic across workers (the
    poll task is a single beat-driven run); the `reserve` absorbs the race. Unused share of quiet offices is not lent to busy ones."""
    def __init__(self, usage: UsageStore, daily_limit: int = 10_000, reserve: int = 500, clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 *, tenant: str | None = None, share: int | None = None) -> None:
        self.usage, self.limit, self.reserve, self.clock, self.tenant, self.share = usage, daily_limit, reserve, clock, tenant, share

    async def spend(self, units: int) -> None:
        """Raises QuotaExhausted when the call would cut into the reserve (kept for the owner's own use of the same Google project), OfficeShareExhausted for the office's share."""
        day = quota_day(self.clock())
        if await self.usage.used(day) + units > self.limit - self.reserve:
            raise QuotaExhausted()
        if self.tenant and self.share is not None and await self.usage.used(day, self.tenant) + units > self.share:
            raise OfficeShareExhausted()
        await self.usage.add(day, units)
        if self.tenant:
            await self.usage.add(day, units, self.tenant)


MAX_ATTEMPTS = 5
MAX_PAGES = 10                       # 50 threads per page, so at most 500 new threads per pass. ponytail: more than that between two polls (5 min) loses the oldest; raise if ever seen (`capped` in the stats)
FIRST_RUN_WINDOW = timedelta(hours=24)   # a freshly connected channel answers only the last day, never its whole history


def _ts(raw: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")) if raw else None
    except ValueError:
        return None


@dataclass(frozen=True)
class ReplyPlan:
    action: str                 # "public_reply" | "hide"
    text: str = ""
    lead: bool = False          # a real lead: the office gets a handoff notification after the public reply


def _plan_dict(p: ReplyPlan) -> dict:
    return {"action": p.action, "text": p.text, "lead": p.lead}


async def poll_once(*, adapter: YouTubeAdapter, token: str, channel_id: str, guard: QuotaGuard, state: CommentState, handler: CommentHandler,
                    decide: Callable[[str, str], Awaitable[ReplyPlan | None]], on_done: Callable[[str, str, ReplyPlan], Awaitable[None]] | None = None,
                    on_audit=None) -> dict[str, int]:
    """One pass over the newest page. Own comments, already-answered threads and handled comments are skipped. `decide(comment_id, text)` returns the plan or None (skip).
    A failed reply is retried on later passes with backoff (MAX_ATTEMPTS) and is never posted twice (`claim` before the call, `release` only when nothing was posted).
    QuotaExhausted / auth errors propagate: the caller stops this office (or everybody) instead of looping."""
    stats = {"seen": 0, "replied": 0, "skipped": 0, "failed": 0, "pages": 0, "capped": 0}
    since = _ts(await state.since()) or (datetime.now(timezone.utc) - FIRST_RUN_WINDOW)
    newest, items, page_token = None, [], None
    for _ in range(MAX_PAGES):                      # newest first: stop at the first thread older than the watermark
        await guard.spend(COST_LIST)
        try:
            page = await adapter.list_threads(token, channel_id, page_token=page_token)
        except CommentsDisabled:
            return stats
        stats["pages"] += 1
        batch, done = page.get("items", []), False
        for item in batch:
            when = _ts((((item.get("snippet") or {}).get("topLevelComment") or {}).get("snippet") or {}).get("publishedAt"))
            if when is not None:
                newest = when if newest is None or when > newest else newest
                if when < since:
                    done = True
                    break
            items.append(item)
        page_token = page.get("nextPageToken")
        if done or not page_token or not batch:
            break
    else:
        stats["capped"] = 1
    unfinished = False                              # a reply failed / is backing off: keep the watermark so the next pass lists these threads again
    for item in items:
        top = (item.get("snippet") or {}).get("topLevelComment") or {}
        cid, sn = top.get("id"), top.get("snippet") or {}
        if not cid or await state.seen(cid):
            continue
        if await state.deferred(cid):
            unfinished = True
            continue
        stats["seen"] += 1
        author = (sn.get("authorChannelId") or {}).get("value")
        if author == channel_id or (item.get("snippet") or {}).get("totalReplyCount", 0) > 0:
            await state.mark(cid)                   # our own comment, or someone already answered: leave it
            stats["skipped"] += 1
            continue
        text = sn.get("textOriginal") or sn.get("textDisplay") or ""
        raw = await state.pending(cid)
        plan = ReplyPlan(**raw) if raw else await decide(cid, text)
        if plan is None:
            await state.mark(cid)
            stats["skipped"] += 1
            continue
        if not raw:
            await state.set_pending(cid, _plan_dict(plan))
        if not await state.claim(cid):
            unfinished = True
            continue                                # another pass owns it, or it was posted already
        try:
            await guard.spend(COST_WRITE)           # before the call: a failed reply still costs quota
            action, _ = await handler.act(token, cid, plan.action, plan.text, on_audit=on_audit)
        except QuotaExhausted:
            await state.release(cid)                # nothing was posted; the plan stays pending for tomorrow
            raise
        except ChannelSendError as exc:
            await state.release(cid)
            if exc.auth:
                raise
            stats["failed"] += 1
            if await state.fail(cid) >= MAX_ATTEMPTS:
                await state.mark(cid)               # give up quietly: the office sees it in the activity list
            else:
                unfinished = True
            continue
        await state.mark(cid)
        stats["replied" if action in ("public_reply", "hide") else "skipped"] += 1
        if on_done and action != "ignore":
            await on_done(cid, text, plan)
    if newest is not None and not unfinished:
        await state.set_since(newest.isoformat())
    return stats
