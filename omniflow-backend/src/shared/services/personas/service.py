from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import structlog
from sqlalchemy import func, select

from src.shared.db.models import AuditLog, ConsultationSettings, Persona, Plan, Subscription, Tenant

logger = structlog.get_logger(__name__)

TIER_ORDER = {"standard": 0, "signature": 1, "custom": 2}
REQUIRED_TIER = {"signature": "signature", "custom": "custom"}              # persona kind -> the lowest plan tier that may use it
TIER_PLAN_NAME_AR = {"signature": "باقة «صوت أحمد الصائغ»", "custom": "باقة «شخصية مخصصة»"}
MAX_STYLE_GUIDE = 6000
MAX_EXAMPLES = 8


class PersonaError(Exception):
    """A business-rule refusal with an Arabic message the dashboard can show as is."""

    def __init__(self, code: str, message_ar: str, status: int = 403) -> None:
        super().__init__(message_ar)
        self.code, self.message_ar, self.status = code, message_ar, status


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def plan_persona_tier(session, tenant_id: uuid.UUID) -> tuple[str, int]:
    """(persona_tier, max_personas) of the office's current plan. No subscription / unknown or retired plan -> ("standard", 1)."""
    sub = await session.scalar(select(Subscription).where(Subscription.tenant_id == tenant_id))
    if sub is None:
        return "standard", 1
    plan = await session.scalar(select(Plan).where(Plan.code == sub.plan_code))
    if plan is None or plan.persona_tier not in TIER_ORDER:
        return "standard", 1
    return plan.persona_tier, max(int(plan.max_personas or 1), 1)


def _entitled(plan_tier: str, persona: Persona) -> bool:
    return TIER_ORDER.get(plan_tier, 0) >= TIER_ORDER[REQUIRED_TIER[persona.kind]]


def _refusal(persona: Persona) -> PersonaError:
    return PersonaError("PERSONA_NOT_IN_PLAN", f"هذه الشخصية غير متاحة في باقتك الحالية. تحتاج إلى {TIER_PLAN_NAME_AR[REQUIRED_TIER[persona.kind]]} أو أعلى.")


def _usable_reason(persona: Persona, tenant_id: uuid.UUID, plan_tier: str) -> PersonaError | None:
    """Why this persona cannot be the office's active one right now (None = it can)."""
    if not persona.is_active:
        return PersonaError("PERSONA_INACTIVE", "هذه الشخصية غير مفعّلة.", 409)
    if persona.kind == "custom" and persona.owner_tenant_id != tenant_id:
        return PersonaError("PERSONA_NOT_FOUND", "الشخصية غير موجودة.", 404)
    if not _entitled(plan_tier, persona):
        return _refusal(persona)
    if persona.kind == "custom" and persona.consent_confirmed_at is None:
        return PersonaError("PERSONA_CONSENT_MISSING", "لا يمكن تفعيل هذه الشخصية قبل تأكيد موافقة صاحبها من فريق OmniFlow.", 409)
    return None


async def _style_gate(session, tenant_id: uuid.UUID, persona: Persona) -> PersonaError | None:
    """A style we wrote ourselves (not the client's) cannot go live before staff approve a style source for this office."""
    if not persona.unapproved_style:
        return None
    if await session.scalar(select(ConsultationSettings.style_approved_at).where(ConsultationSettings.tenant_id == tenant_id)) is not None:
        return None
    return PersonaError("PERSONA_STYLE_UNAPPROVED", "أسلوب هذه الشخصية لم يُعتمد بعد من مادة العميل. يعتمده فريق OmniFlow قبل التشغيل.", 409)


async def effective_persona(session, tenant_id: uuid.UUID) -> Persona | None:
    """The persona the assistant must use NOW, or None for the standard style. Re-checks the plan, the consent and the owner on every call, so a downgrade, a revoked
    consent or a deactivated persona silently returns the office to the standard style (and the stale pointer is cleared)."""
    persona_id = await session.scalar(select(Tenant.persona_id).where(Tenant.tenant_id == tenant_id))
    if persona_id is None:
        return None
    persona = await session.scalar(select(Persona).where(Persona.persona_id == persona_id))
    plan_tier, _ = await plan_persona_tier(session, tenant_id)
    if persona is None or _usable_reason(persona, tenant_id, plan_tier) is not None or await _style_gate(session, tenant_id, persona) is not None:
        tenant = await session.get(Tenant, tenant_id)
        if tenant is not None and tenant.persona_id is not None:
            tenant.persona_id = None
            session.add(AuditLog(tenant_id=tenant_id, actor_user_id=None, action="persona.reset_to_standard", entity_type="persona", entity_id=str(persona_id),
                                 details={"reason": "plan_downgrade_or_persona_unusable"}))
            logger.info("persona_reset_to_standard", tenant_id=str(tenant_id))
        return None
    return persona


