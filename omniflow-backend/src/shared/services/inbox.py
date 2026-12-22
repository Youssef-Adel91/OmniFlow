"""
Durable inbox for customer messages: a webhook answers 200 only AFTER its messages are committed here (migration 0051_inbound_events).

  handler    verify signature -> accept(items) (ONE insert, no LLM / media / Kafka) -> 200 -> process_many(ids) in the background
             accept() raising means nothing was stored: the handler answers 503 so the platform retries
  process    claim the row -> run the channel's replay() (the same persist + publish code as before) -> done | retry | dead
  recover    Celery, every minute: re-runs rows stuck in received / processing, dead-letters them after INBOX_MAX_ATTEMPTS, deletes old done rows

The unique key (channel, connection_key, provider_message_id) makes a platform retry a no-op, so it never produces a second reply.
The row is the source of truth: it is only marked done after persist AND publish succeeded. The payload is erased when it is done.
"""
from __future__ import annotations

import asyncio
import hashlib
import importlib
import json
import time
import uuid
import weakref
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

import structlog
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert

from src.shared.core.config import get_settings
from src.shared.db.models import InboundEvent
from src.shared.db.session import get_system_session

logger = structlog.get_logger(__name__)

PENDING = ("received", "processing")
RECOVER_BATCH = 500
RECOVER_BUDGET_SECONDS = 180                 # stays under the Celery soft time limit (240 s); the rest waits for the next run

# kind -> module that has `async def replay(payload)`. Imported lazily: the routers import this module.
REPLAYERS = {
    "whatsapp": "src.channel_adapters.whatsapp.router",
    "meta_dm": "src.channel_adapters.instagram.router",
    "meta_comment": "src.channel_adapters.instagram.router",
    "telegram": "src.channel_adapters.telegram.router",
    "canonical": "src.channel_adapters.inbound",          # sms, tiktok, x: the normalised event itself is stored
}


class TenantLookupError(ValueError):
    """The office could not be looked up (database error), as opposed to "no office owns this id"."""


@dataclass
class Item:
    tenant_id: uuid.UUID
    channel: str
    connection_key: str
    provider_message_id: str
    kind: str
    payload: dict[str, Any]
    raw: bytes | None = None                              # what was received; hashed (defaults to the payload)
    sender_ref: str | None = None                         # platform user id, so a customer erasure can find unprocessed rows


@dataclass
class Attempt:
    inbox_id: uuid.UUID
    tenant_id: uuid.UUID
    kind: str
    attempts: int
    state: dict[str, Any] | None = None
    error: str | None = None
    fatal: bool = False


_CURRENT: ContextVar[Attempt | None] = ContextVar("inbox_attempt", default=None)


# ── what the channel code asks while it replays a row (all no-ops outside one) ────────────────────────────────
def current() -> Attempt | None:
    return _CURRENT.get()


def failed(exc: BaseException | str, *, fatal: bool = False) -> None:
    """The channel code caught an error: the row must NOT be marked done. `fatal` = retrying cannot help, a person must look."""
    attempt = _CURRENT.get()
    if attempt:
        attempt.error = attempt.error or (exc if isinstance(exc, str) else type(exc).__name__)
        attempt.fatal = attempt.fatal or fatal


def is_retry() -> bool:
    """True when an earlier attempt may have stored the message and died before publishing it: publish even though the store says duplicate."""
    attempt = _CURRENT.get()
    return bool(attempt and attempt.attempts > 1)


def stamp(event):
    """Same row -> same event_id on every attempt, so the router drops a publish that already went through (SemanticRouterWorker)."""
    attempt = _CURRENT.get()
    return event.model_copy(update={"event_id": uuid.uuid5(uuid.NAMESPACE_URL, f"inbox:{attempt.inbox_id}")}) if attempt else event


async def save_state(state: dict[str, Any]) -> None:
    """Remember a decision that must not be taken twice (comment replies)."""
    attempt = _CURRENT.get()
    if attempt:
        attempt.state = state
        await _save_state(attempt.inbox_id, state)


