## feat/sms-channel
Base: `feat/x-channel` (stack; PR #88 not yet in main). Flag `FEATURE_SMS_CHANNEL`, default OFF.

- Key-based connect (account sid + auth token, verified with the provider, encrypted, migration 0046 + RLS), per-office signed webhook (`X-Twilio-Signature` with the OFFICE's own token), dispatcher branch, 4-state card with webhook URL, sender field and cap.
- **Sender ID is an empty setting**: nothing is sent (and nothing is reserved) until the office enters one.
- Same hard monthly cap as X (atomic, before the call, refund on failure), default 2000 halalas, editable on the card.
- New `Channel.SMS` enum value (stored as text, no DB enum).
- **UNVERIFIED:** Saudi sender-ID rules, real price (placeholder 75 halalas), provider behaviour beyond Twilio's public docs. Never sent a real SMS.
- Checks: sms/x/tiktok/registry/security-audit/connect + RLS tests OK (real PG); frontend tsc clean, lint 0 errors, node 113/113; `check_env_example.py` OK.
