"""The swappable speech-to-text / image-understanding backend. Chosen by MEDIA_PROVIDER; add a provider = one class + one line in `get_provider`."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from src.shared.core.config import get_settings


@dataclass(frozen=True)
class Transcript:
    text: str
    confidence: float | None = None      # 0..1, None when the provider gives no signal
    seconds: float | None = None         # audio length as the provider measured it


class MediaProvider(Protocol):
    name: str

    @property
    def stt_available(self) -> bool: ...
    @property
    def vision_available(self) -> bool: ...
    async def transcribe(self, audio: bytes, *, filename: str, mime: str | None, language: str) -> Transcript: ...
    async def describe_image(self, image: bytes, *, mime: str, language: str) -> str: ...


_override: MediaProvider | None = None


def set_provider(p: MediaProvider | None) -> None:
    """Tests inject a fake here."""
    global _override
    _override = p


def get_provider() -> MediaProvider | None:
    if _override is not None:
        return _override
    cfg = get_settings()
    if cfg.media_provider == "groq":
        from src.shared.services.media.groq import GroqProvider

        return GroqProvider() if (cfg.groq_api_key or "").strip() else None
    return None
