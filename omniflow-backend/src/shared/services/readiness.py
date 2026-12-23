"""Go-live readiness of one office: what is still missing before its bot may be switched on.

`evaluate(facts)` is pure (easy to test); `gather(session, tenant_id)` reads the facts. Every item says WHERE to fix it (`fix_url`, a dashboard path) and has Arabic and English text.
All items are HARD (they block "activate"), except the soft recommendation `bot_tested`.
"""
from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

from sqlalchemy import func, select

from src.shared.core.config import get_settings


@dataclass
class Facts:
    persona_has_unapproved_style: bool = False
    style_approved: bool = False
    consultation_pack_on: bool = False
    approved_replies: int = 0
    handoff_destination: str = ""
    handoff_channel: str = ""
    staff_users: int = 0
    channels_connected: list[str] = field(default_factory=list)
    channels_unhealthy: list[str] = field(default_factory=list)
    plan_mode: str = "full"                 # full | read_only | blocked (entitlements)
    plan_reason: str | None = None
    business_hours_set: bool = False
    legal_accepted_version: str | None = None
    legal_current_version: str = ""
    media_reviewed: bool = False
    bot_tested: bool = False


def _item(key: str, ok: bool, title_ar: str, title_en: str, missing_ar: str, missing_en: str, fix_url: str, *, hard: bool = True, ok_ar: str = "جاهز", ok_en: str = "Ready") -> dict[str, Any]:
    return {"key": key, "status": "ok" if ok else "missing", "hard": hard, "title_ar": title_ar, "title_en": title_en,
            "detail_ar": ok_ar if ok else missing_ar, "detail_en": ok_en if ok else missing_en, "fix_url": fix_url}


def evaluate(f: Facts) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    items.append(_item("persona_style", not (f.persona_has_unapproved_style and not f.style_approved),
                       "اعتماد أسلوب الشخصية", "Persona style approved",
                       "أسلوب الشخصية المختارة لم يُعتمد بعد من مادة العميل (unapproved_style). يعتمده فريق OmniFlow قبل التشغيل.",
                       "The selected persona's style is not approved yet (unapproved_style). The OmniFlow team approves it before go-live.",
                       "/settings#persona"))
    if f.consultation_pack_on:
        items.append(_item("approved_replies", f.approved_replies > 0, "ردود معتمدة", "Approved replies",
                           "لا توجد ردود معتمدة. المساعد لا يكتب ردًا حرًا في وضع الاستشارة، فلن يجد ما يرسله.",
                           "There are no approved replies. In consultation mode the assistant never writes a free answer, so it would have nothing to send.",
                           "/settings#persona", ok_ar=f"{f.approved_replies} رد معتمد", ok_en=f"{f.approved_replies} approved replies"))
    else:
        items.append(_item("approved_replies", True, "ردود معتمدة", "Approved replies", "", "", "/settings#persona",
                           ok_ar="غير مطلوبة لهذه الشخصية", ok_en="Not needed for this persona"))
    if f.consultation_pack_on:
        ok = bool(f.handoff_destination.strip() and f.handoff_channel.strip())
        items.append(_item("handoff_recipient", ok, "مستلم التحويل لموظف", "Handoff recipient",
                           "لم يُحدَّد مستلم التحويل وقناته (واتساب/تيليجرام/بريد). بدونه لن يصل أي تحويل لأحد.",
                           "No handoff recipient and channel set (WhatsApp/Telegram/email). Without it nobody receives a handoff.", "/settings#hours"))
    else:
        items.append(_item("handoff_recipient", f.staff_users > 0, "مستلم التحويل لموظف", "Handoff recipient",
                           "لا يوجد موظف فعّال يستلم التحويلات. أضف عضوًا للفريق.", "No active staff member to receive handoffs. Add a team member.", "/settings#team",
                           ok_ar=f"{f.staff_users} موظف فعّال", ok_en=f"{f.staff_users} active staff"))
    chan_ok = bool(f.channels_connected) and not f.channels_unhealthy
    if not f.channels_connected:
        miss_ar, miss_en = "لا توجد قناة مربوطة. اربط واتساب أو أي قناة أخرى.", "No channel is connected. Connect WhatsApp or another channel."
    else:
        bad = "، ".join(f.channels_unhealthy)
        miss_ar, miss_en = f"قناة تحتاج إعادة ربط: {bad}.", f"A channel needs reconnecting: {bad}."
    items.append(_item("channel", chan_ok, "قناة مربوطة وسليمة", "A connected, healthy channel", miss_ar, miss_en, "/settings#channels",
                       ok_ar="، ".join(f.channels_connected), ok_en=", ".join(f.channels_connected)))
    items.append(_item("plan", f.plan_mode != "blocked", "اشتراك فعّال", "Active plan",
                       f"الاشتراك غير فعّال ({f.plan_reason or 'محظور'}). جدّد من صفحة الفوترة.", f"The subscription is not active ({f.plan_reason or 'blocked'}). Renew from the billing page.", "/settings#billing"))
    items.append(_item("business_hours", f.business_hours_set, "ساعات العمل", "Business hours",
                       "لم تُضبط ساعات العمل بعد.", "Business hours have not been set.", "/settings#hours"))
    legal_ok = bool(f.legal_accepted_version) and f.legal_accepted_version == f.legal_current_version
    items.append(_item("legal", legal_ok, "قبول الشروط والخصوصية", "Terms & privacy accepted",
                       "لم تقبل الشروط وسياسة الخصوصية (أو صدرت نسخة جديدة).", "Terms and privacy policy not accepted yet (or a new version was published).", "/settings#privacy"))
    items.append(_item("media", f.media_reviewed, "مراجعة إعدادات الرسائل الصوتية والصور", "Voice & image settings reviewed",
                       "لم تراجع إعدادات الرسائل الصوتية والصور (الخصوصية والحدود). افتح الصفحة واحفظها مرة.",
                       "Voice and image settings (privacy, limits) were not reviewed. Open the page and save it once.", "/settings#ai"))
    items.append(_item("bot_tested", f.bot_tested, "تجربة البوت", "Bot tried out", "يُنصح بتجربة البوت قبل التشغيل.", "We recommend trying the bot before going live.", "/settings#ai", hard=False))
    missing_hard = [i["key"] for i in items if i["hard"] and i["status"] != "ok"]
    return {"items": items, "ready": not missing_hard, "missing_hard": missing_hard, "done": sum(1 for i in items if i["status"] == "ok"), "total": len(items)}


