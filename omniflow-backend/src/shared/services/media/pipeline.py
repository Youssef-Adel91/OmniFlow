"""Voice note -> text and image -> short description, decided BEFORE routing so the rest of the flow treats the result exactly like a typed message.

    outcome = await pipeline.process(event, tenant_id)
      kind "continue"  -> `outcome.event` is the event to route (transcript in text_content, `transcribed=True`; or an image with its description appended); possibly unchanged
      kind "reply"     -> do not call the AI: send fixed text `outcome.reply_key` (see replies.py) once
      kind "handoff"   -> the customer failed twice in a row: hand the conversation to staff

Rules enforced here, in this order, all BEFORE any paid provider call: feature flag + provider + office switch, the reference exists, the office's monthly cap, declared size / duration,
download (size enforced while streaming), measured duration. Then the provider (timeout + retries with exponential backoff). An empty / low-confidence transcript is never used.
Nothing is ever logged except fixed reason words and counts: no token, no URL, no transcript text.
"""
from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from typing import Any

import structlog

from src.shared.core.config import get_settings
from src.shared.core.enums import Channel, MessageType
from src.shared.events.canonical import CanonicalInboundEvent
from src.shared.redis_client import redis_mgr
from src.shared.services.billing import usage
from src.shared.services.media import download, duration
from src.shared.services.media.errors import MediaError
from src.shared.services.media.provider import MediaProvider, get_provider

logger = structlog.get_logger(__name__)

_FAIL_TTL = 3600
_USAGE_TTL = 45 * 86400
_BACKOFF = (0.5, 1.5, 4.0)


@dataclass
class Outcome:
    kind: str                      # continue | reply | handoff
    event: CanonicalInboundEvent
    reply_key: str | None = None
    reason: str | None = None
    transcript_stored: bool = False


def _sec_key(tid: uuid.UUID) -> str:
    return f"media:{tid}:{usage.period_of()}:sec"


def _img_key(tid: uuid.UUID) -> str:
    return f"media:{tid}:{usage.period_of()}:img"


def _fail_key(tid: uuid.UUID, event: CanonicalInboundEvent) -> str:
    return f"media_fail:{tid}:{event.channel}:{event.platform_user_id}"


async def _counter(key: str) -> int:
    raw = await redis_mgr.get_raw(key)
    return int(raw) if raw and raw.isdigit() else 0


async def current_usage(tenant_id: uuid.UUID) -> dict[str, int]:
    return {"seconds": await _counter(_sec_key(tenant_id)), "images": await _counter(_img_key(tenant_id))}


async def _office_cfg(tenant_id: uuid.UUID) -> dict[str, Any]:
    from src.shared.services import tenant_prefs

    return (await tenant_prefs.get_prefs(tenant_id)).get("media") or tenant_prefs.with_defaults("media", None)


async def _token_for(event: CanonicalInboundEvent, tenant_id: uuid.UUID) -> str | None:
    """The office's own channel token, only for the channels whose media download needs one."""
    from sqlalchemy import select

    from src.shared.db.models import Tenant, TelegramConnection
    from src.shared.db.session import get_system_session
    from src.shared.security.crypto import decrypt_secret

    async with get_system_session() as s:
        if event.channel == Channel.WHATSAPP:
            from src.shared.services import whatsapp_credentials

            tenant = await s.scalar(select(Tenant).where(Tenant.tenant_id == tenant_id))
            return whatsapp_credentials.token_for(tenant) if tenant else None
        if event.channel == Channel.TELEGRAM:
            conn = await s.scalar(select(TelegramConnection).where(TelegramConnection.tenant_id == tenant_id))
            return decrypt_secret(conn.bot_token_enc) if conn else None
    return None


async def _fetch(event: CanonicalInboundEvent, tenant_id: uuid.UUID, limit: int) -> download.Downloaded:
    ref = event.media_url or ""
    if event.channel == Channel.WHATSAPP and ref.startswith("waid:"):
        return await download.fetch_whatsapp(await _token_for(event, tenant_id) or "", ref, max_bytes=limit)
    if event.channel == Channel.TELEGRAM and ref.startswith("tgfile:"):
        return await download.fetch_telegram(await _token_for(event, tenant_id) or "", ref, max_bytes=limit)
    if event.channel in (Channel.INSTAGRAM, Channel.MESSENGER) and ref.startswith("https://"):
        return await download.fetch_cdn(ref, max_bytes=limit)
    raise MediaError("bad_media")


