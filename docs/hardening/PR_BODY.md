## chore/hardening
Base: `feat/sms-channel` (stack; PR #88 not yet in main). Details + what was NOT covered: `docs/security-audit.md` (phase-3 section).

- Rate limit class `channel_hook` (TikTok/SMS/Telegram, per IP, generous), OAuth callbacks at the strict webhook rate, 256KB webhook body cap (413), API CSP, httpx/httpcore loggers WARNING globally + Telegram token shape scrubbed.
- Replay: tested where a timestamp exists (TikTok, svix); the rest rely on store-once ids (documented, cannot add a window to a platform that sends no timestamp).
- New internal `GET /metrics` (Redis-backed business counters) + Prometheus job `omniflow-app` + 6 alert rules (poll task stale, outbound failures, quota/cost-cap exhausted, channel auth failed). `promtool` check passed in a throw-away container.
- Audits: `npm audit fix` -> 0 vulnerabilities; pip-audit: 4 patch bumps in the lock (NOT installed/tested locally, first exercised in CI), 10 packages left with reasons.
- `validate_deploy_files.sh`: UTF-8 file opens (it failed on Windows with cp1252); passes now.
- Secrets-in-logs grep over src and the new channels: no hits.