async def gather(session, tenant_id: uuid.UUID) -> Facts:
    from src.shared.db import models
    from src.shared.services import channel_health, tenant_prefs
    from src.shared.services import whatsapp_credentials
    from src.shared.services.billing import entitlements, quotas

    cfg = get_settings()
    t = await session.scalar(select(models.Tenant).where(models.Tenant.tenant_id == tenant_id))
    f = Facts(legal_current_version=cfg.legal_version)
    if t is None:
        return f
    f.legal_accepted_version = t.legal_accepted_version if t.legal_accepted_at else None
    f.bot_tested = bool((t.onboarding_state or {}).get("bot_tested_at"))
    cs = await session.scalar(select(models.ConsultationSettings).where(models.ConsultationSettings.tenant_id == tenant_id))
    f.style_approved = bool(cs and cs.style_approved_at)
    f.handoff_destination, f.handoff_channel = (cs.handoff_destination if cs else ""), (cs.handoff_channel if cs else "")
    if t.persona_id:
        persona = await session.scalar(select(models.Persona).where(models.Persona.persona_id == t.persona_id))
        if persona is not None:
            f.persona_has_unapproved_style = bool(persona.unapproved_style)
            from src.shared.services.personas import seed_data

            f.consultation_pack_on = persona.key == seed_data.KEY
    if f.consultation_pack_on:
        f.approved_replies = int(await session.scalar(select(func.count()).select_from(models.ApprovedReply).where(
            models.ApprovedReply.tenant_id == tenant_id, models.ApprovedReply.status == "approved")) or 0)
    f.staff_users = int(await session.scalar(select(func.count()).select_from(models.TenantUser).where(
        models.TenantUser.tenant_id == tenant_id, models.TenantUser.is_active.is_(True))) or 0)

    connected: list[tuple[str, str]] = []                    # (health channel key, label)
    if whatsapp_credentials.is_connected(t):
        connected.append(("whatsapp", "واتساب"))
    if t.instagram_page_id and t.instagram_page_access_token:
        connected.append(("facebook", "فيسبوك/إنستجرام"))
    for kind, model_name in {**quotas.CONNECTION_MODELS, "telegram": "TelegramConnection"}.items():
        model = getattr(models, model_name, None)
        if model is not None and await session.scalar(select(model.connection_id).where(model.tenant_id == tenant_id)):
            connected.append((kind, channel_health.CHANNEL_LABEL_AR.get(kind, kind)))
    for key, label in connected:
        f.channels_connected.append(label)
        if await channel_health.get_failure(tenant_id, key):
            f.channels_unhealthy.append(label)
    snap = await entitlements.snapshot(tenant_id)
    f.plan_mode, f.plan_reason = snap.get("mode", "full"), snap.get("reason")
    row = await session.scalar(select(models.TenantPreferences).where(models.TenantPreferences.tenant_id == tenant_id))
    f.business_hours_set = bool(row and row.business_hours)
    f.media_reviewed = bool(tenant_prefs.with_defaults("media", getattr(row, "media", None) if row else None).get("reviewed"))
    return f


async def report(session, tenant_id: uuid.UUID) -> dict[str, Any]:
    from src.shared.db.models import Tenant

    out = evaluate(await gather(session, tenant_id))
    t = await session.scalar(select(Tenant).where(Tenant.tenant_id == tenant_id))
    out["activated_at"] = t.bot_activated_at.isoformat() if t is not None and t.bot_activated_at else None
    out["gate_enforced"] = bool(get_settings().go_live_gate_enabled)
    out["legal_version"] = get_settings().legal_version
    return out


async def bot_is_live(tenant_id: uuid.UUID) -> bool:
    """False only when the go-live gate is ON and this office never activated its bot. Used by the LLM invoker; fails open (a lookup problem never silences an office)."""
    if not get_settings().go_live_gate_enabled:
        return True
    try:
        from src.shared.db.models import Tenant
        from src.shared.db.session import get_system_session

        async with get_system_session() as s:
            at = await s.scalar(select(Tenant.bot_activated_at).where(Tenant.tenant_id == tenant_id))
        return at is not None
    except Exception:  # noqa: BLE001
        return True
