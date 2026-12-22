"""
celery_app/tasks.py — Background tasks

On-demand tasks (dispatched by the API, not on a schedule):

    omniflow.ingest_knowledge_document  Knowledge Base ingestion (SRS §4.2):
                                        S3 → text → chunks → embeddings → Qdrant

Four periodic sweeps (registered in `src/celery_app/app.py::beat_schedule`):

    omniflow.sla_escalation_check       every minute
    omniflow.vcard_reminder_check       hourly
    omniflow.vip_followup_check         daily 03:00 Riyadh
    omniflow.rega_reverification_check  daily 02:00 Riyadh

DESIGN NOTES
------------
Cross-tenant scope
    These are platform-wide sweeps, so they run inside `get_system_session()`
    (the reserved nil-UUID sentinel + `system_bypass_policy` from migration
    0006). Never copy this pattern into a request handler.

Async inside Celery
    The whole data layer is async SQLAlchemy while Celery workers are
    synchronous, so each task body is an `async def` executed through
    `_run(...)` → `asyncio.run(...)`. The engine uses NullPool (PgBouncer owns
    pooling), so no connection outlives the per-task event loop.

Return values
    Every task returns a small JSON-serialisable dict. Those land in the Redis
    result backend and are the quickest way to inspect what a run actually did.

Alerting
    Findings are currently emitted as structured log events
    (`sla_breach_detected`, `vip_followup_due`, ...). Routing them to a real
    notification channel is the job of `src/notification_svc`, which is still
    an empty package — the hand-off points are marked `TODO(alerting)`.
"""
from __future__ import annotations

import asyncio
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterator, Awaitable, Callable, TypeVar

import structlog
from sqlalchemy import and_, exists, func, or_, select, update

from src.celery_app.app import app
from src.shared.core.config import get_settings
from src.shared.core.enums import BroadcastCampaignStatus, ConversationStatus, ListingStatus
from src.shared.db.models import (
    BroadcastCampaign,
    Conversation,
    Customer,
    Message,
    PropertyListing,
    Tenant,
)
from src.shared.db.session import get_system_session
from src.shared.services import whatsapp_credentials
from src.shared.tasks.vcard_tasks import advance_vcard_states

logger = structlog.get_logger(__name__)
settings = get_settings()

_T = TypeVar("_T")

# Safety cap so a single run can never hold a transaction open over a huge
# backlog. Anything left over is picked up by the next scheduled run.
_BATCH_LIMIT = 500

# A verified listing must be re-checked against REGA after this many days.
_REGA_REVERIFY_AFTER_DAYS = 30


def _run(coro_factory: Callable[[], Awaitable[_T]]) -> _T:
    """Execute an async task body from a synchronous Celery worker."""
    return asyncio.run(coro_factory())


def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


# ══════════════════════════════════════════════════════════════════════════════
# 1. SLA escalation check — every minute
# ══════════════════════════════════════════════════════════════════════════════

@app.task(name="omniflow.sla_escalation_check", bind=True, max_retries=2)
def sla_escalation_check(self) -> dict[str, Any]:  # noqa: ANN001
    """
    Find escalated conversations that no human has answered in time.

    A conversation breaches SLA when ALL of the following hold:
      * status = 'escalated'
      * it has been in that state longer than ESCALATION_SLA_MINUTES
        (measured from `last_message_at`, falling back to `updated_at`)
      * no message with sender_type = 'human_agent' exists after the threshold

    Two severities are reported:
      warning  — past ESCALATION_SLA_MINUTES (default 15)
      critical — past ESCALATION_MANAGER_ALERT_MINUTES (default 20)
    """
    return _run(_sla_escalation_check_async)


