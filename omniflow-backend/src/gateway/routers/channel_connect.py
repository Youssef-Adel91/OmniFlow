"""
gateway/routers/channel_connect.py — "ربط القنوات": one place that tells an office, in plain Arabic, where each of WhatsApp / Instagram / Messenger stands
and lets it ask OmniFlow staff to connect a channel it cannot (yet) connect itself.

Office side (`/api/v1/channels`):
  GET  /overview                         the three cards: connected / not_connected / needs_renewal / pending
  POST /connection-requests              "اطلب الربط" (admin of the office) — saved, staff are e-mailed
  POST /connection-requests/{id}/cancel  withdraw an open request

Staff side (`/api/v1/admin/channel-requests`, allow-listed e-mails only, 404 for everybody else):
  GET  ""                                requests across all offices
  POST /{id}/connect-whatsapp            test the number with Meta, store it on the office, close the request, tell the office
  POST /{id}/close                       close without a Graph step (reject, or an Instagram/Messenger request handled another way)

The raw credentials (number id / WABA id / token) are only ever typed in the STAFF panel; nothing here asks an office for them.
"""
from __future__ import annotations

import asyncio
import re
import uuid
from datetime import datetime, timezone
from typing import Annotated, Any, Literal, Optional

import structlog
from fastapi import APIRouter, HTTPException, Path, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.gateway.dependencies import AuthTenantSession, CurrentUser
from src.gateway.routers.settings import _normalize_e164
from src.gateway.routers.support import StaffUser, _staff_emails
from src.shared.core.config import get_settings
from src.shared.core.enums import TenantUserRole
from src.channel_adapters.telegram import service as telegram_service
from src.channel_adapters import cost_cap, oauth2
from src.channel_adapters.tiktok import service as tiktok_service
from src.channel_adapters.sms import service as sms_service
from src.channel_adapters.x import service as x_service
from src.channel_adapters.youtube import oauth as yt_oauth
from src.channel_adapters.youtube import service as yt_service
from src.shared.db import models
from src.shared.db.models import AuditLog, ChannelConnectionRequest, TelegramConnection, Tenant, YoutubeConnection
from src.shared.db.session import get_system_session
from src.shared.security.crypto import encrypt_secret
from src.shared.services import channel_health, email_sender, meta_whatsapp_check, notifications, whatsapp_credentials
from src.shared.services.billing import quotas

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/v1/channels", tags=["Channels"])
admin_router = APIRouter(prefix="/api/v1/admin/channel-requests", tags=["Channels (staff)"])

CHANNELS: tuple[str, ...] = ("whatsapp", "instagram", "messenger", "telegram", "youtube")
CHANNEL_LABEL_AR = {"whatsapp": "واتساب", "instagram": "إنستجرام", "messenger": "ماسنجر", "telegram": "تيليجرام", "youtube": "يوتيوب", "tiktok": "تيك توك", "x": "X", "sms": "الرسائل القصيرة"}
# Channels behind a feature flag that offices cannot see until the owner switches it on (flag + platform app configured): name -> (service module, connection model name).
# Each module offers `available()`, `PROVIDER` (OAuth channels), `connect_from_code`, `disconnect`.
FLAGGED: dict[str, tuple[Any, str]] = {"tiktok": (tiktok_service, "TiktokConnection"), "x": (x_service, "XConnection"), "sms": (sms_service, "SmsConnection")}
_DIGITS = re.compile(r"^\d{5,30}$")


