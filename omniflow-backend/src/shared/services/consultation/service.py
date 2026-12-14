"""Database side of the consultation pack. Every query names the tenant: RLS is the second lock, not the only one."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from html import escape

import structlog
from sqlalchemy import func, or_, select, update

from src.shared.db.models import (
    ApprovedReply,
    AuditLog,
    ConsultationLesson,
    ConsultationReference,
    ConsultationSettings,
    Conversation,
    ConversationNote,
    Message,
    Persona,
)
from src.shared.db.session import get_tenant_session
from src.shared.services.consultation import flow
from src.shared.services.personas import seed_data
from src.shared.services.personas import service as personas

logger = structlog.get_logger(__name__)
NOTE_PREFIX = "📋 ملخص التحويل"
EDITABLE_SETTINGS = ("handoff_destination", "handoff_channel", "handoff_email", "client_channel", "voice_sample_url", "voice_consent_note")
REASON_AR = {"medical": "طبي", "policy": "وثيقة تأمين", "new_case": "حالة جديدة أو معقدة", "unsettled": "لا يحسمه المرجع"}

# Section 5 of the client document v1.0, verbatim. The only reply this product ships; every other one is added by staff.
EXAMPLE_REPLY = {
    "topic": "damage_claim_first_response",
    "stage": "first_contact",
    "title": "أول رد على استفسار مطالبة ضرر",
    "text_ar": "الله يعوّضك خير. ممكن ترسل صور واضحة للضرر نفسه؟ وبعدها، العقار عليه تمويل بنكي للحين أو شريته كاش؟ "
               "إذا عليه تمويل، وش اسم البنك وهل العقد باقي ساري والأقساط مستمرة؟ وإذا شريته كاش، هل عندك رخصة بناء؟",
    "notes": "source: client document v1.0",
}
EXAMPLE_APPROVED_AT = datetime(2026, 12, 12, tzinfo=timezone.utc)


class ConsultationError(Exception):
    def __init__(self, code: str, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def _now() -> datetime:
    return datetime.now(timezone.utc)


def audit(session, tenant_id, action: str, entity: str, entity_id, **details) -> None:
    session.add(AuditLog(tenant_id=tenant_id, actor_user_id=None, action=f"consultation.{action}", entity_type=entity,
                         entity_id=str(entity_id) if entity_id else None, details=details or None))


@dataclass
class Pack:
    persona_name: str
    style_guide: str
    replies: list[flow.Reply]


async def load_pack(tenant_id: uuid.UUID) -> Pack | None:
    """The pack is on only when the office's EFFECTIVE persona is Ahmed's (which already means: plan signature or above, and an approved style source)."""
    async with get_tenant_session(tenant_id) as session:
        persona = await personas.effective_persona(session, tenant_id)
        if persona is None or persona.key != seed_data.KEY:
            return None
        rows = await approved(session, tenant_id)
        return Pack(persona.display_name, persona.style_guide,
                    [flow.Reply(str(r.reply_id), r.stage, r.topic, r.title, r.text_ar) for r in rows])


# ── settings ────────────────────────────────────────────────────────────────────────────────────────────────────────
async def get_settings_row(session, tenant_id: uuid.UUID) -> ConsultationSettings:
    """The office's row, or an empty one that is NOT yet saved."""
    row = await session.scalar(select(ConsultationSettings).where(ConsultationSettings.tenant_id == tenant_id))
    return row or ConsultationSettings(tenant_id=tenant_id, **{f: "" for f in EDITABLE_SETTINGS}, style_source_note="")


async def update_settings(session, tenant_id: uuid.UUID, changes: dict, *, staff: str) -> ConsultationSettings:
    row = await get_settings_row(session, tenant_id)
    for key, value in changes.items():
        if key in EDITABLE_SETTINGS and value is not None:
            setattr(row, key, value.strip())
    session.add(row)
    audit(session, tenant_id, "settings_updated", "consultation_settings", tenant_id, by=staff, fields=sorted(changes))
    await session.flush()
    return row


