"""Connection lifecycle shared by the OAuth channels (TikTok, X): save the account after the code exchange, hand out a usable access token (refreshing it, flipping the row to
`needs_renewal` ONCE when the platform refuses the refresh token), disconnect. `model` is the channel's connection table (same columns: tenant_id, account_id, account_name,
refresh_token_enc, access_token_enc, access_expires_at, status). Tokens only ever pass through encrypt_secret / decrypt_secret and are never logged."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable

import structlog
from sqlalchemy import select

from src.channel_adapters import oauth2
from src.shared.db.session import get_system_session
from src.shared.security.crypto import decrypt_secret, encrypt_secret
from src.shared.services import channel_health

logger = structlog.get_logger(__name__)
Lookup = Callable[[str, dict], Awaitable[tuple[str, str | None]]]       # (access_token, raw token response) -> (account id, display name)


async def connect(model, p: oauth2.Provider, session, tenant_id: uuid.UUID, code: str, verifier: str | None, lookup: Lookup, health_key: str):
    tokens = await oauth2.exchange_code(p, code, verifier)
    account_id, name = await lookup(tokens["access_token"], tokens["raw"])
    async with get_system_session() as sysdb:                          # RLS hides other offices' rows from the tenant session
        taken = await sysdb.scalar(select(model.tenant_id).where(model.account_id == account_id, model.tenant_id != tenant_id))
    if taken:
        raise oauth2.OAuthError("ACCOUNT_TAKEN", f"هذا الحساب مربوط بمكتب آخر.")
    row = await session.scalar(select(model).where(model.tenant_id == tenant_id)) or model(connection_id=uuid.uuid4(), tenant_id=tenant_id, refresh_token_enc="")
    row.account_id, row.account_name, row.status = account_id, name, "active"
    row.refresh_token_enc, row.access_token_enc, row.access_expires_at = encrypt_secret(tokens["refresh_token"]), encrypt_secret(tokens["access_token"]), tokens["expires_at"]
    session.add(row)
    await session.flush()
    await channel_health.clear(tenant_id, health_key)
    logger.info("oauth_channel_connected", channel=p.name, tenant_id=str(tenant_id))
    return row


async def mark_needs_renewal(row, health_key: str) -> None:
    row.status = "needs_renewal"
    await channel_health.mark_auth_failed(row.tenant_id, health_key, "platform refused the token")


async def usable_token(model, p: oauth2.Provider, row, health_key: str) -> str | None:
    """A valid access token (refreshed when it expires within 2 minutes). None = needs renewal (row flipped) or the platform is unreachable right now (nothing flipped)."""
    now = datetime.now(timezone.utc)
    if row.access_token_enc and row.access_expires_at and row.access_expires_at - now > timedelta(minutes=2):
        tok = decrypt_secret(row.access_token_enc)
        if tok:
            return tok
    refresh_token = decrypt_secret(row.refresh_token_enc)
    if not refresh_token:
        await mark_needs_renewal(row, health_key)
        return None
    try:
        fresh = await oauth2.refresh(p, refresh_token)
    except oauth2.TokenRevoked:
        await mark_needs_renewal(row, health_key)
        return None
    except oauth2.OAuthError:
        return None
    row.access_token_enc, row.access_expires_at = encrypt_secret(fresh["access_token"]), fresh["expires_at"]
    if fresh.get("refresh_token"):
        row.refresh_token_enc = encrypt_secret(fresh["refresh_token"])
    return fresh["access_token"]


async def disconnect(model, session, tenant_id: uuid.UUID, health_key: str) -> bool:
    row = await session.scalar(select(model).where(model.tenant_id == tenant_id))
    if row is None:
        return False
    await session.delete(row)
    await session.flush()
    await channel_health.clear(tenant_id, health_key)
    return True
