"""Plan-limit enforcement for everything a tenant can add: properties, contacts, team seats, channels, campaigns.

`ensure_can_add` raises `QuotaExceeded` (mapped to HTTP 402 PLAN_LIMIT_REACHED by `to_http`). `remaining` lets bulk imports trim a
batch instead of failing the whole file. Exempt (grandfathered / internal) tenants are never limited, and BILLING_ENFORCE_LIMITS=false
switches the whole thing off. AI replies are NOT handled here — that hard cap sits in the LLM invoker (credits.py).

Contacts created by an inbound customer message are never blocked (dropping a real customer's first message would be worse than going
over the contact quota): they are counted, shown on the billing page, and block *manual* adds / imports until the plan is raised.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select

from src.shared.core.config import get_settings
from src.shared.db.models import BroadcastCampaign, Customer, Plan, PropertyListing, Subscription, Tenant
from src.shared.db.session import get_system_session
from src.shared.services.billing import catalog


# Channels that never count toward the plan's `channels` limit (owner decision: Telegram is free for now). One line to change later.
# `channels_in_use` counts only WhatsApp + Instagram/Messenger page, so a channel listed here must also stay out of that count.
# Channels linked through their own connection table (YouTube, TikTok, X, SMS): COUNTED by default; owner decision pending for the new ones (add the name to UNCOUNTED_CHANNELS to make one free).
CONNECTION_MODELS = {"youtube": "YoutubeConnection", "tiktok": "TiktokConnection", "x": "XConnection", "sms": "SmsConnection"}
UNCOUNTED_CHANNELS = frozenset({"telegram"})   # YouTube is COUNTED by default (like Meta channels); to make it free add "youtube" here (one line)


class QuotaExceeded(Exception):
    def __init__(self, resource: str, limit: int | None, used: int, *, unavailable: bool = False):
        self.resource, self.limit, self.used, self.unavailable = resource, limit, used, unavailable
        label = catalog.LABELS_AR.get(resource, resource)
        label_en = catalog.LABELS_EN.get(resource, resource)
        if unavailable:
            msg = f"«{label}» غير متاحة في باقتك الحالية. رقِّ الباقة من صفحة الفوترة."
            self.message_en = f"“{label_en}” is not available on your current plan. Upgrade from the billing page."
        else:
            msg = f"وصلت إلى حد {label} في باقتك ({limit}). رقِّ الباقة أو أضف سعة من صفحة الفوترة."
            self.message_en = f"You have reached the {label_en} limit of your plan ({limit}). Upgrade or add capacity from the billing page."
        super().__init__(msg)


def to_http(exc: QuotaExceeded) -> HTTPException:
    return HTTPException(status_code=402, detail={"code": "PLAN_LIMIT_REACHED", "resource": exc.resource, "limit": exc.limit,
                                                  "used": exc.used, "message": str(exc), "message_en": exc.message_en})


def enforcement_on() -> bool:
    cfg = get_settings()
    return bool(cfg.billing_gate_enabled and cfg.billing_enforce_limits)


async def limits_of(session, tenant_id: uuid.UUID) -> dict | None:
    """Effective limits for the tenant; None = unlimited."""
    if not enforcement_on():
        return None
    # 1) the caller's own session — sees a subscription row created earlier in the same (uncommitted) request, and never takes a lock.
    sub = await session.scalar(select(Subscription).where(Subscription.tenant_id == tenant_id))
    if sub is not None:
        plan = await session.scalar(select(Plan).where(Plan.code == sub.plan_code))
        return catalog.effective_limits(sub, plan)
    # 2) bare onboarding sessions carry no tenant GUC (RLS hides the row) and a brand-new tenant may not have its lazy trial row yet:
    #    `ensure_subscription` on a system session finds or creates it, so the trial caps apply from the very first action.
    from src.shared.services.billing import service

    async with get_system_session() as sysdb:
        sub = await service.ensure_subscription(sysdb, tenant_id)
        plan = await sysdb.scalar(select(Plan).where(Plan.code == sub.plan_code))
        return catalog.effective_limits(sub, plan)


async def count_of(session, tenant_id: uuid.UUID, resource: str) -> int:
    if resource == "properties":
        stmt = select(func.count()).select_from(PropertyListing).where(PropertyListing.tenant_id == tenant_id)
    elif resource == "contacts":
        stmt = select(func.count()).select_from(Customer).where(Customer.tenant_id == tenant_id, Customer.erased_at.is_(None))
    elif resource == "seats":
        from src.shared.services import team

        return (await team.seat_usage_raw(session, tenant_id))["used"]
    elif resource == "channels":
        return await channels_in_use(session, tenant_id)
    elif resource == "whatsapp_numbers":
        t = await session.scalar(select(Tenant).where(Tenant.tenant_id == tenant_id))
        return 1 if (t and t.whatsapp_phone_number_id) else 0
    elif resource == "campaigns":
        stmt = select(func.count()).select_from(BroadcastCampaign).where(BroadcastCampaign.tenant_id == tenant_id)
    else:
        raise ValueError(f"unknown resource {resource!r}")
    return int(await session.scalar(stmt) or 0)


async def channels_in_use(session, tenant_id: uuid.UUID) -> int:
    t = await session.scalar(select(Tenant).where(Tenant.tenant_id == tenant_id))
    if t is None:
        return 0
    n = int(bool(t.whatsapp_phone_number_id)) + int(bool(t.instagram_page_id))
    for kind in CONNECTION_MODELS:
        if kind not in UNCOUNTED_CHANNELS and await _has_connection(session, tenant_id, kind):
            n += 1
    return n


async def _has_connection(session, tenant_id: uuid.UUID, kind: str) -> bool:
    from src.shared.db import models

    model = getattr(models, CONNECTION_MODELS[kind], None)            # a channel whose table does not exist in this build simply is not there
    return bool(model is not None and await session.scalar(select(model.connection_id).where(model.tenant_id == tenant_id)))


async def remaining(session, tenant_id: uuid.UUID, resource: str) -> int | None:
    """Free capacity for a countable resource; None = unlimited."""
    limits = await limits_of(session, tenant_id)
    if limits is None or not limits.get(resource):
        return None
    return max(0, int(limits[resource]) - await count_of(session, tenant_id, resource))


async def ensure_can_add(session, tenant_id: uuid.UUID, resource: str, adding: int = 1) -> None:
    limits = await limits_of(session, tenant_id)
    if limits is None:
        return
    limit = limits.get(resource)
    if not limit:
        return
    used = await count_of(session, tenant_id, resource)
    if used + adding > int(limit):
        raise QuotaExceeded(resource, int(limit), used)


async def ensure_feature(session, tenant_id: uuid.UUID, feature: str) -> None:
    """Boolean features (`campaigns`): an explicit False blocks; a missing key means included."""
    limits = await limits_of(session, tenant_id)
    if limits is not None and limits.get(feature) is False:
        raise QuotaExceeded(feature, None, 0, unavailable=True)


async def ensure_channel_slot(session, tenant_id: uuid.UUID, kind: str) -> None:
    """Connecting a channel that is not connected yet must fit the plan's `channels` limit (trial: 1). `kind` = whatsapp | meta_page."""
    if kind in UNCOUNTED_CHANNELS:
        return
    limits = await limits_of(session, tenant_id)
    if limits is None or not limits.get("channels"):
        return
    t = await session.scalar(select(Tenant).where(Tenant.tenant_id == tenant_id))
    if kind in CONNECTION_MODELS:
        already = await _has_connection(session, tenant_id, kind)
    else:
        already = bool(t and (t.whatsapp_phone_number_id if kind == "whatsapp" else t.instagram_page_id))
    if already:
        return
    used = await channels_in_use(session, tenant_id)
    if used + 1 > int(limits["channels"]):
        raise QuotaExceeded("channels", int(limits["channels"]), used)