async def _with_retries(fn, *args, **kw):
    attempts = 1 + max(0, get_settings().media_max_retries)
    last: MediaError | None = None
    for i in range(attempts):
        try:
            return await fn(*args, **kw)
        except MediaError as exc:
            last = exc
            if exc.reason not in ("provider_failed", "timeout") or i == attempts - 1:
                break
            await asyncio.sleep(_BACKOFF[min(i, len(_BACKOFF) - 1)])
    raise MediaError(last.reason if last else "provider_failed") from None


async def _fail(event: CanonicalInboundEvent, tenant_id: uuid.UUID, reason: str, *, soft: bool = False) -> Outcome:
    """`soft` = not the customer's fault and not worth a handoff count (feature off, cap reached): just ask them to type."""
    if soft:
        logger.info("media_degraded", reason=reason, channel=str(event.channel))
        return Outcome("reply", event, "type_please", reason)
    key = _fail_key(tenant_id, event)
    n = await redis_mgr.incr_counter(key, ttl=_FAIL_TTL) or 1
    logger.warning("media_failed", reason=reason, consecutive=n, channel=str(event.channel))
    from src.shared.observability.app_metrics import bump

    await bump("media_failed_total", reason)
    if n >= get_settings().media_failure_threshold:
        await redis_mgr.delete_raw(key)
        return Outcome("handoff", event, "handoff", reason)
    return Outcome("reply", event, "retry", reason)


async def _effective_cap(tenant_id: uuid.UUID, office_cap: int, plan_key: str) -> int:
    """The office's own cap can only LOWER what its plan allows."""
    try:
        from src.shared.services.billing import quotas

        plan_cap = await quotas.plan_limit(tenant_id, plan_key)
    except Exception:  # noqa: BLE001 - a billing hiccup must not silence the assistant
        plan_cap = None
    return office_cap if plan_cap is None else min(office_cap, plan_cap)


async def _notify_cap_once(tenant_id: uuid.UUID, what: str) -> None:
    if not await redis_mgr.set_if_absent(f"media_cap_alert:{tenant_id}:{usage.period_of()}:{what}", "1", ttl=_USAGE_TTL):
        return
    try:
        from src.shared.db.session import get_system_session
        from src.shared.services.notifications import notify_safe

        title = "وصلت إلى حد الرسائل الصوتية الشهري" if what == "seconds" else "وصلت إلى حد تحليل الصور الشهري"
        async with get_system_session() as ns:
            await notify_safe(ns, tenant_id, "usage_threshold", title,
                              "لن يحوّل المساعد الرسائل الصوتية/الصور إلى نص حتى بداية الشهر القادم؛ سيطلب من العميل الكتابة. يمكنك رفع الحد من الإعدادات ← الوسائط.",
                              "/settings#media", dedupe_key=f"media_cap:{what}:{usage.period_of()}")
    except Exception as exc:  # noqa: BLE001
        logger.warning("media_cap_notice_failed", error=type(exc).__name__)


async def _store_transcript(tenant_id: uuid.UUID, event: CanonicalInboundEvent, text: str, retention: str) -> bool:
    """Save the transcript on the stored message (marked transcribed). Default retention also drops our reference to the audio file: only the text is kept."""
    from sqlalchemy import update

    from src.shared.db.models import Message
    from src.shared.db.session import get_tenant_session

    values: dict[str, Any] = {"text_content": text, "transcribed": True}
    if retention == "delete_after_processing":
        values["s3_media_url"] = None
    try:
        async with get_tenant_session(tenant_id) as s:
            res = await s.execute(update(Message).where(Message.platform_message_id == event.platform_message_id).values(**values))
            return (res.rowcount or 0) > 0
    except Exception as exc:  # noqa: BLE001 - the answer still goes out; only the stored copy is missing
        logger.warning("media_transcript_store_failed", error=type(exc).__name__)
        return False


async def process(event: CanonicalInboundEvent, tenant_id: uuid.UUID, *, provider: MediaProvider | None = None) -> Outcome:
    cfg = get_settings()
    if event.message_type not in (MessageType.AUDIO, MessageType.IMAGE):
        return Outcome("continue", event)
    if event.message_type == MessageType.AUDIO and event.text_content and event.transcribed:
        return Outcome("continue", event)                       # already transcribed (redelivered event)
    office = await _office_cfg(tenant_id)
    is_audio = event.message_type == MessageType.AUDIO

    # ── switches: global flag, office switch, provider + key ─────────────────────
    flag = cfg.feature_multimodal_voice if is_audio else cfg.feature_multimodal_vision
    if not flag or not office.get("voice_enabled" if is_audio else "image_enabled", True):
        return await _unavailable(event, "disabled", is_audio)
    provider = provider or get_provider()
    if provider is None or not (provider.stt_available if is_audio else provider.vision_available):
        return await _unavailable(event, "disabled", is_audio)

    if is_audio:
        return await _audio(event, tenant_id, office, provider)
    return await _image(event, tenant_id, office, provider)