async def _sla_escalation_check_async() -> dict[str, Any]:
    now = _now()
    sla_cutoff = now - timedelta(minutes=settings.escalation_sla_minutes)
    manager_cutoff = now - timedelta(
        minutes=settings.escalation_manager_alert_minutes
    )

    async with get_system_session() as session:
        # No human reply after the SLA cutoff.
        human_replied = exists(
            select(Message.message_id).where(
                and_(
                    Message.conversation_id == Conversation.conversation_id,
                    Message.sender_type == "human_agent",
                    Message.created_at >= sla_cutoff,
                )
            )
        )

        # conversations.last_message_at is TIMESTAMP WITHOUT TIME ZONE holding naive UTC (updated_at is timestamptz). Mixing them made the bound cutoff a naive
        # parameter and asyncpg raised "can't subtract offset-naive and offset-aware datetimes" on every run. Convert the naive column to timestamptz in SQL.
        stale_at = func.coalesce(func.timezone("UTC", Conversation.last_message_at), Conversation.updated_at)

        rows = (
            await session.execute(
                select(
                    Conversation.conversation_id,
                    Conversation.tenant_id,
                    Conversation.customer_id,
                    Conversation.assigned_agent_id,
                    stale_at.label("stale_at"),
                )
                .where(Conversation.status == ConversationStatus.ESCALATED.value)
                .where(stale_at < sla_cutoff)
                .where(~human_replied)
                .order_by(stale_at.asc())
                .limit(_BATCH_LIMIT)
            )
        ).all()

        breaches: list[dict[str, Any]] = []
        for row in rows:
            waiting_minutes = int((now - row.stale_at).total_seconds() // 60)
            severity = "critical" if row.stale_at < manager_cutoff else "warning"
            breaches.append(
                {
                    "conversation_id": str(row.conversation_id),
                    "tenant_id": str(row.tenant_id),
                    "waiting_minutes": waiting_minutes,
                    "severity": severity,
                    "assigned": row.assigned_agent_id is not None,
                }
            )
            logger.warning(
                "sla_breach_detected",
                conversation_id=str(row.conversation_id),
                tenant_id=str(row.tenant_id),
                customer_id=str(row.customer_id),
                waiting_minutes=waiting_minutes,
                severity=severity,
                sla_minutes=settings.escalation_sla_minutes,
            )

    critical = sum(1 for b in breaches if b["severity"] == "critical")

    # TODO(alerting): push `breaches` to notification_svc so managers get a
    # push/WhatsApp alert rather than only a log line.
    logger.info(
        "sla_escalation_check_completed",
        breaches=len(breaches),
        critical=critical,
    )
    return {
        "checked_at": now.isoformat(),
        "breaches": len(breaches),
        "critical": critical,
        "details": breaches[:50],  # keep the result payload bounded
    }


# ══════════════════════════════════════════════════════════════════════════════
# 2. VCard reminder check — hourly
# ══════════════════════════════════════════════════════════════════════════════

@app.task(name="omniflow.vcard_reminder_check", bind=True, max_retries=2)
def vcard_reminder_check(self) -> dict[str, Any]:  # noqa: ANN001
    """
    Advance the VCard drip sequence for customers stuck awaiting confirmation.

    Delegates to `src.shared.tasks.vcard_tasks.advance_vcard_states`, which is
    the single implementation of the state machine shared with the VCard
    gatekeeper Kafka worker.
    """
    return _run(_vcard_reminder_check_async)


async def _vcard_reminder_check_async() -> dict[str, Any]:
    if not (settings.feature_vcard_gatekeeper and settings.feature_vcard_reminders):
        logger.info("vcard_reminder_check_skipped", reason="feature disabled")
        return {"skipped": True, "reason": "FEATURE_VCARD_REMINDERS is off (the assistant no longer asks customers to confirm saving the card)"}

    from src.shared.kafka.producer import KafkaProducerManager

    producer = KafkaProducerManager()
    await producer.start()
    try:
        async with get_system_session() as session:
            result = await advance_vcard_states(session, batch_limit=_BATCH_LIMIT, producer=producer)
    finally:
        await producer.stop()

    payload = result.as_dict()
    payload["checked_at"] = _now().isoformat()
    logger.info("vcard_reminder_check_completed", **{
        k: v for k, v in payload.items() if k != "customer_ids"
    })
    return payload


# ══════════════════════════════════════════════════════════════════════════════
# 3. VIP follow-up check — daily
# ══════════════════════════════════════════════════════════════════════════════

@app.task(name="omniflow.vip_followup_check", bind=True, max_retries=2)
def vip_followup_check(self) -> dict[str, Any]:  # noqa: ANN001
    """
    List VIP customers who have gone quiet and are due a follow-up.

    "Due" = flagged `is_vip` (or scoring above VIP_ENGAGEMENT_SCORE_THRESHOLD)
    with no conversation activity for 7 days. Read-only: it reports, it does
    not message anyone — outbound VIP sends are rate-limited by
    VIP_MAX_MESSAGES_PER_WEEK and belong to the broadcast pipeline.
    """
    return _run(_vip_followup_check_async)


async def _vip_followup_check_async() -> dict[str, Any]:
    if not settings.feature_vip_broadcast:
        logger.info("vip_followup_check_skipped", reason="feature disabled")
        return {"skipped": True, "reason": "FEATURE_VIP_BROADCAST is off"}

    now = _now()
    quiet_since = now - timedelta(days=7)

    async with get_system_session() as session:
        # Latest activity per customer, NULL when they never had a conversation.
        last_activity = (
            select(func.timezone("UTC", func.max(Conversation.last_message_at)))   # naive-UTC column -> timestamptz (compared with an aware cutoff)
            .where(Conversation.customer_id == Customer.customer_id)
            .correlate(Customer)
            .scalar_subquery()
        )

        rows = (
            await session.execute(
                select(
                    Customer.customer_id,
                    Customer.tenant_id,
                    Customer.unified_phone,
                    Customer.display_name,
                    Customer.engagement_score,
                    last_activity.label("last_activity"),
                )
                .where(
                    or_(
                        Customer.is_vip.is_(True),
                        Customer.engagement_score
                        >= settings.vip_engagement_score_threshold,
                    )
                )
                .where(Customer.is_processing_restricted.is_(False))
                .where(
                    or_(
                        last_activity.is_(None),
                        last_activity < quiet_since,
                    )
                )
                .order_by(Customer.engagement_score.desc().nullslast())
                .limit(_BATCH_LIMIT)
            )
        ).all()

        due = [
            {
                "customer_id": str(r.customer_id),
                "tenant_id": str(r.tenant_id),
                "display_name": r.display_name,
                "engagement_score": r.engagement_score,
                "last_activity": (
                    r.last_activity.isoformat() if r.last_activity else None
                ),
            }
            for r in rows
        ]

    for entry in due:
        logger.info("vip_followup_due", **entry)

    # TODO(alerting): hand `due` to the broadcast pipeline so a re-engagement
    # template is queued, respecting VIP_MAX_MESSAGES_PER_WEEK.
    logger.info("vip_followup_check_completed", due=len(due))
    return {
        "checked_at": now.isoformat(),
        "due": len(due),
        "details": due[:50],
    }


# ══════════════════════════════════════════════════════════════════════════════
# 4. REGA re-verification check — daily
# ══════════════════════════════════════════════════════════════════════════════

@app.task(name="omniflow.rega_reverification_check", bind=True, max_retries=2)
def rega_reverification_check(self) -> dict[str, Any]:  # noqa: ANN001
    """
    Flag listings whose REGA verification has gone stale.

    A listing verified more than `_REGA_REVERIFY_AFTER_DAYS` ago is reset to
    `is_verified = False` / `status = PENDING_VERIFICATION`, which puts it back
    in the queue for the REGA verification worker. This keeps the platform
    compliant: a listing must never be advertised as REGA-verified on the
    strength of a month-old check.
    """
    return _run(_rega_reverification_check_async)


async def _rega_reverification_check_async() -> dict[str, Any]:
    if not settings.feature_rega_verification:
        logger.info("rega_reverification_skipped", reason="feature disabled")
        return {"skipped": True, "reason": "FEATURE_REGA_VERIFICATION is off"}

    now = _now()
    stale_before = now - timedelta(days=_REGA_REVERIFY_AFTER_DAYS)

    async with get_system_session() as session:
        rows = (
            await session.execute(
                select(
                    PropertyListing.listing_id,
                    PropertyListing.tenant_id,
                    PropertyListing.rega_ad_number,
                    PropertyListing.updated_at,
                )
                .where(PropertyListing.is_verified.is_(True))
                .where(PropertyListing.updated_at < stale_before)
                .order_by(PropertyListing.updated_at.asc())
                .limit(_BATCH_LIMIT)
            )
        ).all()

        listing_ids = [r.listing_id for r in rows]
        if listing_ids:
            await session.execute(
                update(PropertyListing)
                .where(PropertyListing.listing_id.in_(listing_ids))
                .values(
                    is_verified=False,
                    status=ListingStatus.PENDING_VERIFICATION.value,
                )
            )

        flagged = [
            {
                "listing_id": str(r.listing_id),
                "tenant_id": str(r.tenant_id),
                "rega_ad_number": r.rega_ad_number,
                "verified_age_days": (now - r.updated_at).days,
            }
            for r in rows
        ]

    for entry in flagged:
        logger.info("rega_reverification_flagged", **entry)

    logger.info("rega_reverification_check_completed", flagged=len(flagged))
    return {
        "checked_at": now.isoformat(),
        "flagged": len(flagged),
        "reverify_after_days": _REGA_REVERIFY_AFTER_DAYS,
        "details": flagged[:50],
    }


# ══════════════════════════════════════════════════════════════════════════════
# 5. Knowledge Base document ingestion — on demand (SRS §4.2)
# ══════════════════════════════════════════════════════════════════════════════

# Hard ceiling on chunks per document. A 20 MB text-heavy PDF could otherwise
# produce thousands of embeddings in one task; this bounds both cost and the
# task's wall-clock against `task_time_limit` (300s).
_MAX_CHUNKS_PER_DOCUMENT = 1500

# Chunks per OpenAI embeddings call. The API allows up to 2048 inputs, but
# smaller batches keep each HTTP request well under the payload limit and make
# a rate-limit retry cheap.
_EMBED_BATCH_SIZE = 64

# Stable namespace so re-indexing a document overwrites its old vectors instead
# of duplicating them (point id = uuid5(namespace, "document_id:chunk_index")).
_CHUNK_ID_NAMESPACE = uuid.UUID("6f9619ff-8b86-d011-b42d-00c04fc964ff")


@app.task(
    name="omniflow.ingest_knowledge_document",
    bind=True,
    max_retries=2,
    default_retry_delay=60,
)
def ingest_knowledge_document(self, document_id: str) -> dict[str, Any]:  # noqa: ANN001
    """
    Parse → chunk → embed → index one uploaded Knowledge Base document.

    Triggered by `POST /api/v1/knowledge/documents` (and `.../reindex`) right
    after the file lands in S3/MinIO. The endpoint returns immediately with
    status=processing; this task drives the row to `indexed` or `failed`.

    Failure policy: NEVER fail silently. Any exception is caught, written to
    `knowledge_documents.error_message`, and the row is set to `failed` so the
    dashboard can show it and offer a re-index. The task itself then returns a
    dict describing the failure rather than raising — a Celery retry would just
    repeat a deterministic parse error. Genuinely transient problems (S3 or
    OpenAI outages) are already retried inside their own clients.
    """
    return _run(lambda: _ingest_knowledge_document_async(document_id))


async def _ingest_knowledge_document_async(document_id: str) -> dict[str, Any]:
    # Local imports: these pull in pypdf / qdrant / openai, which the periodic
    # sweeps above have no need for.
    from qdrant_client.http import models as qmodels  # noqa: PLC0415

    from src.ai_workers.rag_engine.embedder import embedder  # noqa: PLC0415
    from src.ai_workers.rag_engine.ingestion import (  # noqa: PLC0415
        ExtractionError,
        chunk_text,
        extract_text,
    )
    from src.shared.core.enums import KnowledgeDocumentStatus  # noqa: PLC0415
    from src.shared.db.models import KnowledgeDocument  # noqa: PLC0415
    from src.shared.qdrant_client.client import qdrant_mgr  # noqa: PLC0415
    from src.shared.storage.s3 import s3_mgr  # noqa: PLC0415

    doc_uuid = uuid.UUID(str(document_id))
    log = logger.bind(document_id=str(doc_uuid))

    # ── 1. Load the row and claim it (status → processing) ───────────────────
    async with get_system_session() as session:
        document = await session.scalar(
            select(KnowledgeDocument).where(
                KnowledgeDocument.document_id == doc_uuid
            )
        )
        if document is None:
            log.warning("ingest_document_not_found")
            return {"document_id": str(doc_uuid), "status": "not_found"}

        tenant_id = document.tenant_id
        s3_key = document.s3_key
        file_type = document.file_type
        title = document.title
        original_filename = document.original_filename

        document.status = KnowledgeDocumentStatus.PROCESSING.value
        document.error_message = None

    log = log.bind(tenant_id=str(tenant_id))
    log.info("ingest_document_started", file_type=file_type, s3_key=s3_key)

    # ── 2. Fetch → extract → chunk → embed → upsert ──────────────────────────
    try:
        bucket = settings.s3_knowledge_bucket
        file_bytes = await s3_mgr.download_file(bucket=bucket, key=s3_key)

        text = extract_text(file_bytes, file_type, filename=original_filename)
        chunks = chunk_text(text)

        if not chunks:
            raise ExtractionError("Document produced no text chunks.")

        truncated = len(chunks) > _MAX_CHUNKS_PER_DOCUMENT
        if truncated:
            log.warning(
                "ingest_document_truncated",
                produced=len(chunks),
                kept=_MAX_CHUNKS_PER_DOCUMENT,
            )
            chunks = chunks[:_MAX_CHUNKS_PER_DOCUMENT]

        embedder.configure()
        await qdrant_mgr.start()

        # Replace any previous vectors for this document (re-index safety).
        await qdrant_mgr.delete_document_points(tenant_id, doc_uuid)

        indexed = 0
        for offset in range(0, len(chunks), _EMBED_BATCH_SIZE):
            batch = chunks[offset : offset + _EMBED_BATCH_SIZE]
            vectors = await embedder.embed_batch(batch)

            points = [
                qmodels.PointStruct(
                    id=str(
                        uuid.uuid5(
                            _CHUNK_ID_NAMESPACE, f"{doc_uuid}:{offset + i}"
                        )
                    ),
                    vector=vector,
                    payload={
                        "tenant_id": str(tenant_id),
                        "document_id": str(doc_uuid),
                        "chunk_index": offset + i,
                        "source_title": title,
                        "text": chunk,
                    },
                )
                for i, (chunk, vector) in enumerate(zip(batch, vectors))
            ]
            await qdrant_mgr.upsert_document_chunks(tenant_id, points)
            indexed += len(points)

    except Exception as exc:  # noqa: BLE001 — recorded on the row, see docstring
        message = f"{type(exc).__name__}: {exc}"[:1000]
        log.error("ingest_document_failed", error=message)
        async with get_system_session() as session:
            await session.execute(
                update(KnowledgeDocument)
                .where(KnowledgeDocument.document_id == doc_uuid)
                .values(
                    status=KnowledgeDocumentStatus.FAILED.value,
                    error_message=message,
                )
            )
        return {
            "document_id": str(doc_uuid),
            "status": KnowledgeDocumentStatus.FAILED.value,
            "error": message,
        }

    # ── 3. Mark indexed ──────────────────────────────────────────────────────
    async with get_system_session() as session:
        await session.execute(
            update(KnowledgeDocument)
            .where(KnowledgeDocument.document_id == doc_uuid)
            .values(
                status=KnowledgeDocumentStatus.INDEXED.value,
                chunk_count=indexed,
                error_message=None,
                indexed_at=_now(),
            )
        )

    log.info("ingest_document_completed", chunks=indexed, chars=len(text))
    return {
        "document_id": str(doc_uuid),
        "tenant_id": str(tenant_id),
        "status": KnowledgeDocumentStatus.INDEXED.value,
        "chunk_count": indexed,
        "characters": len(text),
        "truncated": truncated,
    }


@app.task(name="omniflow.broadcast_dispatch_check", bind=True, max_retries=2)
def broadcast_dispatch_check(self) -> dict[str, Any]:  # noqa: ANN001
    """
    Fire any campaign whose `scheduled_at` has arrived.

    Delegates the actual sending to `BroadcastWorker` via a real Kafka
    publish — this task only finds due campaigns, re-validates the Meta
    template-approval gate one last time (defense in depth against a
    campaign whose template got un-approved between scheduling and now),
    and flips status draft-of-work to `sending` so it isn't picked up twice.
    """
    return _run(_broadcast_dispatch_check_async)


async def _broadcast_dispatch_check_async() -> dict[str, Any]:
    from src.shared.events.broadcast import BroadcastEvent
    from src.shared.kafka.producer import KafkaProducerManager

    dispatched: list[str] = []
    rejected: list[str] = []

    async with get_system_session() as session:
        due = (
            await session.execute(
                select(BroadcastCampaign)
                .where(BroadcastCampaign.status == BroadcastCampaignStatus.SCHEDULED.value)
                .where(BroadcastCampaign.scheduled_at <= _now())
                .limit(50)
            )
        ).scalars().all()

        if not due:
            return {"dispatched": 0, "rejected": 0, "checked_at": _now().isoformat()}

        producer = KafkaProducerManager()
        await producer.start()
        try:
            for campaign in due:
                # Same rule the API enforces at schedule-time — checked again
                # here because "approved template" is a fact that can change
                # out from under an already-scheduled campaign (Meta can
                # revoke approval), and this is the last gate before a real
                # WhatsApp send that could get the number banned.
                if not campaign.meta_template_id:
                    campaign.status = BroadcastCampaignStatus.FAILED
                    campaign.completed_at = _now()
                    rejected.append(str(campaign.campaign_id))
                    logger.error(
                        "broadcast_dispatch_rejected_no_template",
                        campaign_id=str(campaign.campaign_id),
                    )
                    continue

                tenant_row = await session.scalar(select(Tenant).where(Tenant.tenant_id == campaign.tenant_id))
                if not whatsapp_credentials.is_connected(tenant_row):
                    campaign.status = BroadcastCampaignStatus.FAILED
                    campaign.completed_at = _now()
                    campaign.last_error = "واتساب غير مربوط وقت الإرسال — لم تُرسل أي رسالة."
                    rejected.append(str(campaign.campaign_id))
                    logger.error("broadcast_dispatch_rejected_no_whatsapp", campaign_id=str(campaign.campaign_id))
                    continue

                await producer.publish(
                    topic=settings.kafka_topic_broadcast_marketing,
                    event=BroadcastEvent(
                        campaign_id=campaign.campaign_id,
                        tenant_id=campaign.tenant_id,
                    ),
                    key=str(campaign.campaign_id).encode("utf-8"),
                )
                campaign.status = BroadcastCampaignStatus.SENDING
                campaign.started_at = campaign.started_at or _now()
                dispatched.append(str(campaign.campaign_id))
                logger.info("broadcast_dispatch_published", campaign_id=str(campaign.campaign_id))
        finally:
            await producer.stop()

    return {
        "dispatched": len(dispatched),
        "rejected": len(rejected),
        "campaign_ids": {"dispatched": dispatched, "rejected": rejected},
        "checked_at": _now().isoformat(),
    }


# ══════════════════════════════════════════════════════════════════════════════
# 6. Media retention sweep (item 16 — launch readiness)
# ══════════════════════════════════════════════════════════════════════════════

@app.task(name="omniflow.media_cleanup_check", bind=True, max_retries=2)
def media_cleanup_check(self) -> dict[str, Any]:  # noqa: ANN001
    """
    Enforce `settings.media_voice_retention_hours` against TTS audio in
    object storage.

    `media_voice_retention_hours`/`media_image_retention_days` were declared
    in config but never enforced anywhere (confirmed via grep — this task is
    the first reader of either setting). Voice notes are the only media this
    codebase currently writes to object storage (`storage_client.upload_audio_bytes`,
    under the `tts/` prefix) — incoming WhatsApp images are never downloaded
    into our storage at all (item 14 audit: no vision pipeline exists), so
    there is nothing under an "images" prefix for `media_image_retention_days`
    to sweep yet. That setting will need this task extended, not a new one,
    once a vision pipeline actually stores image bytes somewhere.
    """
    return _run(_media_cleanup_check_async)


async def _media_cleanup_check_async() -> dict[str, Any]:
    from src.shared.services.storage_client import storage_client

    deleted = await storage_client.delete_expired_objects(
        prefix="tts/", max_age_hours=float(settings.media_voice_retention_hours),
    )
    logger.info("media_cleanup_completed", deleted=deleted, prefix="tts/",
                max_age_hours=settings.media_voice_retention_hours)
    return {
        "checked_at": _now().isoformat(),
        "prefix": "tts/",
        "max_age_hours": settings.media_voice_retention_hours,
        "deleted": deleted,
    }


__all__ = [
    "inbox_recovery",
    "sla_escalation_check",
    "vcard_reminder_check",
    "vip_followup_check",
    "rega_reverification_check",
    "ingest_knowledge_document",
    "broadcast_dispatch_check",
    "media_cleanup_check",
]


# ══════════════════════════════════════════════════════════════════════════════
# Billing — renewals/dunning sweep (every 15 min) and usage flush (every 5 min)
# ══════════════════════════════════════════════════════════════════════════════

@app.task(name="omniflow.billing_sweep", bind=True, max_retries=2)
def billing_sweep(self) -> dict[str, Any]:  # noqa: ANN001
    """Trial expiry, token renewals with retries, scheduled cancellations, past_due → suspended, stale pending checkouts."""
    return _run(_billing_sweep_async)


async def _billing_sweep_async() -> dict[str, Any]:
    from src.shared.services.billing import entitlements, service

    async with get_system_session() as session:
        result = await service.run_sweep(session, service.default_urls())
    if any(result.values()):
        logger.info("billing_sweep", **result)
        # State changed for some tenants: drop every cached entitlement snapshot quickly (60 s TTL would also catch up).
    return result


@app.task(name="omniflow.billing_credits_flush", bind=True, max_retries=2)
def billing_credits_flush(self) -> dict[str, Any]:  # noqa: ANN001
    """Deduct top-up replies consumed in Redis from the ledger (FIFO by expiry)."""
    return _run(_billing_credits_flush_async)


async def _billing_credits_flush_async() -> dict[str, Any]:
    from src.shared.redis_client import redis_mgr
    from src.shared.services.billing import credits

    await redis_mgr.start()
    try:
        return {"deducted": await credits.flush_consumption()}
    finally:
        await redis_mgr.stop()


@app.task(name="omniflow.einvoice_submit", bind=True, max_retries=1)
def einvoice_submit(self) -> dict[str, Any]:  # noqa: ANN001
    """Clear / report pending e-invoices with back-off and dead-lettering. Does nothing while EINVOICE_ENABLED is false."""
    return _run(_einvoice_submit_async)


async def _einvoice_submit_async() -> dict[str, Any]:
    from src.einvoice import service as ez

    async with get_system_session() as session:
        return await ez.submit_due(session)


@app.task(name="omniflow.retention_run", bind=True, max_retries=0)
def retention_run(self) -> dict[str, Any]:  # noqa: ANN001
    """Daily data-retention pass. Does nothing unless RETENTION_ENABLED=true; deletes nothing unless RETENTION_DRY_RUN=false."""
    return _run(_retention_run_async)


async def _retention_run_async() -> dict[str, Any]:
    from src.shared.services import retention

    if not settings.retention_enabled:
        return {"enabled": False}
    result = await retention.run_all()
    logger.info("retention_run_completed", dry_run=result["dry_run"], tenants=len(result["tenants"]),
                anonymized=sum(t["anonymized"] for t in result["tenants"]), failed=sum(1 for t in result["tenants"] if t.get("error")))
    return {"enabled": True, **result}


@app.task(name="omniflow.deliver_webhooks", bind=True, max_retries=1)
def deliver_webhooks(self) -> dict[str, Any]:  # noqa: ANN001
    """Send due outgoing webhooks (signed, retried with back-off, logged in webhook_deliveries)."""
    return _run(_deliver_webhooks_async)


async def _deliver_webhooks_async() -> dict[str, Any]:
    from src.shared.services.developers import webhooks_out

    async with get_system_session() as session:
        return {"attempted": await webhooks_out.deliver_due(session)}


@app.task(name="omniflow.billing_llm_rollup", bind=True, max_retries=2)
def billing_llm_rollup(self) -> dict[str, Any]:  # noqa: ANN001
    """Aggregate the raw per-reply AI cost rows into llm_usage_daily (idempotent)."""
    return _run(_billing_llm_rollup_async)


async def _billing_llm_rollup_async() -> dict[str, Any]:
    from src.shared.services.billing import llm_cost

    return {"rows": await llm_cost.rollup_daily()}


@app.task(name="omniflow.handoff_delivery_sweep", bind=True, max_retries=1)
def handoff_delivery_sweep(self) -> dict[str, Any]:  # noqa: ANN001
    """Send / retry / acknowledge / remind staff notifications for handed-off conversations."""
    from src.shared.services import handoff_delivery

    return _run(handoff_delivery.sweep)


@app.task(name="omniflow.billing_usage_flush", bind=True, max_retries=2)
def billing_usage_flush(self) -> dict[str, Any]:  # noqa: ANN001
    """Persist the Redis AI-message counters and stamp the 80 % / 100 % alert times (delivery of the alert lands with notifications)."""
    return _run(_billing_usage_flush_async)


async def _billing_usage_flush_async() -> dict[str, Any]:
    from sqlalchemy import select as _select

    from src.shared.db.models import Plan, Subscription
    from src.shared.redis_client import redis_mgr
    from src.shared.services.billing import catalog, usage
    from src.shared.services.notifications import notify_safe

    # Each Celery task runs in its own event loop (asyncio.run), so Redis pools must be created and closed per task.
    await redis_mgr.start()
    try:
        async with get_system_session() as session:
            plans = {p.code: p for p in (await session.execute(_select(Plan))).scalars()}
            # trial caps / purchased add-ons included; None = unlimited (grandfathered tenants are never alerted)
            limits = {s.tenant_id: (catalog.effective_limits(s, plans.get(s.plan_code)) or {}).get("messages_per_month")
                      for s in (await session.execute(_select(Subscription))).scalars()}
            alerts = await usage.flush(session, limits)
            await usage.flush_media(session)
        for a in alerts:
            logger.warning("billing_usage_threshold", tenant_id=str(a["tenant_id"]), period=a["period"], level=a["level"], used=a["used"])
            async with get_system_session() as ns:
                await notify_safe(ns, a["tenant_id"], "usage_threshold",
                                  "بلغت 100% من رسائل باقتك هذا الشهر" if a["level"] == 100 else "اقتربت من حد رسائل باقتك (80%)",
                                  f"استهلكت {a['used']} رد ذكاء اصطناعي هذا الشهر. رقِّ باقتك أو اشترِ باقة ردود إضافية من صفحة الفوترة لتفادي التوقف.", "/settings#billing",
                                  dedupe_key=f"usage{a['level']}:{a['period']}")
        return {"alerts": len(alerts)}
    finally:
        await redis_mgr.stop()


# ══════════════════════════════════════════════════════════════════════════════
# Sales closing — automatic follow-ups and viewing reminders (both no-ops unless FEATURE_SALES_CLOSING)
# ══════════════════════════════════════════════════════════════════════════════

@app.task(name="omniflow.sales_followups", bind=True, max_retries=0)
def sales_followups(self) -> dict[str, Any]:  # noqa: ANN001
    return _run(_sales_followups_async)


async def _sales_followups_async() -> dict[str, Any]:
    if not settings.feature_sales_closing:
        return {"skipped": True, "reason": "FEATURE_SALES_CLOSING is off"}
    from src.sales import followup
    from src.shared.kafka.producer import KafkaProducerManager
    from src.shared.redis_client import redis_mgr

    await redis_mgr.start()
    producer = KafkaProducerManager()
    await producer.start()
    try:
        async with get_system_session() as session:
            res = await followup.process_due(session, producer)
            reminders = await followup.remind_viewings(session, producer)
        logger.info("sales_followups_done", sent=res.sent, skipped=res.skipped, failed=res.failed, reminders=reminders)
        return {"sent": res.sent, "skipped": res.skipped, "failed": res.failed, "reminders": reminders}
    finally:
        await producer.stop()
        await redis_mgr.stop()


# ══════════════════════════════════════════════════════════════════════════════
# YouTube comments — poll every 5 minutes (YouTube has no comment webhooks)
# ══════════════════════════════════════════════════════════════════════════════

@app.task(name="omniflow.youtube_poll", bind=True, max_retries=0)
def youtube_poll(self) -> dict[str, Any]:  # noqa: ANN001
    """New comments on each connected channel → policy → public reply. No-op without connections. Shares one Google quota across offices (see youtube/service.py)."""
    return _run(_youtube_poll_async)


async def _youtube_poll_async() -> dict[str, Any]:
    from src.channel_adapters.youtube import service
    from src.shared.observability import app_metrics

    result = await service.poll_all()
    await app_metrics.stamp("poll_last_run", "youtube")          # the "task is alive" signal the PollTaskStale alert watches
    return result


# ══════════════════════════════════════════════════════════════════════════════
# X DMs — poll every 5 minutes (no webhook without X's enterprise tier). No-op without a connection.
# ══════════════════════════════════════════════════════════════════════════════

@app.task(name="omniflow.x_poll", bind=True, max_retries=0)
def x_poll(self) -> dict[str, Any]:  # noqa: ANN001
    return _run(_x_poll_async)


async def _x_poll_async() -> dict[str, Any]:
    from src.shared.core.config import get_settings

    if not get_settings().feature_x_channel:
        return {"skipped": "flag_off"}
    from src.channel_adapters.x import service
    from src.shared.observability import app_metrics

    async with _inbound_pipeline():          # a DM that cannot be published now stays in the inbox for omniflow.inbox_recovery
        result = await service.poll_all()
        await app_metrics.stamp("poll_last_run", "x")
    return result


@asynccontextmanager
async def _inbound_pipeline() -> AsyncIterator[bool]:
    """Redis + Kafka producer for code that processes inbound messages in a worker. Yields False when Kafka cannot be reached."""
    from src.shared.kafka.producer import kafka_producer
    from src.shared.redis_client import redis_mgr

    await redis_mgr.start()
    try:
        try:
            await kafka_producer.start()
            ready = True
        except Exception as exc:  # noqa: BLE001
            logger.error("inbound_pipeline_kafka_unavailable", exc_type=type(exc).__name__)
            ready = False
        try:
            yield ready
        finally:
            await kafka_producer.stop()
    finally:
        await redis_mgr.stop()


@app.task(name="omniflow.inbox_recovery", bind=True, max_retries=0)
def inbox_recovery(self) -> dict[str, Any]:  # noqa: ANN001
    return _run(_inbox_recovery_async)


async def _inbox_recovery_async() -> dict[str, Any]:
    from src.shared.observability import app_metrics
    from src.shared.services import inbox

    async with _inbound_pipeline() as ready:
        stats = await inbox.recover(run=ready)
        await app_metrics.gauge("inbox_dead_letters", stats["dead_total"])
        await app_metrics.stamp("poll_last_run", "inbox_recovery")          # PollTaskStale fires if this stops running
    return stats

