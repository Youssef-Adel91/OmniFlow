"""
gateway/routers/consultation.py — staff only (allow-listed e-mails, 404 for everybody else): `/api/v1/admin/consultation/{tenant_id}`.

  GET    ""                         settings, what is still waiting for the client, approved-style gate
  PATCH  /settings                  handoff destination / channel / e-mail, client channel, voice sample and consent
  POST   /style-approval            the go-live gate for the Ahmed persona
  GET/POST /replies                 list / add a draft
  PUT    /replies/{id}              edit = new draft version
  POST   /replies/{id}/approve      /retire
  POST   /replies/seed-example      the one reply of the client document
  GET/POST /references              search / add (source and verification date required); DELETE /references/{id}
  GET    /lessons                   lesson candidates;  POST /lessons/{id}/approve (-> draft reply)  /reject
"""
from __future__ import annotations

import uuid
from datetime import date
from typing import Any, Literal, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from src.gateway.routers.support import StaffUser
from src.shared.db.models import ApprovedReply, ConsultationReference, ConsultationSettings, Tenant
from src.shared.db.session import get_system_session
from src.shared.services.consultation import service as svc

router = APIRouter(prefix="/api/v1/admin/consultation/{tenant_id}", tags=["Consultation pack (staff)"])


class SettingsBody(BaseModel):
    handoff_destination: Optional[str] = Field(default=None, max_length=500)       # who receives the case (shown to the customer)
    handoff_channel: Optional[Literal["", "email"]] = None                          # "" = the inbox "needs human" queue only
    handoff_email: Optional[str] = Field(default=None, max_length=255)
    client_channel: Optional[str] = Field(default=None, max_length=500)             # recorded; replies are not shaped per channel yet
    voice_sample_url: Optional[str] = Field(default=None, max_length=500)           # recorded; no voice is built
    voice_consent_note: Optional[str] = Field(default=None, max_length=500)


class NoteBody(BaseModel):
    note: str = Field(min_length=5, max_length=500)


class ReplyBody(BaseModel):
    topic: str = Field(min_length=2, max_length=80)
    stage: Literal["first_contact", "answer"] = "answer"
    title: str = Field(min_length=2, max_length=200)
    text_ar: str = Field(min_length=2, max_length=4000)
    professional_name: Optional[str] = Field(default=None, max_length=120)
    notes: Optional[str] = Field(default=None, max_length=1000)


class ReferenceBody(BaseModel):
    bank_name: str = Field(min_length=1, max_length=500)
    insurer_name: str = Field(min_length=1, max_length=500)
    document_type: str = Field(min_length=1, max_length=500)
    information_source: str = Field(min_length=1, max_length=500)
    verified_at: date


