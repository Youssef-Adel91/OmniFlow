"""
gateway/routers/personas.py — "شخصية البوت": which persona (speaking style) the assistant uses, by plan.

Office side (`/api/v1/personas`):
  GET   /                      personas the office can see, locked / unlocked by its plan, and the current choice
  PUT   /current               choose a persona (admin); a persona outside the plan or without consent is refused with an Arabic message
  POST  /preview               a short trial reply in a persona's style (admin; rate-limited, nothing is stored or billed to a customer)
  POST  /custom                create a custom persona (admin; custom plan only; unusable until staff confirm consent)
  PATCH /custom/{id}           edit it (editing the style withdraws the consent)

Staff side (`/api/v1/admin/personas`, allow-listed e-mails only, 404 for everybody else):
  GET   ""                     every persona across offices
  PATCH /{id}                  edit any persona (e.g. replace the shared Ahmed style guide)
  POST  /{id}/consent          record the real person's consent (note required) — audit-logged
  POST  /{id}/revoke-consent   withdraw it
"""
from __future__ import annotations

import uuid
from typing import Any, Optional

import structlog
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from src.gateway.dependencies import AdminUser, AuthTenantSession, CurrentUser
from src.gateway.routers.support import StaffUser
from src.shared.db.models import Persona, Tenant
from src.shared.db.session import get_system_session
from src.shared.redis_client import redis_mgr
from src.shared.services.personas import service as svc

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/v1/personas", tags=["Personas"])
admin_router = APIRouter(prefix="/api/v1/admin/personas", tags=["Personas (staff)"])
PREVIEW_PER_HOUR = 10


def _http(exc: svc.PersonaError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"code": exc.code, "message": exc.message_ar})


class CurrentBody(BaseModel):
    persona_id: Optional[uuid.UUID] = None            # null = back to the standard style


class PreviewBody(BaseModel):
    persona_id: Optional[uuid.UUID] = None
    message: str = Field(min_length=1, max_length=300)


class Example(BaseModel):
    customer: str = Field(max_length=500)
    reply: str = Field(max_length=800)


class CustomBody(BaseModel):
    key: str = Field(min_length=2, max_length=60)
    display_name: str = Field(min_length=2, max_length=120)
    style_guide: str = Field(min_length=10, max_length=svc.MAX_STYLE_GUIDE)
    few_shot_examples: list[Example] = Field(default_factory=list, max_length=svc.MAX_EXAMPLES)


class EditBody(BaseModel):
    display_name: Optional[str] = Field(default=None, max_length=120)
    style_guide: Optional[str] = Field(default=None, max_length=svc.MAX_STYLE_GUIDE)
    few_shot_examples: Optional[list[Example]] = Field(default=None, max_length=svc.MAX_EXAMPLES)
    is_active: Optional[bool] = None


class ConsentBody(BaseModel):
    note: str = Field(min_length=5, max_length=500)


def _full(p: Persona) -> dict[str, Any]:
    return {"persona_id": str(p.persona_id), "key": p.key, "kind": p.kind, "display_name": p.display_name, "style_guide": p.style_guide,
            "few_shot_examples": p.few_shot_examples or [], "owner_tenant_id": str(p.owner_tenant_id) if p.owner_tenant_id else None, "is_active": p.is_active,
            "consent_confirmed_at": p.consent_confirmed_at.isoformat() if p.consent_confirmed_at else None, "consent_note": p.consent_note,
            "consent_confirmed_by": p.consent_confirmed_by}


# ── office side ─────────────────────────────────────────────────────────────────────────────────────────────────────
@router.get("", summary="Personas visible to this office, with plan locks and the current choice")
async def list_personas(user: CurrentUser, session: AuthTenantSession) -> dict[str, Any]:
    return await svc.available_for(session, user.tenant_id)


@router.put("/current", summary="Choose the active persona (admin)")
async def set_current(body: CurrentBody, user: AdminUser, session: AuthTenantSession) -> dict[str, Any]:
    try:
        await svc.assign_persona(session, user.tenant_id, body.persona_id, actor_user_id=user.user_id)
    except svc.PersonaError as exc:
        raise _http(exc) from exc
    await session.flush()
    return await svc.available_for(session, user.tenant_id)


@router.post("/preview", summary="A short trial reply in a persona's style (admin)")
async def preview(body: PreviewBody, user: AdminUser, session: AuthTenantSession) -> dict[str, Any]:
    from src.ai_engine import prompt_layers
    from src.ai_engine.company_context import compose_system_prompt, get_company_context, get_tenant_persona
    from src.ai_workers.llm_invoker.client import gemini_client
    from src.shared.core.enums import RoutingTier

    persona: Persona | None = None
    if body.persona_id is not None:
        persona = await session.scalar(select(Persona).where(Persona.persona_id == body.persona_id))
        if persona is None or persona.owner_tenant_id not in (None, user.tenant_id) or not persona.is_active:
            raise _http(svc.PersonaError("PERSONA_NOT_FOUND", "الشخصية غير موجودة.", 404))
        plan_tier, _ = await svc.plan_persona_tier(session, user.tenant_id)
        if not svc._entitled(plan_tier, persona):
            raise _http(svc._refusal(persona))
    used = await redis_mgr.incr_counter(f"persona:preview:{user.tenant_id}", ttl=3600)
    if used is not None and used > PREVIEW_PER_HOUR:
        raise HTTPException(status_code=429, detail={"code": "PREVIEW_RATE_LIMITED", "message": "وصلت إلى الحد الأقصى للمعاينات هذه الساعة. حاول لاحقًا."})
    base = (await get_tenant_persona(user.tenant_id) or "").strip() or "أنت المساعد الذكي لهذا المكتب العقاري. تتحدث بأسلوب مهني ودافئ وموجز."
    context = compose_system_prompt(base, await get_company_context(user.tenant_id))
    persona_text = prompt_layers.persona_layer(persona.display_name, persona.style_guide, persona.few_shot_examples) if persona else None
    prompt = prompt_layers.compose_layers(prompt_layers.system_rules(), persona_text, context)
    try:
        resp = await gemini_client.generate_response(messages=[{"role": "user", "parts": [{"text": body.message}]}], tier=RoutingTier.L1_TRIAGE, system_prompt=prompt,
                                                     tenant_context={}, rag_context=None)
    except Exception as exc:  # noqa: BLE001
        logger.warning("persona_preview_failed", error=type(exc).__name__)
        raise HTTPException(status_code=503, detail={"code": "PREVIEW_UNAVAILABLE", "message": "تعذّرت المعاينة الآن. حاول بعد قليل."}) from exc
    return {"reply": resp.text, "persona_id": str(persona.persona_id) if persona else None}


