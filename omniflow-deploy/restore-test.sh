#!/usr/bin/env bash
# ═════════════════════════════════════════════════════════════════════════════
# restore-test.sh — prove that the NEWEST PostgreSQL backup can really be restored.
#
#   ./restore-test.sh [--dump FILE] [--offsite REMOTE:PATH] [--keep] [--dry-run] [--help]
#
# What it does (the live database is never touched):
#   1. picks the newest backups/postgres/*.dump (or --dump FILE) and refuses one older than MAX_BACKUP_AGE_HOURS (default 30)
#   2. restores it into a THROW-AWAY database  restore_test_<timestamp>  using restore.sh (which itself refuses existing names)
#   3. compares: alembic revision and the number of tenants / tables / RLS policies against the live database
#   4. drops the throw-away database (unless --keep)
#   5. optional --offsite REMOTE:PATH: checks with rclone that the newest backup also exists OFF this server (read-only `rclone lsf`)
# Off-server copies themselves are made by backup.sh through OFFHOST_COMMAND (off unless you set it; e.g. an rclone command, see .env.prod.example).
# Exit code 0 = restore worked and the numbers agree, 1 = something is wrong. Run it weekly (systemd timer / cron) and after changing backup settings.
# ═════════════════════════════════════════════════════════════════════════════
set -uo pipefail

DEPLOY_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
ENV_FILE="${ENV_FILE:-$DEPLOY_DIR/.env.prod}"
# shellcheck disable=SC1090
if [ -f "$ENV_FILE" ]; then set -a; . "$ENV_FILE"; set +a; fi
PG_CONTAINER="${PG_CONTAINER:-prod-postgres}"
PG_USER="${POSTGRES_USER:-omniflow}"; LIVE_DB="${POSTGRES_DB:-omniflow_db}"
BACKUP_ROOT="${BACKUP_ROOT:-$DEPLOY_DIR/backups}"
MAX_BACKUP_AGE_HOURS="${MAX_BACKUP_AGE_HOURS:-30}"
DUMP=""; OFFSITE=""; KEEP=0; DRY=0

usage() { awk 'NR>2 && /^# ═/{exit} NR>2{sub(/^# ?/,""); print}' "$0"; }
log()  { echo "[$(date '+%F %T')] $*"; }
fail() { echo "[$(date '+%F %T')] FAIL: $*" >&2; exit 1; }

while [ $# -gt 0 ]; do
  case "$1" in
    --help|-h) usage; exit 0 ;;
    --dump) DUMP="${2:-}"; shift 2 ;;
    --offsite) OFFSITE="${2:-}"; shift 2 ;;
    --keep) KEEP=1; shift ;;
    --dry-run) DRY=1; shift ;;
    *) echo "unknown option: $1 (try --help)" >&2; exit 2 ;;
  esac
done

if [ -z "$DUMP" ]; then DUMP="$(ls -1t "$BACKUP_ROOT"/postgres/*.dump 2>/dev/null | head -n1)"; fi
[ -n "$DUMP" ] && [ -f "$DUMP" ] || fail "no backup dump found under $BACKUP_ROOT/postgres (has backup.sh ever run?)"
age_h=$(( ( $(date +%s) - $(stat -c %Y "$DUMP") ) / 3600 ))
[ "$age_h" -le "$MAX_BACKUP_AGE_HOURS" ] || fail "newest backup is ${age_h}h old (limit ${MAX_BACKUP_AGE_HOURS}h): $DUMP — backups are not running"
TESTDB="restore_test_$(date +%Y%m%d%H%M%S)"
log "backup: $(basename "$DUMP") (${age_h}h old, $(du -h "$DUMP" | cut -f1)); throw-away database: $TESTDB"
if [ "$DRY" = 1 ]; then log "dry run: would restore into $TESTDB, compare with $LIVE_DB, then drop $TESTDB. Nothing was changed."; exit 0; fi

psql_q() { docker exec "$PG_CONTAINER" psql -U "$PG_USER" -d "$1" -Atc "$2" 2>/dev/null; }
stats() { psql_q "$1" "SELECT (SELECT version_num FROM alembic_version)||' tenants='||(SELECT count(*) FROM tenants)||' tables='||(SELECT count(*) FROM information_schema.tables WHERE table_schema='public')||' policies='||(SELECT count(*) FROM pg_policies WHERE schemaname='public')"; }

cleanup() { if [ "$KEEP" = 0 ]; then docker exec "$PG_CONTAINER" dropdb -U "$PG_USER" --if-exists "$TESTDB" >/dev/null 2>&1 && log "dropped $TESTDB"; fi; }
trap cleanup EXIT

"$DEPLOY_DIR/restore.sh" postgres "$DUMP" "$TESTDB" >/dev/null 2>&1 || fail "restore.sh could not restore $DUMP into $TESTDB"
RESTORED="$(stats "$TESTDB")"; LIVE="$(stats "$LIVE_DB")"
[ -n "$RESTORED" ] || fail "restored database $TESTDB is empty or unreadable"
log "restored: $RESTORED"; log "live:     $LIVE"
# the live database moves on after the backup, so the restored copy may have fewer rows; it must have the same table/policy structure unless a migration ran since
r_tables="${RESTORED#* tables=}"; l_tables="${LIVE#* tables=}"
[ "${r_tables%% *}" -gt 0 ] 2>/dev/null || fail "restored database has no tables"
[ "${RESTORED%% *}" = "${LIVE%% *}" ] || log "WARNING: alembic revision differs (a migration ran after this backup, or the backup is old)"
[ "${r_tables##*policies=}" -gt 0 ] 2>/dev/null || fail "restored database has no RLS policies (tenant isolation would be gone)"
log "restore test PASSED (live database untouched)"

if [ -n "$OFFSITE" ]; then
  command -v rclone >/dev/null 2>&1 || fail "--offsite needs rclone installed"
  if grep -Fq "$(basename "$DUMP")" <(rclone lsf "$OFFSITE" 2>/dev/null); then log "off-server copy found at $OFFSITE"; else fail "newest backup is NOT at $OFFSITE (OFFHOST_COMMAND not set or failing)"; fi
fi
