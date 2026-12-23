## Task 8 — Load / abuse check

**Added:** `loadtest/` (Locust file, `run_local.sh`, `summarize.py`, README; outside the Docker build contexts, results git-ignored) and `docs/capacity.md` (results table, abuse findings, tuning recommendations, honest limits). No application code was changed.

**Ran (once, locally, 4 vCPU/16 GB, generator on the same box, PostgreSQL + Redis + PgBouncer, no Kafka/workers/LLM/nginx):** stages 25–300 virtual users and an abuse run with the rate limiter on.

**Headline findings:** clean up to ~80 req/s; error lines start at ~165 req/s (inbound message persisted after the 200 is sent, so a saturated DB loses messages silently); tenant look-up is uncached per message; Meta webhooks are intentionally not rate limited by the app (nginx is the shield; not tested); Telegram wrong-secret probes queue behind real traffic; PgBouncer default pool (100) equals PostgreSQL default max_connections (100).

**NOT verified:** the target server itself, nginx limits, the Kafka/worker/LLM path, Redpanda memory tuning, PostgreSQL tuning values (standard guidance only).
