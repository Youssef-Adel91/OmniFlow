#!/usr/bin/env bash
# run_local.sh — throw-away local load run: gateway (4 uvicorn workers, like docker-compose.prod.yml) against a LOCAL PostgreSQL + Redis, then Locust stages.
#
#   loadtest/run_local.sh [--stages "10 25 50 100 200 400"] [--seconds 25] [--rate-limit on|off] [--classes "WebhookTraffic ApiBrowsing AbuseTraffic"] [--help]
#
# Needs: a PostgreSQL with the OmniFlow schema (alembic head) and a Redis, reachable with the variables below, python deps of omniflow-backend + `pip install locust`.
# Kafka is NOT started: webhook publishing fails fast and is logged, so numbers are for the HTTP edge (signature check, parsing, tenant lookup, DB writes), not for the
# whole AI pipeline (workers + LLM). Use --rate-limit off for capacity numbers and --rate-limit on to watch the abuse limiter answer 429.
# Only test values are used. Results go to loadtest/results/ (git-ignored).
set -uo pipefail
HERE="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"; ROOT="$HERE/.."
STAGES="10 25 50 100 200 400"; SECONDS_PER=25; RL=off; CLASSES="WebhookTraffic ApiBrowsing AbuseTraffic"; PORT="${PORT:-8765}"
while [ $# -gt 0 ]; do case "$1" in
  --help|-h) awk 'NR>1 && /^set -/{exit} NR>1{sub(/^# ?/,""); print}' "$0"; exit 0 ;;
  --stages) STAGES="$2"; shift 2 ;; --seconds) SECONDS_PER="$2"; shift 2 ;; --rate-limit) RL="$2"; shift 2 ;; --classes) CLASSES="$2"; shift 2 ;;
  *) echo "unknown option: $1" >&2; exit 2 ;; esac; done
: "${DATABASE_URL:?set DATABASE_URL (postgresql+asyncpg://...) to a throw-away database}"
: "${PGHOST_LOCAL:=localhost}"
command -v locust >/dev/null || { echo "pip install locust" >&2; exit 2; }
mkdir -p "$HERE/results"
export APP_ENV=development SECRET_KEY=test-secret-key-not-for-production JWT_SECRET_KEY=test-jwt-key-not-for-production META_WEBHOOK_HMAC_SECRET=test-webhook-secret
export FIELD_ENCRYPTION_KEY=test-field-key POSTGRES_PASSWORD="${POSTGRES_PASSWORD:-x}" REDIS_PASSWORD="${REDIS_PASSWORD:-test-password}" QDRANT_API_KEY=test-key CLICKHOUSE_PASSWORD=test-password
export GOOGLE_AI_API_KEY=mock CLERK_ISSUER_URL=https://test.clerk.accounts.dev BILLING_GATE_ENABLED=false POSTGRES_HOST="$PGHOST_LOCAL" PGBOUNCER_HOST="$PGHOST_LOCAL" PGBOUNCER_PORT="${PGBOUNCER_PORT:-5432}"
export POSTGRES_USER="${POSTGRES_USER:-postgres}" POSTGRES_DB="${POSTGRES_DB:-omni_ci}" REDIS_HOST=localhost
[ "$RL" = on ] && export RATE_LIMIT_ENABLED=true || export RATE_LIMIT_ENABLED=false
export LOADTEST_HMAC_SECRET=test-webhook-secret LOADTEST_PHONE_NUMBER_ID=loadtest-phone-id
cd "$ROOT/omniflow-backend" || exit 1
python - <<'PY'
import asyncio, os, uuid
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
async def main():
    e = create_async_engine(os.environ["DATABASE_URL"])
    async with e.begin() as c:
        have = (await c.execute(text("SELECT tenant_id FROM tenants WHERE business_name='LOADTEST' LIMIT 1"))).scalar()
        if have is None:
            await c.execute(text("INSERT INTO tenants (tenant_id,business_name,fal_license_number,subscription_tier,status,max_ai_conversations,onboarding_status,whatsapp_phone_number_id,created_at,updated_at) "
                                 "VALUES (:t,'LOADTEST',:f,'economic','active',100000,'completed','loadtest-phone-id',now(),now())"), {"t": uuid.uuid4(), "f": "FAL-LT-" + uuid.uuid4().hex[:8]})
    await e.dispose()
asyncio.run(main())
PY
python -m uvicorn src.gateway.main:create_app --factory --port "$PORT" --workers 4 --no-access-log --log-level warning > "$HERE/results/server.log" 2>&1 &
SERVER_PID=$!
trap 'kill "$SERVER_PID" 2>/dev/null; wait "$SERVER_PID" 2>/dev/null' EXIT
for _ in $(seq 1 120); do curl -s -o /dev/null -m 2 "http://127.0.0.1:$PORT/health" && break; sleep 1; done
curl -s -o /dev/null -m 2 "http://127.0.0.1:$PORT/health" || { echo "gateway did not start; see loadtest/results/server.log" >&2; exit 1; }
echo "rate-limit=$RL stages=[$STAGES] ${SECONDS_PER}s each, 4 uvicorn workers; load generator shares this machine"
for N in $STAGES; do
  OUT="$HERE/results/stage_${RL}_${N}"; BEFORE="$(wc -l < "$HERE/results/server.log")"
  (cd "$HERE" && locust -f locustfile.py --headless -u "$N" -r "$N" -t "${SECONDS_PER}s" --host "http://127.0.0.1:$PORT" --csv "$OUT" --only-summary $CLASSES >/dev/null 2>&1)
  python "$HERE/summarize.py" "$OUT" "$N" "$(tail -n +"$((BEFORE+1))" "$HERE/results/server.log" | grep -cE 'unhandled_exception|persist_error|cold_path_error|inbox_write_failed|inbox_claim_failed|inbox_status_write_failed')"
done
kill "$SERVER_PID" 2>/dev/null; wait "$SERVER_PID" 2>/dev/null; sleep 2    # stop the gateway first: late background tasks would re-create rows
# cleanup: the throw-away office and everything the run created for it
python - <<'PY'
import asyncio, os
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
async def main():
    e = create_async_engine(os.environ["DATABASE_URL"])
    async with e.begin() as c:
        t = (await c.execute(text("SELECT tenant_id FROM tenants WHERE business_name='LOADTEST'"))).scalar()
        if t is not None:
            for q in ("DELETE FROM messages WHERE conversation_id IN (SELECT conversation_id FROM conversations WHERE tenant_id=:t)", "DELETE FROM conversations WHERE tenant_id=:t",
                      "DELETE FROM customers WHERE tenant_id=:t", "DELETE FROM audit_logs WHERE tenant_id=:t", "DELETE FROM tenants WHERE tenant_id=:t"):
                await c.execute(text(q), {"t": t})
    await e.dispose()
asyncio.run(main())
PY