async def plan_limit(tenant_id: uuid.UUID, key: str) -> int | None:
    """A plan ceiling for code that has no DB session (media pipeline, paid-channel cost cap). None = unlimited / exempt / enforcement off.
    Reads the cached entitlements snapshot, so it costs one Redis read on the hot path."""
    if not enforcement_on():
        return None
    from src.shared.services.billing import entitlements

    snap = await entitlements.snapshot(tenant_id)
    if snap.get("exempt"):
        return None
    v = (snap.get("limits") or {}).get(key)
    return int(v) if isinstance(v, int) and not isinstance(v, bool) else None


async def _xsms_spent(session, tenant_id: uuid.UUID) -> int:
    from src.shared.db import models

    month = datetime.now(timezone.utc).strftime("%Y-%m")
    total = 0
    for name in ("XConnection", "SmsConnection"):
        model = getattr(models, name, None)
        if model is not None:
            total += int(await session.scalar(select(func.coalesce(func.sum(model.spent_halalas), 0)).where(model.tenant_id == tenant_id, model.spent_month == month)) or 0)
    return total


_BLOCK_TEXT = {
    "count": ("وصلت إلى حد {ar} في باقتك؛ لا يمكنك إضافة المزيد حتى ترقية الباقة.", "You have reached your plan's {en} limit; you cannot add more until you upgrade."),
    "media_seconds_per_month": ("وصلت إلى حد الرسائل الصوتية الشهري؛ سيطلب المساعد من العملاء كتابة رسائلهم حتى بداية الشهر القادم أو ترقية الباقة.",
                                "You have used this month's voice-note allowance; the assistant will ask customers to type until next month or until you upgrade."),
    "xsms_spend_cap_halalas": ("وصل إنفاق X والرسائل النصية إلى سقف باقتك؛ أُوقف الإرسال عبرهما حتى الشهر القادم أو ترقية الباقة.",
                               "X / SMS spending reached your plan's ceiling; sending through them is paused until next month or until you upgrade."),
}


