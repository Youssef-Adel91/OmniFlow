# Durable inbound messages

**Rule:** a webhook answers `200` only after the message is committed to PostgreSQL (`inbound_events`, migration `0051`). If it cannot be committed the answer is `503`, so the platform retries.

## Inbound paths: before and after
"Before" is `phase4/handbook-final`.

| path | before: 200 sent | before: first durable write | now: before the 200 |
|---|---|---|---|
| WhatsApp `POST /webhooks/whatsapp` | on return of `receive_whatsapp_message`, right after queueing a background task | `_process_whatsapp_value` → `persist_inbound_message`, after the 200 | signature → office lookup → inbox insert |
| Instagram DM `POST /webhooks/meta` | on return of `receive_meta_event` | `_persist_and_publish`, after the 200 | signature → account lookup → inbox insert |
| Messenger DM (same route) | same | same | same |
| Facebook / Instagram comments (same route) | same | decision (Redis, Graph calls) then `_persist_and_publish`, after the 200 | signature → account lookup → inbox insert; the decision is taken later, once, and saved on the row |
| Telegram `POST /webhooks/telegram/{id}` | after queueing `_process` | `persist_inbound_message` in `_process`, after the 200 | secret header → inbox insert |
| SMS `POST /webhooks/sms/{id}` | after queueing `ingest` | `inbound.ingest`, after the 200 | signature → inbox insert |
| TikTok `POST /webhooks/tiktok` | after queueing `_process` | `inbound.ingest`, after the 200 (even the office lookup was after it) | signature → office lookup → inbox insert |
| X (poller, `omniflow.x_poll`) | no 200: we fetch | `inbound.ingest`; the `since_id` watermark moved even when storing failed | inbox insert, **then** the watermark moves |
| YouTube (poller, `omniflow.youtube_poll`) | no 200: we fetch | none for the comment text; progress is kept in Redis | **unchanged**: nothing is acknowledged to YouTube, and an unfinished pass lists the comment again |
| Web chat | — | — | there is no web-chat inbound route in this code base |

Also fixed on the way: `x_poll` ran in Celery without a started Kafka producer, so X DMs were stored but never published to the assistant.

WhatsApp **delivery statuses** (sent / delivered / read / failed) are not customer messages; they are still processed after the 200 without the inbox. Payment, Clerk and data-deletion webhooks are not customer messages and were not changed.

## Flow
1. The handler verifies the signature, then `inbox.accept()` does one multi-row insert (no LLM, no media download, no Kafka). WhatsApp, Meta and TikTok need one office lookup first.
2. `200`. A background task claims the row (`received` → `processing`), runs the same persist + Kafka publish code as before, and marks it `done` only when both worked. The payload is then erased (the hash and provider id stay).
3. `omniflow.inbox_recovery` (Celery beat, every 60 s) re-runs rows untouched for `INBOX_STALE_SECONDS` × attempts. After `INBOX_MAX_ATTEMPTS` the row is `dead`: kept, never deleted automatically, alerted (`InboundDeadLetters`). When Kafka is unreachable the job touches no row, so an outage does not use up attempts.
4. Done rows are deleted after `INBOX_RETENTION_DAYS` (30). A customer erasure deletes that person's unprocessed rows.

## No duplicate replies
- Unique key `(channel, connection_key, provider_message_id)`: a platform retry inserts nothing and returns `200`.
- A re-run of a row uses the same `event_id`; the semantic router skips an `event_id` it already processed (Redis, 7 days). So a crash between "published" and "done" does not reply twice.
- A comment's public template / hide is never repeated. If a process dies in the middle of that decision, the row is dead-lettered for a person instead of being retried.

## Settings
`INBOX_WRITE_TIMEOUT_SECONDS` (5), `INBOX_PROCESS_CONCURRENCY` (10 per process), `INBOX_STALE_SECONDS` (120), `INBOX_MAX_ATTEMPTS` (8, about an hour), `INBOX_RETENTION_DAYS` (30).

## Deploy
Run migration `0051` before the new code (`deploy.sh` already runs `alembic upgrade head` first). `celery-worker` and `celery-beat` must be running: they are the safety net.

## Dead letters
```sql
-- what failed (run with psql as the PostgreSQL superuser, POSTGRES_USER: the application role is restricted by RLS)
SELECT id, channel, attempts, last_error, received_at FROM inbound_events WHERE status = 'dead' ORDER BY received_at;
-- after fixing the cause, try again (attempts = 1, not 0: a re-run must publish even if the message was already stored)
UPDATE inbound_events SET status = 'received', attempts = 1, updated_at = now() - interval '1 day' WHERE status = 'dead' AND last_error <> 'comment_decision_lost';
```
For `comment_decision_lost`, open the post and reply by hand.

## Limits
- The guarantee covers acknowledgement → Kafka. After that it relies on Redpanda keeping its data and on the workers' dead-letter topics, as before.
- The router's duplicate check needs Redis; if Redis loses its data while a row is being re-run, that one message could be answered twice.
- `503` only helps if the provider retries. Meta and Telegram document retries. SMS-provider and TikTok retry behaviour was **not verified**.
- Not tested with a real Redpanda, a real platform retry, or a killed container: the crash tests stop the processing step and run the recovery job against real PostgreSQL.
