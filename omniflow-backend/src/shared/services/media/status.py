"""What the admin UI shows about voice / image handling: is it on, and if not, WHY (a code the UI renders in Arabic and English), plus this month's usage against the office's caps."""
from __future__ import annotations

import uuid
from typing import Any

from src.shared.core.config import get_settings
from src.shared.services.media import pipeline
from src.shared.services.media.provider import get_provider


def _reason(flag: bool, provider, available: bool, office_on: bool) -> str:
    if not flag:
        return "flag_off"                   # the platform owner has not switched the feature on (FEATURE_MULTIMODAL_*)
    if provider is None:
        return "no_key"                     # no provider configured / no key
    if not available:
        return "no_model"                   # provider present but no speech / vision model configured
    if not office_on:
        return "office_off"                 # this office turned it off in its media settings
    return "ok"


async def media_status(tenant_id: uuid.UUID, office: dict[str, Any]) -> dict[str, Any]:
    cfg = get_settings()
    prov = get_provider()
    voice = _reason(cfg.feature_multimodal_voice, prov, bool(prov and prov.stt_available), bool(office.get("voice_enabled", True)))
    image = _reason(cfg.feature_multimodal_vision, prov, bool(prov and prov.vision_available), bool(office.get("image_enabled", True)))
    used = await pipeline.current_usage(tenant_id)
    return {
        "provider": prov.name if prov else None,
        "voice": {"active": voice == "ok", "reason": voice},
        "image": {"active": image == "ok", "reason": image},
        "usage": {"seconds": used["seconds"], "seconds_cap": await pipeline._effective_cap(tenant_id, int(office.get("monthly_seconds_cap", cfg.media_monthly_seconds_cap)), "media_seconds_per_month"),
                  "images": used["images"], "images_cap": int(office.get("monthly_image_cap", cfg.media_monthly_image_cap))},
        "limits": {"max_audio_seconds": cfg.media_max_audio_seconds, "max_audio_bytes": cfg.media_max_audio_bytes, "max_image_bytes": cfg.media_max_image_bytes},
    }