async def snapshot(session, tenant_id: uuid.UUID) -> dict[str, Any]:
    """For the billing page: every limited resource with used / limit (+ bilingual labels), the usage-metered extras, and WHY something is blocked."""
    limits = await limits_of(session, tenant_id)
    out: dict[str, Any] = {"unlimited": limits is None, "resources": {}, "extras": {}, "blocks": []}
    if limits is None:
        return out
    for key in ("properties", "contacts", "seats", "channels", "whatsapp_numbers"):
        if limits.get(key):
            used = await count_of(session, tenant_id, key)
            over = used > int(limits[key])
            out["resources"][key] = {"used": used, "limit": int(limits[key]), "label_ar": catalog.LABELS_AR[key], "label_en": catalog.LABELS_EN[key], "over": over,
                                     "remaining": max(0, int(limits[key]) - used)}
            if used >= int(limits[key]):
                ar, en = _BLOCK_TEXT["count"]
                out["blocks"].append({"resource": key, "code": "limit_reached", "message_ar": ar.format(ar=catalog.LABELS_AR[key]), "message_en": en.format(en=catalog.LABELS_EN[key])})
    out["campaigns"] = limits.get("campaigns") is not False
    if limits.get("campaigns") is False:
        out["blocks"].append({"resource": "campaigns", "code": "not_in_plan", "message_ar": "الحملات التسويقية غير متاحة في باقتك الحالية.", "message_en": "Marketing campaigns are not available on your current plan."})
    # metered extras: voice-note seconds (Redis counter) and X/SMS spend (connection rows); a plan limit of 0 means "not included"
    if "media_seconds_per_month" in limits:
        try:
            from src.shared.services.media import pipeline

            used = (await pipeline.current_usage(tenant_id))["seconds"]
        except Exception:  # noqa: BLE001 - Redis down: show the limit without usage rather than failing the page
            used = 0
        lim = int(limits["media_seconds_per_month"])
        out["extras"]["media_seconds_per_month"] = {"used": used, "limit": lim, "unit": "seconds", "label_ar": catalog.LABELS_AR["media_seconds_per_month"],
                                                    "label_en": catalog.LABELS_EN["media_seconds_per_month"], "remaining": max(0, lim - used), "over": used >= lim}
        if used >= lim:
            ar, en = _BLOCK_TEXT["media_seconds_per_month"]
            out["blocks"].append({"resource": "media_seconds_per_month", "code": "limit_reached", "message_ar": ar, "message_en": en})
    if "xsms_spend_cap_halalas" in limits:
        spent, lim = await _xsms_spent(session, tenant_id), int(limits["xsms_spend_cap_halalas"])
        out["extras"]["xsms_spend_cap_halalas"] = {"used": spent, "limit": lim, "unit": "halalas", "label_ar": catalog.LABELS_AR["xsms_spend_cap_halalas"],
                                                   "label_en": catalog.LABELS_EN["xsms_spend_cap_halalas"], "remaining": max(0, lim - spent), "over": spent >= lim}
        if spent >= lim and lim > 0:
            ar, en = _BLOCK_TEXT["xsms_spend_cap_halalas"]
            out["blocks"].append({"resource": "xsms_spend_cap_halalas", "code": "limit_reached", "message_ar": ar, "message_en": en})
    return out


# ── HTTP-flavoured wrappers for routers ───────────────────────────────────────

async def guard_add(session, tenant_id: uuid.UUID, resource: str, adding: int = 1) -> None:
    try:
        await ensure_can_add(session, tenant_id, resource, adding)
    except QuotaExceeded as exc:
        raise to_http(exc) from exc


async def guard_feature(session, tenant_id: uuid.UUID, feature: str) -> None:
    try:
        await ensure_feature(session, tenant_id, feature)
    except QuotaExceeded as exc:
        raise to_http(exc) from exc


async def guard_channel(session, tenant_id: uuid.UUID, kind: str) -> None:
    try:
        await ensure_channel_slot(session, tenant_id, kind)
    except QuotaExceeded as exc:
        raise to_http(exc) from exc
