# Deploy plan: new dedicated VPS (Swift Home / OmniFlow)

The platform goes on a **new, dedicated VPS**. Never on the server that hosts another site (nginx/PHP/MySQL): the stack brings its own nginx container on 80/443 and its own PostgreSQL, so sharing would clash. Most of the machinery already exists in `omniflow-deploy/` (deploy.sh, backup.sh, rollback.sh, nginx, monitoring, RUNBOOK.md, MANUAL_STEPS.md). This file is the order to follow and the answer to "how do I change things after the first upload".

## 0. Before you touch the server
- Server size: **KVM 2 (2 vCPU / 8 GB) is the minimum for a pilot, KVM 4 (4 vCPU / 16 GB) is recommended.** Plan names and specs are as we remember them from Hostinger's list: unverified, confirm in hPanel before buying. The stack is 17 long-running containers (Postgres, PgBouncer, Redis, Redpanda/Kafka, Qdrant, MinIO, FastAPI, Next.js, 6 workers, Celery worker and beat, nginx) plus two one-shot jobs (`migrate`, `minio-init`). On 8 GB expect memory pressure under load; the bootstrap script adds a 4 GB swap file. No load test has been done. 100+ GB SSD.
- Order a fresh VPS with Ubuntu 24.04 or newer. Note its IP; put it in the domain's DNS as an A record (and www). Wait until it resolves.
- Accounts and keys, all new: Clerk production instance (pk_live / sk_live), LLM key (default provider in .env.prod.example is Groq, `GROQ_API_KEY`), Meta keys, Moyasar sandbox keys, Sentry DSN, mail provider.
- Rotate any key that leaked earlier (Gemini, Instagram), as MANUAL_STEPS.md says.

## 0.5 Server bootstrap (once, as root, on the new VPS)
```bash
apt-get update && apt-get install -y git
git clone https://github.com/Youssef-Adel91/OmniFlow.git /opt/omniflow
cd /opt/omniflow/omniflow-deploy
./bootstrap-server.sh --dry-run     # read what it would do
./bootstrap-server.sh               # apt upgrade, 4 GB swap, Docker + Compose v2, git, fail2ban, ufw (22/80/443), unattended upgrades
```
It exits with an error (and changes nothing) if nginx, apache2, mysql or mariadb is already running, or anything listens on 80/443/3306. It does not touch SSH settings: set up key-only login yourself once your key works.

## 1. First deployment (once)
1. The repo is already at `/opt/omniflow` and Docker is installed (step 0.5).
2. `cd omniflow-deploy && cp .env.prod.example .env.prod && chmod 600 .env.prod`, fill every `<REQUIRED>` value. Strong, different passwords. `APP_POSTGRES_USER` must differ from the schema owner. `APP_ENV=production`.
3. `sed -i 's/SERVER_DOMAIN/your-domain/g' nginx/prod.conf nginx/snippets/security-headers.conf` (both files).
4. `./deploy.sh` (self-signed cert first, migrations 0040 and 0041 run inside it, DB role is provisioned, health check at the end).
5. Real certificate: run the certbot command that deploy.sh prints, then `restart nginx`.
6. Seeds, once (run them directly here; `update.sh --seed` would pull and rebuild again):
   `docker compose --env-file .env.prod -f docker-compose.prod.yml run --rm --no-deps migrate python -m src.shared.services.billing.plan_seed seed`
   then the same with `python -m src.shared.services.personas seed --update`.
7. Backups: set `OFFHOST_COMMAND`, run `./backup.sh` by hand once, check `./backup-status.sh` says OK, enable the systemd timers (`omniflow-deploy/systemd`).
8. Monitoring stack and a real alert receiver: fill the `ALERT_*` values in `.env.prod`, run `monitoring/render-alertmanager.sh`, set `ALERTMANAGER_CONFIG=./monitoring/alertmanager.generated.yml`, restart alertmanager (Telegram and/or email; nothing is sent until you do).
8.5. Safety net: `./smoke.sh --base-url https://your-domain` after every deploy, `./restore-test.sh` weekly (restores the newest backup into a throw-away database and compares it with the live one). Optional off-server copy: set `OFFHOST_COMMAND` (rclone example in `.env.prod.example`); it is OFF by default.
9. Acceptance tests in MANUAL_STEPS.md section D (Clerk sign-in, payment sandbox, a real WhatsApp message, a restore drill).

## 2. Changing things after the first upload
| What changed | What to do |
|---|---|
| Code merged to main | `cd /opt/omniflow/omniflow-deploy && ./update.sh` (backup, fast-forward pull, rebuild, migrate, health check) |
| Plans or personas changed | `./update.sh --seed` |
| LLM key, Meta token, any secret | edit `.env.prod`, then `docker compose --env-file .env.prod -f docker-compose.prod.yml up -d` (recreates only the services whose env changed). No code change, no rebuild |
| Domain or `NEXT_PUBLIC_*` value | the frontend must be rebuilt, because these are build-time values: `./deploy.sh` |
| Something broke | `./rollback.sh`, and read the migration warning at the top of deploy.sh first (migrations are not reverted automatically; restore the pre-deploy dump from `backup.sh` if needed) |

Tag every release (`git tag -a vX.Y.Z`) so a rollback target exists.

## 3. Known gaps
- `smoke.sh`, `restore-test.sh` and `render-alertmanager.sh` were exercised only locally (smoke.sh against a local FastAPI process with a throw-away secret; the alertmanager file was checked with `amtool check-config`; `restore-test.sh` only `--dry-run`/argument handling because no Docker daemon was available). None has run on a real VPS.
- `bootstrap-server.sh` and `update.sh` are new: the dry-run was exercised in a throwaway Ubuntu 24.04 container and shellchecked, but neither has run on a real VPS yet.
- No load test; compose sets no CPU or memory limits on purpose.
- The Meta app (Live mode, App Review, data-deletion URL) is a separate track, see docs/go-live-checklist.md section D.