async def assign_persona(session, tenant_id: uuid.UUID, persona_id: uuid.UUID | None, *, actor_user_id: uuid.UUID | None = None) -> Persona | None:
    """Make `persona_id` the office's active persona (None = back to the standard style). Raises PersonaError with an Arabic message when the plan/consent do not allow it."""
    tenant = await session.get(Tenant, tenant_id)
    if tenant is None:
        raise PersonaError("TENANT_NOT_FOUND", "المنشأة غير موجودة.", 404)
    if persona_id is None:
        tenant.persona_id = None
        session.add(AuditLog(tenant_id=tenant_id, actor_user_id=actor_user_id, action="persona.assigned", entity_type="persona", entity_id=None, details={"persona": None}))
        return None
    persona = await session.scalar(select(Persona).where(Persona.persona_id == persona_id))
    if persona is None or (persona.owner_tenant_id not in (None, tenant_id)):
        raise PersonaError("PERSONA_NOT_FOUND", "الشخصية غير موجودة.", 404)
    plan_tier, _ = await plan_persona_tier(session, tenant_id)
    problem = _usable_reason(persona, tenant_id, plan_tier) or await _style_gate(session, tenant_id, persona)
    if problem is not None:
        raise problem
    tenant.persona_id = persona.persona_id
    session.add(AuditLog(tenant_id=tenant_id, actor_user_id=actor_user_id, action="persona.assigned", entity_type="persona", entity_id=str(persona.persona_id),
                         details={"persona": persona.key, "kind": persona.kind}))
    return persona


async def available_for(session, tenant_id: uuid.UUID) -> dict[str, Any]:
    """What the "شخصية البوت" tab shows: every persona the office could see, whether the plan unlocks it, and the current choice."""
    plan_tier, max_personas = await plan_persona_tier(session, tenant_id)
    current = await effective_persona(session, tenant_id)
    rows = (await session.execute(select(Persona).where(Persona.is_active.is_(True)).order_by(Persona.kind, Persona.display_name))).scalars().all()
    items = []
    for p in rows:
        if p.owner_tenant_id not in (None, tenant_id):
            continue                                                                    # defence in depth on top of RLS
        entitled = _entitled(plan_tier, p)
        items.append({"persona_id": str(p.persona_id), "key": p.key, "kind": p.kind, "display_name": p.display_name, "locked": not entitled,
                      "required_plan_tier": REQUIRED_TIER[p.kind], "needs_consent": p.kind == "custom" and p.consent_confirmed_at is None,
                      "consent_confirmed": p.consent_confirmed_at is not None, "unapproved_style": p.unapproved_style, "selected": current is not None and p.persona_id == current.persona_id})
    owned = await session.scalar(select(func.count()).select_from(Persona).where(Persona.owner_tenant_id == tenant_id, Persona.is_active.is_(True))) or 0
    return {"plan_persona_tier": plan_tier, "max_personas": max_personas, "owned_personas": int(owned), "can_create": plan_tier == "custom" and owned < max_personas,
            "current_persona_id": str(current.persona_id) if current else None, "personas": items}


def _clean_examples(examples: list[Any] | None) -> list[dict[str, str]]:
    out = []
    for e in (examples or [])[:MAX_EXAMPLES]:
        if isinstance(e, dict) and str(e.get("customer", "")).strip() and str(e.get("reply", "")).strip():
            out.append({"customer": str(e["customer"]).strip()[:500], "reply": str(e["reply"]).strip()[:800]})
    return out


def _clean_text(value: str, what: str, limit: int) -> str:
    v = (value or "").strip()
    if not v:
        raise PersonaError("PERSONA_INVALID", f"{what} مطلوب.", 422)
    if len(v) > limit:
        raise PersonaError("PERSONA_INVALID", f"{what} أطول من {limit} حرفًا.", 422)
    return v


