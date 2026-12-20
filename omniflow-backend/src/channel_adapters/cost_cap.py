"""
Hard monthly cost cap per office for the PAID channels (X, SMS). The cap lives on the office's own connection row (`monthly_cap_halalas`, default LOW), the spend in the same row
(`spent_halalas` for `spent_month` = "YYYY-MM" UTC), and `reserve` is ONE atomic UPDATE: a send is allowed only if spent + cost still fits, otherwise nothing is added and the
caller refuses the send BEFORE calling the platform. `release` gives the reservation back when the platform call failed. Prices are estimates from settings (unverified): the cap
protects the office from a runaway bill, it is not an invoice.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import case, func, update

from src.channel_adapters.base import ChannelSendError
from src.shared.db.session import get_system_session


def month_key(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).strftime("%Y-%m")


class CapReached(ChannelSendError):
    """Refused before sending: the office's monthly cap would be exceeded. Not retryable, not an auth problem."""
    def __init__(self, label: str) -> None:
        super().__init__(f"سقف التكلفة الشهري لقناة {label} وصل حده، لم يُرسل الرد. ارفع السقف من إعدادات القناة أو انتظر الشهر الجديد.")


async def reserve(model, tenant_id: uuid.UUID, cost_halalas: int, label: str, *, now: datetime | None = None) -> None:
    m = month_key(now)
    same = model.spent_month == m
    spent_now = case((same, model.spent_halalas), else_=0)
    cap = model.monthly_cap_halalas
    ceiling = await _plan_ceiling(tenant_id)
    if ceiling is not None:                                  # the office's own cap can only LOWER what its plan allows (limit key xsms_spend_cap_halalas)
        cap = func.least(cap, ceiling)
    async with get_system_session() as s:
        res = await s.execute(update(model).where(model.tenant_id == tenant_id, spent_now + cost_halalas <= cap)
                              .values(spent_halalas=spent_now + cost_halalas, spent_month=m).returning(model.tenant_id))
        ok = res.first() is not None
    if not ok:
        from src.shared.observability import app_metrics

        await app_metrics.bump("quota_exhausted_total", f"cost_cap_{model.__tablename__.removesuffix('_connections')}")
        await _notify_once(tenant_id, label, m)
        raise CapReached(label)


async def _plan_ceiling(tenant_id: uuid.UUID) -> int | None:
    """The plan's X/SMS spend ceiling in halalas, or None (no limit / exempt / billing enforcement off / the lookup failed: a billing hiccup must not stop an office's sends)."""
    try:
        from src.shared.services.billing import quotas

        return await quotas.plan_limit(tenant_id, "xsms_spend_cap_halalas")
    except Exception:  # noqa: BLE001
        return None


async def release(model, tenant_id: uuid.UUID, cost_halalas: int, *, now: datetime | None = None) -> None:
    m = month_key(now)
    async with get_system_session() as s:
        await s.execute(update(model).where(model.tenant_id == tenant_id, model.spent_month == m, model.spent_halalas >= cost_halalas)
                        .values(spent_halalas=model.spent_halalas - cost_halalas))


async def _notify_once(tenant_id: uuid.UUID, label: str, month: str) -> None:
    try:
        from src.shared.db.session import get_tenant_session
        from src.shared.services import notifications

        async with get_tenant_session(tenant_id) as s:
            await notifications.notify_safe(s, tenant_id, "channel_cost_cap", f"وصلت لسقف تكلفة {label}", f"أُوقف الإرسال عبر {label} حتى نهاية الشهر لأن سقف التكلفة الشهري وصل حده. يمكنك رفعه من إعدادات القناة.",
                                            "/settings#channels", dedupe_key=f"cost_cap:{label}:{tenant_id}:{month}")
    except Exception:  # noqa: BLE001  (a notification problem must never change the refusal)
        pass
