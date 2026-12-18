## Telegram channel, end to end

**What changes for a customer:** an office can connect its own Telegram bot on the "ربط القنوات" screen (office admin pastes the BotFather token, or asks staff). Customers who write to the bot in a private chat get answered by the same assistant pipeline as WhatsApp.

### Changes
- Migration `0042_telegram_connections`: table with encrypted bot token and per-office webhook secret, tenant RLS + system bypass; `telegram` allowed in `channel_connection_requests`.
- `POST /api/v1/webhooks/telegram/{connection_id}`: secret header check (constant time, fail closed, 401), unknown id 404, then persist + Kafka like WhatsApp. Always 200 after authentication (Telegram retries non-2xx). Only private-chat text is processed; voice/photo/documents are acknowledged and logged only.
- `channel_adapters/telegram/service.py`: `connect_bot` (format check, `getMe`, fresh secret, `setWebhook` with `allowed_updates=["message"]`, save only on success), `disconnect_bot`. Token never logged, never returned, never put in an error.
- API: office admin `POST /channels/telegram/connect`, `POST /channels/telegram/check`, `DELETE /channels/telegram`; staff `POST /admin/channel-requests/{id}/connect-telegram`; "اطلب الربط" accepts `telegram`; staff cannot close a Telegram request without the test.
- Dispatcher: Telegram branch; dead token -> FAILED + "needs renewal" + DLQ, no retry; blocked bot -> FAILED and acknowledged; 429/5xx -> retried (`ChannelSendError.retryable`, new, default False).
- Frontend: Telegram card (token form, check, disconnect), 4-state handling, staff panel row. Office-facing copy says "رمز البوت", no banned technical words.
- `docs/channels.md` updated honestly.

### Not done
- **Never tried against real Telegram** (no test bot token was provided, none invented). Everything is mocked.
- No media in or out; Telegram does not count toward the plan's `channels` limit (open question).
- Changed existing assertions in `tests/test_channel_connect.py` (3 card unpacking lines + expected card list) because there are now 4 cards.

### Tests run
- Backend (Python 3.12, fresh venv, torch excluded): `tests/test_telegram_channel.py` (new, 15 tests), `test_telegram_adapter.py`, `test_channel_connect.py`, `test_channel_health_selfheal.py` and a keyword subset (`telegram|channel|dispatch|delivery|webhook|rls|migration|meta`): 157 passed, 39 skipped. **Full suite not run** (no complete local env: Kafka/ML deps), CI will.
- `ruff check --select E9,F` on changed files clean (the repo's full default ruleset reports thousands of pre-existing findings, not touched).
- Migration SQL (`alembic upgrade 0041:0042 --sql`) executed on a scratch database in the local Postgres container (dropped afterwards): applies, 2 policies present, `telegram` accepted.
- Frontend: `tsc --noEmit` clean, `eslint` 0 errors (2 pre-existing warnings), `node --test` 110/110, `next build` OK.

### Deploy notes
Run migrations (`deploy.sh` does). `PUBLIC_BASE_URL` must be the https production origin before anyone connects a bot, otherwise connect answers "NO_PUBLIC_URL". Webhook path must be reachable from Telegram (nginx proxies `/api/`).

### Open questions
- Should Telegram count toward the plan's channel limit?
- Voice/photo support: needs Telegram `getFile` download + the existing audio pipeline.

Generated with Claude Code
