"""LLM resilience: circuit breaker around the primary provider, an optional second provider, and metrics.

Order of attempts for one customer message:
  1. primary provider (skipped instantly while its breaker is OPEN, except one probe call after the cooldown),
  2. fallback provider — only when LLM_FALLBACK_API_KEY and LLM_FALLBACK_MODEL are both set (otherwise this step does not exist),
  3. the caller sends the canned "we'll get back to you" reply and hands the conversation to a person.
The breaker is per worker process (in memory): simple, no shared state to go stale. Metrics go through app_metrics (Redis counters):
llm_primary_failed_total, llm_fallback_used_total, llm_fallback_failed_total, llm_all_failed_total, llm_breaker_open_total.
"""
from __future__ import annotations

import asyncio
import time
from typing import Any, Awaitable, Callable

import structlog

from src.shared.core.config import get_settings

logger = structlog.get_logger(__name__)


class CircuitBreaker:
    def __init__(self, threshold: int, cooldown: float, clock: Callable[[], float] = time.monotonic):
        self.threshold, self.cooldown, self._clock = max(1, threshold), cooldown, clock
        self.failures = 0
        self.opened_at: float | None = None
        self._probing = False

    @property
    def state(self) -> str:
        if self.opened_at is None:
            return "closed"
        return "half_open" if self._clock() - self.opened_at >= self.cooldown else "open"

    def allow(self) -> bool:
        st = self.state
        if st == "closed":
            return True
        if st == "half_open" and not self._probing:
            self._probing = True                  # exactly one probe call
            return True
        return False

    def success(self) -> None:
        self.failures, self.opened_at, self._probing = 0, None, False

    def failure(self) -> bool:
        """Record a failure; True when this call OPENED the breaker."""
        self._probing = False
        self.failures += 1
        if self.failures >= self.threshold:
            newly = self.opened_at is None or self.state == "half_open"
            self.opened_at = self._clock()
            return newly
        return False


_breaker: CircuitBreaker | None = None


def breaker() -> CircuitBreaker:
    global _breaker
    if _breaker is None:
        s = get_settings()
        _breaker = CircuitBreaker(s.llm_breaker_failure_threshold, s.llm_breaker_cooldown_seconds)
    return _breaker


def reset_for_tests(b: CircuitBreaker | None = None) -> None:
    global _breaker, _fallback_override
    _breaker, _fallback_override = b, None


def fallback_enabled() -> bool:
    s = get_settings()
    return bool(_fallback_override or (s.llm_fallback_api_key.strip() and s.llm_fallback_model.strip()))


def status() -> dict[str, Any]:
    """For the admin/ops view: why fallback is or is not active."""
    s = get_settings()
    reason = "ok" if fallback_enabled() else ("no_key" if not s.llm_fallback_api_key.strip() else "no_model")
    return {"fallback_enabled": fallback_enabled(), "fallback_reason": reason, "breaker": breaker().state}


FallbackFn = Callable[..., Awaitable[Any]]
_fallback_override: FallbackFn | None = None


def set_fallback(fn: FallbackFn | None) -> None:
    global _fallback_override
    _fallback_override = fn


async def _openai_compatible_fallback(*, messages, tier, system_prompt, max_tokens: int, temperature: float):
    from openai import AsyncOpenAI

    from src.ai_workers.llm_invoker.client import LLMResponse

    s = get_settings()
    chat = [{"role": "system", "content": system_prompt}]
    for m in messages:
        role = "assistant" if m.get("role") == "model" else m.get("role", "user")
        content = m.get("content") or "\n".join(m.get("parts", []))
        if role in ("user", "assistant") and content:
            chat.append({"role": role, "content": content})
    client = AsyncOpenAI(api_key=s.llm_fallback_api_key, base_url=s.llm_fallback_base_url, max_retries=0, timeout=s.llm_fallback_timeout_seconds)
    started = time.monotonic()
    try:
        r = await asyncio.wait_for(client.chat.completions.create(model=s.llm_fallback_model, messages=chat, max_tokens=max_tokens, temperature=temperature),
                                   timeout=s.llm_fallback_timeout_seconds)
    finally:
        await client.close()
    ch = r.choices[0]
    text = (ch.message.content or "").strip()
    if not text:
        raise RuntimeError("empty fallback response")
    u = r.usage
    return LLMResponse(text=text, model_used=f"fallback:{r.model or s.llm_fallback_model}", tier=tier, input_tokens=u.prompt_tokens if u else 0,
                       output_tokens=u.completion_tokens if u else 0, total_tokens=u.total_tokens if u else 0,
                       latency_ms=int((time.monotonic() - started) * 1000), finish_reason={"length": "MAX_TOKENS", "content_filter": "SAFETY"}.get(ch.finish_reason, "STOP"))


async def generate(primary: FallbackFn, *, messages, tier, system_prompt, tenant_context=None, rag_context=None, attempts: int = 2):
    """Returns (response|None, last_exception|None). None means every provider failed: the caller sends the canned reply + handoff."""
    from src.shared.observability.app_metrics import bump

    br, last = breaker(), None
    if br.allow():
        for i in range(attempts):
            try:
                resp = await primary(messages=messages, tier=tier, system_prompt=system_prompt, tenant_context=tenant_context, rag_context=rag_context)
                br.success()
                return resp, None
            except Exception as exc:  # noqa: BLE001
                last = exc
                await bump("llm_primary_failed_total", type(exc).__name__)
                logger.warning("llm_primary_failed", attempt=i + 1, error=type(exc).__name__, breaker=br.state)
                if br.failure():
                    await bump("llm_breaker_open_total")
                    logger.error("llm_breaker_opened", failures=br.failures)
                    break
    else:
        last = RuntimeError("primary LLM circuit breaker open")
    if fallback_enabled():
        s = get_settings()
        fb = _fallback_override or _openai_compatible_fallback
        try:
            resp = await fb(messages=messages, tier=tier, system_prompt=system_prompt, max_tokens=int(min(1024, s.llm_max_output_tokens)), temperature=0.4) \
                if fb is _openai_compatible_fallback else await fb(messages=messages, tier=tier, system_prompt=system_prompt)
            await bump("llm_fallback_used_total")
            return resp, None
        except Exception as exc:  # noqa: BLE001
            last = exc
            await bump("llm_fallback_failed_total", type(exc).__name__)
            logger.warning("llm_fallback_failed", error=type(exc).__name__)
    await bump("llm_all_failed_total")
    return None, last
