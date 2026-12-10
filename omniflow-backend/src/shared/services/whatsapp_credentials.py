"""
Which WhatsApp credentials may a tenant send with? ONE place decides, so the dispatcher, broadcasts, the settings checks and the channel cards agree.

Rules (nothing else, no fallback to a shared or environment token):
  1. The office's OWN token (`Tenant.meta_access_token`, Fernet-encrypted; older rows may still be plaintext).
  2. Otherwise OUR system-user token (`META_SYSTEM_USER_TOKEN`) — but only when the office's number sits under OUR WhatsApp Business Account
     (`Tenant.whatsapp_waba_id == META_WHATSAPP_BUSINESS_ACCOUNT_ID`). A number under anybody else's WABA is never sent with our token.

A stored value that is Fernet ciphertext but cannot be decrypted (the encryption key changed, the value was truncated) is NOT a token: sending it to Meta
produces a confusing "Authentication Error". It is reported as `token_undecryptable` so the card can say "reconnect" and the cause is visible in the logs.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import structlog

from src.shared.core.config import get_settings
from src.shared.security.crypto import decrypt_secret

logger = structlog.get_logger(__name__)

# Fernet tokens are url-safe base64 of 0x80 || timestamp ..., so they always start with "gAAAAA"; a real Meta token starts with "EA".
_FERNET_PREFIX = "gAAAA"


@dataclass(frozen=True)
class WhatsappCreds:
    phone_number_id: str
    access_token: str
    source: str            # "tenant" | "platform"


def _own_token(tenant: Any) -> tuple[str | None, str | None]:
    """(token, problem). problem is None when the tenant has no token at all, or "token_undecryptable"."""
    stored = (getattr(tenant, "meta_access_token", None) or "").strip()
    if not stored:
        return None, None
    plain = decrypt_secret(stored)
    if plain:
        return plain, None
    if stored.startswith(_FERNET_PREFIX):
        return None, "token_undecryptable"
    return stored, None        # legacy plaintext written before encryption existed


def uses_platform_number(tenant: Any) -> bool:
    """True when the tenant's number is registered under OUR WhatsApp Business Account."""
    cfg = get_settings()
    ours = (cfg.meta_whatsapp_business_account_id or "").strip()
    return bool(ours and getattr(tenant, "whatsapp_phone_number_id", None) and (getattr(tenant, "whatsapp_waba_id", None) or "").strip() == ours)


def resolve(tenant: Any) -> WhatsappCreds | None:
    """The credentials to send with, or None (not connected, or the stored token is unusable)."""
    phone_id = getattr(tenant, "whatsapp_phone_number_id", None) if tenant is not None else None
    if not phone_id:
        return None
    token, _problem = _own_token(tenant)
    if token:
        return WhatsappCreds(str(phone_id), token, "tenant")
    system_token = (get_settings().meta_system_user_token or "").strip()
    if system_token and uses_platform_number(tenant):
        return WhatsappCreds(str(phone_id), system_token, "platform")
    return None


def problem(tenant: Any) -> str | None:
    """Why `resolve` returned None: "not_connected" | "token_undecryptable" | "no_token". None when credentials exist."""
    if tenant is None or not getattr(tenant, "whatsapp_phone_number_id", None):
        return "not_connected"
    if resolve(tenant) is not None:
        return None
    _token, why = _own_token(tenant)
    return why or "no_token"


def is_connected(tenant: Any) -> bool:
    return resolve(tenant) is not None


def token_for(tenant: Any) -> str | None:
    creds = resolve(tenant)
    return creds.access_token if creds else None
