## feat/tiktok-channel
Base: `feat/telegram-media` (stack; PR #88 not yet in main). Flag `FEATURE_TIKTOK_CHANNEL`, default OFF.

- OAuth connect/disconnect, encrypted tokens (migration 0044 + RLS), 4-state card (ar/en), signed webhook with replay window, dispatcher branch, "needs renewal" handling.
- Shared pieces reused by X and SMS: `channel_adapters/oauth2.py` (PKCE-capable OAuth), `oauth_connection.py`, `cost_cap.py` (atomic monthly cap), `outbound.py` (generic dispatcher branch), generalised channel-limit counting (`CONNECTION_MODELS`).
- **UNVERIFIED against TikTok docs:** inbound payload shape, send endpoint, messaging scope name, signature header. Comments NOT built. See `docs/channels.md`.
- Checks run: tiktok/registry/connect/security-audit/RLS tests (real PG for RLS) OK; frontend tsc clean, lint 0 errors, node tests 113/113; `check_env_example.py` OK. Not run: real TikTok, Playwright.
