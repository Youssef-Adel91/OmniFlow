## feat/x-channel
Base: `feat/tiktok-channel` (stack; PR #88 not yet in main). Flag `FEATURE_X_CHANNEL`, default OFF.

- OAuth 2.0 + PKCE connect, encrypted tokens (migration 0045 + RLS), 4-state card, DM **poll** every 5 min (first run only sets the watermark), dispatcher branch, "needs renewal".
- **Hard monthly cost cap per office**, stored on the office row, default 2000 halalas (SAR 20): one atomic UPDATE before the X call, refund on failure, notification once, editable on the card (`PUT /channels/x/cap`, audited). Proven with 120 concurrent reserves on real PostgreSQL (exactly 100 pass).
- Found + fixed: the cap notification kind `channel_cost_cap` was not registered in `notifications.KINDS` (the test log showed `notification_failed`); registered.
- Shared helper `channel_adapters/inbound.py` (TikTok webhook now uses it).
- **UNVERIFIED:** OAuth token URL / `offline.access`, price per DM (placeholder setting), plan/tier required by X. Reads (polling) are not under the cap. Comments/mentions NOT built. See `docs/channels.md`.
- Checks: x/tiktok/registry/security-audit/connect + RLS tests OK (real PG); frontend tsc clean, lint 0 errors, node 113/113; `check_env_example.py` OK. Not run: real X, Playwright.