async def approve_style(session, tenant_id: uuid.UUID, *, staff: str, note: str) -> ConsultationSettings:
    """The go-live gate: staff record which client material the Ahmed style rests on. For now only approved replies count as evidence."""
    if not await approved(session, tenant_id):
        raise ConsultationError("NO_STYLE_EVIDENCE", "لا يوجد رد معتمد من العميل يمكن الاستناد إليه في الأسلوب.")
    row = await get_settings_row(session, tenant_id)
    row.style_source_note, row.style_approved_at, row.style_approved_by = note.strip()[:500], _now(), staff[:255]
    session.add(row)
    audit(session, tenant_id, "style_approved", "consultation_settings", tenant_id, by=staff, note=note[:500])
    await session.flush()
    return row


# ── approved replies ────────────────────────────────────────────────────────────────────────────────────────────────
async def approved(session, tenant_id: uuid.UUID) -> list[ApprovedReply]:
    """Only these may ever reach a customer: draft and retired rows are never returned."""
    return list((await session.execute(select(ApprovedReply).where(ApprovedReply.tenant_id == tenant_id, ApprovedReply.status == "approved")
                                       .order_by(ApprovedReply.created_at))).scalars())


async def list_replies(session, tenant_id: uuid.UUID) -> list[ApprovedReply]:
    return list((await session.execute(select(ApprovedReply).where(ApprovedReply.tenant_id == tenant_id)
                                       .order_by(ApprovedReply.topic, ApprovedReply.reply_key, ApprovedReply.version.desc()))).scalars())


async def _reply(session, tenant_id: uuid.UUID, reply_id: uuid.UUID) -> ApprovedReply:
    row = await session.scalar(select(ApprovedReply).where(ApprovedReply.reply_id == reply_id, ApprovedReply.tenant_id == tenant_id))
    if row is None:
        raise ConsultationError("REPLY_NOT_FOUND", "الرد غير موجود.", 404)
    return row


async def add_draft(session, tenant_id: uuid.UUID, *, topic: str, stage: str, title: str, text_ar: str, staff: str,
                    professional_name: str | None = None, notes: str | None = None, reply_key: uuid.UUID | None = None, version: int = 1) -> ApprovedReply:
    persona_id = await session.scalar(select(Persona.persona_id).where(Persona.key == seed_data.KEY, Persona.owner_tenant_id.is_(None)))
    if persona_id is None:
        raise ConsultationError("PERSONA_NOT_SEEDED", "Seed the shared persona first: python -m src.shared.services.personas seed")
    row = ApprovedReply(reply_id=uuid.uuid4(), tenant_id=tenant_id, persona_id=persona_id, reply_key=reply_key or uuid.uuid4(), version=version,
                        topic=topic, stage=stage, title=title, text_ar=text_ar, professional_name=professional_name or None, notes=notes, status="draft")
    session.add(row)
    audit(session, tenant_id, "reply_drafted", "approved_reply", row.reply_id, by=staff, version=version)
    await session.flush()
    return row


async def edit_reply(session, tenant_id: uuid.UUID, reply_id: uuid.UUID, *, staff: str, **changes) -> ApprovedReply:
    """An edit is a NEW draft version; what customers receive does not change until that draft is approved."""
    old = await _reply(session, tenant_id, reply_id)
    latest = await session.scalar(select(func.max(ApprovedReply.version)).where(ApprovedReply.tenant_id == tenant_id, ApprovedReply.reply_key == old.reply_key))
    fields = {f: getattr(old, f) for f in ("topic", "stage", "title", "text_ar", "professional_name", "notes")}
    fields.update({k: v for k, v in changes.items() if v is not None})
    return await add_draft(session, tenant_id, staff=staff, reply_key=old.reply_key, version=int(latest) + 1, **fields)


async def approve_reply(session, tenant_id: uuid.UUID, reply_id: uuid.UUID, *, staff: str, at: datetime | None = None) -> ApprovedReply:
    row = await _reply(session, tenant_id, reply_id)
    if row.status != "draft":
        raise ConsultationError("NOT_A_DRAFT", "يمكن اعتماد المسودات فقط.")
    await session.execute(update(ApprovedReply).where(ApprovedReply.tenant_id == tenant_id, ApprovedReply.reply_key == row.reply_key,
                                                      ApprovedReply.status == "approved").values(status="retired"))
    row.status, row.approved_at, row.approved_by = "approved", at or _now(), staff[:255]
    audit(session, tenant_id, "reply_approved", "approved_reply", row.reply_id, by=staff, version=row.version)
    await session.flush()
    return row