def _err(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def _require_office_admin(user: Any) -> None:
    if getattr(user, "role", None) != TenantUserRole.ADMIN:
        raise _err(403, "FORBIDDEN", "ربط القنوات وطلب الربط لمدير الحساب فقط.")


# ══════════════════════════════════════════════════════════════════════════════
# The cards (pure: easy to test, no I/O)
# ══════════════════════════════════════════════════════════════════════════════

def card_state(*, connected: bool, linked: bool, failing: bool, pending: bool) -> str:
    """
    connected  — a usable link exists (nothing stored that Meta already refused)
    linked     — something is stored for the channel, usable or not (so "needs_renewal" can be told apart from "never connected")
    failing    — channel_health says Meta recently refused this channel's token
    pending    — an open "اطلب الربط" request exists
    """
    if connected and not failing:
        return "connected"
    if pending:
        return "pending"
    if linked:
        return "needs_renewal"
    return "not_connected"


def whatsapp_self_service() -> bool:
    cfg = get_settings()
    return bool(cfg.feature_whatsapp_embedded_signup and cfg.meta_app_id and cfg.meta_es_config_id and cfg.meta_app_secret)


def facebook_self_service() -> bool:
    cfg = get_settings()
    return bool(cfg.meta_app_id and cfg.meta_app_secret and cfg.meta_oauth_redirect_uri)


def request_dict(r: Any) -> dict[str, Any]:
    return {
        "request_id": str(r.request_id), "channel": r.channel, "status": r.status, "contact_phone": r.contact_phone,
        "display_name": r.display_name, "preferred_time": r.preferred_time, "notes": r.notes,
        "admin_note": r.admin_note, "created_at": r.created_at.isoformat() if r.created_at else None,
        "completed_at": r.completed_at.isoformat() if r.completed_at else None,
    }


def cost_cap_dict(row: Any) -> dict[str, Any]:
    """The paid channels' hard monthly cap on the card (halalas; spent counts only this month)."""
    spent = row.spent_halalas if row.spent_month == cost_cap.month_key() else 0
    return {"cap_halalas": row.monthly_cap_halalas, "spent_halalas": spent, "reached": spent >= row.monthly_cap_halalas}


def build_cards(tenant: Any, *, failing: dict[str, bool], open_requests: dict[str, Any], telegram: Any = None, youtube: Any = None, flagged: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """The four channel cards (`telegram` = the office's TelegramConnection row or None) for one office. `failing` is keyed by channel_health channel (whatsapp / facebook / instagram), `open_requests` by request channel."""
    page_ok = bool(tenant.instagram_page_id and tenant.instagram_page_access_token)
    ig_ok = bool(page_ok and tenant.instagram_account_id)
    wa_ok = whatsapp_credentials.is_connected(tenant)
    fb_self, wa_self = facebook_self_service(), whatsapp_self_service()

    def card(channel: str, *, connected: bool, linked: bool, failing_flag: bool, name: str | None, self_service: bool, hint: str | None = None) -> dict[str, Any]:
        req = open_requests.get(channel)
        return {
            "channel": channel, "label": CHANNEL_LABEL_AR[channel],
            "state": card_state(connected=connected, linked=linked, failing=failing_flag, pending=req is not None),
            "name": name if connected or linked else None,
            "self_service": self_service, "hint": hint,
            "request": request_dict(req) if req is not None else None,
        }

    cards = [
        card("whatsapp", connected=wa_ok, linked=bool(tenant.whatsapp_phone_number_id), failing_flag=failing.get("whatsapp", False),
             name=tenant.whatsapp_display_phone_number or "رقم واتساب مربوط", self_service=wa_self),
        card("instagram", connected=ig_ok, linked=ig_ok, failing_flag=failing.get("instagram", False) or failing.get("facebook", False),
             name=(f"@{tenant.instagram_username}" if tenant.instagram_username else "حساب إنستجرام مربوط"), self_service=fb_self,
             hint="الصفحة مربوطة لكن لا يوجد حساب إنستجرام احترافي مرتبط بها." if page_ok and not tenant.instagram_account_id else None),
        card("messenger", connected=page_ok, linked=page_ok, failing_flag=failing.get("facebook", False),
             name=tenant.facebook_page_name or "صفحة فيسبوك مربوطة", self_service=fb_self),
        card("telegram", connected=telegram is not None, linked=telegram is not None, failing_flag=failing.get("telegram", False),
             name=(f"@{telegram.bot_username}" if telegram is not None and telegram.bot_username else "بوت تيليجرام مربوط"), self_service=False),
        card("youtube", connected=youtube is not None and youtube.status == "active", linked=youtube is not None, failing_flag=failing.get("youtube", False),
             name=(youtube.channel_title or "قناة يوتيوب مربوطة") if youtube is not None else None, self_service=yt_oauth.configured(),
             hint=None if yt_oauth.configured() else "ربط يوتيوب غير مفعّل بعد على المنصة، تواصل مع الدعم."),
    ]
    if youtube is None and not yt_oauth.configured():
        # Google OAuth is not set up on this platform: a card whose button can only fail would just generate support tickets, so offices do not see it at all (an office that is
        # ALREADY linked keeps its card so it can still disconnect). The card appears by itself once GOOGLE_OAUTH_CLIENT_ID / _SECRET are set.
        cards = [c for c in cards if c["channel"] != "youtube"]
    for kind, (svc, _model) in FLAGGED.items():           # TikTok / X / SMS: hidden while the owner's flag is OFF, unless the office already has a link (so it can disconnect)
        row = (flagged or {}).get(kind)
        if row is None and not svc.available():
            continue
        cards.append({"channel": kind, "label": CHANNEL_LABEL_AR[kind], "state": card_state(connected=row is not None and row.status == "active", linked=row is not None, failing=failing.get(kind, False), pending=False),
                      "name": ((row.account_name or CHANNEL_LABEL_AR[kind] + " مربوط") if row is not None else None), "self_service": svc.available(), "hint": None, "request": None,
                      **({"cost_cap": cost_cap_dict(row)} if row is not None and hasattr(row, "monthly_cap_halalas") else {}),
                      **({"sender_id": row.sender_id, "webhook_url": sms_service.webhook_url(row.connection_id)} if row is not None and kind == "sms" else {})})
    return cards


async def _failing(tenant_id: uuid.UUID) -> dict[str, bool]:
    """channel_health alarms (Redis) of this office, keyed by health channel."""
    return {ch: bool(await channel_health.get_failure(tenant_id, ch)) for ch in ("whatsapp", "facebook", "instagram", "telegram", "youtube", *FLAGGED)}


async def _open_requests(session: Any) -> dict[str, Any]:
    rows = (await session.execute(select(ChannelConnectionRequest).where(ChannelConnectionRequest.status == "pending"))).scalars().all()
    return {r.channel: r for r in rows}


# ══════════════════════════════════════════════════════════════════════════════
# Office endpoints
# ══════════════════════════════════════════════════════════════════════════════

@router.get("/overview", summary="The channel cards (WhatsApp, Instagram, Messenger, Telegram) with their state")
async def channels_overview(user: CurrentUser, session: AuthTenantSession) -> dict[str, Any]:
    tenant = await session.scalar(select(Tenant).where(Tenant.tenant_id == user.tenant_id))
    if tenant is None:
        raise _err(404, "NOT_FOUND", "المنشأة غير موجودة.")
    tg_row = await session.scalar(select(TelegramConnection).where(TelegramConnection.tenant_id == user.tenant_id))
    yt_row = await session.scalar(select(YoutubeConnection).where(YoutubeConnection.tenant_id == user.tenant_id))
    flagged = {k: await session.scalar(select(getattr(models, name)).where(getattr(models, name).tenant_id == user.tenant_id)) for k, (_s, name) in FLAGGED.items()}
    cards = build_cards(tenant, failing=await _failing(user.tenant_id), open_requests=await _open_requests(session), telegram=tg_row, youtube=yt_row, flagged=flagged)
    return {"channels": cards, "any_connected": any(c["state"] == "connected" for c in cards), "can_manage": user.role == TenantUserRole.ADMIN}


class ConnectionRequestBody(BaseModel):
    channel: Literal["whatsapp", "instagram", "messenger", "telegram"]
    contact_phone: str = Field(..., min_length=5, max_length=30)
    display_name: str = Field(..., min_length=2, max_length=120)
    preferred_time: str = Field(..., min_length=2, max_length=120)
    notes: Optional[str] = Field(default=None, max_length=500)


async def _email_staff(tenant_name: str, req: ChannelConnectionRequest) -> int:
    """Best effort: tell the staff a request is waiting. Never raises, never logs the phone number or the message."""
    emails = sorted(_staff_emails())
    if not emails:
        logger.warning("channel_request_no_staff_emails", tip="set SUPPORT_STAFF_EMAILS so staff are told about new requests")
        return 0
    title = f"طلب ربط جديد — {CHANNEL_LABEL_AR[req.channel]} — {tenant_name}"
    body = (f"المكتب: {tenant_name}\nالقناة: {CHANNEL_LABEL_AR[req.channel]}\nالاسم الظاهر للعملاء: {req.display_name}\n"
            f"رقم التواصل: {req.contact_phone}\nالوقت المناسب: {req.preferred_time}\n" + (f"ملاحظات: {req.notes}\n" if req.notes else "")
            + "\nافتح لوحة طلبات الربط لإتمامه.")
    link = str(get_settings().frontend_url).rstrip("/") + "/ar/admin/channel-requests"
    html, text = email_sender.render(title, body, link_label="فتح طلبات الربط", link=link)
    results = await asyncio.gather(*[email_sender.send(e, title, html, text) for e in emails], return_exceptions=True)
    return sum(1 for r in results if r is True)


@router.post("/connection-requests", summary="Ask OmniFlow staff to connect a channel for this office (admin)", status_code=201)
async def create_connection_request(body: ConnectionRequestBody, user: CurrentUser, session: AuthTenantSession) -> dict[str, Any]:
    _require_office_admin(user)
    try:
        phone = _normalize_e164(body.contact_phone)
    except ValueError as exc:
        raise _err(422, "INVALID_PHONE", "رقم التواصل غير صالح. اكتبه مع رمز الدولة، مثل +9665xxxxxxxx.") from exc

    tenant = await session.scalar(select(Tenant).where(Tenant.tenant_id == user.tenant_id))
    if tenant is None:
        raise _err(404, "NOT_FOUND", "المنشأة غير موجودة.")
    open_requests = await _open_requests(session)
    tg_row = await session.scalar(select(TelegramConnection).where(TelegramConnection.tenant_id == user.tenant_id))
    card = next(c for c in build_cards(tenant, failing=await _failing(user.tenant_id), open_requests={}, telegram=tg_row) if c["channel"] == body.channel)
    if card["state"] == "connected":
        raise _err(409, "ALREADY_CONNECTED", f"{CHANNEL_LABEL_AR[body.channel]} مربوط بالفعل.")
    if body.channel in open_requests:
        raise _err(409, "REQUEST_EXISTS", f"عندك طلب ربط {CHANNEL_LABEL_AR[body.channel]} قيد التنفيذ بالفعل.")

    row = ChannelConnectionRequest(
        tenant_id=user.tenant_id, channel=body.channel, contact_phone=phone, display_name=body.display_name.strip(),
        preferred_time=body.preferred_time.strip(), notes=(body.notes or "").strip() or None,
        requested_by_user_id=getattr(user, "user_id", None), requested_by_email=getattr(user, "email", None))
    try:
        async with session.begin_nested():
            session.add(row)
            await session.flush()
    except IntegrityError as exc:       # two clicks at once: the partial unique index lets only one open request through
        raise _err(409, "REQUEST_EXISTS", f"عندك طلب ربط {CHANNEL_LABEL_AR[body.channel]} قيد التنفيذ بالفعل.") from exc
    session.add(AuditLog(tenant_id=user.tenant_id, actor_user_id=getattr(user, "user_id", None), action="channel.connection_requested",
                         entity_type="channel_request", entity_id=str(row.request_id), details={"channel": body.channel}))
    await session.flush()
    await session.refresh(row)
    emailed = await _email_staff(tenant.business_name, row)
    logger.info("channel_connection_requested", tenant_id=str(user.tenant_id), channel=body.channel, staff_emailed=emailed)
    return request_dict(row)


@router.post("/connection-requests/{request_id}/cancel", summary="Withdraw an open request (admin)")
async def cancel_connection_request(user: CurrentUser, session: AuthTenantSession, request_id: Annotated[uuid.UUID, Path()]) -> dict[str, Any]:
    _require_office_admin(user)
    row = await session.scalar(select(ChannelConnectionRequest).where(ChannelConnectionRequest.request_id == request_id))
    if row is None:
        raise _err(404, "NOT_FOUND", "الطلب غير موجود.")
    if row.status != "pending":
        raise _err(409, "NOT_PENDING", "هذا الطلب لم يعد قيد التنفيذ.")
    row.status = "cancelled"
    row.completed_at = datetime.now(timezone.utc)
    await session.flush()
    return request_dict(row)


class ConnectTelegramBody(BaseModel):
    bot_token: str = Field(..., min_length=20, max_length=100, description="From @BotFather. Checked with Telegram, stored encrypted, never logged or returned.")


def _telegram_http_error(exc: telegram_service.TelegramConnectError) -> HTTPException:
    return _err(409 if exc.code == "BOT_ALREADY_CONNECTED" else 422, exc.code, exc.message)


@router.post("/telegram/connect", summary="Connect the office's Telegram bot with its BotFather token (admin)")
async def connect_telegram(body: ConnectTelegramBody, user: CurrentUser, session: AuthTenantSession) -> dict[str, Any]:
    _require_office_admin(user)
    try:
        row = await telegram_service.connect_bot(session, user.tenant_id, body.bot_token)
    except telegram_service.TelegramConnectError as exc:
        raise _telegram_http_error(exc) from exc
    session.add(AuditLog(tenant_id=user.tenant_id, actor_user_id=getattr(user, "user_id", None), action="channel.telegram_connected",
                         entity_type="telegram_connection", entity_id=str(row.connection_id), details={"bot_username": row.bot_username}))
    open_req = (await _open_requests(session)).get("telegram")
    if open_req is not None:
        open_req.status, open_req.completed_at = "completed", datetime.now(timezone.utc)
    await session.flush()
    await channel_health.clear(user.tenant_id, "telegram")
    return {"connected": True, "bot_username": row.bot_username}


@router.post("/telegram/check", summary="Check the connected Telegram bot still works (admin)")
async def check_telegram(user: CurrentUser, session: AuthTenantSession) -> dict[str, Any]:
    _require_office_admin(user)
    token = await telegram_service.bot_token_for(session, user.tenant_id)
    if not token:
        raise _err(404, "NOT_CONNECTED", "تيليجرام غير مربوط.")
    try:
        await telegram_service.tg.get_me(token)
    except telegram_service.ChannelSendError as exc:
        if exc.auth:
            await channel_health.mark_auth_failed(user.tenant_id, "telegram", str(exc))
            return {"ok": False}
        raise _err(502, "TELEGRAM_UNREACHABLE", "تعذّر الاتصال بـ Telegram. حاول بعد قليل.") from None
    await channel_health.clear(user.tenant_id, "telegram")
    return {"ok": True}


@router.delete("/telegram", summary="Disconnect the Telegram bot (admin)")
async def disconnect_telegram(user: CurrentUser, session: AuthTenantSession) -> dict[str, Any]:
    _require_office_admin(user)
    removed = await telegram_service.disconnect_bot(session, user.tenant_id)
    if removed:
        session.add(AuditLog(tenant_id=user.tenant_id, actor_user_id=getattr(user, "user_id", None), action="channel.telegram_disconnected",
                             entity_type="telegram_connection", entity_id=str(user.tenant_id), details={}))
        await channel_health.clear(user.tenant_id, "telegram")
    return {"disconnected": removed}


# ── YouTube (Google OAuth, the office connects its own channel) ───────────────────────────────────────────

def _yt_http_error(exc: yt_oauth.YouTubeOAuthError) -> HTTPException:
    return _err(503 if exc.code in ("NOT_CONFIGURED", "NO_PUBLIC_URL") else 409 if exc.code == "CHANNEL_TAKEN" else 502 if exc.code == "UNREACHABLE" else 422, exc.code, exc.message)


@router.post("/youtube/start", summary="Start linking the office's YouTube channel: returns the Google consent URL (admin)")
async def youtube_start(user: CurrentUser, session: AuthTenantSession, next: Annotated[str | None, Query(max_length=200)] = None) -> dict[str, Any]:
    """`next`: the page the admin started from (a plain relative path such as /en/settings; anything else is ignored). Google sends the browser back there."""
    _require_office_admin(user)
    try:
        yt_oauth.require_configured()
        await quotas.guard_channel(session, user.tenant_id, "youtube")
        return {"authorize_url": yt_oauth.authorize_url(await yt_oauth.new_state(user.tenant_id, next))}
    except yt_oauth.YouTubeOAuthError as exc:
        raise _yt_http_error(exc) from exc


@router.get("/youtube/callback", summary="Google redirects here after consent (no login header: the signed one-time state names the office)", include_in_schema=False)
async def youtube_callback(code: str | None = Query(default=None), state: str | None = Query(default=None), error: str | None = Query(default=None)):
    from fastapi.responses import RedirectResponse

    from src.shared.db.session import get_tenant_session

    base = (get_settings().public_base_url or "").rstrip("/")
    ctx = await yt_oauth.consume_state_ctx(state)
    back = lambda outcome: RedirectResponse(f"{base}{ctx[1] if ctx else yt_oauth.DEFAULT_RETURN}?youtube={outcome}", status_code=303)        # noqa: E731
    if ctx is None:
        return back("error_state")
    tenant_id = ctx[0]
    if error or not code:
        return back("denied")
    try:
        async with get_tenant_session(tenant_id) as session:
            row = await yt_service.connect_from_code(session, tenant_id, code)
            session.add(AuditLog(tenant_id=tenant_id, actor_user_id=None, action="channel.youtube_connected", entity_type="youtube_connection", entity_id=str(row.connection_id),
                                 details={"channel_id": row.channel_id}))
    except yt_oauth.YouTubeOAuthError as exc:
        logger.info("youtube_connect_failed", code=exc.code)
        return back("error_" + exc.code.lower())
    return back("connected")


@router.delete("/youtube", summary="Disconnect YouTube: revoke at Google (best effort) and delete the stored credentials (admin)")
async def disconnect_youtube(user: CurrentUser, session: AuthTenantSession) -> dict[str, Any]:
    _require_office_admin(user)
    removed = await yt_service.disconnect(session, user.tenant_id)
    if removed:
        session.add(AuditLog(tenant_id=user.tenant_id, actor_user_id=getattr(user, "user_id", None), action="channel.youtube_disconnected",
                             entity_type="youtube_connection", entity_id=str(user.tenant_id), details={}))
    return {"disconnected": removed}


# ── TikTok / X (generic OAuth channels behind a feature flag) ───────────────────────────────────────────────

def _flagged_or_404(kind: str):
    svc = FLAGGED[kind][0]
    if not svc.available():
        raise _err(404, "NOT_AVAILABLE", "هذه القناة غير متاحة بعد.")        # the same answer whether the flag is off or the app is not configured
    return svc


@router.post("/{kind}/start", summary="Start linking a flagged OAuth channel (TikTok / X): returns the consent URL (admin)")
async def flagged_start(kind: Annotated[str, Path(pattern="^(tiktok|x)$")], user: CurrentUser, session: AuthTenantSession, next: Annotated[str | None, Query(max_length=200)] = None) -> dict[str, Any]:
    _require_office_admin(user)
    if kind not in FLAGGED:
        raise _err(404, "NOT_AVAILABLE", "هذه القناة غير متاحة بعد.")
    svc = _flagged_or_404(kind)
    try:
        await quotas.guard_channel(session, user.tenant_id, kind)
        return {"authorize_url": await oauth2.start(svc.PROVIDER, user.tenant_id, next)}
    except oauth2.OAuthError as exc:
        raise _err(503 if exc.code in ("NOT_CONFIGURED", "NO_PUBLIC_URL") else 502 if exc.code == "UNREACHABLE" else 422, exc.code, exc.message) from exc


@router.get("/{kind}/callback", summary="The platform redirects here after consent (no login header: the signed one-time state names the office)", include_in_schema=False)
async def flagged_callback(kind: Annotated[str, Path(pattern="^(tiktok|x)$")], code: str | None = Query(default=None), state: str | None = Query(default=None), error: str | None = Query(default=None)):
    from fastapi.responses import RedirectResponse

    from src.shared.db.session import get_tenant_session

    if kind not in FLAGGED:
        raise _err(404, "NOT_AVAILABLE", "هذه القناة غير متاحة بعد.")
    svc = FLAGGED[kind][0]
    base = (get_settings().public_base_url or "").rstrip("/")
    ctx = await oauth2.consume_state(svc.PROVIDER, state)
    back = lambda outcome: RedirectResponse(f"{base}{ctx[1] if ctx else oauth2.DEFAULT_RETURN}?{kind}={outcome}", status_code=303)        # noqa: E731
    if ctx is None or not svc.available():
        return back("error_state")
    tenant_id, _next, verifier = ctx
    if error or not code:
        return back("denied")
    try:
        async with get_tenant_session(tenant_id) as session:
            row = await svc.connect_from_code(session, tenant_id, code, verifier)
            session.add(AuditLog(tenant_id=tenant_id, actor_user_id=None, action=f"channel.{kind}_connected", entity_type=f"{kind}_connection", entity_id=str(row.connection_id), details={}))
    except oauth2.OAuthError as exc:
        logger.info("oauth_connect_failed", channel=kind, code=exc.code)
        return back("error_" + exc.code.lower())
    return back("connected")


class SmsConnectBody(BaseModel):
    account_sid: str = Field(..., min_length=10, max_length=64)
    auth_token: str = Field(..., min_length=8, max_length=128)
    sender_id: Optional[str] = Field(default=None, max_length=32)


class SmsSenderBody(BaseModel):
    sender_id: str = Field(default="", max_length=32)


def _sms_http_error(exc: sms_service.SmsConnectError) -> HTTPException:
    return _err(502 if exc.code == "UNREACHABLE" else 404 if exc.code == "NOT_CONNECTED" else 422, exc.code, exc.message)


@router.post("/sms/connect", summary="Connect the office's SMS provider account: account sid + auth token, checked with the provider (admin)")
async def connect_sms(body: SmsConnectBody, user: CurrentUser, session: AuthTenantSession) -> dict[str, Any]:
    _require_office_admin(user)
    _flagged_or_404("sms")
    try:
        await quotas.guard_channel(session, user.tenant_id, "sms")
        row = await sms_service.connect(session, user.tenant_id, body.account_sid, body.auth_token, body.sender_id)
    except sms_service.SmsConnectError as exc:
        raise _sms_http_error(exc) from exc
    session.add(AuditLog(tenant_id=user.tenant_id, actor_user_id=getattr(user, "user_id", None), action="channel.sms_connected", entity_type="sms_connection", entity_id=str(row.connection_id), details={}))
    return {"connected": True, "webhook_url": sms_service.webhook_url(row.connection_id), "sender_id": row.sender_id}


@router.put("/sms/sender", summary="Set or clear the office's SMS sender ID (admin). Empty = cannot send yet")
async def set_sms_sender(body: SmsSenderBody, user: CurrentUser, session: AuthTenantSession) -> dict[str, Any]:
    _require_office_admin(user)
    try:
        sender = await sms_service.set_sender(session, user.tenant_id, body.sender_id)
    except sms_service.SmsConnectError as exc:
        raise _sms_http_error(exc) from exc
    return {"sender_id": sender}


class CapBody(BaseModel):
    cap_halalas: int = Field(..., ge=0, le=5_000_000)


@router.put("/{kind}/cap", summary="Set this office's hard monthly cost cap (halalas) for a PAID channel: X / SMS (admin)")
async def set_cost_cap(kind: Annotated[str, Path(pattern="^(x|sms)$")], body: CapBody, user: CurrentUser, session: AuthTenantSession) -> dict[str, Any]:
    _require_office_admin(user)
    if kind not in FLAGGED:
        raise _err(404, "NOT_AVAILABLE", "هذه القناة غير متاحة بعد.")
    row = await session.scalar(select(getattr(models, FLAGGED[kind][1])).where(getattr(models, FLAGGED[kind][1]).tenant_id == user.tenant_id))
    if row is None:
        raise _err(404, "NOT_CONNECTED", "القناة غير مربوطة.")
    row.monthly_cap_halalas = body.cap_halalas
    session.add(AuditLog(tenant_id=user.tenant_id, actor_user_id=getattr(user, "user_id", None), action=f"channel.{kind}_cost_cap_set", entity_type=f"{kind}_connection", entity_id=str(user.tenant_id), details={"cap_halalas": body.cap_halalas}))
    return cost_cap_dict(row)


@router.delete("/{kind}", summary="Disconnect a flagged OAuth channel and delete its stored credentials (admin)")
async def flagged_disconnect(kind: Annotated[str, Path(pattern="^(tiktok|x|sms)$")], user: CurrentUser, session: AuthTenantSession) -> dict[str, Any]:
    _require_office_admin(user)
    if kind not in FLAGGED:
        raise _err(404, "NOT_AVAILABLE", "هذه القناة غير متاحة بعد.")
    removed = await FLAGGED[kind][0].disconnect(session, user.tenant_id)
    if removed:
        session.add(AuditLog(tenant_id=user.tenant_id, actor_user_id=getattr(user, "user_id", None), action=f"channel.{kind}_disconnected", entity_type=f"{kind}_connection", entity_id=str(user.tenant_id), details={}))
    return {"disconnected": removed}


# ══════════════════════════════════════════════════════════════════════════════
# Staff panel
# ══════════════════════════════════════════════════════════════════════════════

def _staff_item(r: ChannelConnectionRequest, t: Tenant | None) -> dict[str, Any]:
    return {
        **request_dict(r), "tenant_id": str(r.tenant_id), "business_name": t.business_name if t else None, "requested_by_email": r.requested_by_email,
        "handled_by_email": r.handled_by_email,
        "current": {"whatsapp_phone_number_id": t.whatsapp_phone_number_id if t else None, "whatsapp_waba_id": t.whatsapp_waba_id if t else None,
                    "whatsapp_display_phone_number": t.whatsapp_display_phone_number if t else None, "page_connected": bool(t and t.instagram_page_id)},
    }


@admin_router.get("", summary="Staff: connection requests across all offices (newest first)")
async def staff_list_requests(staff: StaffUser, status_filter: Annotated[str, Query(alias="status", pattern="^(pending|completed|rejected|cancelled|all)$")] = "pending") -> dict[str, Any]:
    async with get_system_session() as session:
        stmt = select(ChannelConnectionRequest, Tenant).join(Tenant, Tenant.tenant_id == ChannelConnectionRequest.tenant_id)
        if status_filter != "all":
            stmt = stmt.where(ChannelConnectionRequest.status == status_filter)
        rows = (await session.execute(stmt.order_by(ChannelConnectionRequest.created_at.desc()).limit(200))).all()
        return {"items": [_staff_item(r, t) for r, t in rows], "pending_total": sum(1 for r, _ in rows if r.status == "pending"),
                "platform": {"system_token_set": bool((get_settings().meta_system_user_token or "").strip()),
                             "our_waba_id": (get_settings().meta_whatsapp_business_account_id or "").strip() or None}}


class ConnectWhatsappBody(BaseModel):
    phone_number_id: str = Field(..., pattern=r"^\d{5,30}$")
    waba_id: str = Field(..., pattern=r"^\d{5,30}$")
    access_token: Optional[str] = Field(default=None, max_length=1024, description="The office's own token. Empty = use OUR system-user token (only for a number under our WABA).")
    note: Optional[str] = Field(default=None, max_length=500)


async def _tell_office(session: Any, tenant_id: uuid.UUID, req: ChannelConnectionRequest, *, done: bool, note: str | None) -> None:
    label = CHANNEL_LABEL_AR[req.channel]
    if done:
        title, text = f"تم ربط {label}", f"أكمل فريق OmniFlow ربط {label} لمكتبك. جرّب «ابعت رسالة تجربة» من صفحة القنوات للتأكد."
    else:
        title, text = f"تعذّر تنفيذ طلب ربط {label}", (note or "تواصل معنا من الدعم لنساعدك في إكمال الربط.")
    await notifications.notify_safe(session, tenant_id, "channel_request_update", title, text, "/settings#channels", dedupe_key=f"channel_request:{req.request_id}:{req.status}")


@admin_router.post("/{request_id}/connect-whatsapp", summary="Staff: test the number with Meta, link it to the office and close the request")
async def staff_connect_whatsapp(body: ConnectWhatsappBody, staff: StaffUser, request_id: Annotated[uuid.UUID, Path()]) -> dict[str, Any]:
    cfg = get_settings()
    own_token = (body.access_token or "").strip() or None
    system_token = (cfg.meta_system_user_token or "").strip()
    ours = (cfg.meta_whatsapp_business_account_id or "").strip()
    if own_token:
        token, source = own_token, "tenant"
    elif system_token and ours and body.waba_id == ours:
        token, source = system_token, "platform"
    else:
        raise _err(422, "NO_TOKEN", "هذا الرقم ليس تحت حساب واتساب الخاص بنا، ولا يوجد رمز خاص بالمكتب. أدخل رمز المكتب أو استخدم رقمًا تحت حسابنا.")

    async with get_system_session() as session:
        req = await session.scalar(select(ChannelConnectionRequest).where(ChannelConnectionRequest.request_id == request_id).with_for_update())
        if req is None:
            raise _err(404, "NOT_FOUND", "الطلب غير موجود.")
        if req.channel != "whatsapp":
            raise _err(409, "WRONG_CHANNEL", "هذا الطلب ليس لواتساب. استخدم «إغلاق الطلب».")
        if req.status != "pending":
            raise _err(409, "NOT_PENDING", "هذا الطلب لم يعد قيد التنفيذ.")

        try:
            info = await meta_whatsapp_check.inspect_phone_number(body.phone_number_id, token)
            if source == "platform" and not await meta_whatsapp_check.number_belongs_to_waba(body.waba_id, body.phone_number_id, token):
                raise meta_whatsapp_check.WhatsappCheckError("not_under_our_waba", "الرقم ليس ضمن الأرقام المسجّلة تحت حساب واتساب الخاص بنا.")
        except meta_whatsapp_check.WhatsappCheckError as exc:
            logger.info("channel_request_whatsapp_test_failed", request_id=str(request_id), reason=exc.reason, graph_code=exc.graph_code)
            raise _err(422, exc.reason, exc.message) from exc

        taken = await session.scalar(select(Tenant.tenant_id).where(Tenant.whatsapp_phone_number_id == body.phone_number_id, Tenant.tenant_id != req.tenant_id))
        if taken:
            raise _err(409, "NUMBER_ALREADY_CONNECTED", "هذا الرقم مرتبط بمكتب آخر.")
        tenant = await session.scalar(select(Tenant).where(Tenant.tenant_id == req.tenant_id))
        if tenant is None:
            raise _err(404, "NOT_FOUND", "المنشأة غير موجودة.")
        await quotas.guard_channel(session, req.tenant_id, "whatsapp")

        tenant.whatsapp_phone_number_id = body.phone_number_id
        tenant.whatsapp_waba_id = body.waba_id
        tenant.meta_access_token = encrypt_secret(own_token) if own_token else None
        if info.display_phone_number:
            tenant.whatsapp_display_phone_number = info.display_phone_number
        req.status, req.completed_at = "completed", datetime.now(timezone.utc)
        req.handled_by_email = getattr(staff, "email", None)
        req.admin_note = (body.note or "").strip() or None
        try:
            await session.flush()
        except IntegrityError as exc:
            raise _err(409, "NUMBER_ALREADY_CONNECTED", "هذا الرقم مرتبط بمكتب آخر.") from exc
        session.add(AuditLog(tenant_id=req.tenant_id, actor_user_id=getattr(staff, "user_id", None), action="channel.whatsapp_connected_by_staff",
                             entity_type="channel_request", entity_id=str(req.request_id), details={"token_source": source, "staff": getattr(staff, "email", None)}))
        await _tell_office(session, req.tenant_id, req, done=True, note=None)
        result = {"connected": True, "token_source": source, "display_phone_number": info.display_phone_number, "verified_name": info.verified_name,
                  "quality_rating": info.quality_rating, "request": request_dict(req)}
        tenant_id = req.tenant_id
    await channel_health.clear(tenant_id, "whatsapp")        # a fresh link: forget any earlier "needs renewal" alarm
    logger.info("channel_request_whatsapp_connected", request_id=str(request_id), tenant_id=str(tenant_id), token_source=source)
    return result


@admin_router.post("/{request_id}/connect-telegram", summary="Staff: test the bot token with Telegram, register the webhook, link it to the office and close the request")
async def staff_connect_telegram(body: ConnectTelegramBody, staff: StaffUser, request_id: Annotated[uuid.UUID, Path()]) -> dict[str, Any]:
    async with get_system_session() as session:
        req = await session.scalar(select(ChannelConnectionRequest).where(ChannelConnectionRequest.request_id == request_id).with_for_update())
        if req is None:
            raise _err(404, "NOT_FOUND", "الطلب غير موجود.")
        if req.channel != "telegram":
            raise _err(409, "WRONG_CHANNEL", "هذا الطلب ليس لتيليجرام.")
        if req.status != "pending":
            raise _err(409, "NOT_PENDING", "هذا الطلب لم يعد قيد التنفيذ.")
        try:
            row = await telegram_service.connect_bot(session, req.tenant_id, body.bot_token)
        except telegram_service.TelegramConnectError as exc:
            raise _telegram_http_error(exc) from exc
        req.status, req.completed_at = "completed", datetime.now(timezone.utc)
        req.handled_by_email = getattr(staff, "email", None)
        session.add(AuditLog(tenant_id=req.tenant_id, actor_user_id=getattr(staff, "user_id", None), action="channel.telegram_connected_by_staff",
                             entity_type="channel_request", entity_id=str(req.request_id), details={"bot_username": row.bot_username, "staff": getattr(staff, "email", None)}))
        await _tell_office(session, req.tenant_id, req, done=True, note=None)
        result, tenant_id = {"connected": True, "bot_username": row.bot_username, "request": request_dict(req)}, req.tenant_id
    await channel_health.clear(tenant_id, "telegram")
    return result


class CloseRequestBody(BaseModel):
    status: Literal["completed", "rejected"]
    note: Optional[str] = Field(default=None, max_length=500)


@admin_router.post("/{request_id}/close", summary="Staff: close a request without a WhatsApp test (reject it, or an Instagram/Messenger link done another way)")
async def staff_close_request(body: CloseRequestBody, staff: StaffUser, request_id: Annotated[uuid.UUID, Path()]) -> dict[str, Any]:
    async with get_system_session() as session:
        req = await session.scalar(select(ChannelConnectionRequest).where(ChannelConnectionRequest.request_id == request_id).with_for_update())
        if req is None:
            raise _err(404, "NOT_FOUND", "الطلب غير موجود.")
        if req.status != "pending":
            raise _err(409, "NOT_PENDING", "هذا الطلب لم يعد قيد التنفيذ.")
        tenant = await session.scalar(select(Tenant).where(Tenant.tenant_id == req.tenant_id))
        if body.status == "completed":
            if req.channel == "whatsapp":
                raise _err(409, "USE_CONNECT", "واتساب يُغلق بزر «اختبار وربط» حتى يُتأكد من الرقم عند Meta.")
            if req.channel == "telegram":
                raise _err(409, "USE_CONNECT", "تيليجرام يُغلق بزر «اختبار وربط» حتى يُتأكد من رمز البوت عند Telegram.")
            linked = bool(tenant and tenant.instagram_page_id and tenant.instagram_page_access_token and (req.channel == "messenger" or tenant.instagram_account_id))
            if not linked:
                raise _err(409, "NOT_LINKED_YET", "الصفحة غير مربوطة بعد لهذا المكتب. اربطها أولًا ثم أغلق الطلب.")
        req.status, req.completed_at = body.status, datetime.now(timezone.utc)
        req.handled_by_email = getattr(staff, "email", None)
        req.admin_note = (body.note or "").strip() or None
        await session.flush()
        session.add(AuditLog(tenant_id=req.tenant_id, actor_user_id=getattr(staff, "user_id", None), action=f"channel.request_{body.status}",
                             entity_type="channel_request", entity_id=str(req.request_id), details={"channel": req.channel, "staff": getattr(staff, "email", None)}))
        await _tell_office(session, req.tenant_id, req, done=body.status == "completed", note=req.admin_note)
        return request_dict(req)