async def create_custom(session, tenant_id: uuid.UUID, *, key: str, display_name: str, style_guide: str, few_shot_examples: list[Any] | None = None,
                        actor_user_id: uuid.UUID | None = None) -> Persona:
    """A custom persona for this office. Needs the custom plan and a free slot; it stays unusable until OmniFlow staff confirm the person's consent."""
    plan_tier, max_personas = await plan_persona_tier(session, tenant_id)
    if plan_tier != "custom":
        raise PersonaError("PERSONA_NOT_IN_PLAN", f"إنشاء شخصية مخصصة يحتاج إلى {TIER_PLAN_NAME_AR['custom']}.")
    owned = await session.scalar(select(func.count()).select_from(Persona).where(Persona.owner_tenant_id == tenant_id, Persona.is_active.is_(True))) or 0
    if owned >= max_personas:
        raise PersonaError("PERSONA_LIMIT", f"وصلت إلى الحد الأقصى للشخصيات في باقتك ({max_personas}).", 409)
    key = _clean_text(key, "المعرّف", 60).lower().replace(" ", "-")
    clash = await session.scalar(select(Persona.persona_id).where(Persona.owner_tenant_id == tenant_id, Persona.key == key))
    if clash is not None:
        raise PersonaError("PERSONA_KEY_TAKEN", "يوجد لديك شخصية بنفس المعرّف.", 409)
    p = Persona(persona_id=uuid.uuid4(), key=key, kind="custom", display_name=_clean_text(display_name, "الاسم", 120),
                style_guide=_clean_text(style_guide, "دليل الأسلوب", MAX_STYLE_GUIDE), few_shot_examples=_clean_examples(few_shot_examples), owner_tenant_id=tenant_id, is_active=True)
    session.add(p)
    session.add(AuditLog(tenant_id=tenant_id, actor_user_id=actor_user_id, action="persona.created", entity_type="persona", entity_id=str(p.persona_id), details={"key": key}))
    await session.flush()
    return p


async def update_persona(session, persona: Persona, *, tenant_id: uuid.UUID | None, display_name: str | None = None, style_guide: str | None = None,
                         few_shot_examples: list[Any] | None = None, is_active: bool | None = None, actor: str | None = None) -> Persona:
    """Edit a persona. For a custom persona a change to the style or examples WITHDRAWS the consent (the person agreed to a specific text)."""
    changed_style = False
    if display_name is not None:
        persona.display_name = _clean_text(display_name, "الاسم", 120)
    if style_guide is not None and style_guide.strip() != persona.style_guide:
        persona.style_guide, changed_style = _clean_text(style_guide, "دليل الأسلوب", MAX_STYLE_GUIDE), True
    if few_shot_examples is not None:
        new = _clean_examples(few_shot_examples)
        changed_style = changed_style or new != (persona.few_shot_examples or [])
        persona.few_shot_examples = new
    if is_active is not None:
        persona.is_active = is_active
    if persona.kind == "custom" and changed_style and persona.consent_confirmed_at is not None:
        persona.consent_confirmed_at = None
        persona.consent_note = None
        persona.consent_confirmed_by = None
        if persona.owner_tenant_id:
            session.add(AuditLog(tenant_id=persona.owner_tenant_id, actor_user_id=None, action="persona.consent_withdrawn_on_edit", entity_type="persona",
                                 entity_id=str(persona.persona_id), details={"edited_by": actor}))
    persona.updated_at = _now()
    await session.flush()
    return persona


async def confirm_consent(session, persona: Persona, *, staff_email: str, note: str) -> Persona:
    """OmniFlow staff confirm the real person behind a custom persona agreed. Audit-logged on the owning office."""
    if persona.kind != "custom" or persona.owner_tenant_id is None:
        raise PersonaError("PERSONA_NO_CONSENT_NEEDED", "الموافقة مطلوبة للشخصيات المخصصة فقط.", 409)
    note = (note or "").strip()
    if len(note) < 5:
        raise PersonaError("PERSONA_INVALID", "اكتب ملاحظة الموافقة (كيف ومتى وافق صاحب الشخصية).", 422)
    persona.consent_confirmed_at, persona.consent_note, persona.consent_confirmed_by = _now(), note[:500], staff_email[:255]
    session.add(AuditLog(tenant_id=persona.owner_tenant_id, actor_user_id=None, action="persona.consent_confirmed", entity_type="persona", entity_id=str(persona.persona_id),
                         details={"by": staff_email, "note": note[:500], "persona": persona.key}))
    await session.flush()
    return persona


async def revoke_consent(session, persona: Persona, *, staff_email: str, note: str = "") -> Persona:
    persona.consent_confirmed_at = persona.consent_note = persona.consent_confirmed_by = None
    if persona.owner_tenant_id:
        session.add(AuditLog(tenant_id=persona.owner_tenant_id, actor_user_id=None, action="persona.consent_revoked", entity_type="persona", entity_id=str(persona.persona_id),
                             details={"by": staff_email, "note": (note or "")[:500]}))
    await session.flush()
    return persona
