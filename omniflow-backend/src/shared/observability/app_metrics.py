"""Business metrics for Prometheus that survive process boundaries. The dispatcher and the Celery tasks are separate processes from the gateway, so they only write small counters / "last run"
stamps into Redis (cache DB) and the gateway's internal `GET /metrics` renders them. Failing to record a metric must never change what the caller does (every call swallows errors).

    await bump("outbound_failed_total", "tiktok")        -> omniflow_outbound_failed_total{label="tiktok"} 12      (counter, kept 40 days)
    await stamp("poll_last_run", "x")                     -> omniflow_poll_last_run_timestamp_seconds{label="x"} 1766000000
"""
from __future__ import annotations

import re
import time

from src.shared.redis_client import redis_mgr

_C, _T, _G = "om:c:", "om:t:", "om:g:"
_SAFE = re.compile(r"[^a-z0-9_:.-]")


def _part(value: str) -> str:
    return _SAFE.sub("_", (value or "none").lower())[:48]


async def bump(name: str, label: str = "") -> None:
    try:
        await redis_mgr.incr_counter(f"{_C}{_part(name)}|{_part(label)}", ttl=40 * 86400)
    except Exception:  # noqa: BLE001
        pass


async def stamp(name: str, label: str = "") -> None:
    try:
        await redis_mgr.set_raw(f"{_T}{_part(name)}|{_part(label)}", str(int(time.time())), ttl=7 * 86400)
    except Exception:  # noqa: BLE001
        pass


async def gauge(name: str, value: int, label: str = "") -> None:
    try:
        await redis_mgr.set_raw(f"{_G}{_part(name)}|{_part(label)}", str(int(value)), ttl=7 * 86400)
    except Exception:  # noqa: BLE001
        pass


async def render() -> str:
    """Prometheus text exposition of everything recorded so far."""
    lines: list[str] = []
    for prefix, suffix, kind in ((_C, "", "counter"), (_T, "_timestamp_seconds", "gauge"), (_G, "", "gauge")):
        seen: set[str] = set()
        for key, value in sorted((await redis_mgr.scan_counters(f"{prefix}*")).items()):
            name, _, label = key[len(prefix):].partition("|")
            metric = f"omniflow_{name}{suffix}"
            if metric not in seen:
                lines.append(f"# TYPE {metric} {kind}")
                seen.add(metric)
            lines.append(f'{metric}{{label="{label}"}} {value}')
    return "\n".join(lines) + "\n"
