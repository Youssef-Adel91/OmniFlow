"""
Google OAuth 2.0 (web server flow) for the office's OWN YouTube channel. Client id / secret come from GOOGLE_OAUTH_CLIENT_ID / GOOGLE_OAUTH_CLIENT_SECRET only.
Mock-tested only: never tried against real Google. No token, code or secret is ever logged or put in an error message.

`state` = `<nonce>.<hmac>`: the HMAC (keyed with FIELD_ENCRYPTION_KEY) rejects a tampered state before Redis is touched; Redis maps the nonce to the tenant that
started the flow and is consumed once (replay-proof), so the callback (a browser redirect from Google, no login header) can only ever link the tenant that asked.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import structlog

from src.shared.core.config import get_settings
from src.shared.redis_client import redis_mgr

logger = structlog.get_logger(__name__)

# One scope covers read + reply + moderate comments (youtube.readonly cannot write). Source: developers.google.com/youtube/v3/guides/auth/server-side-web-apps
SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
CHANNELS_URL = "https://www.googleapis.com/youtube/v3/channels"
STATE_TTL_S = 600
_PREFIX = "yt_oauth_state:"


class YouTubeOAuthError(Exception):
    """`code`: NOT_CONFIGURED | NO_PUBLIC_URL | BAD_STATE | DENIED | GOOGLE_REFUSED | UNREACHABLE | NO_CHANNEL | NO_REFRESH_TOKEN. The message never contains a secret."""
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


class TokenRevoked(Exception):
    """Google refused the refresh token (invalid_grant: revoked, expired or password changed). The connection needs renewal; do not retry."""


def configured() -> bool:
    cfg = get_settings()
    return bool(cfg.google_oauth_client_id and cfg.google_oauth_client_secret)


def redirect_uri() -> str:
    base = (get_settings().public_base_url or "").rstrip("/")
    if not base.startswith("https://"):
        raise YouTubeOAuthError("NO_PUBLIC_URL", "ربط يوتيوب يحتاج رابط الموقع العام (HTTPS). اضبط PUBLIC_BASE_URL أولًا.")
    return f"{base}/api/v1/channels/youtube/callback"


def require_configured() -> None:
    if not configured():
        raise YouTubeOAuthError("NOT_CONFIGURED", "ربط يوتيوب غير مفعّل بعد على المنصة. تواصل مع فريق الدعم ليفعّله.")


def _sign(nonce: str) -> str:
    key = get_settings().field_encryption_key.encode()
    return hmac.new(key, f"yt-oauth:{nonce}".encode(), hashlib.sha256).hexdigest()[:32]


DEFAULT_RETURN = "/ar/settings"
_SAFE_PATH = re.compile(r"^/[A-Za-z0-9_\-]+(/[A-Za-z0-9_\-]+){0,5}/?$")


def safe_return_path(path: str | None) -> str:
    """Where to send the browser after Google: ONLY a same-site relative path of plain segments (`/ar/settings`). Anything else (absolute URL, `//host`, backslash, query,
    fragment, dots, encodings, control characters) falls back to the default, so the callback can never become an open redirect."""
    return path if isinstance(path, str) and len(path) <= 200 and _SAFE_PATH.fullmatch(path) else DEFAULT_RETURN


async def new_state(tenant_id: uuid.UUID, return_path: str | None = None) -> str:
    nonce = secrets.token_urlsafe(24)
    await redis_mgr.set_raw(_PREFIX + nonce, json.dumps({"tenant_id": str(tenant_id), "next": safe_return_path(return_path)}), ttl=STATE_TTL_S)
    return f"{nonce}.{_sign(nonce)}"


async def consume_state_ctx(state: str | None) -> tuple[uuid.UUID, str] | None:
    """(tenant, return path) the state was issued to, once; None for anything forged, tampered, expired or already used."""
    if not state or "." not in state:
        return None
    nonce, sig = state.rsplit(".", 1)
    if not hmac.compare_digest(sig, _sign(nonce)):
        return None
    raw = await redis_mgr.getdel_raw(_PREFIX + nonce)
    try:
        data = json.loads(raw) if raw else None
        return (uuid.UUID(data["tenant_id"]), safe_return_path(data.get("next"))) if data else None     # the path is re-validated on the way out too
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


async def consume_state(state: str | None) -> uuid.UUID | None:
    """The tenant the state was issued to, once; None for anything forged, tampered, expired or already used."""
    ctx = await consume_state_ctx(state)
    return ctx[0] if ctx else None


def authorize_url(state: str) -> str:
    require_configured()
    q = httpx.QueryParams({"client_id": get_settings().google_oauth_client_id, "redirect_uri": redirect_uri(), "response_type": "code", "scope": SCOPE,
                           "access_type": "offline", "prompt": "consent", "include_granted_scopes": "false", "state": state})
    return f"{AUTH_URL}?{q}"


async def _post(client: httpx.AsyncClient | None, url: str, data: dict[str, str]) -> httpx.Response:
    own = client is None
    c = client or httpx.AsyncClient(timeout=15.0)
    try:
        return await c.post(url, data=data)
    except httpx.HTTPError as exc:
        raise YouTubeOAuthError("UNREACHABLE", "تعذّر الاتصال بجوجل. حاول بعد قليل.") from None
    finally:
        if own:
            await c.aclose()


def _expiry(body: dict[str, Any]) -> datetime:
    return datetime.now(timezone.utc) + timedelta(seconds=max(60, int(body.get("expires_in") or 3600) - 60))


async def exchange_code(code: str, *, client: httpx.AsyncClient | None = None) -> dict[str, Any]:
    """{'access_token','refresh_token','expires_at'}. Without a refresh token we cannot keep polling, so that is an error."""
    require_configured()
    cfg = get_settings()
    r = await _post(client, TOKEN_URL, {"code": code, "client_id": cfg.google_oauth_client_id, "client_secret": cfg.google_oauth_client_secret,
                                        "redirect_uri": redirect_uri(), "grant_type": "authorization_code"})
    if r.status_code != 200:
        logger.info("youtube_code_exchange_refused", status=r.status_code)
        raise YouTubeOAuthError("GOOGLE_REFUSED", "رفضت جوجل طلب الربط. ابدأ الربط من جديد.")
    body = r.json()
    if not body.get("refresh_token") or not body.get("access_token"):
        raise YouTubeOAuthError("NO_REFRESH_TOKEN", "لم تُرجع جوجل إذنًا دائمًا. ابدأ الربط من جديد ووافق على كل الصلاحيات.")
    return {"access_token": body["access_token"], "refresh_token": body["refresh_token"], "expires_at": _expiry(body)}


async def refresh(refresh_token: str, *, client: httpx.AsyncClient | None = None) -> dict[str, Any]:
    """New access token. `TokenRevoked` on invalid_grant (never retried); YouTubeOAuthError(UNREACHABLE) on a transient failure."""
    require_configured()
    cfg = get_settings()
    r = await _post(client, TOKEN_URL, {"refresh_token": refresh_token, "client_id": cfg.google_oauth_client_id, "client_secret": cfg.google_oauth_client_secret,
                                        "grant_type": "refresh_token"})
    if r.status_code == 200:
        body = r.json()
        return {"access_token": body["access_token"], "expires_at": _expiry(body)}
    try:
        err = r.json().get("error")
    except ValueError:
        err = None
    if r.status_code in (400, 401) and err in ("invalid_grant", "invalid_client", "unauthorized_client"):
        raise TokenRevoked()
    logger.warning("youtube_refresh_failed", status=r.status_code)
    raise YouTubeOAuthError("UNREACHABLE", "تعذّر تجديد صلاحية جوجل مؤقتًا.")


async def revoke(token: str, *, client: httpx.AsyncClient | None = None) -> bool:
    """Best effort: a dead token or a network problem must never block disconnecting."""
    try:
        r = await _post(client, REVOKE_URL, {"token": token})
        return r.status_code == 200
    except YouTubeOAuthError:
        return False


async def my_channel(access_token: str, *, client: httpx.AsyncClient | None = None) -> tuple[str, str | None]:
    """(channel id, title) of the signed-in Google account's YouTube channel."""
    own = client is None
    c = client or httpx.AsyncClient(timeout=15.0)
    try:
        r = await c.get(CHANNELS_URL, params={"part": "snippet", "mine": "true"}, headers={"Authorization": f"Bearer {access_token}"})
    except httpx.HTTPError:
        raise YouTubeOAuthError("UNREACHABLE", "تعذّر الاتصال بيوتيوب. حاول بعد قليل.") from None
    finally:
        if own:
            await c.aclose()
    items = (r.json().get("items") if r.status_code == 200 else None) or []
    if not items:
        raise YouTubeOAuthError("NO_CHANNEL", "حساب جوجل هذا ليس عليه قناة يوتيوب. اختر الحساب الذي يملك قناة المكتب.")
    return items[0]["id"], (items[0].get("snippet") or {}).get("title")