# ── accept ────────────────────────────────────────────────────────────────────────────────────────────────────
def _clean(value: Any) -> Any:
    """PostgreSQL refuses NUL and lone surrogates: without this one odd message would answer 503 for ever."""
    if isinstance(value, str):
        return value.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, dict):
        return {_clean(k): _clean(v) for k, v in value.items()}
    return [_clean(v) for v in value] if isinstance(value, list) else value


def _row(item: Item) -> dict[str, Any]:
    payload = _clean(item.payload)
    raw = item.raw if item.raw is not None else json.dumps(payload, sort_keys=True, default=str).encode()
    digest = hashlib.sha256(raw).hexdigest()
    key = _clean(item.provider_message_id)
    if not key or len(key) > 256:
        key = "sha256:" + hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()
    return {"id": uuid.uuid4(), "tenant_id": item.tenant_id, "channel": item.channel, "connection_key": _clean(item.connection_key)[:128], "provider_message_id": key,
            "kind": item.kind, "payload": payload, "payload_sha256": digest, "sender_ref": (_clean(item.sender_ref or "")[:128]) or None}


async def accept(items: list[Item]) -> list[uuid.UUID]:
    """Store the messages durably. Returns the ids of the NEW rows (a redelivery returns none). Raises when nothing could be committed."""
    if not items:
        return []
    return await asyncio.wait_for(_insert([_row(i) for i in items]), get_settings().inbox_write_timeout_seconds)


async def _insert(rows: list[dict[str, Any]]) -> list[uuid.UUID]:
    stmt = insert(InboundEvent).values(rows).on_conflict_do_nothing(index_elements=["channel", "connection_key", "provider_message_id"]).returning(InboundEvent.id)
    async with get_system_session() as session:
        return list((await session.execute(stmt)).scalars())


# ── process ───────────────────────────────────────────────────────────────────────────────────────────────────
_gates: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore]" = weakref.WeakKeyDictionary()


def _gate() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    if loop not in _gates:
        _gates[loop] = asyncio.Semaphore(max(1, get_settings().inbox_process_concurrency))
    return _gates[loop]


async def process_many(ids: list[uuid.UUID]) -> None:
    """The fast path after the 200. Bounded, so a burst cannot take the connections the next insert needs."""
    for inbox_id in ids:
        async with _gate():
            await process(inbox_id)


async def process(inbox_id: uuid.UUID, *, recovering: bool = False) -> str | None:
    """One attempt. Returns "done" | "retry" | "dead", or None when the row is not ours to take. Never raises."""
    try:
        row = await _claim(inbox_id, recovering)
    except Exception as exc:  # noqa: BLE001 - the row stays; recovery takes it later
        logger.error("inbox_claim_failed", inbox_id=str(inbox_id), exc_type=type(exc).__name__)
        return None
    if row is None:
        return None
    attempt = Attempt(inbox_id, row["tenant_id"], row["kind"], row["attempts"], row.get("state"))
    token = _CURRENT.set(attempt)
    try:
        await importlib.import_module(REPLAYERS[row["kind"]]).replay(row["payload"])
    except Exception as exc:  # noqa: BLE001
        failed(exc)
    finally:
        _CURRENT.reset(token)
    try:
        if attempt.error is None:
            await _finish(inbox_id)
            return "done"
        dead = attempt.fatal or attempt.attempts >= get_settings().inbox_max_attempts
        await _fail(inbox_id, attempt.error[:80], dead)
        (logger.error if dead else logger.warning)("inbox_dead_letter" if dead else "inbox_processing_failed", inbox_id=str(inbox_id), attempts=attempt.attempts, error=attempt.error)
        return "dead" if dead else "retry"
    except Exception as exc:  # noqa: BLE001 - stays 'processing'; recovery re-runs it (same event_id, so no second reply)
        logger.error("inbox_status_write_failed", inbox_id=str(inbox_id), exc_type=type(exc).__name__)
        return None


