## Task 6 — PDPL / platform compliance

**Checked first (already existed, not rebuilt):** Meta data-deletion callback `POST /api/v1/webhooks/meta/data-deletion` (+ original path) with `signed_request` HMAC-SHA256 verification, public status page lookup `GET .../status?code=`, per-customer export/anonymise with audit log, the global retention job (OFF + dry-run by default). Their existing tests (`test_meta_data_deletion*.py`, `test_retention.py`) still pass.

**Added**
- Per-conversation tools for the office admin: `GET /api/v1/privacy/conversations/{id}/export` and `POST .../delete` (typed-id confirmation). Delete wipes message text + media pointers + consultation notes, keeps the rows (counts/analytics), clears the Redis chat cache. Both write `audit_logs` (`privacy.export_conversation`, `privacy.delete_conversation`). Admin only; another office's conversation = 404.
- New `privacy` preferences section (migration 0050): `conversation_retention_days`, `media_retention_days` (0 = keep, minimum 7), `consent_notice_enabled` (OFF) + `consent_notice_text` (PLACEHOLDER wording).
- `retention.office_retention` runs inside the existing daily retention job: conversations idle longer than the office's number are wiped, old media pointers dropped; dry-run reports only; idempotent; per-tenant isolated; counted in the `retention.run` audit row.
- UI: "Retention and consent notice" card in Settings > Privacy.

**Tested** (`tests/test_privacy_phase4.py`, real PostgreSQL): defaults keep everything, short periods rejected, export content + audit, cross-tenant 404, delete wipes + audit + other office untouched, dry-run keeps, real run wipes only old conversations of this office, media-only retention keeps text, idempotent. Frontend `tsc` clean.

**NOT verified / not done**
- The office retention step only runs when the platform job is enabled (`RETENTION_ENABLED=true`, and `RETENTION_DRY_RUN=false` to actually delete). Both stay at the safe defaults.
- The consent notice text is stored and editable but is **not yet sent automatically** to customers; wiring needs the lawyer-approved wording first.
- Meta callback was not called by Meta itself (no real Meta app here); verified with locally signed requests.
- Inbound media files are not stored by us (only platform ids), so "media retention" drops pointers, not files.
