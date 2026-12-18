#!/usr/bin/env bash
# bootstrap-server.sh - prepare a FRESH, DEDICATED Ubuntu 24.04+ VPS for the Swift Home / OmniFlow stack.
# Run as root, once, on a server that hosts nothing else:   sudo ./bootstrap-server.sh [--dry-run]
# Safe to re-run. It REFUSES to run if nginx/apache/mysql/mariadb is already listening on 80, 443 or 3306
# (the platform brings its own nginx in Docker; never share a server with another site).
# Contains no secrets. NOT TESTED on a real server yet: run the first time with someone watching.
set -euo pipefail

DRY=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY=1 ;;
    -h|--help) sed -n '2,6p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg (use --dry-run or --help)" >&2; exit 2 ;;
  esac
done

CHANGES=()
note() { CHANGES+=("$1"); }
# run: execute, or only print under --dry-run
run() { if [ "$DRY" -eq 1 ]; then echo "[dry-run] $*"; else "$@"; fi; }

[ "$DRY" -eq 1 ] || [ "$(id -u)" -eq 0 ] || { echo "ERROR: run as root (sudo)." >&2; exit 1; }
# shellcheck disable=SC1091
[ -r /etc/os-release ] && . /etc/os-release
if [ "${ID:-}" != "ubuntu" ]; then echo "ERROR: Ubuntu only (found: ${ID:-unknown})." >&2; exit 1; fi
if [ "${VERSION_ID%%.*}" -lt 24 ] 2>/dev/null; then echo "ERROR: Ubuntu 24.04 or newer required (found $VERSION_ID)." >&2; exit 1; fi

# ── 1. refuse a server that already hosts something ──────────────────────────
conflicts=""
if command -v ss >/dev/null 2>&1; then
  conflicts="$(ss -H -ltnp 2>/dev/null | awk '{n=split($4,a,":"); p=a[n]; if (p==80||p==443||p==3306) print $4" "$NF}' || true)"
fi
for svc in nginx apache2 mysql mariadb; do
  if systemctl is-active --quiet "$svc" 2>/dev/null; then conflicts="$conflicts"$'\n'"service active: $svc"; fi
done
if [ -n "$(echo "$conflicts" | tr -d '[:space:]')" ]; then
  echo "ERROR: this server already runs other web/database software. Found:" >&2
  echo "$conflicts" | sed '/^$/d; s/^/  /' >&2
  echo "Swift Home needs ports 80/443 for its own nginx container. Use a NEW dedicated VPS." >&2
  echo "Nothing was changed." >&2
  exit 1
fi
echo "OK: no nginx/apache/mysql/mariadb on 80/443/3306."

export DEBIAN_FRONTEND=noninteractive

# ── 2. packages ──────────────────────────────────────────────────────────────
run apt-get update -y
run apt-get -y upgrade
note "apt update + upgrade"
run apt-get install -y ca-certificates curl gnupg git fail2ban ufw unattended-upgrades
note "installed: ca-certificates curl gnupg git fail2ban ufw unattended-upgrades"

# ── 3. swap (4 GB) only if the host has none ─────────────────────────────────
if [ -n "$(swapon --show --noheadings 2>/dev/null)" ]; then
  echo "swap already present, skipping"
else
  run fallocate -l 4G /swapfile
  run chmod 600 /swapfile
  run mkswap /swapfile
  run swapon /swapfile
  if ! grep -qs '^/swapfile ' /etc/fstab; then
    if [ "$DRY" -eq 1 ]; then echo "[dry-run] append swapfile line to /etc/fstab"; else echo '/swapfile none swap sw 0 0' >> /etc/fstab; fi
  fi
  note "created 4 GB swap at /swapfile (persisted in /etc/fstab)"
fi

# ── 4. Docker Engine + Compose v2 from Docker's official apt repo ────────────
if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
  echo "docker + compose v2 already installed, skipping"
else
  run install -m 0755 -d /etc/apt/keyrings
  run curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  run chmod a+r /etc/apt/keyrings/docker.asc
  if [ "$DRY" -eq 1 ]; then
    echo "[dry-run] write /etc/apt/sources.list.d/docker.sources (download.docker.com, ${UBUNTU_CODENAME:-${VERSION_CODENAME:-?}})"
  else
    cat > /etc/apt/sources.list.d/docker.sources <<DOCKER
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: ${UBUNTU_CODENAME:-$VERSION_CODENAME}
Components: stable
Signed-By: /etc/apt/keyrings/docker.asc
DOCKER
  fi
  run apt-get update -y
  run apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  run systemctl enable --now docker
  note "installed Docker Engine + Compose v2 (official repo)"
fi

# ── 5. firewall: 22, 80, 443 only ────────────────────────────────────────────
run ufw default deny incoming
run ufw default allow outgoing
run ufw allow 22/tcp
run ufw allow 80/tcp
run ufw allow 443/tcp
run ufw --force enable
note "ufw enabled: allow 22, 80, 443 only. (Docker-published ports bypass ufw: compose must publish only 80/443.)"

# ── 6. fail2ban + unattended security upgrades ───────────────────────────────
run systemctl enable --now fail2ban
note "fail2ban enabled (default sshd jail)"
run systemctl enable --now unattended-upgrades
if [ "$DRY" -eq 1 ]; then
  echo "[dry-run] write /etc/apt/apt.conf.d/20auto-upgrades"
else
  printf 'APT::Periodic::Update-Package-Lists "1";\nAPT::Periodic::Unattended-Upgrade "1";\n' > /etc/apt/apt.conf.d/20auto-upgrades
fi
note "unattended security upgrades enabled"

echo
MODE="done"; [ "$DRY" -eq 1 ] && MODE="DRY RUN, nothing changed"
echo "================ summary ($MODE) ================"
printf ' - %s\n' "${CHANGES[@]}"
echo "Next: git clone the repo to /opt/omniflow, then follow docs/deploy/HOSTINGER_DEPLOY_PLAN.md step 1."
echo "Not done here on purpose: SSH key-only login (do it yourself after confirming your key works), domain/DNS, .env.prod."
