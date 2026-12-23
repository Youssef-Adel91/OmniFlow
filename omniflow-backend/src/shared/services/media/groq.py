"""Groq (OpenAI-compatible) provider: /audio/transcriptions (Whisper) and, when MEDIA_VISION_MODEL is set, /chat/completions with an image.

Never logs the key, the request URL with parameters, or the response body: errors become a MediaError with a fixed reason.
"""
from __future__ import annotations

import asyncio
import base64
import math

import httpx

from src.shared.core.config import get_settings
from src.shared.services.media.errors import MediaError
from src.shared.services.media.provider import Transcript

_BASE = "https://api.groq.com/openai/v1"
_VISION_PROMPT = {
    "ar": "صف هذه الصورة في جملتين قصيرتين بالعربية لموظف مبيعات عقاري (مثلاً: لقطة شاشة لإعلان، صك، هوية، مخطط شقة، صورة عقار). اذكر النص الظاهر فيها إن وُجد. لا تحاول معرفة هوية أي شخص ولا تذكر أسماء أشخاص من ملامحهم. إن لم تفهم الصورة قل ذلك.",
    "en": "Describe this image in two short sentences for a real-estate sales agent (e.g. a listing screenshot, a title deed, an ID, a floor plan, a property photo). Quote visible text if any. Never identify or name a person from their face or appearance. If you cannot tell what it is, say so.",
}


class GroqProvider:
    name = "groq"

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._cfg = get_settings()
        self._client = client

    @property
    def stt_available(self) -> bool:
        return bool(self._cfg.groq_api_key.strip() and self._cfg.media_stt_model)

    @property
    def vision_available(self) -> bool:
        return bool(self._cfg.groq_api_key.strip() and self._cfg.media_vision_model.strip())

    async def _post(self, path: str, **kw) -> dict:
        key = self._cfg.groq_api_key.strip()
        timeout = httpx.Timeout(self._cfg.media_http_timeout_seconds, connect=5.0)
        client = self._client or httpx.AsyncClient(timeout=timeout)
        failed: str | None = None
        data: dict | None = None
        try:
            r = await client.post(f"{_BASE}{path}", headers={"Authorization": f"Bearer {key}"}, timeout=timeout, **kw)
            if r.status_code in (429, 500, 502, 503, 504):
                failed = "provider_failed"
            elif r.status_code in (401, 403):
                failed = "disabled"                    # a bad / revoked key: retrying cannot help
            elif r.status_code == 413:
                failed = "too_large"
            elif r.status_code >= 400:
                failed = "bad_media" if r.status_code in (400, 415, 422) else "provider_failed"
            else:
                data = r.json()
        except (httpx.TimeoutException, asyncio.TimeoutError):
            failed = "timeout"
        except (httpx.HTTPError, ValueError):
            failed = "provider_failed"
        finally:
            if self._client is None:
                await client.aclose()
        if failed or not isinstance(data, dict):
            raise MediaError(failed or "provider_failed") from None      # raised outside the except blocks: the httpx error text can hold the URL
        return data

    async def transcribe(self, audio: bytes, *, filename: str, mime: str | None, language: str = "ar") -> Transcript:
        data = await self._post(
            "/audio/transcriptions",
            data={"model": self._cfg.media_stt_model, "language": language, "response_format": "verbose_json", "temperature": "0"},
            files={"file": (filename, audio, mime or "application/octet-stream")})
        text = str(data.get("text") or "").strip()
        segs = [s for s in (data.get("segments") or []) if isinstance(s, dict)]
        conf: float | None = None
        if segs:
            lp = [float(s["avg_logprob"]) for s in segs if isinstance(s.get("avg_logprob"), (int, float))]
            ns = [float(s["no_speech_prob"]) for s in segs if isinstance(s.get("no_speech_prob"), (int, float))]
            if lp:
                conf = max(0.0, min(1.0, math.exp(sum(lp) / len(lp))))         # avg log-prob -> a 0..1 probability-like score
                if ns and sum(ns) / len(ns) > 0.8:
                    conf = min(conf, 0.1)                                       # the model thinks it is silence
        dur = data.get("duration")
        return Transcript(text, conf, float(dur) if isinstance(dur, (int, float)) else None)

    async def describe_image(self, image: bytes, *, mime: str, language: str = "ar") -> str:
        if not self.vision_available:
            raise MediaError("disabled")
        url = f"data:{mime};base64,{base64.b64encode(image).decode()}"
        data = await self._post("/chat/completions", json={
            "model": self._cfg.media_vision_model, "temperature": 0, "max_tokens": 220,
            "messages": [{"role": "user", "content": [{"type": "text", "text": _VISION_PROMPT.get(language, _VISION_PROMPT["ar"])},
                                                      {"type": "image_url", "image_url": {"url": url}}]}]})
        try:
            return str(data["choices"][0]["message"]["content"] or "").strip()
        except (KeyError, IndexError, TypeError):
            raise MediaError("provider_failed") from None
