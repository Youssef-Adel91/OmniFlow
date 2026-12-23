## Task 4 — Handoff delivery reaches a human

**What changed**
- New table `handoff_deliveries` (migration 0049, tenant RLS + system bypass): one row per handoff with status pending/sent/failed/acked, attempts, next attempt, error *code* only (never a URL/token), reminder stamp.
- `handoff.notify_channel` (none/whatsapp/telegram/email) + `notify_destination` (validated per channel) in tenant preferences; default `none` = old behaviour (in-app notification only). UI fields in Settings > Hours & Handoff (AR).
- `services/handoff_delivery.py`: enqueued from `perform_handoff` (not for PDPL-restricted / human-active reasons). Message = last 3 customer messages (truncated) + reason + link to the conversation. Sensitive reasons (consultation/medical/legal…) send **no message content**, only "see dashboard".
- Celery beat `omniflow.handoff_delivery_sweep` every 60 s: send, retry with back-off 1m/5m/15m/1h (max 5 attempts, then `failed`, metric `handoff_delivery_failed_total`, in-app admin notification), acknowledge (conversation left ESCALATED or a human replied), **one** reminder after `handoff.sla_minutes` if unacknowledged.
- The customer is still told by `perform_handoff` that a person will reply (office handoff message in hours, out-of-hours message with next opening otherwise).

**Tested** (fake senders, real PostgreSQL): prefs validation, send content (summary + link), sensitive-reason redaction, retry/back-off, give-up after 5, acknowledgement, single reminder, sweep. 14 tests in `tests/test_handoff_delivery.py`.

**NOT verified**
- No real WhatsApp / Telegram / SMTP call was made. 
- WhatsApp: Meta only accepts free text to a staff phone if that phone messaged the office number in the last 24 h; otherwise an approved template is required (not implemented). Expect `failed` deliveries in that case — the admin gets an in-app notice.
- Telegram: the staff member must have started the office bot first.
- Email needs SMTP configured (existing `email_sender`).
- The consultation pack's own `handoff_destination` is not yet merged into this setting; the new setting is separate.
