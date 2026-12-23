## Task 7 — Deployment safety net

**Added (nothing was run on a real server)**
- `omniflow-deploy/smoke.sh` (+ `--help`, `--base-url`, `--env-file`, `--no-docker`): health + readiness, login boundary (sign-in page, anonymous API = 401/403, optional `SMOKE_BEARER_TOKEN`), a fake webhook per enabled channel (WhatsApp and Instagram/Messenger signed with `META_WEBHOOK_HMAC_SECRET`, forged signature must be rejected; Telegram wrong-secret rejected; TikTok/SMS only when their feature flag is true), migrations at head, active plans present, disk < 85 %, memory ≥ 10 %, every compose service running/healthy. The secret is read from the env file without sourcing and handed to curl through stdin (`-K -`), never printed.
- `omniflow-deploy/restore-test.sh`: restores the newest Postgres dump into a throw-away DB via `restore.sh`, compares alembic revision / tables / RLS policies with live, drops it; fails if the newest backup is older than `MAX_BACKUP_AGE_HOURS` (30); optional `--offsite remote:path` (rclone, read-only). Off-server copying itself stays in `backup.sh` (`OFFHOST_COMMAND`, OFF by default; rclone example in `.env.prod.example`).
- `monitoring/render-alertmanager.sh`: `ALERT_*` variables → Telegram and/or email receivers; secrets go to `monitoring/secrets/` (600, git-ignored) via `*_file` options; output file git-ignored; compose mounts `${ALERTMANAGER_CONFIG:-./monitoring/alertmanager.yml}` so the safe committed default is unchanged.
- `tests/validate_deploy_files.sh` extended (syntax, shellcheck, `--help`/unknown-option behaviour, no secret echo, rendered alertmanager config, promtool/amtool when installed); new CI job `deploy-files` (Linux runners).
- RUNBOOK section 12.4 and `docs/deploy/HOSTINGER_DEPLOY_PLAN.md` updated.

**Verified here**
- `bash tests/validate_deploy_files.sh`: all static checks pass (shellcheck 0.12, `promtool check rules` + `test rules`, `amtool check-config` v0.27.0 on telegram+email / telegram-only / nothing-configured outputs, compose resolves, 17 services `restart: always`).
- `smoke.sh` against a local gateway (PG + Redis, no Kafka, no frontend): signed WhatsApp + Instagram/Messenger webhooks → 200, forged → 403, Telegram wrong secret → 404, TikTok → 404, anonymous API → 401; it correctly FAILED readiness (Kafka down) and sign-in page (no frontend). 10 pass / 2 expected fails / 3 skipped.

**NOT verified**
- Nothing ran on a real VPS or against real Meta/Telegram. No Docker daemon here: `smoke.sh`'s migrations/seed/container section, `restore-test.sh` (beyond `--dry-run`, age check and option handling) and the alertmanager delivery itself (real Telegram message / email) were not executed.
- A real Clerk login is not covered (needs a browser session token: `SMOKE_BEARER_TOKEN`).
- Finding: the server verifies Meta signatures with `META_WEBHOOK_HMAC_SECRET`, which must equal `META_APP_SECRET`; smoke.sh uses the former (falls back to the latter).