async def _unavailable(event: CanonicalInboundEvent, reason: str, is_audio: bool) -> Outcome:
    if is_audio:
        return Outcome("reply", event, "type_please", reason)
    if event.text_content:                                       # a caption is still a typed message: answer it, ignore the picture
        return Outcome("continue", event, reason=reason)
    return Outcome("reply", event, "image_ack", reason)


async def _audio(event, tenant_id, office, provider) -> Outcome:
    cfg = get_settings()
    if not event.media_url:                                      # e.g. a Telegram voice already over our size/length limit: no reference was kept
        return await _fail(event, tenant_id, "too_large", soft=True)
    cap = await _effective_cap(tenant_id, int(office.get("monthly_seconds_cap", cfg.media_monthly_seconds_cap)), "media_seconds_per_month")
    if await _counter(_sec_key(tenant_id)) >= cap:
        await _notify_cap_once(tenant_id, "seconds")
        return await _fail(event, tenant_id, "cap_reached", soft=True)
    declared = event.media_duration_seconds
    if declared is not None and declared > cfg.media_max_audio_seconds:
        return await _fail(event, tenant_id, "too_long", soft=True)
    try:
        media = await _with_retries(_fetch, event, tenant_id, cfg.media_max_audio_bytes)
        measured = duration.measure(media.data)
        secs = measured if measured is not None else declared
        if secs is not None and secs > cfg.media_max_audio_seconds:
            return await _fail(event, tenant_id, "too_long", soft=True)
        if secs is not None and await _counter(_sec_key(tenant_id)) + secs > cap:
            await _notify_cap_once(tenant_id, "seconds")
            return await _fail(event, tenant_id, "cap_reached", soft=True)
        tr = await _with_retries(provider.transcribe, media.data, filename=f"voice.{media.ext}", mime=media.mime, language="ar")
    except MediaError as exc:
        return await _fail(event, tenant_id, exc.reason)
    finally:
        media = None                                             # the bytes never outlive this call
    billed = int(max(1, round(tr.seconds or secs or 1)))
    await redis_mgr.incr_by(_sec_key(tenant_id), billed, ttl=_USAGE_TTL)
    text = (tr.text or "").strip()
    if len(text) < cfg.media_min_transcript_chars:
        return await _fail(event, tenant_id, "empty")
    if tr.confidence is not None and tr.confidence < cfg.media_min_confidence:
        return await _fail(event, tenant_id, "low_confidence")
    await redis_mgr.delete_raw(_fail_key(tenant_id, event))
    stored = await _store_transcript(tenant_id, event, text, office.get("retention", cfg.media_retention_default))
    return Outcome("continue", event.model_copy(update={"text_content": text, "transcribed": True, "message_type": MessageType.TEXT}), transcript_stored=stored)


async def _image(event, tenant_id, office, provider) -> Outcome:
    cfg = get_settings()
    if not event.media_url:
        return await _unavailable(event, "bad_media", False)
    cap = int(office.get("monthly_image_cap", cfg.media_monthly_image_cap))
    if await _counter(_img_key(tenant_id)) >= cap:
        await _notify_cap_once(tenant_id, "images")
        return await _unavailable(event, "cap_reached", False)
    try:
        media = await _with_retries(_fetch, event, tenant_id, cfg.media_max_image_bytes)
        mime = (media.mime or "").split(";")[0].strip().lower()
        if mime not in ("image/jpeg", "image/png", "image/webp"):
            raise MediaError("bad_media")
        desc = await _with_retries(provider.describe_image, media.data, mime=mime, language="ar")
    except MediaError as exc:
        logger.info("media_image_unavailable", reason=exc.reason, channel=str(event.channel))
        return await _unavailable(event, exc.reason, False)
    finally:
        media = None
    await redis_mgr.incr_by(_img_key(tenant_id), 1, ttl=_USAGE_TTL)
    desc = (desc or "").strip()[:600]
    if not desc:
        return await _unavailable(event, "empty", False)
    caption = (event.text_content or "").strip()
    note = f"[وصف آلي للصورة المرسلة، للسياق فقط وقد يكون غير دقيق: {desc}]"
    return Outcome("continue", event.model_copy(update={"text_content": f"{caption}\n{note}".strip()}))
