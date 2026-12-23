"""X: provider (OAuth 2.0 + PKCE), connect, the paid-call guard, the DM poll."""
from __future__ import annotations

import uuid

import structlog
from sqlalchemy import select

from src.channel_adapters import cost_cap, inbound, oauth2, oauth_connection
from src.channel_adapters.x.adapter import XAdapter, XAuthError
from src.channel_adapters.base import ChannelSendError
from src.shared.core.config import get_settings
from src.shared.db.models import XConnection
from src.shared.db.session import get_system_session
from src.shared.services import inbox

logger = structlog.get_logger(__name__)
HEALTH = "x"
LABEL = "X"
PROVIDER = oauth2.Provider(
    name="x", label_ar="X", authorize_url="https://x.com/i/oauth2/authorize", token_url="https://api.x.com/2/oauth2/token",       # token URL UNVERIFIED (docs/channels.md)
    scopes=lambda: get_settings().x_scopes, client_id=lambda: get_settings().x_client_id, client_secret=lambda: get_settings().x_client_secret, pkce=True, basic_auth=True)


def available() -> bool:
    return bool(get_settings().feature_x_channel and oauth2.configured(PROVIDER))


async def _lookup(access_token: str, raw: dict):
    try:
        return await XAdapter().me(access_token)
    except ChannelSendError:
        raise oauth2.OAuthError("NO_ACCOUNT", "تعذّر قراءة حساب X. ابدأ الربط من جديد.") from None


async def connect_from_code(session, tenant_id: uuid.UUID, code: str, verifier: str | None = None):
    return await oauth_connection.connect(XConnection, PROVIDER, session, tenant_id, code, verifier, _lookup, HEALTH)      # a fresh row gets the column default cap (2000 halalas), never "unlimited"


async def disconnect(session, tenant_id: uuid.UUID) -> bool:
    return await oauth_connection.disconnect(XConnection, session, tenant_id, HEALTH)


async def outbound_token(tenant_id: uuid.UUID) -> str | None:
    async with get_system_session() as s:
        row = await s.scalar(select(XConnection).where(XConnection.tenant_id == tenant_id, XConnection.status == "active"))
        return await oauth_connection.usable_token(XConnection, PROVIDER, row, HEALTH) if row else None


async def send(tenant_id: uuid.UUID, token: str, to: str, text: str) -> str | None:
    """The cap is checked BEFORE the platform is called; a failed call gives the reservation back."""
    cost = get_settings().x_dm_send_cost_halalas
    await cost_cap.reserve(XConnection, tenant_id, cost, LABEL)
    try:
        return await XAdapter().send_text(token, to, text)
    except ChannelSendError:
        await cost_cap.release(XConnection, tenant_id, cost)
        raise


async def poll_all() -> dict[str, int]:
    """Every connected office: new DMs -> the normal inbound pipeline. First run only sets the watermark (no replay of old DMs). ponytail: sequential, fine for tens of offices."""
    stats = {"offices": 0, "new": 0, "errors": 0}
    async with get_system_session() as s:
        ids = (await s.execute(select(XConnection.tenant_id).where(XConnection.status == "active"))).scalars().all()
    for tid in ids:
        stats["offices"] += 1
        try:
            stats["new"] += await _poll_one(tid)
        except Exception as exc:  # noqa: BLE001
            stats["errors"] += 1
            logger.warning("x_poll_failed", tenant_id=str(tid), exc_type=type(exc).__name__)
    return stats


async def _poll_one(tenant_id: uuid.UUID) -> int:
    async with get_system_session() as s:
        row = await s.scalar(select(XConnection).where(XConnection.tenant_id == tenant_id, XConnection.status == "active"))
        if row is None:
            return 0
        token = await oauth_connection.usable_token(XConnection, PROVIDER, row, HEALTH)
        if not token:
            return 0
        adapter = XAdapter()
        try:
            payload = await adapter.fetch_dms(token)
        except XAuthError:
            await oauth_connection.mark_needs_renewal(row, HEALTH)
            return 0
        except ChannelSendError:
            return 0                                               # 429 / 5xx / network: try again next poll
        events = adapter.parse(payload, tenant_id, own_id=row.account_id)
        ids = [int(e.platform_message_id[2:]) for e in events if e.platform_message_id[2:].isdigit()]
        newest, since = (max(ids) if ids else None), (int(row.since_id) if row.since_id and row.since_id.isdigit() else None)
        if since is None:
            if newest is not None:
                row.since_id = str(newest)                         # first run: remember where we are, answer nothing old
            return 0
        fresh = [e for e in events if e.platform_message_id[2:].isdigit() and int(e.platform_message_id[2:]) > since]
        ids = await inbound.accept(tenant_id, fresh, row.account_id)          # raises -> the watermark below does not move, the DMs are read again
        await inbox.process_many(ids)
        n = len(ids)
        if newest is not None and newest > since:
            row.since_id = str(newest)
        return n
