"""
gateway/routers/readiness.py — go-live readiness of the caller's office (prefix /api/v1/readiness).

    GET  /                what is still missing (admin / auditor)
    POST /activate        switch the bot on; 409 + the missing items while a hard item is red (admin)
    POST /deactivate      switch it off again (admin)
    POST /accept-legal    record that the admin accepted the current terms + privacy version (admin)
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from src.gateway.dependencies import AuthTenantSession, CurrentUser
from src.shared.core.config import get_settings
from src.shared.core.enums import TenantUserRole
from src.shared.db.models import AuditLog, Tenant
from src.shared.services import readiness

router = APIRouter(prefix="/api/v1/readiness", tags=["Readiness"])


def _admin(user: CurrentUser) -> None:
    if user.role != TenantUserRole.ADMIN:
        raise HTTPException(status_code=403, detail={"code": "FORBIDDEN", "message": "للمدير فقط", "message_en": "Admins only"})


async def _tenant(session, user) -> Tenant:
    t = await session.scalar(select(Tenant).where(Tenant.tenant_id == user.tenant_id))
    if t is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "الشركة غير موجودة"})
    return t


@router.get("", summary="What is still missing before this office can go live")
async def get_readiness(user: CurrentUser, session: AuthTenantSession) -> dict:
    if user.role not in (TenantUserRole.ADMIN, TenantUserRole.AUDITOR):
        raise HTTPException(status_code=403, detail={"code": "FORBIDDEN", "message": "للمدير فقط", "message_en": "Admins only"})
    return await readiness.report(session, user.tenant_id)


@router.post("/accept-legal", summary="Record acceptance of the current terms and privacy version")
async def accept_legal(user: CurrentUser, session: AuthTenantSession) -> dict:
    _admin(user)
    t = await _tenant(session, user)
    t.legal_accepted_at, t.legal_accepted_version = datetime.now(timezone.utc), get_settings().legal_version
    t.legal_accepted_by = str(getattr(user, "user_id", ""))[:255]
    session.add(AuditLog(tenant_id=user.tenant_id, actor_user_id=getattr(user, "user_id", None), action="readiness.legal_accepted", entity_type="tenant",
                         entity_id=str(user.tenant_id), details={"version": t.legal_accepted_version}))
    await session.flush()
    return {"accepted_version": t.legal_accepted_version}


@router.post("/activate", summary="Switch the bot on (refused while a hard item is missing)")
async def activate(user: CurrentUser, session: AuthTenantSession) -> dict:
    _admin(user)
    rep = await readiness.report(session, user.tenant_id)
    if not rep["ready"]:
        raise HTTPException(status_code=409, detail={
            "code": "NOT_READY", "message": "لا يمكن تفعيل البوت قبل إكمال البنود المطلوبة.", "message_en": "The bot cannot be activated until the required items are done.",
            "missing": [i for i in rep["items"] if i["hard"] and i["status"] != "ok"]})
    t = await _tenant(session, user)
    t.bot_activated_at = t.bot_activated_at or datetime.now(timezone.utc)
    session.add(AuditLog(tenant_id=user.tenant_id, actor_user_id=getattr(user, "user_id", None), action="readiness.bot_activated", entity_type="tenant", entity_id=str(user.tenant_id), details={}))
    await session.flush()
    return {"activated_at": t.bot_activated_at.isoformat()}


@router.post("/deactivate", summary="Switch the bot off")
async def deactivate(user: CurrentUser, session: AuthTenantSession) -> dict:
    _admin(user)
    t = await _tenant(session, user)
    t.bot_activated_at = None
    session.add(AuditLog(tenant_id=user.tenant_id, actor_user_id=getattr(user, "user_id", None), action="readiness.bot_deactivated", entity_type="tenant", entity_id=str(user.tenant_id), details={}))
    await session.flush()
    return {"activated_at": None}