async def retire_reply(session, tenant_id: uuid.UUID, reply_id: uuid.UUID, *, staff: str) -> ApprovedReply:
    row = await _reply(session, tenant_id, reply_id)
    row.status = "retired"
    audit(session, tenant_id, "reply_retired", "approved_reply", row.reply_id, by=staff)
    await session.flush()
    return row


async def seed_example(session, tenant_id: uuid.UUID, *, staff: str) -> ApprovedReply:
    """Add the one reply of the client document to this office, already approved on the document date. Idempotent."""
    existing = await session.scalar(select(ApprovedReply).where(ApprovedReply.tenant_id == tenant_id, ApprovedReply.topic == EXAMPLE_REPLY["topic"]).limit(1))
    if existing is not None:
        return existing
    row = await add_draft(session, tenant_id, staff=staff, **EXAMPLE_REPLY)
    return await approve_reply(session, tenant_id, row.reply_id, staff="client document v1.0", at=EXAMPLE_APPROVED_AT)


# ── reference table (a search aid for staff; the assistant never reads it) ──────────────────────────────────────────
async def search_references(session, tenant_id: uuid.UUID, q: str = "") -> list[ConsultationReference]:
    stmt = select(ConsultationReference).where(ConsultationReference.tenant_id == tenant_id)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(*(getattr(ConsultationReference, c).ilike(like) for c in ("bank_name", "insurer_name", "document_type", "information_source"))))
    return list((await session.execute(stmt.order_by(ConsultationReference.verified_at.desc()))).scalars())


async def add_reference(session, tenant_id: uuid.UUID, *, staff: str, verified_at: date, **fields: str) -> ConsultationReference:
    clean = {k: (v or "").strip() for k, v in fields.items()}
    if len(clean) != 4 or not all(clean.values()) or verified_at is None:
        raise ConsultationError("REFERENCE_INCOMPLETE", "كل الأعمدة مطلوبة، ومنها المصدر وتاريخ التحقق.", 422)
    row = ConsultationReference(reference_id=uuid.uuid4(), tenant_id=tenant_id, verified_at=verified_at, added_by=staff[:255], **clean)
    session.add(row)
    audit(session, tenant_id, "reference_added", "consultation_reference", row.reference_id, by=staff)
    await session.flush()
    return row


# ── handoff and lesson candidates ───────────────────────────────────────────────────────────────────────────────────
def _note(package: dict) -> str:
    lines = [f"{NOTE_PREFIX} — السبب: {REASON_AR.get(package['reason'], package['reason'])}", f"الحالة بكلام العميل: {package['summary']}"]
    lines += [f"س: {p['q']}\nج: {p['a']}" for p in package["questions"]]
    if package["attachments"]:
        lines.append(f"صور الضرر: {len(package['attachments'])}")
    return "\n".join(lines)[:4000]


async def load_case(tenant_id: uuid.UUID, conversation_id: uuid.UUID) -> dict:
    async with get_tenant_session(tenant_id) as session:
        data = await session.scalar(select(Conversation.consultation).where(Conversation.conversation_id == conversation_id, Conversation.tenant_id == tenant_id))
    return (data or {}).get("case") or {}


async def save_case(tenant_id: uuid.UUID, conversation_id: uuid.UUID, case: dict) -> None:
    async with get_tenant_session(tenant_id) as session:
        conv = await session.scalar(select(Conversation).where(Conversation.conversation_id == conversation_id, Conversation.tenant_id == tenant_id))
        if conv is not None:
            conv.consultation = {**(conv.consultation or {}), "case": case}


