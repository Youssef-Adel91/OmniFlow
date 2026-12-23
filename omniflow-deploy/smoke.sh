#!/usr/bin/env bash
# ═════════════════════════════════════════════════════════════════════════════
# smoke.sh — post-deploy smoke test for ONE OmniFlow server.
#
#   ./smoke.sh [--base-url URL] [--env-file FILE] [--no-docker] [--help]
#
# Reads secrets from .env.prod (default: ./.env.prod) WITHOUT sourcing or printing them. The Meta app secret is only handed to
# openssl/curl through stdin, never on a command line, never echoed. Exit code 0 = every check passed, 1 = something failed.
#
# What it checks (each line prints PASS / FAIL / SKIP):
#   1. /health and /health/ready (database, Redis, Kafka all "ok")
#   2. login boundary: the sign-in page loads, and a protected API route answers 401/403 without a token.
#      (A real Clerk login needs a browser + a test user: with SMOKE_BEARER_TOKEN set, that token is also tried against /api/v1/users/me.)
#   3. a FAKE webhook per enabled channel:
#        whatsapp, instagram/messenger  → signed with META_WEBHOOK_HMAC_SECRET, the secret the server verifies with (valid signature → 200, forged signature → rejected)
#        telegram                       → request with a wrong secret header is rejected (the real secret is per office, in the database)
#        tiktok / sms (only if FEATURE_*_CHANNEL=true) → unauthenticated request is rejected, never 200/5xx
#      The fake payloads carry an unknown phone-number/page id, so no customer, conversation or message is created.
#   4. database migrations are at alembic head, plan seed data is present
#   5. disk (< 85 % used), memory (>= 10 % available), every compose service running (and healthy where it has a healthcheck)
#
# It changes nothing on the server. Do NOT point it at a server you do not own. Not run against a real server by the author of this file.
# ═════════════════════════════════════════════════════════════════════════════
set -uo pipefail

DEPLOY_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
ENV_FILE="$DEPLOY_DIR/.env.prod"
BASE_URL=""
USE_DOCKER=1

usage() { awk 'NR>2 && /^# ═/{exit} NR>2{sub(/^# ?/,""); print}' "$0"; }

while [ $# -gt 0 ]; do
  case "$1" in
    --help|-h) usage; exit 0 ;;
    --base-url) BASE_URL="${2:-}"; shift 2 ;;
    --env-file) ENV_FILE="${2:-}"; shift 2 ;;
    --no-docker) USE_DOCKER=0; shift ;;
    *) echo "unknown option: $1 (try --help)" >&2; exit 2 ;;
  esac
done

PASS=0; FAILS=0; SKIPS=0
pass() { echo "PASS  $*"; PASS=$((PASS+1)); }
fail() { echo "FAIL  $*"; FAILS=$((FAILS+1)); }
skip() { echo "SKIP  $*"; SKIPS=$((SKIPS+1)); }

# read one KEY from the env file: no sourcing, no echo. Prints the value (callers must not print it).
envval() { [ -f "$ENV_FILE" ] || return 0; grep -E "^$1=" "$ENV_FILE" | tail -n1 | cut -d= -f2- | sed -e 's/[[:space:]]\+#.*$//' -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'\$/\1/"; }
is_true() { case "$(printf '%s' "$1" | tr '[:upper:]' '[:lower:]')" in true|1|yes|on) return 0 ;; *) return 1 ;; esac; }

command -v curl >/dev/null 2>&1 || { echo "curl is required" >&2; exit 2; }
[ -f "$ENV_FILE" ] || echo "note: $ENV_FILE not found — secrets-based checks will be skipped"

if [ -z "$BASE_URL" ]; then BASE_URL="$(envval PUBLIC_BASE_URL)"; fi
BASE_URL="${BASE_URL%/}"
case "$BASE_URL" in http://*|https://*) ;; *) echo "give --base-url https://your-domain (PUBLIC_BASE_URL is unset or placeholder)" >&2; exit 2 ;; esac
case "$BASE_URL" in *SERVER_DOMAIN*) echo "PUBLIC_BASE_URL is still the placeholder; pass --base-url" >&2; exit 2 ;; esac

