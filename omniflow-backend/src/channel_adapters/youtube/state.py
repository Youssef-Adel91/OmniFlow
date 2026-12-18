"""Redis-backed memory for the YouTube poller: shared daily quota counters and per-comment state. Everything expires; if Redis is down the poll is skipped (never guessed)."""
from __future__ import annotations

import json

from src.shared.redis_client import redis_mgr

DAY_TTL_S = 3 * 24 * 3600
SEEN_TTL_S = 30 * 24 * 3600
CLAIM_TTL_S = 30 * 24 * 3600
PENDING_TTL_S = 3 * 24 * 3600
BACKOFF_S = (300, 900, 3600, 4 * 3600, 12 * 3600)       # after attempt 1..5


class RedisUsage:
    """Global counter `yt:quota:{day}` (one Google project = one quota) plus `yt:quota:{day}:{tenant}` for the office's fair share."""
    @staticmethod
    def _k(day: str, tenant: str | None) -> str:
        return f"yt:quota:{day}" + (f":{tenant}" if tenant else "")

    async def used(self, day: str, tenant: str | None = None) -> int:
        raw = await redis_mgr.get_raw(self._k(day, tenant))
        return int(raw) if raw else 0

    async def add(self, day: str, units: int, tenant: str | None = None) -> None:
        await redis_mgr.incr_by(self._k(day, tenant), units, ttl=DAY_TTL_S)


class RedisCommentState:
    def __init__(self, tenant_id: str) -> None:
        self.t = tenant_id

    def _k(self, kind: str, cid: str) -> str:
        return f"yt:{kind}:{self.t}:{cid}"

    async def seen(self, cid: str) -> bool:
        return await redis_mgr.get_raw(self._k("seen", cid)) is not None

    async def mark(self, cid: str) -> None:
        await redis_mgr.set_raw(self._k("seen", cid), "1", ttl=SEEN_TTL_S)

    async def claim(self, cid: str) -> bool:
        return await redis_mgr.set_if_absent(self._k("claim", cid), "1", ttl=CLAIM_TTL_S)

    async def release(self, cid: str) -> None:
        await redis_mgr.delete_raw(self._k("claim", cid))

    async def deferred(self, cid: str) -> bool:
        return await redis_mgr.get_raw(self._k("defer", cid)) is not None

    async def fail(self, cid: str) -> int:
        n = await redis_mgr.incr_counter(self._k("tries", cid), ttl=2 * 24 * 3600) or 1
        await redis_mgr.set_raw(self._k("defer", cid), "1", ttl=BACKOFF_S[min(n, len(BACKOFF_S)) - 1])
        return n

    async def pending(self, cid: str) -> dict | None:
        raw = await redis_mgr.get_raw(self._k("pending", cid))
        return json.loads(raw) if raw else None

    async def set_pending(self, cid: str, plan: dict) -> None:
        await redis_mgr.set_raw(self._k("pending", cid), json.dumps(plan, ensure_ascii=False), ttl=PENDING_TTL_S)

    async def since(self) -> str | None:
        return await redis_mgr.get_raw(f"yt:since:{self.t}")

    async def set_since(self, iso: str) -> None:
        await redis_mgr.set_raw(f"yt:since:{self.t}", iso, ttl=SEEN_TTL_S)
