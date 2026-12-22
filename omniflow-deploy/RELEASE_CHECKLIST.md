# Production release checklist

The current working tree is a verified local development milestone, not an approved production release. See `../IMPLEMENTATION_STATUS.md` for evidence and unfinished product paths.

## Before staging

- Use a reviewed commit and retain its image tags/digests for rollback. Python dependencies and infrastructure images still need reproducible version pinning and vulnerability review.
- Complete `.env.prod` from `.env.prod.example` on the target host. Keep it out of Git. Production credentials must be distinct from local test credentials.
- Set `APP_POSTGRES_USER` to a dedicated application role, distinct from the migration owner in `POSTGRES_USER`. Do not grant SUPERUSER or BYPASSRLS to the application role. Migration and role provisioning must run before the application.
- Set the actual domain in Nginx, CORS, API/frontend URLs and Clerk configuration. Configure provider webhook URLs/signatures. Build the frontend with the correct public Clerk key and `NEXT_PUBLIC_API_URL`; these are build-time values.
- Keep unfinished paid reports and unconfigured voice integrations disabled. Their production paths now reject placeholders, but disabling them does not complete the associated product journeys.
- Complete public storage addressing for signed media/report links and logos, and verify private-bucket access. The current MinIO initialization/backup coverage is not yet a complete storage deployment.
- Sentry is now initialised in the gateway, every Kafka worker and Celery (PII-redacting logs everywhere); **verify an event actually arrives** (`DSN` set → raise a test error). Define alert routing in `monitoring/alertmanager.yml` (ships with a no-op receiver), and an incident owner (`RUNBOOK.md` §14). Worker liveness is `GET /health/workers` (Redis heartbeats) + container healthchecks; Kafka lag/DLQ checks are in `RUNBOOK.md` §4.

## Changes since PR #60 — do these before the next release