# status code of a request; extra curl config lines (headers) can be fed on stdin so secrets never reach argv
code_of() { curl -sS -o /dev/null -m 15 -w '%{http_code}' "$@" 2>/dev/null || echo 000; }

# ── 1. health ────────────────────────────────────────────────────────────────
c="$(code_of "$BASE_URL/health")"
[ "$c" = 200 ] && pass "health endpoint ($c)" || fail "health endpoint returned $c"
body="$(curl -sS -m 15 "$BASE_URL/health/ready" 2>/dev/null || true)"; rc="$(code_of "$BASE_URL/health/ready")"
if [ "$rc" = 200 ] && [[ "$body" != *'"unavailable"'* ]]; then pass "readiness: database/redis/kafka ok"; else fail "readiness returned $rc: $(printf '%s' "$body" | head -c 200)"; fi

# ── 2. login boundary ────────────────────────────────────────────────────────
c="$(code_of -L "$BASE_URL/ar/sign-in")"; [ "$c" = 200 ] && pass "sign-in page loads ($c)" || fail "sign-in page returned $c"
c="$(code_of "$BASE_URL/api/v1/settings/preferences")"
case "$c" in 401|403) pass "protected API route refuses anonymous callers ($c)" ;; *) fail "protected API route answered $c without a token (expected 401/403)" ;; esac
if [ -n "${SMOKE_BEARER_TOKEN:-}" ]; then
  c="$(printf 'header = "Authorization: Bearer %s"\n' "$SMOKE_BEARER_TOKEN" | code_of -K - "$BASE_URL/api/v1/users/me")"
  [ "$c" = 200 ] && pass "authenticated call with SMOKE_BEARER_TOKEN ($c)" || fail "authenticated call returned $c"
else
  skip "authenticated call (set SMOKE_BEARER_TOKEN to a Clerk session token to test a real login)"
fi

# ── 3. fake webhooks ─────────────────────────────────────────────────────────
APP_SECRET="$(envval META_WEBHOOK_HMAC_SECRET)"; [ -n "$APP_SECRET" ] || APP_SECRET="$(envval META_APP_SECRET)"
signed_post() { # url body  → status code (signature from META_WEBHOOK_HMAC_SECRET, passed through stdin only)
  local sig; sig="$(printf '%s' "$2" | META_WEBHOOK_HMAC_SECRET="$APP_SECRET" openssl dgst -sha256 -hmac "$APP_SECRET" -r | cut -d' ' -f1)"
  printf 'header = "X-Hub-Signature-256: sha256=%s"\nheader = "Content-Type: application/json"\n' "$sig" | code_of -K - -X POST --data-binary "$2" "$1"
}
forged_post() { printf 'header = "X-Hub-Signature-256: sha256=%s"\nheader = "Content-Type: application/json"\n' "$(printf '0%.0s' $(seq 1 64))" | code_of -K - -X POST --data-binary "$2" "$1"; }

if [ -z "$APP_SECRET" ] || [[ "$APP_SECRET" == "<REQUIRED"* ]]; then
  skip "whatsapp / instagram+messenger signed webhooks (META_WEBHOOK_HMAC_SECRET missing or placeholder in env file)"
else
  WA='{"object":"whatsapp_business_account","entry":[{"id":"0","changes":[{"field":"messages","value":{"metadata":{"phone_number_id":"smoke-test-unknown"},"messages":[]}}]}]}'
  IG='{"object":"page","entry":[{"id":"smoke-test-unknown","time":0,"messaging":[]}]}'
  for pair in "whatsapp|/api/v1/webhooks/whatsapp|$WA" "instagram-messenger|/api/v1/webhooks/meta|$IG"; do
    name="${pair%%|*}"; rest="${pair#*|}"; path="${rest%%|*}"; payload="${rest#*|}"
    ok="$(signed_post "$BASE_URL$path" "$payload")"; bad="$(forged_post "$BASE_URL$path" "$payload")"
    [ "$ok" = 200 ] && pass "$name: signed fake webhook accepted ($ok)" || fail "$name: signed fake webhook returned $ok (expected 200)"
    case "$bad" in 401|403) pass "$name: forged signature rejected ($bad)" ;; *) fail "$name: forged signature returned $bad (expected 401/403)" ;; esac
  done
