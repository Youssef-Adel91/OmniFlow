"""TikTok: provider description, connect, credential lookup for the dispatcher, webhook tenant lookup."""
from __future__ import annotations

import uuid

from sqlalchemy import select

from src.channel_adapters import oauth2, oauth_connection
from src.shared.core.config import get_settings
from src.shared.db.models import TiktokConnection
from src.shared.db.session import get_system_session

HEALTH = "tiktok"
PROVIDER = oauth2.Provider(
    name="tiktok", label_ar="تيك توك", authorize_url="https://www.tiktok.com/v2/auth/authorize/", token_url="https://open.tiktokapis.com/v2/oauth/token/",
    scopes=lambda: get_settings().tiktok_scopes, client_id=lambda: get_settings().tiktok_client_key, client_secret=lambda: get_settings().tiktok_client_secret,
    scope_sep=",", id_param="client_key")


def available() -> bool:
    """Flag ON and the TikTok app configured: only then do offices see the card."""
    return bool(get_settings().feature_tiktok_channel and oauth2.configured(PROVIDER))


async def _lookup(access_token: str, raw: dict):
    if not raw.get("open_id"):
        raise oauth2.OAuthError("NO_ACCOUNT", "لم يُرجع تيك توك هوية الحساب. ابدأ الربط من جديد.")
    return str(raw["open_id"]), None


async def connect_from_code(session, tenant_id: uuid.UUID, code: str, verifier: str | None = None):
    return await oauth_connection.connect(TiktokConnection, PROVIDER, session, tenant_id, code, verifier, _lookup, HEALTH)


async def disconnect(session, tenant_id: uuid.UUID) -> bool:
    return await oauth_connection.disconnect(TiktokConnection, session, tenant_id, HEALTH)


async def outbound_token(tenant_id: uuid.UUID) -> str | None:
    """A usable access token for the dispatcher (system session: the dispatcher runs without a user)."""
    async with get_system_session() as s:
        row = await s.scalar(select(TiktokConnection).where(TiktokConnection.tenant_id == tenant_id, TiktokConnection.status == "active"))
        return await oauth_connection.usable_token(TiktokConnection, PROVIDER, row, HEALTH) if row else None


async def tenant_for_account(account_id: str) -> uuid.UUID | None:
    async with get_system_session() as s:
        return await s.scalar(select(TiktokConnection.tenant_id).where(TiktokConnection.account_id == account_id, TiktokConnection.status == "active"))