def _stale():
    """Untouched for INBOX_STALE_SECONDS x attempts (a growing back-off)."""
    return text("inbound_events.updated_at < now() - make_interval(secs => :stale * greatest(inbound_events.attempts, 1))").bindparams(stale=get_settings().inbox_stale_seconds)


async def _claim(inbox_id: uuid.UUID, recovering: bool) -> dict[str, Any] | None:
    where = [InboundEvent.id == inbox_id]
    where += [InboundEvent.status.in_(PENDING), _stale()] if recovering else [InboundEvent.status == "received", InboundEvent.attempts == 0]
    stmt = (update(InboundEvent).where(*where).values(status="processing", attempts=InboundEvent.attempts + 1, updated_at=func.now())
            .returning(InboundEvent.tenant_id, InboundEvent.kind, InboundEvent.attempts, InboundEvent.state, InboundEvent.payload)
            .execution_options(synchronize_session=False))
    async with get_system_session() as session:
        row = (await session.execute(stmt)).mappings().first()
        return dict(row) if row else None


async def _set(inbox_id: uuid.UUID, **values: Any) -> None:
    async with get_system_session() as session:
        await session.execute(update(InboundEvent).where(InboundEvent.id == inbox_id).values(**values).execution_options(synchronize_session=False))


async def _finish(inbox_id: uuid.UUID) -> None:
    from sqlalchemy import null

    await _set(inbox_id, status="done", payload=null(), state=null(), sender_ref=None, last_error=None, updated_at=func.now(), processed_at=func.now())


async def _fail(inbox_id: uuid.UUID, error: str, dead: bool) -> None:
    await _set(inbox_id, status="dead" if dead else "received", last_error=error, updated_at=func.now())


async def _save_state(inbox_id: uuid.UUID, state: dict[str, Any]) -> None:
    await _set(inbox_id, state=state)


# ── recovery + retention (Celery: omniflow.inbox_recovery) ────────────────────────────────────────────────────
async def recover(*, run: bool = True) -> dict[str, int]:
    """`run=False` (Kafka down): touch no row, so an outage does not use up anybody's attempts."""
    cfg = get_settings()
    stats = {"done": 0, "retry": 0, "dead_now": 0, "purged": 0, "dead_total": 0}
    ids: list[uuid.UUID] = []
    async with get_system_session() as session:
        exhausted = await session.execute(update(InboundEvent).where(InboundEvent.status.in_(PENDING), InboundEvent.attempts >= cfg.inbox_max_attempts, _stale())
                                          .values(status="dead", last_error="attempts_exhausted", updated_at=func.now()).execution_options(synchronize_session=False))
        stats["dead_now"] = exhausted.rowcount or 0
        if run:
            ids = list((await session.execute(select(InboundEvent.id).where(InboundEvent.status.in_(PENDING), _stale()).order_by(InboundEvent.updated_at).limit(RECOVER_BATCH))).scalars())
    deadline = time.monotonic() + RECOVER_BUDGET_SECONDS
    for inbox_id in ids:
        if time.monotonic() > deadline:
            break
        outcome = await process(inbox_id, recovering=True)
        if outcome:
            stats["dead_now" if outcome == "dead" else outcome] += 1
    async with get_system_session() as session:
        old = text("inbound_events.updated_at < now() - make_interval(days => :days)").bindparams(days=cfg.inbox_retention_days)
        if cfg.inbox_retention_days > 0:
            stats["purged"] = (await session.execute(delete(InboundEvent).where(InboundEvent.status == "done", old).execution_options(synchronize_session=False))).rowcount or 0
        stats["dead_total"] = await session.scalar(select(func.count()).select_from(InboundEvent).where(InboundEvent.status == "dead")) or 0
    return stats


async def forget_sender(session, tenant_id: uuid.UUID, sender_refs: set[str]) -> int:
    """Customer erasure: drop this person's rows that still hold a payload."""
    if not sender_refs:
        return 0
    res = await session.execute(delete(InboundEvent).where(InboundEvent.tenant_id == tenant_id, InboundEvent.sender_ref.in_(sender_refs)).execution_options(synchronize_session=False))
    return res.rowcount or 0