def _row(obj, *fields: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for f in fields:
        v = getattr(obj, f)
        out[f] = v.isoformat() if hasattr(v, "isoformat") else str(v) if isinstance(v, uuid.UUID) else v
    return out


def _reply(r: ApprovedReply) -> dict[str, Any]:
    return _row(r, "reply_id", "reply_key", "version", "topic", "stage", "title", "text_ar", "professional_name", "status", "approved_at", "approved_by", "notes")


def _reference(r: ConsultationReference) -> dict[str, Any]:
    return _row(r, "reference_id", "bank_name", "insurer_name", "document_type", "information_source", "verified_at", "added_by")


def _settings(s: ConsultationSettings) -> dict[str, Any]:
    return _row(s, *svc.EDITABLE_SETTINGS, "style_source_note", "style_approved_at", "style_approved_by")


async def _call(tenant_id: uuid.UUID, fn):
    """One system session, always scoped to the office in the URL (every service query names it)."""
    try:
        async with get_system_session() as s:
            if await s.scalar(select(Tenant.tenant_id).where(Tenant.tenant_id == tenant_id)) is None:
                raise svc.ConsultationError("TENANT_NOT_FOUND", "المنشأة غير موجودة.", 404)
            return await fn(s)
    except svc.ConsultationError as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": exc.message}) from exc


@router.get("")
async def overview(tenant_id: uuid.UUID, user: StaffUser) -> dict[str, Any]:
    async def run(s):
        cfg = await svc.get_settings_row(s, tenant_id)
        more = [r for r in await svc.approved(s, tenant_id) if r.topic != svc.EXAMPLE_REPLY["topic"]]
        waiting = {"handoff_destination": not cfg.handoff_destination, "voice_sample_and_consent": not (cfg.voice_sample_url and cfg.voice_consent_note),
                   "client_channel": not cfg.client_channel, "approved_replies_bank": not more}
        return {"settings": _settings(cfg), "waiting_for_client": waiting, "handoff_destination_confirmed": bool(cfg.handoff_destination),
                "style_approved": cfg.style_approved_at is not None}

    return await _call(tenant_id, run)


@router.patch("/settings")
async def patch_settings(tenant_id: uuid.UUID, body: SettingsBody, user: StaffUser) -> dict[str, Any]:
    async def run(s):
        return _settings(await svc.update_settings(s, tenant_id, body.model_dump(exclude_none=True), staff=user.email))

    return await _call(tenant_id, run)


@router.post("/style-approval")
async def style_approval(tenant_id: uuid.UUID, body: NoteBody, user: StaffUser) -> dict[str, Any]:
    async def run(s):
        return _settings(await svc.approve_style(s, tenant_id, staff=user.email, note=body.note))

    return await _call(tenant_id, run)


@router.get("/replies")
async def replies(tenant_id: uuid.UUID, user: StaffUser) -> dict[str, Any]:
    async def run(s):
        return {"replies": [_reply(r) for r in await svc.list_replies(s, tenant_id)]}

    return await _call(tenant_id, run)


@router.post("/replies", status_code=201)
async def add_reply(tenant_id: uuid.UUID, body: ReplyBody, user: StaffUser) -> dict[str, Any]:
    async def run(s):
        return _reply(await svc.add_draft(s, tenant_id, staff=user.email, **body.model_dump()))

    return await _call(tenant_id, run)


@router.post("/replies/seed-example", status_code=201)
async def seed_example(tenant_id: uuid.UUID, user: StaffUser) -> dict[str, Any]:
    async def run(s):
        return _reply(await svc.seed_example(s, tenant_id, staff=user.email))

    return await _call(tenant_id, run)


@router.put("/replies/{reply_id}")
async def edit_reply(tenant_id: uuid.UUID, reply_id: uuid.UUID, body: ReplyBody, user: StaffUser) -> dict[str, Any]:
    async def run(s):
        return _reply(await svc.edit_reply(s, tenant_id, reply_id, staff=user.email, **body.model_dump()))

    return await _call(tenant_id, run)


@router.post("/replies/{reply_id}/approve")
async def approve(tenant_id: uuid.UUID, reply_id: uuid.UUID, user: StaffUser) -> dict[str, Any]:
    async def run(s):
        return _reply(await svc.approve_reply(s, tenant_id, reply_id, staff=user.email))

    return await _call(tenant_id, run)


@router.post("/replies/{reply_id}/retire")
async def retire(tenant_id: uuid.UUID, reply_id: uuid.UUID, user: StaffUser) -> dict[str, Any]:
    async def run(s):
        return _reply(await svc.retire_reply(s, tenant_id, reply_id, staff=user.email))

    return await _call(tenant_id, run)


@router.get("/references")
async def references(tenant_id: uuid.UUID, user: StaffUser, q: str = "") -> dict[str, Any]:
    async def run(s):
        return {"references": [_reference(r) for r in await svc.search_references(s, tenant_id, q)]}

    return await _call(tenant_id, run)


@router.post("/references", status_code=201)
async def add_reference(tenant_id: uuid.UUID, body: ReferenceBody, user: StaffUser) -> dict[str, Any]:
    async def run(s):
        return _reference(await svc.add_reference(s, tenant_id, staff=user.email, **body.model_dump()))

    return await _call(tenant_id, run)


@router.delete("/references/{reference_id}", status_code=204)
async def remove_reference(tenant_id: uuid.UUID, reference_id: uuid.UUID, user: StaffUser) -> None:
    async def run(s):
        await s.execute(delete(ConsultationReference).where(ConsultationReference.reference_id == reference_id, ConsultationReference.tenant_id == tenant_id))
        svc.audit(s, tenant_id, "reference_removed", "consultation_reference", reference_id, by=user.email)

    await _call(tenant_id, run)


@router.get("/lessons")
async def lessons(tenant_id: uuid.UUID, user: StaffUser) -> dict[str, Any]:
    async def run(s):
        return {"lessons": [{**_row(r, "lesson_id", "conversation_id", "package", "status", "reviewed_by", "reviewed_at", "reply_id", "created_at"), "human_reply": reply}
                            for r, reply in await svc.list_lessons(s, tenant_id)]}

    return await _call(tenant_id, run)


@router.post("/lessons/{lesson_id}/approve")
async def approve_lesson(tenant_id: uuid.UUID, lesson_id: uuid.UUID, body: ReplyBody, user: StaffUser) -> dict[str, Any]:
    async def run(s):
        lesson = await svc.review_lesson(s, tenant_id, lesson_id, staff=user.email, draft=body.model_dump(exclude={"notes"}))
        return _row(lesson, "lesson_id", "status", "reply_id")

    return await _call(tenant_id, run)


@router.post("/lessons/{lesson_id}/reject")
async def reject_lesson(tenant_id: uuid.UUID, lesson_id: uuid.UUID, user: StaffUser) -> dict[str, Any]:
    async def run(s):
        return _row(await svc.review_lesson(s, tenant_id, lesson_id, staff=user.email, draft=None), "lesson_id", "status", "reply_id")

    return await _call(tenant_id, run)
