"""
Generic OAuth 2.0 authorization-code flow for the new channels (TikTok, X). One `Provider` describes a platform; the functions do the rest: signed single-use `state` (HMAC with
FIELD_ENCRYPTION_KEY + a Redis nonce that names the office, the return page and the PKCE verifier), authorize URL, code exchange, refresh. No token, code, secret or
verifier is ever logged or put into an error message. Mock-tested only: NEVER tried against the real platforms.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import httpx
import structlog

from src.shared.core.config import get_settings
from src.shared.redis_client import redis_mgr

logger = structlog.get_logger(__name__)

STATE_TTL_S = 600
DEFAULT_RETURN = "/ar/settings"
_SAFE_PATH = re.compile(r"^/[A-Za-z0-9_\-]+(/[A-Za-z0-9_\-]+){0,5}/?$")


class OAuthError(Exception):
    """`code`: NOT_CONFIGURED | NO_PUBLIC_URL | BAD_STATE | DENIED | REFUSED | UNREACHABLE | NO_ACCOUNT | NO_REFRESH_TOKEN | ACCOUNT_TAKEN. The message never contains a secret."""
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


class TokenRevoked(Exception):
    """The platform refused the refresh token for good (revoked / expired): the connection needs renewal; never retried."""


@dataclass(frozen=True)
class Provider:
    name: str                                   # "tiktok" | "x": also the URL segment and the state prefix
    label_ar: str
    authorize_url: str
    token_url: str
    scopes: Callable[[], str]
    client_id: Callable[[], str]
    client_secret: Callable[[], str]
    scope_sep: str = " "
    id_param: str = "client_id"                 # TikTok calls it client_key
    pkce: bool = False
    basic_auth: bool = False                    # X confidential clients authenticate the token call with HTTP Basic


def safe_return_path(path: str | None) -> str:
    """Same rule as YouTube: only a same-site relative path of plain segments, else the default (no open redirect)."""
    return path if isinstance(path, str) and len(path) <= 200 and _SAFE_PATH.fullmatch(path) else DEFAULT_RETURN


def configured(p: Provider) -> bool:
    return bool(p.client_id() and p.client_secret())


def require_configured(p: Provider) -> None:
    if not configured(p):
        raise OAuthError("NOT_CONFIGURED", f"ربط {p.label_ar} غير مفعّل بعد على المنصة. تواصل مع فريق الدعم ليفعّله.")


def redirect_uri(p: Provider) -> str:
    base = (get_settings().public_base_url or "").rstrip("/")
    if not base.startswith("https://"):
        raise OAuthError("NO_PUBLIC_URL", f"ربط {p.label_ar} يحتاج رابط الموقع العام (HTTPS). اضبط PUBLIC_BASE_URL أولًا.")
    return f"{base}/api/v1/channels/{p.name}/callback"


def _sign(p: Provider, nonce: str) -> str:
    return hmac.new(get_settings().field_encryption_key.encode(), f"{p.name}-oauth:{nonce}".encode(), hashlib.sha256).hexdigest()[:32]


def _verifier_challenge() -> tuple[str, str]:
    v = secrets.token_urlsafe(48)
    return v, base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode()


async def start(p: Provider, tenant_id: uuid.UUID, return_path: str | None = None) -> str:
    """The URL to send the browser to."""
    require_configured(p)
    redirect = redirect_uri(p)
    nonce = secrets.token_urlsafe(24)
    verifier, challenge = _verifier_challenge() if p.pkce else (None, None)
    await redis_mgr.set_raw(f"{p.name}_oauth_state:{nonce}", json.dumps({"tenant_id": str(tenant_id), "next": safe_return_path(return_path), "v": verifier}), ttl=STATE_TTL_S)
    q = {p.id_param: p.client_id(), "redirect_uri": redirect, "response_type": "code", "scope": p.scopes().replace(" ", p.scope_sep) if p.scope_sep != " " else p.scopes(),
         "state": f"{nonce}.{_sign(p, nonce)}"}
    if challenge:
        q.update(code_challenge=challenge, code_challenge_method="S256")
    return f"{p.authorize_url}?{httpx.QueryParams(q)}"


async def consume_state(p: Provider, state: str | None) -> tuple[uuid.UUID, str, str | None] | None:
    """(tenant, return path, pkce verifier) once; None for anything forged, tampered, expired or used."""
    if not state or "." not in state:
        return None
    nonce, sig = state.rsplit(".", 1)
    if not hmac.compare_digest(sig, _sign(p, nonce)):
        return None
    raw = await redis_mgr.getdel_raw(f"{p.name}_oauth_state:{nonce}")
    try:
        d = json.loads(raw) if raw else None
        return (uuid.UUID(d["tenant_id"]), safe_return_path(d.get("next")), d.get("v")) if d else None
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


async def _token_call(p: Provider, data: dict[str, str], client: httpx.AsyncClient | None) -> httpx.Response:
    own, failed = client is None, False
    c = client or httpx.AsyncClient(timeout=15.0)
    auth = httpx.BasicAuth(p.client_id(), p.client_secret()) if p.basic_auth else None
    if not p.basic_auth:
        data = {**data, p.id_param: p.client_id(), "client_secret": p.client_secret()}
    try:
        return await c.post(p.token_url, data=data, auth=auth, headers={"Accept": "application/json"})
    except httpx.HTTPError:
        failed = True
    finally:
        if own:
            await c.aclose()
    if failed:
        raise OAuthError("UNREACHABLE", f"تعذّر الاتصال بـ{p.label_ar}. حاول بعد قليل.")      # outside the except: the httpx error text holds the URL
    raise AssertionError  # pragma: no cover


def _expiry(body: dict[str, Any]) -> datetime:
    return datetime.now(timezone.utc) + timedelta(seconds=max(60, int(body.get("expires_in") or 3600) - 60))


async def exchange_code(p: Provider, code: str, verifier: str | None, *, client: httpx.AsyncClient | None = None) -> dict[str, Any]:
    require_configured(p)
    data = {"code": code, "grant_type": "authorization_code", "redirect_uri": redirect_uri(p)}
    if verifier:
        data["code_verifier"] = verifier
    r = await _token_call(p, data, client)
    if r.status_code != 200:
        logger.info("oauth_code_exchange_refused", channel=p.name, status=r.status_code)
        raise OAuthError("REFUSED", f"رفض {p.label_ar} طلب الربط. ابدأ الربط من جديد.")
    body = r.json()
    if not body.get("access_token") or not body.get("refresh_token"):
        raise OAuthError("NO_REFRESH_TOKEN", f"لم يُرجع {p.label_ar} إذنًا دائمًا. ابدأ الربط من جديد ووافق على كل الصلاحيات.")
    return {"access_token": body["access_token"], "refresh_token": body["refresh_token"], "expires_at": _expiry(body), "raw": {k: v for k, v in body.items() if k in ("open_id", "scope")}}


async def refresh(p: Provider, refresh_token: str, *, client: httpx.AsyncClient | None = None) -> dict[str, Any]:
    """New tokens (X rotates the refresh token: it is returned when it changed). TokenRevoked on invalid_grant; OAuthError(UNREACHABLE) on a transient failure."""
    require_configured(p)
    r = await _token_call(p, {"refresh_token": refresh_token, "grant_type": "refresh_token"}, client)
    if r.status_code == 200:
        body = r.json()
        return {"access_token": body["access_token"], "refresh_token": body.get("refresh_token"), "expires_at": _expiry(body)}
    try:
        err = r.json().get("error")
    except ValueError:
        err = None
    if r.status_code in (400, 401) and err in ("invalid_grant", "invalid_client", "unauthorized_client", "invalid_request"):
        raise TokenRevoked()
    logger.warning("oauth_refresh_failed", channel=p.name, status=r.status_code)
    raise OAuthError("UNREACHABLE", f"تعذّر تجديد صلاحية {p.label_ar} مؤقتًا.")