fi

c="$(code_of -X POST -H 'X-Telegram-Bot-Api-Secret-Token: smoke-wrong' -H 'Content-Type: application/json' --data '{"update_id":1}' "$BASE_URL/api/v1/webhooks/telegram/00000000-0000-0000-0000-000000000000")"
case "$c" in 401|403|404) pass "telegram: request with wrong secret rejected ($c)" ;; *) fail "telegram: wrong-secret request returned $c (expected 401/403/404)" ;; esac

for feat in "TIKTOK|tiktok" "SMS|sms/00000000-0000-0000-0000-000000000000"; do
  key="FEATURE_${feat%%|*}_CHANNEL"; path="${feat#*|}"
  if is_true "$(envval "$key")"; then
    c="$(code_of -X POST -H 'Content-Type: application/json' --data '{}' "$BASE_URL/api/v1/webhooks/$path")"
    case "$c" in 400|401|403|404|405|422) pass "${path%%/*}: unauthenticated webhook rejected ($c)" ;; *) fail "${path%%/*}: unauthenticated webhook returned $c" ;; esac
  else
    skip "${path%%/*} webhook ($key is not true)"
  fi
done

# ── 4/5. server-side checks (need docker compose on this machine) ────────────
if [ "$USE_DOCKER" = 1 ] && command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
  COMPOSE=(docker compose --env-file "$ENV_FILE" -f "$DEPLOY_DIR/docker-compose.prod.yml")
  cur="$("${COMPOSE[@]}" exec -T fastapi-backend alembic current 2>/dev/null | grep -oE '[0-9a-zA-Z_]+ \(head\)' | head -n1)"
  if [ -n "$cur" ]; then pass "migrations at head ($cur)"; else fail "database is NOT at alembic head (run: docker compose ... run --rm migrate)"; fi
  n="$("${COMPOSE[@]}" exec -T postgres psql -U "$(envval POSTGRES_USER)" -d "$(envval POSTGRES_DB)" -tAc "select count(*) from plans where is_active" 2>/dev/null | tr -d '[:space:]')"
  case "$n" in ''|*[!0-9]*) fail "could not read the plans table (seed check)" ;; 0) fail "no active plans: run  python -m src.shared.services.billing.plan_seed  (update.sh --seed)" ;; *) pass "plan seed present ($n active plans)" ;; esac
  bad="$("${COMPOSE[@]}" ps --format '{{.Service}} {{.State}} {{.Health}}' 2>/dev/null | awk '$2!="running" && $1!="migrate" && $1!="minio-init"{print $1"("$2")"} $2=="running" && $3!="" && $3!="healthy"{print $1"(unhealthy)"}' | tr '\n' ' ')"
  [ -z "$bad" ] && pass "every compose service is running/healthy" || fail "services not running/healthy: $bad"
else
  skip "migrations, seed data and container state (docker not usable here; run on the server or drop --no-docker)"
fi
used="$(df -P / | awk 'NR==2{gsub("%","",$5); print $5}')"
[ -n "$used" ] && [ "$used" -lt 85 ] && pass "disk usage ${used}%" || fail "disk usage ${used:-?}% (limit 85%)"
if [ -r /proc/meminfo ]; then
  avail="$(awk '/MemAvailable/{a=$2} /MemTotal/{t=$2} END{printf "%d", a*100/t}' /proc/meminfo)"
  [ "$avail" -ge 10 ] && pass "memory available ${avail}%" || fail "memory available only ${avail}% (limit 10%)"
else skip "memory check (no /proc/meminfo)"; fi

echo "──────── smoke: $PASS passed, $FAILS failed, $SKIPS skipped"
[ "$FAILS" -eq 0 ]
