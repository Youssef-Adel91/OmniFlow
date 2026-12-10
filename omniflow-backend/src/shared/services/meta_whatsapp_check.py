"""
Ask Meta whether a WhatsApp number + token pair is real BEFORE we store or use it ("test, then save"): `GET /{phone_number_id}` with the token.

Used by the onboarding PATCH (an office typing its own credentials via the API) and by the staff panel ("اختبار وربط"). Every failure is turned into
a short reason code and a plain Arabic sentence, never a raw Graph message, and the token is never logged or echoed.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx
import structlog

from src.channel_adapters.meta_errors import GraphError, parse_graph_error
from src.shared.core.config import get_settings

logger = structlog.get_logger(__name__)
_TIMEOUT_S = 10.0
_PHONE_FIELDS = "display_phone_number,verified_name,quality_rating"


class WhatsappCheckError(Exception):
    """Meta refused (or could not be reached). `reason` is a stable code for the UI/tests, `message` is the Arabic sentence to show."""

    def __init__(self, reason: str, message: str, *, graph_code: int = 0, http_status: int = 0) -> None:
        super().__init__(message)
        self.reason, self.message, self.graph_code, self.http_status = reason, message, graph_code, http_status


@dataclass(frozen=True)
class PhoneInfo:
    phone_number_id: str
    display_phone_number: str | None
    verified_name: str | None
    quality_rating: str | None


def explain(err: GraphError) -> tuple[str, str]:
    """(reason, Arabic sentence) for a Graph error."""
    if err.is_token_error():
        return "token_invalid", "رمز الربط منتهي أو غير صحيح. أنشئ رمزًا جديدًا ثم أعد المحاولة."
    if err.code in (10, 200, 299, 3):
        return "permission_denied", "الرمز لا يملك صلاحية على هذا الرقم. تأكد أنه صادر من نفس الحساب التجاري ويملك صلاحية إرسال رسائل واتساب."
    if err.code in (100, 33) or err.status == 404:
        return "phone_id_invalid", "معرّف رقم واتساب غير صحيح أو لا يتبع هذا الحساب. راجع الرقم وأعد المحاولة."
    if err.code in (4, 17, 32, 613) or err.status == 429:
        return "rate_limited", "أوقفت Meta الطلبات مؤقتًا لكثرتها. حاول مرة أخرى بعد دقائق."
    return "meta_rejected", f"رفضت Meta الطلب (رمز {err.code or err.status})."


def _network_error() -> WhatsappCheckError:
    return WhatsappCheckError("network", "تعذّر الاتصال بـ Meta الآن. تحقق من الاتصال وحاول بعد قليل.")


def _graph_url(path: str) -> str:
    cfg = get_settings()
    return f"{cfg.graph_base_url}/{cfg.meta_graph_api_version}/{path}"


async def _get(client: httpx.AsyncClient, path: str, token: str, params: dict[str, Any]) -> dict[str, Any]:
    try:
        resp = await client.get(_graph_url(path), params=params, headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError as exc:
        logger.warning("whatsapp_check_network_error", error=type(exc).__name__)
        raise _network_error() from exc
    if resp.status_code >= 400:
        err = parse_graph_error(resp)
        reason, message = explain(err)
        logger.info("whatsapp_check_refused", reason=reason, **err.log_fields())
        raise WhatsappCheckError(reason, message, graph_code=err.code, http_status=err.status)
    try:
        data = resp.json()
    except ValueError as exc:
        raise _network_error() from exc
    return data if isinstance(data, dict) else {}


async def inspect_phone_number(phone_number_id: str, token: str, *, client: httpx.AsyncClient | None = None) -> PhoneInfo:
    """Raises WhatsappCheckError. On success returns what Meta says about the number (display number, verified name, quality)."""
    owns = client is None
    client = client or httpx.AsyncClient(timeout=_TIMEOUT_S)
    try:
        data = await _get(client, phone_number_id, token, {"fields": _PHONE_FIELDS})
    finally:
        if owns:
            await client.aclose()
    return PhoneInfo(phone_number_id, data.get("display_phone_number"), data.get("verified_name"), data.get("quality_rating"))


async def number_belongs_to_waba(waba_id: str, phone_number_id: str, token: str, *, client: httpx.AsyncClient | None = None) -> bool:
    """True when `phone_number_id` is one of the numbers registered under `waba_id` (checked with `token`). Raises WhatsappCheckError."""
    owns = client is None
    client = client or httpx.AsyncClient(timeout=_TIMEOUT_S)
    try:
        data = await _get(client, f"{waba_id}/phone_numbers", token, {"fields": "id", "limit": 200})
    finally:
        if owns:
            await client.aclose()
    return any(str(n.get("id")) == str(phone_number_id) for n in data.get("data", []) if isinstance(n, dict))
