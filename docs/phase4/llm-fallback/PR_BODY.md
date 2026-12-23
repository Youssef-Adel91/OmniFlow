## Task 5 — LLM fallback, circuit breaker, alert

**What changed**
- `services/llm_resilience.py`: in-process circuit breaker (opens after `LLM_BREAKER_FAILURE_THRESHOLD` consecutive primary failures, one probe call after `LLM_BREAKER_COOLDOWN_SECONDS`), optional second provider (OpenAI-compatible; **OFF unless `LLM_FALLBACK_API_KEY` and `LLM_FALLBACK_MODEL` are both set**), `status()` reason (`ok | no_key | no_model`).
- llm_invoker now: primary (2 attempts, per-tier timeouts unchanged) → fallback → canned Arabic apology **and a real handoff** (`perform_handoff(required=True, reason="llm_unavailable")`, which also notifies staff via Task 4) instead of the bare status flip.
- Metrics: `llm_primary_failed_total`, `llm_fallback_used_total`, `llm_fallback_failed_total`, `llm_all_failed_total`, `llm_breaker_open_total`.
- One alert `LlmAllProvidersFailing` (critical) in `omniflow-deploy/monitoring/rules/omniflow-alerts.yml`.
- 6 new env vars (documented in the 3 env files).

**Tested**
- 9 unit tests (`tests/test_llm_resilience.py`) with failing fake providers: breaker open/half-open/probe, retry, skip while open, fallback used, fallback failing, key-without-model = off.
- `promtool check rules` (21 rules OK) and `promtool test rules monitoring/tests/llm-alerts.test.yml` (alert fires after failures, silent before/after).

**NOT verified**
- No real Gemini/Groq/OpenRouter outage was simulated; the fallback client was not called against a live provider.
- Breaker state is per worker process (not shared across workers) by design.
- The admin-UI status line for fallback is not added (status() is available for it).
