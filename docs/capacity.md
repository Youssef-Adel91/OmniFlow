# Capacity and abuse check (target: 4 vCPU / 16 GB, one VPS)

**What was measured (2026-12, one run, in the build container, NOT on the target server):** 4 vCPU / 16 GB, Locust and the gateway on the same machine (the generator took a share of the CPU), PostgreSQL 16 and Redis 7 local, PgBouncer 1.22 in transaction mode (pool 60) in front of PostgreSQL, gateway = 4 uvicorn workers like `docker-compose.prod.yml`. **No Kafka, no workers, no LLM.** So these are numbers for the HTTP edge: signature check, parsing, tenant look-up and the database writes of an inbound message — not for the whole AI pipeline. Reproduce with `loadtest/run_local.sh` (`loadtest/README.md`).

## Results: before and after the durable inbox (rate limiter off, 25 s per stage)
Same container, same settings, same day; before each run the database was recreated and PgBouncer restarted. **One run each.** "Before" = `phase4/handbook-final`; "after" = durable inbox (`docs/durable-webhooks.md`). "Stored" was counted 20 s after each stage: `messages` rows before, `inbound_events` rows after. All columns except the first four are about the signed WhatsApp webhook only.

| users | all req/s before → after | all p95 ms before → after | gateway error lines before → after | before: webhooks `200` / stored / **lost** | after: webhooks `200` / stored / **lost** | webhook req/s before → after | webhook p95 ms before → after |
|---|---|---|---|---|---|---|---|
| 25 | 78 → 68 | 95 → 230 | 0 → 0 | 1 548 / 1 616 / **0** | 1 128 / 1 165 / **0** | 64 → 47 | 90 → 250 |
| 50 | 165 → 112 | 74 → 350 | 116 → 0 | 3 486 / 3 117 / **369** | 1 760 / 1 851 / **0** | 145 → 73 | 65 → 370 |
| 100 | 302 → 181 | 120 → 550 | 140 → 0 | 6 666 / 2 375 / **4 291** | 2 561 / 2 695 / **0** | 266 → 107 | 110 → 590 |
| 150 | 408 → 246 | 570 → 720 | 2 215 → 0 | 8 726 / 1 996 / **6 730** | 3 212 / 3 416 / **0** | 362 → 133 | 290 → 780 |
| 200 | 360 → 272 | 1 300 → 890 | 5 841 → 0 | 7 368 / 1 195 / **6 173** | 3 346 / 3 562 / **0** | 305 → 138 | 1 100 → 980 |
| 300 | 571 → 336 | 1 200 → 1 400 | 3 439 → 0 | 12 031 / 854 / **11 177** | 3 618 / 3 905 / **0** | 495 → 149 | 890 → 1 600 |

No client-side failures (non-200) in either run. "Stored" can exceed the `200` count: requests still in flight when a stage ended were committed but not counted by Locust.

**What this shows:** before, most acknowledged messages were lost under load. After, no stage stored fewer rows than it acknowledged (a count comparison; the commit-before-`200` order itself is covered by `tests/test_inbox_db.py`). **It is not faster:** the edge accepts fewer requests per second (about 150 webhooks/s at most here, against ~500 acknowledged before) and latency is higher at low and medium load, because every message is now really written and then processed with several database transactions. A real office sends a few messages per second.

**Not covered:** no Kafka, so processing could not finish (rows stay pending for the recovery job); "after stored" means safe in the inbox, not answered.

## Abuse checks (≈1 000 abusive requests per run, rate limiter on and off)
Forged and missing signatures → `403`; 2 MB signed body → handled without a crash; malformed JSON → handled; bad bearer → `401`; unauthenticated API → `401`. No 5xx on those paths in the final runs. Findings:
1. **Meta webhooks (WhatsApp, Instagram/Messenger) are deliberately NOT rate limited by the app** (`security_middleware.classify`), only HMAC-checked; the throttle is nginx (`auth_limit` 10 r/s per IP, burst 50, `omniflow-deploy/nginx/prod.conf`). **nginx was not part of this run**, so that layer is untested here.
2. The Telegram webhook with a wrong secret does an uncached database look-up per request. Under load it queued behind real traffic (p50 4–10 s) and, with no PgBouncer in front of PostgreSQL, returned `500` (`TooManyConnectionsError`). The app limiter (600/min per IP for Telegram/TikTok/SMS) is the protection; keep PgBouncer in the path.
3. Persisting after acknowledging lost inbound messages silently when the database was saturated. **Fixed** by the durable inbox (`docs/durable-webhooks.md`): commit first, `503` if the commit fails.

## Tuning recommendations (measured items marked ✔, the rest is standard guidance NOT verified on this workload)
- ✔ **PgBouncer in front of PostgreSQL is mandatory** (the app uses `NullPool`: one connection per statement burst). `DEFAULT_POOL_SIZE` is 100 in `docker-compose.prod.yml`, which equals PostgreSQL's default `max_connections=100`, leaving no room for backups/psql/migrations. Set PostgreSQL `max_connections=200` (compose `command: postgres -c max_connections=200`) or lower the pool to ~60 (the value used in this run).
- PostgreSQL has no tuning flags in compose. On 16 GB shared with 16 other containers start with `shared_buffers=2GB`, `effective_cache_size=6GB`, `work_mem=16MB`, `maintenance_work_mem=256MB`. Not measured.
- ✔ **Cache the phone-number-id → tenant look-up** (Redis, ~60 s): today every inbound message pays one extra database round-trip, before it can be stored. Suggested code change, not done here.
- ✔ Persist before acknowledging: done (durable inbox).
- Gateway workers: compose uses 4 uvicorn workers on a 4-vCPU box that also runs PostgreSQL, Redis, Redpanda, Qdrant, MinIO and 7 workers. Start with 3 if CPU steal or load average stays above 4; the Kafka consumer workers are single processes. Not measured (no workers ran).
- Redpanda: compose sets `--smp 2 --memory 2G`; keep it (do not give it more than 2–3 GB on this box) and add `--reserve-memory 0M --overprovisioned` when sharing CPU. Not measured (no Kafka here).
- Redis: `maxmemory 1gb` with `noeviction` — if it fills up, writes start failing instead of evicting; the `RedisMemoryHigh` alert (> 90 %) already covers it; raise `maxmemory` before raising traffic.
- nginx webhook zone: 10 r/s per IP is fine for a few offices; Meta sends from a small IP pool, so a busy account with delivery-status bursts may see `429`s (Meta retries). Raise `auth_limit` for `/api/v1/webhooks/` to ~30 r/s if you see it in `limit_req` logs.

## Honest limits
Single short run per stage on a laptop-class container; the generator competes for the same CPU; no Kafka/LLM/workers; no nginx; synthetic traffic (one office, 6 sentences). Treat the numbers as an order-of-magnitude and the findings as the useful part. Re-run `loadtest/run_local.sh` on the real server before the first big client (it needs a throw-away database, not the production one).
