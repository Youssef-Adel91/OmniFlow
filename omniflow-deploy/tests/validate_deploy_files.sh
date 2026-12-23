#!/usr/bin/env bash
# Static validation of the deployment files. Needs NO Docker daemon (only the docker CLI + compose plugin for `config`).
# Does NOT prove the stack boots — that needs a real host (see MANUAL_STEPS.md).
set -euo pipefail
DEPLOY_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$DEPLOY_DIR"
fail() { echo "FAIL: $*"; exit 1; }

for f in deploy.sh backup.sh restore.sh rollback.sh backup-status.sh update.sh bootstrap-server.sh tests/*.sh; do bash -n "$f" || fail "bash -n $f"; done
echo "PASS: shell syntax"

# new-server scripts: static behaviour checks (nothing is executed on the host; bootstrap needs a real Ubuntu VPS)
if command -v shellcheck >/dev/null 2>&1; then shellcheck update.sh bootstrap-server.sh || fail "shellcheck"; echo "PASS: shellcheck"; else echo "SKIP: shellcheck not installed"; fi
grep -q -- '--dry-run' bootstrap-server.sh || fail "bootstrap-server.sh has no --dry-run"
for port in 80 443 3306; do grep -q "p==$port" bootstrap-server.sh || fail "bootstrap-server.sh does not check port $port"; done
grep -q 'exit 1' bootstrap-server.sh && grep -q 'nginx apache2 mysql mariadb' bootstrap-server.sh || fail "bootstrap-server.sh must refuse existing nginx/apache/mysql/mariadb"
grep -q 'ufw allow 22/tcp' bootstrap-server.sh && grep -q 'ufw allow 80/tcp' bootstrap-server.sh && grep -q 'ufw allow 443/tcp' bootstrap-server.sh || fail "ufw rules"
if grep -Eq 'ufw allow ([0-9]+)(/tcp)?$' bootstrap-server.sh && grep -E 'ufw allow' bootstrap-server.sh | grep -Evq '(22|80|443)/tcp'; then fail "ufw opens a port other than 22/80/443"; fi
if grep -Eqi '(password|secret|token|api[_-]?key)=[^ ]' bootstrap-server.sh update.sh; then fail "possible secret in new scripts"; fi
grep -q 'merge --ff-only' update.sh && grep -q 'seed" -eq 1' update.sh || fail "update.sh: ff-only and --seed gate required"
[ "$(grep -c 'plan_seed' update.sh)" -eq 1 ] || fail "update.sh seeds must appear once, inside the --seed branch"
[ "$(bash update.sh --bogus 2>/dev/null; echo $?)" = 2 ] || fail "update.sh must reject unknown options"
[ "$(bash bootstrap-server.sh --bogus 2>/dev/null; echo $?)" = 2 ] || fail "bootstrap-server.sh must reject unknown options"
echo "PASS: bootstrap-server.sh / update.sh static checks"

# compose files resolve with a throw-away env file made from the example (placeholders replaced; never a real secret)
TMP_ENV="$(mktemp)"; trap 'rm -f "$TMP_ENV" .env.prod.validate' EXIT
python3 - "$TMP_ENV" <<'PY'
import re, sys
out = []
for line in open(".env.prod.example", encoding="utf-8"):
    m = re.match(r"^([A-Z_0-9]+)=(.*)$", line.rstrip("\n"))
    if m:
        v = re.sub(r"\s+#.*$", "", m.group(2))
        out.append(f"{m.group(1)}={'dummyvalue' if (v == '' or v.startswith('<REQUIRED')) else v}")
open(sys.argv[1], "w", encoding="utf-8").write("\n".join(out) + "\n")
PY
DUP="$(awk -F= '/^[A-Z_0-9]+=/{c[$1]++} END{for(k in c) if(c[k]>1) print k}' .env.prod.example)"
[ -z "$DUP" ] || fail ".env.prod.example has duplicate keys: $DUP"
echo "PASS: no duplicate keys in .env.prod.example"
# the compose files reference `env_file: .env.prod`; give them a disposable one if the real one is absent
CREATED=0; if [ ! -f .env.prod ]; then cp "$TMP_ENV" .env.prod; CREATED=1; fi
trap 'rm -f "$TMP_ENV"; [ "$CREATED" -eq 1 ] && rm -f .env.prod' EXIT
docker compose --env-file "$TMP_ENV" -f docker-compose.prod.yml --profile maintenance config --quiet || fail "docker-compose.prod.yml"
docker compose --env-file "$TMP_ENV" -f docker-compose.prod.yml -f docker-compose.monitoring.yml config --quiet || fail "compose + monitoring"
echo "PASS: compose files resolve"
# every always-on service must restart automatically
python3 - "$TMP_ENV" <<'PY'
import subprocess, sys, json
cfg = json.loads(subprocess.check_output(["docker", "compose", "--env-file", sys.argv[1], "-f", "docker-compose.prod.yml", "--profile", "maintenance", "config", "--format", "json"]))
bad = [n for n, s in cfg["services"].items() if n not in ("migrate", "minio-init") and s.get("restart") != "always"]
assert not bad, f"services without restart: always -> {bad}"
print("PASS: restart: always on", len(cfg["services"]) - 2, "services")
PY
python3 - <<'PY'
import yaml
for f in ("monitoring/prometheus.yml", "monitoring/rules/omniflow-alerts.yml", "monitoring/blackbox.yml", "monitoring/alertmanager.yml"):
    yaml.safe_load(open(f, encoding="utf-8"))
rules = yaml.safe_load(open("monitoring/rules/omniflow-alerts.yml", encoding="utf-8"))
names = [r["alert"] for g in rules["groups"] for r in g["rules"]]
assert len(names) == len(set(names)), "duplicate alert names"
print("PASS: monitoring YAML parses;", len(names), "alert rules")
PY
echo "ALL STATIC CHECKS PASSED (promtool/nginx -t were not run: no daemon)."