@router.post("/custom", status_code=201, summary="Create a custom persona (admin, custom plan)")
async def create_custom(body: CustomBody, user: AdminUser, session: AuthTenantSession) -> dict[str, Any]:
    try:
        p = await svc.create_custom(session, user.tenant_id, key=body.key, display_name=body.display_name, style_guide=body.style_guide,
                                    few_shot_examples=[e.model_dump() for e in body.few_shot_examples], actor_user_id=user.user_id)
    except svc.PersonaError as exc:
        raise _http(exc) from exc
    return _full(p)


@router.patch("/custom/{persona_id}", summary="Edit one of the office's own custom personas (admin)")
async def edit_custom(persona_id: uuid.UUID, body: EditBody, user: AdminUser, session: AuthTenantSession) -> dict[str, Any]:
    p = await session.scalar(select(Persona).where(Persona.persona_id == persona_id, Persona.owner_tenant_id == user.tenant_id))
    if p is None:
        raise _http(svc.PersonaError("PERSONA_NOT_FOUND", "الشخصية غير موجودة.", 404))
    try:
        await svc.update_persona(session, p, tenant_id=user.tenant_id, display_name=body.display_name, style_guide=body.style_guide,
                                 few_shot_examples=[e.model_dump() for e in body.few_shot_examples] if body.few_shot_examples is not None else None,
                                 is_active=body.is_active, actor=str(user.user_id))
    except svc.PersonaError as exc:
        raise _http(exc) from exc
    return _full(p)


# ── staff side ──────────────────────────────────────────────────────────────────────────────────────────────────────
@admin_router.get("", summary="Staff: every persona")
async def admin_list(user: StaffUser) -> dict[str, Any]:
    async with get_system_session() as s:
        rows = (await s.execute(select(Persona).order_by(Persona.kind, Persona.created_at))).scalars().all()
        names = {r[0]: r[1] for r in (await s.execute(select(Tenant.tenant_id, Tenant.business_name))).all()}
        return {"personas": [{**_full(p), "owner_name": names.get(p.owner_tenant_id)} for p in rows]}


@admin_router.patch("/{persona_id}", summary="Staff: edit a persona (e.g. replace the shared Ahmed style guide)")
async def admin_edit(persona_id: uuid.UUID, body: EditBody, user: StaffUser) -> dict[str, Any]:
    async with get_system_session() as s:
        p = await s.scalar(select(Persona).where(Persona.persona_id == persona_id))
        if p is None:
            raise _http(svc.PersonaError("PERSONA_NOT_FOUND", "الشخصية غير موجودة.", 404))
        try:
            await svc.update_persona(s, p, tenant_id=p.owner_tenant_id, display_name=body.display_name, style_guide=body.style_guide,
                                     few_shot_examples=[e.model_dump() for e in body.few_shot_examples] if body.few_shot_examples is not None else None,
                                     is_active=body.is_active, actor=user.email)
        except svc.PersonaError as exc:
            raise _http(exc) from exc
        await s.commit()
        return _full(p)


@admin_router.post("/{persona_id}/consent", summary="Staff: record that the real person behind a custom persona agreed")
async def admin_consent(persona_id: uuid.UUID, body: ConsentBody, user: StaffUser) -> dict[str, Any]:
    async with get_system_session() as s:
        p = await s.scalar(select(Persona).where(Persona.persona_id == persona_id))
        if p is None:
            raise _http(svc.PersonaError("PERSONA_NOT_FOUND", "الشخصية غير موجودة.", 404))
        try:
            await svc.confirm_consent(s, p, staff_email=user.email, note=body.note)
        except svc.PersonaError as exc:
            raise _http(exc) from exc
        await s.commit()
        return _full(p)


@admin_router.post("/{persona_id}/revoke-consent", summary="Staff: withdraw the consent (the persona stops being used at once)")
async def admin_revoke(persona_id: uuid.UUID, body: ConsentBody, user: StaffUser) -> dict[str, Any]:
    async with get_system_session() as s:
        p = await s.scalar(select(Persona).where(Persona.persona_id == persona_id))
        if p is None:
            raise _http(svc.PersonaError("PERSONA_NOT_FOUND", "الشخصية غير موجودة.", 404))
        await svc.revoke_consent(s, p, staff_email=user.email, note=body.note)
        await s.commit()
        return _full(p)