async def hand_over(tenant_id: uuid.UUID, conversation_id: uuid.UUID, package: dict) -> str | None:
    """Put the conversation in the needs-human queue with its package and a lesson candidate. Returns the sentence for the customer (None: a person already has it).

    Until the client says who receives the summary, this queue IS the destination (`handoff_destination` empty)."""
    from src.shared.services.handoff import perform_handoff

    package = {**package, "at": _now().isoformat()}
    result = await perform_handoff(tenant_id, conversation_id, reason="consultation", required=True)       # not the reason itself: "medical" would travel to notifications and webhooks
    if not result.applied:
        return None
    async with get_tenant_session(tenant_id) as session:
        conv = await session.scalar(select(Conversation).where(Conversation.conversation_id == conversation_id, Conversation.tenant_id == tenant_id))
        conv.consultation = {"handoff": package}
        session.add(ConversationNote(tenant_id=tenant_id, conversation_id=conversation_id, body=_note(package), severity="info"))
        session.add(ConsultationLesson(tenant_id=tenant_id, conversation_id=conversation_id, package=package, status="pending"))
        cfg = await get_settings_row(session, tenant_id)
        destination, channel, email = cfg.handoff_destination, cfg.handoff_channel, cfg.handoff_email
    if channel == "email" and email:
        await _email_destination(email, conversation_id)
    text = flow.HANDOFF_TEXT.format(destination=destination or flow.DEFAULT_DESTINATION)
    return text if result.within_hours or not result.text else f"{text}\n{result.text}"


async def _email_destination(address: str, conversation_id: uuid.UUID) -> None:
    """Only a pointer to the inbox: the case itself (possibly medical) is not put in an e-mail."""
    from src.shared.services import email_sender

    try:
        body = f"حالة محوّلة من المساعد تنتظر المراجعة في صندوق الوارد: /inbox?conversation={conversation_id}"
        await email_sender.send(address, "حالة محوّلة من المساعد", f"<p dir='rtl'>{escape(body)}</p>", body)
    except Exception as exc:  # noqa: BLE001 — the queue already holds the case
        logger.warning("consultation_destination_email_failed", error=type(exc).__name__)


async def _human_reply(session, lesson: ConsultationLesson) -> str | None:
    """The person's latest message in that conversation since the handoff."""
    return await session.scalar(select(Message.text_content).where(
        Message.conversation_id == lesson.conversation_id, Message.sender_type == "human_agent", Message.created_at >= lesson.created_at)
        .order_by(Message.created_at.desc()).limit(1))


async def list_lessons(session, tenant_id: uuid.UUID, *, limit: int = 100) -> list[tuple[ConsultationLesson, str | None]]:
    rows = (await session.execute(select(ConsultationLesson).where(ConsultationLesson.tenant_id == tenant_id)
                                  .order_by(ConsultationLesson.created_at.desc()).limit(limit))).scalars().all()
    return [(r, r.human_reply or await _human_reply(session, r)) for r in rows]


async def review_lesson(session, tenant_id: uuid.UUID, lesson_id: uuid.UUID, *, staff: str, draft: dict | None) -> ConsultationLesson:
    """A person decides. `draft` (written by staff, without anything identifying the customer) becomes a DRAFT reply that still needs approval;
    None rejects the candidate. Nothing is copied from the conversation into a reply by itself."""
    lesson = await session.scalar(select(ConsultationLesson).where(ConsultationLesson.lesson_id == lesson_id, ConsultationLesson.tenant_id == tenant_id))
    if lesson is None:
        raise ConsultationError("LESSON_NOT_FOUND", "الدرس غير موجود.", 404)
    if lesson.status != "pending":
        raise ConsultationError("ALREADY_REVIEWED", "تمت مراجعة هذا الدرس.")
    lesson.human_reply = await _human_reply(session, lesson)
    if draft is not None:
        lesson.reply_id = (await add_draft(session, tenant_id, staff=staff, notes=f"lesson candidate {lesson_id}", **draft)).reply_id
    lesson.status, lesson.reviewed_by, lesson.reviewed_at = "approved" if draft is not None else "rejected", staff[:255], _now()
    audit(session, tenant_id, f"lesson_{lesson.status}", "consultation_lesson", lesson_id, by=staff)
    await session.flush()
    return lesson
