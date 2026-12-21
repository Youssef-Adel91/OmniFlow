# Capacity and abuse check (target: 4 vCPU / 16 GB, one VPS)

**What was measured (2026-12, one run, in the build container, NOT on the target server):** 4 vCPU / 16 GB, Locust and the gateway on the same machine (the generator took a share of the CPU), PostgreSQL 16 and Redis 7 local, PgBouncer 1.22 in transaction mode (pool 60) in front of PostgreSQL, gateway = 4 uvicorn workers like `docker-compose.prod.yml`. **No Kafka, no workers, no LLM.** So these are numbers for the HTTP edge: signature check, parsing, tenant look-up and the database writes of an inbound message — not for the whole AI pipeline. Reproduce with `loadtest/run_local.sh` (`loadtest/README.md`).

## Results (rate limiter off, 25 s per stage, 60 % signed WhatsApp webhooks)
| virtual users | req/s | p50 ms | p95 ms | p99 ms | client-side failures | gateway error log lines |
|---|---|---|---|---|---|---|
| 25 | 79 | 39 | 110 | 650 | 0 | **0** |
| 50 | 165 | 6 | 89 | 840 | 0 | 84 |
| 100 | 289 | 17 | 130 | 1 200 | 0 | 631 |
| 150 | 409 | 18 | 640 | 3 000 | 0 | 2 133 |
| 200 | 498 | 36 | 230 | 3 000 | 0 | 7 186 |
| 300 | 563 | 70 | 1 400 | 3 100 | 0 | 14 346 |

**Where it starts to hurt:** latency stays low up to ~100 users (~290 req/s) and the p99 tail grows from ~1 s; but **errors start already at ~50 users (~165 req/s)**: the webhook answers `200` first and then persists the message in a background task; once the database connection pool is busy the tenant look-up times out and the **message is not stored** (logged as `whatsapp_inbound_persist_error` / `whatsapp_tenant_resolve_cold_path_error`; Meta is not told, so it does not retry). Clean up to ~80 req/s sustained. A real office sends a few messages per second at most, so there is a large margin, but a broadcast reply storm or a bot flood could reach this. The log-line count is not a percentage (one request can log several lines).

## Abuse checks (≈1 000 abusive requests per run, rate limiter on and off)
Forged and missing signatures → `403`; 2 MB signed body → handled without a crash; malformed JSON → handled; bad bearer → `401`; unauthenticated API → `401`. No 5xx on those paths in the final runs. Findings:
1. **Meta webhooks (WhatsApp, Instagram/Messenger) are deliberately NOT rate limited by the app** (`security_middleware.classify`), only HMAC-checked; the throttle is nginx (`auth_limit` 10 r/s per IP, burst 50, `omniflow-deploy/nginx/prod.conf`). **nginx was not part of this run**, so that layer is untested here.
2. The Telegram webhook with a wrong secret does an uncached database look-up per request. Under load it queued behind real traffic (p50 4–10 s) and, with no PgBouncer in front of PostgreSQL, returned `500` (`TooManyConnectionsError`). The app limiter (600/min per IP for Telegram/TikTok/SMS) is the protection; keep PgBouncer in the path.
3. Persisting after acknowledging means a saturated database loses inbound messages silently (above). Not changed in this task.

## Tuning recommendations (measured items marked ✔, the rest is standard guidance NOT verified on this workload)
- ✔ **PgBouncer in front of PostgreSQL is mandatory** (the app uses `NullPool`: one connection per statement burst). `DEFAULT_POOL_SIZE` is 100 in `docker-compose.prod.yml`, which equals PostgreSQL's default `max_connections=100`, leaving no room for backups/psql/migrations. Set PostgreSQL `max_connections=200` (compose `command: postgres -c max_connections=200`) or lower the pool to ~60 (the value used in this run).
- PostgreSQL has no tuning flags in compose. On 16 GB shared with 16 other containers start with `shared_buffers=2GB`, `effective_cache_size=6GB`, `work_mem=16MB`, `maintenance_work_mem=256MB`. Not measured.
- ✔ **Cache the phone-number-id → tenant look-up** (Redis, ~60 s): today every inbound message pays one extra database round-trip, which is where the time-outs above come from. Suggested code change, not done here.
- Persist before acknowledging, or bound background persists with a semaphore, so overload becomes `503` (Meta retries) instead of a lost message. Not done here.
- Gateway workers: compose uses 4 uvicorn workers on a 4-vCPU box that also runs PostgreSQL, Redis, Redpanda, Qdrant, MinIO and 7 workers. Start with 3 if CPU steal or load average stays above 4; the Kafka consumer workers are single processes. Not measured (no workers ran).
- Redpanda: compose sets `--smp 2 --memory 2G`; keep it (do not give it more than 2–3 GB on this box) and add `--reserve-memory 0M --overprovisioned` when sharing CPU. Not measured (no Kafka here).
- Redis: `maxmemory 1gb` with `noeviction` — if it fills up, writes start failing instead of evicting; the `RedisMemoryHigh` alert (> 90 %) already covers it; raise `maxmemory` before raising traffic.
- nginx webhook zone: 10 r/s per IP is fine for a few offices; Meta sends from a small IP pool, so a busy account with delivery-status bursts may see `429`s (Meta retries). Raise `auth_limit` for `/api/v1/webhooks/` to ~30 r/s if you see it in `limit_req` logs.

## Honest limits
Single short run per stage on a laptop-class container; the generator competes for the same CPU; no Kafka/LLM/workers; no nginx; synthetic traffic (one office, 6 sentences). Treat the numbers as an order-of-magnitude and the findings as the useful part. Re-run `loadtest/run_local.sh` on the real server before the first big client (it needs a throw-away database, not the production one).