- **Migration 0051 (durable inbox) must run before the new code**, and `celery-worker` + `celery-beat` must be up (they re-run unfinished inbound messages). See `docs/durable-webhooks.md`.
- **Migrations 0037 → 0039 must run before the new code.** `0038` adds `messages.tenant_id` and makes the unique key `(tenant_id, platform_message_id)`. It **stops with a message** if one tenant already holds the same platform message id twice: resolve those rows first (nothing is deleted for you), then re-run. Take a backup first; downgrade refuses if two tenants now share an id. `0039` marks starter/pro/business as placeholder prices.
- **Plans and prices.** Edit `src/shared/services/billing/plans_config.json` with the real prices, set `"prices_final": true`, then run in the `migrate` service: `python -m src.shared.services.billing.plan_seed seed` and `... finalize --yes` (use `--dry-run` first). Until then billing returns `PLACEHOLDER_PRICING` for paid plans in production, by design.
- **Database role.** Backend, every Kafka worker and Celery now refuse to start in production when connected as a superuser or BYPASSRLS role. Confirm `APP_POSTGRES_USER` is the role created by `provision-app-role.sql`; `/health/ready` reports the same.
- **Workers.** Confirm all of these are running: router, llm_invoker, outbound (exactly one consumer per partition), broadcast, vault, celery worker and celery beat.
- **Comment replies** are off unless `FEATURE_SOCIAL_COMMENT_REPLIES` is on **and** the office enabled them. Keep the flag off until a live comment test on a test page/account has passed.
- **Channel connection.** Connect channels is merged (#68, migration 0037). Set `META_WHATSAPP_BUSINESS_ACCOUNT_ID`, and `META_SYSTEM_USER_TOKEN` when you have it; then run `switch-to-system-token.bat` once (local, not committed). Check the staff email list contains the person who handles `/admin/channel-requests`.
- **Meta errors.** An invalid token is logged with a structured reason and is no longer retried; watch for it in Sentry/logs and renew the token rather than waiting for retries.
- **CI** runs on ubuntu-latest with Postgres and Redis; all three checks (`backend`, `frontend`, `secrets`) must be green before merge.

## Meta app settings — after the domain is decided

Do this in the Meta developer console for the OmniFlow app once `SERVER_DOMAIN` is final and `PUBLIC_BASE_URL` / `NEXT_PUBLIC_BASE_URL` are set (the three links must be reachable without signing in; Meta checks them):

- **Privacy Policy URL:** `https://SERVER_DOMAIN/ar/privacy` (English: `/en/privacy`).
- **Terms of Service URL:** `https://SERVER_DOMAIN/ar/terms`.
- **User data deletion:** choose "Data deletion request URL" and enter `https://SERVER_DOMAIN/api/v1/webhooks/meta/data-deletion`. The instructions page for people is `https://SERVER_DOMAIN/ar/data-deletion`.
- Fill `PUBLIC_CONTACT_EMAIL`, `PUBLIC_LEGAL_ENTITY_NAME`, `PUBLIC_LEGAL_ADDRESS` and `PUBLIC_RETENTION_PERIOD` in `.env.prod` and restart the frontend; until then the three pages show a visible "not configured yet" marker instead of the value. The legal texts are drafts until a lawyer approves them.
- `META_APP_SECRET` must be the real app secret: the deletion callback refuses every request when it is empty or wrong.
- Test with the console's "Send test" request, then open the returned confirmation link (or `GET /api/v1/webhooks/meta/data-deletion/status?code=...`). Honest limit: Meta sends an app-scoped user id, while customers who message a Page are known by a page-scoped id, so those customers are erased through the in-app tool or a support ticket, not by this callback.

## Operator documents (added with the launch-readiness work)

- `MANUAL_STEPS.md` — everything only a human can do (domain, VPS, Clerk/Moyasar/Sentry/email accounts, off-host backup target, legal texts, pricing decisions) and the acceptance tests to run on the real host.
- `RUNBOOK.md` — Arabic incident runbook (bot silent, API down, DB down, Kafka lag, payments, certificates, restore, rollback).
- `rollback.sh` (dry-run by default), `backup-status.sh`, `systemd/` timers, `monitoring/rules/` + Alertmanager + black-box probes.
- `bash tests/validate_deploy_files.sh` — static validation (no Docker daemon needed). `nginx -t`, `promtool check rules`, a real boot and a real restore were **not** run where these files were written.
- Edge CSP (`nginx/snippets/security-headers.conf`) now allows Clerk/Turnstile on `SERVER_DOMAIN` — before this the production sign-in page would have been blocked. Replace `SERVER_DOMAIN` in **both** `prod.conf` and the snippet, then check the browser console for CSP violations.

## Staging checks

Run from the deployment directory on a Linux host:

```bash
docker compose --env-file .env.prod -f docker-compose.prod.yml --profile maintenance config --quiet
./deploy.sh
```

The deployment script builds the migration image, starts the data plane, runs migrations with owner credentials, provisions application grants, then starts compute services. It does not roll back automatically.

- `/health` checks the API process; `/health/ready` checks database, Redis and Kafka. Production readiness also rejects an RLS-bypassing database role. Neither endpoint establishes worker delivery, storage access, LLM availability or product acceptance.
- Verify Clerk sign-in, tenant isolation, inbox history/SSE/reconnect, takeover, durable human replies, return to AI and settings against the deployed stack.
- Exercise the real worker pipeline with explicitly designated test recipients. Validate retry/DLQ recovery and provider delivery callbacks; local mocked sends are not proof of live delivery.
- Test RAG using real embeddings and tenant-owned documents. Test storage downloads through the public HTTPS endpoint, including expiry and denied cross-tenant access.
- Paid reports/payment and other incomplete SRS paths require implementation and acceptance before being sold.
- Run backup and restore drills. PostgreSQL restoration was tested locally in a disposable container; off-host copies and Qdrant/MinIO restoration remain unverified. Default MinIO coverage includes media, reports, temporary media, assets and knowledge buckets, with a separate timestamp/bucket destination. Set `MINIO_SOURCE_BUCKETS` if custom storage buckets are used. These mirrors copy current objects; they do not preserve all source object versions or replace off-host backups.
- Issue a valid public TLS certificate and verify HTTPS without `-k`. The deployment script permits self-signed bootstrap certificates for ACME setup; its readiness message is not TLS approval.
- Run representative concurrency/load tests and verify resource limits. The current backend image includes the full ML/document stack and is large.

## Rollback

Take a fresh backup, identify the exact previous image/source revision, and review schema compatibility before restarting old code. Do not blindly downgrade or restore over current data: both can discard changes made after the backup.

Use the `migrate` maintenance service for reviewed Alembic downgrade operations, because the application role intentionally lacks schema ownership. Retain release images; deployment no longer globally prunes unrelated or previous images.

## Local verification commands

```powershell
# From omniflow-backend
.\.venv\Scripts\python.exe -m unittest discover -s tests -t . -q
.\.venv\Scripts\python.exe scripts/validate_local_migrations.py --via-pgbouncer --inbox

# From omniflow-frontend
node --test --test-isolation=none tests/*.test.cjs
npm run lint
npm run build
```

`tests/__init__.py` isolates test settings from real credentials; keep `-t .` in backend discovery. The database validator refuses remote hosts and rolls back its temporary schema/data. The Linux-only `tests/backup_failure.sh` verifies backup failure handling with a fake Docker command and does not contact services.
