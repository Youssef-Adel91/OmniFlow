"""Make sure a handoff reaches a PERSON, outside the dashboard.

`perform_handoff` already flips the conversation to ESCALATED and drops an in-app notification. That is invisible to staff who are not
looking at the inbox, so the office can also choose a channel (`handoff.notify_channel`: whatsapp | telegram | email) and a destination.
Each handoff then creates one `handoff_deliveries` row which a Celery sweep sends (retrying with back-off), marks acknowledged once a person
answers or takes the conversation, and — if nobody did within `handoff.sla_minutes` — sends ONE reminder.

Honest limits (see docs/phase4/handoff-delivery/PR_BODY.md): a WhatsApp free-text message to a staff phone is only accepted by Meta when that
phone messaged the office number in the last 24h (otherwise an approved template is needed — not implemented). Telegram needs the person to have
started the office bot. Neither has been exercised against the real platforms from CI; the senders are injectable and tested with fakes.
After MAX_ATTEMPTS the delivery is `failed`, a metric is bumped and admins get an in-app notification.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable

import structlog
from sqlalchemy import select, update

from src.shared.core.config import get_settings
from src.shared.core.enums import ConversationStatus
from src.shared.db.models import Conversation, HandoffDelivery, Message, Tenant
from src.shared.db.session import get_tenant_session

logger = structlog.get_logger(__name__)

MAX_ATTEMPTS = 5
BACKOFF_SECONDS = (60, 300, 900, 3600)          # after attempt 1..4
SENSITIVE_PREFIXES = ("consultation", "sensitive", "medical", "legal", "complaint_private")
_SILENT = ("pdpl_processing_restricted", "human_agent_active")

Sender = Callable[[uuid.UUID, str, str, str], Awaitable[None]]   # (tenant_id, destination, subject, text) -> raises on failure
_senders: dict[str, Sender] = {}


class DeliveryError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code[:60]


def set_sender(channel: str, fn: Sender | None) -> None:
    """Tests inject fakes here."""
    if fn is None:
        _senders.pop(channel, None)
    else:
        _senders[channel] = fn


def conversation_link(conversation_id: uuid.UUID) -> str:
    s = get_settings()
    base = (s.public_base_url or "").rstrip("/") or str(s.frontend_url).rstrip("/")
    return f"{base}/ar/inbox?conversation={conversation_id}"


def build_text(summary: str, link: str, *, reminder: bool = False) -> tuple[str, str]:
    subject = ("تذكير: " if reminder else "") + "عميل ينتظر ردّ موظف"
    head = "⏰ تذكير — لم يردّ أحد بعد.\n" if reminder else "🔔 محادثة تحتاج موظفًا.\n"
    body = head + (summary + "\n" if summary else "") + "افتح المحادثة: " + link
    return subject, body


async def _summary(session, conversation_id: uuid.UUID, reason: str) -> str:
    if reason and reason.startswith(SENSITIVE_PREFIXES):
        return "السبب: حالة حساسة — التفاصيل داخل لوحة التحكم فقط."
    rows = (await session.execute(
        select(Message.text_content).where(Message.conversation_id == conversation_id, Message.sender_type == "customer",
                                           Message.text_content.is_not(None))
        .order_by(Message.created_at.desc()).limit(3))).scalars().all()
    lines = [(t or "").strip().replace("\n", " ")[:140] for t in reversed(rows) if (t or "").strip()]
    out = "آخر رسائل العميل:\n" + "\n".join(f"• {t}" for t in lines) if lines else ""
    if reason and not reason.startswith(_SILENT):
        out = f"السبب: {reason[:80]}\n" + out
    return out[:900]


async def enqueue(tenant_id: uuid.UUID, conversation_id: uuid.UUID, handoff_prefs: dict, *, reason: str, now: datetime | None = None) -> bool:
    """Create the delivery row when the office chose a channel. Never raises (a handoff must not fail because of this)."""
    channel, dest = handoff_prefs.get("notify_channel", "none"), handoff_prefs.get("notify_destination", "")
    if channel == "none" or not dest:
        return False
    try:
        async with get_tenant_session(tenant_id) as session:
            summary = await _summary(session, conversation_id, reason)
            session.add(HandoffDelivery(tenant_id=tenant_id, conversation_id=conversation_id, channel=channel, destination=dest,
                                        summary=summary, next_attempt_at=now or datetime.now(timezone.utc)))
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("handoff_delivery_enqueue_failed", error=type(exc).__name__)
        return False


# ── real senders (not exercised against live platforms in CI) ────────────────────────────────────────────────────────
async def _send_telegram(tenant_id, dest, subject, text):
    from src.channel_adapters.base import ChannelSendError
    from src.channel_adapters.telegram import service as telegram_service
    from src.channel_adapters.telegram.adapter import TelegramAdapter

    async with get_tenant_session(tenant_id) as session:
        token = await telegram_service.bot_token_for(session, tenant_id)
    if not token:
        raise DeliveryError("no_telegram_bot")
    try:
        await TelegramAdapter(None).send_text(token, dest, text)
    except ChannelSendError as exc:
        raise DeliveryError("telegram_auth" if exc.auth else "telegram_failed") from None


async def _send_whatsapp(tenant_id, dest, subject, text):
    from src.channel_adapters.whatsapp.client import whatsapp_client
    from src.shared.services import whatsapp_credentials

    async with get_tenant_session(tenant_id) as session:
        tenant = await session.scalar(select(Tenant).where(Tenant.tenant_id == tenant_id))
    creds = whatsapp_credentials.resolve(tenant)
    if creds is None:
        raise DeliveryError("no_whatsapp_connection")
    try:
        await whatsapp_client.send_text_message(phone_number_id=creds.phone_number_id, to=dest.lstrip("+"), text=text, access_token=creds.access_token)
    except Exception as exc:  # noqa: BLE001  (24h window / auth / network all land here; the detail may carry a URL so only the class is kept)
        raise DeliveryError(f"whatsapp_{type(exc).__name__}"[:60]) from None


async def _send_email(tenant_id, dest, subject, text):
    from src.shared.services import email_sender

    html = "<p>" + text.replace("&", "&amp;").replace("<", "&lt;").replace("\n", "<br>") + "</p>"
    if not await email_sender.send(dest, subject, html, text):
        raise DeliveryError("email_not_sent")


_REAL: dict[str, Sender] = {"telegram": _send_telegram, "whatsapp": _send_whatsapp, "email": _send_email}


def _backoff(attempts: int) -> timedelta:
    return timedelta(seconds=BACKOFF_SECONDS[min(attempts, len(BACKOFF_SECONDS)) - 1])


async def _acknowledged(session, conv: Conversation | None, since: datetime) -> bool:
    if conv is None or conv.status != ConversationStatus.ESCALATED:
        return True
    n = await session.scalar(select(Message.message_id).where(Message.conversation_id == conv.conversation_id, Message.sender_type == "human_agent",
                                                              Message.created_at >= since).limit(1))
    return n is not None


async def process_one(tenant_id: uuid.UUID, delivery_id: uuid.UUID, now: datetime, sla_minutes: int) -> str:
    """One state-machine step. Returns what happened: sent | retry | failed | acked | reminded | skip."""
    from src.shared.observability.app_metrics import bump

    async with get_tenant_session(tenant_id) as session:
        d = await session.get(HandoffDelivery, delivery_id)
        if d is None or d.status in ("failed", "acked"):
            return "skip"
        conv = await session.get(Conversation, d.conversation_id)
        if await _acknowledged(session, conv, d.created_at):
            d.status, d.acknowledged_at = "acked", now
            return "acked"
        subject, text = build_text(d.summary, conversation_link(d.conversation_id), reminder=d.status == "sent")
        if d.status == "sent":
            if d.reminder_sent_at or now < d.sent_at + timedelta(minutes=sla_minutes):
                return "skip"
        elif d.next_attempt_at > now:
            return "skip"
        sender = _senders.get(d.channel) or _REAL[d.channel]
        try:
            await sender(tenant_id, d.destination, subject, text)
        except Exception as exc:  # noqa: BLE001
            code = exc.code if isinstance(exc, DeliveryError) else type(exc).__name__[:60]
            if d.status == "sent":                      # the reminder failed: not worth retrying, the first message already went
                d.reminder_sent_at, d.last_error = now, code
                return "skip"
            d.attempts += 1
            d.last_error = code
            if d.attempts >= MAX_ATTEMPTS:
                d.status = "failed"
                await bump("handoff_delivery_failed_total", d.channel)
                from src.shared.services.notifications import notify_safe

                await notify_safe(session, tenant_id, "handoff", "تعذّر إشعار الموظف بتحويل محادثة",
                                  "لم نستطع إرسال إشعار التحويل عبر القناة المختارة. افتح صندوق الوارد وتحقق من إعدادات التحويل.",
                                  f"/inbox?conversation={d.conversation_id}", dedupe_key=f"hdf:{d.delivery_id}")
                return "failed"
            d.next_attempt_at = now + _backoff(d.attempts)
            return "retry"
        if d.status == "sent":
            d.reminder_sent_at = now
            await bump("handoff_reminder_total", d.channel)
            return "reminded"
        d.status, d.sent_at, d.attempts, d.last_error = "sent", now, d.attempts + 1, None
        await bump("handoff_delivery_sent_total", d.channel)
        return "sent"


async def sweep(now: datetime | None = None) -> dict[str, int]:
    """Process every due delivery across tenants (called by the Celery beat task)."""
    from src.shared.db.session import get_system_session
    from src.shared.services import tenant_prefs as prefs_svc

    now = now or datetime.now(timezone.utc)
    async with get_system_session() as session:
        rows = (await session.execute(
            select(HandoffDelivery.tenant_id, HandoffDelivery.delivery_id).where(
                HandoffDelivery.status.in_(("pending", "sent")),
                (HandoffDelivery.next_attempt_at <= now) | (HandoffDelivery.status == "sent")).limit(500))).all()
    stats: dict[str, int] = {}
    sla_cache: dict[uuid.UUID, int] = {}
    for tid, did in rows:
        try:
            if tid not in sla_cache:
                sla_cache[tid] = int((await prefs_svc.get_prefs(tid))["handoff"].get("sla_minutes", 15))
            res = await process_one(tid, did, now, sla_cache[tid])
        except Exception as exc:  # noqa: BLE001
            logger.warning("handoff_delivery_step_failed", error=type(exc).__name__)
            res = "error"
        stats[res] = stats.get(res, 0) + 1
    return stats
