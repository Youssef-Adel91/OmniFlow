# Adding a messaging platform

A new platform should be one small PR: **one adapter file, one webhook route, one registry entry, one card, tests.** The contract is `omniflow-backend/src/channel_adapters/base.py`, the index of platforms is `src/channel_adapters/registry.py`. WhatsApp, Instagram and Messenger predate the contract and keep their own routers (deliberately not refactored: they run in production paths, see "What was not refactored"). Telegram is the reference implementation.

Before you start, check feasibility in `docs/channel-feasibility.md` (is there an official API a third party can use at all).

## The contract
| Piece | Required | Where |
|---|---|---|
| `name` | yes | adapter class attribute, equals the `Channel` enum value |
| `verify(headers, raw_body) -> bool` | yes | authenticate BEFORE parsing; constant-time compare; fail closed when no secret is configured |
| `parse(payload, tenant_id) -> list[CanonicalInboundEvent]` | yes | never raises on a payload it does not understand, returns `[]` |
| `async send_text(token, to, text) -> str or None` | yes | returns the platform message id; raises `ChannelSendError(auth=True)` for a dead credential (feeds the "needs renewal" card), `ChannelSendError(retryable=True)` for 429/5xx |
| `send_media` / `send_buttons` / `reply_to_comment` | optional | `SupportsMedia`, `SupportsButtons`, `SupportsComments`; declare them in the registry `capabilities` |
| connect flow | yes | `connect_flow` in the registry: `embedded_signup`, `facebook_oauth`, `bot_token`, `assisted_only` |
| health / renewal | yes | a `channel_health` key; the card shows "الربط محتاج تجديد" while `channel_health.get_failure(...)` is set; a successful send clears it |

`tests/test_channel_registry.py` fails if a registered adapter lacks a required method, declares a capability it does not implement (or implements one it did not declare), uses an unknown health key, or a live channel is not registered.

## Recipe (worked example: a hypothetical "Viber" bot)
1. **Enum.** Add `VIBER = "viber"` to `Channel` in `src/shared/core/enums.py` (already present for TikTok, X, Snapchat, Telegram, Web). Conversations store the channel as a string, so no enum migration is needed.
2. **Adapter** `src/channel_adapters/viber/adapter.py`:
   ```python
   class ViberAdapter:
       name = "viber"
       def __init__(self, webhook_secret: str | None) -> None: ...
       def verify(self, headers, raw_body) -> bool: ...        # Viber signs the body with HMAC-SHA256 in X-Viber-Content-Signature
       def parse(self, payload, tenant_id): ...                # -> [CanonicalInboundEvent(channel=Channel.VIBER, platform_message_id="vb:<user>:<token>", platform_conversation_id=<user id>, platform_user_id=<user id>, ...)]
       async def send_text(self, token, to, text): ...         # httpx; never log the URL or the token
   ```
   Copy the shape of `telegram/adapter.py`: prefixed message ids make duplicates detectable, private chats only, ignore bots, scrub errors.
3. **Webhook route** `src/channel_adapters/viber/router.py` and one `app.include_router(...)` line in `gateway/main.py`: look the office up by an opaque connection id in the URL, `verify`, `parse`, `persist_inbound_message(...)` (skip when it returns the nil message id: duplicate), `kafka_producer.publish(...)` with the same headers as WhatsApp. Return 200 after authentication so the platform does not retry forever.
4. **Credentials.** One table per platform with encrypted secrets and tenant RLS (copy migration `0042_telegram_connections` when it lands), or reuse an existing tenant column if the platform shares a token with another channel. Allow the new channel in `ck_channel_requests_channel` so "اطلب الربط" works.
5. **Connect flow + card.** Add the card in `routers/channel_connect.py::build_cards`, a staff "اختبار وربط" endpoint, and the entry in `src/lib/channelsCopy.ts` (labels, prerequisites). Office-facing copy must not contain technical words (a test scans for them).
6. **Outbound.** One branch in `ai_workers/outbound_dispatcher/worker.py`: resolve the credential, call `adapter.send_text`, map `ChannelSendError`: auth -> FAILED + `channel_health.mark_auth_failed` + DLQ, retryable -> let the consumer retry, anything else -> FAILED and acknowledge.
7. **Registry.** One `ChannelSpec(...)` line in `registry.py`. Add the channel to `LIVE` in `tests/test_channel_registry.py`.
8. **Tests.** Adapter unit tests (verify, parse, send with a mocked HTTP client), webhook route test (wrong secret 401, unknown id 404, valid update persisted and published, duplicate skipped), connect test (bad token, success stores encrypted), dispatcher test (delivered, dead credential, retryable). `tests/test_telegram_channel.py` is the template.
9. **Docs.** Update the table in `docs/channels.md` honestly: mocked only until it has been tried against the real platform.

## Comments on posts (optional capability)
A platform that has comments on the business's own posts declares `"comments"` in `capabilities` AND a `CommentCaps` in `ChannelSpec.comment_caps` (`channel_adapters/comments.py`): `receives`, `replies_public`, `replies_private`, `hides`, `deletes`, `max_public_len`. The registry test fails if one is set without the other, or a declared flag has no method on the adapter:

| Flag | Adapter method (Protocol in `base.py`) |
|---|---|
| `replies_public` | `reply_to_comment(token, comment_id, text)` (`SupportsComments`) |
| `replies_private` | `send_private_reply(token, comment_id, text)` (`SupportsPrivateReply`) |
| `hides` / `deletes` | `hide_comment(token, comment_id)` / `delete_comment(...)` (`SupportsHideComment` / `SupportsDeleteComment`) |

`CommentHandler(adapter, caps, policy).act(token, comment_id, wanted, text)` is the shared service: it downgrades an unsupported action (public → private → ignore), applies the policy (`price_in_public=False` by default: a public comment never carries a price, via the same `strip_prices` the Meta path uses), caps the length, calls the adapter and reports to an `on_audit` callback. A new platform therefore writes only the platform calls. The working Meta path (`instagram/comment_actions.py`) is NOT moved onto it yet; Instagram and Messenger are registered with their real behaviour (public, private, hide) and `adapter=None`. Moving them is a later PR guarded by `test_comment_replies.py` / `test_swift_comment_rules.py`.

## What was not refactored
WhatsApp, Instagram and Messenger have their parsing, verification and sending spread over their routers, clients and the dispatcher, with platform specifics (24-hour window and templates, comment moderation, Private Reply, shared Page token). Moving them behind the Protocol would touch production paths for no customer benefit and none of it could be tried against real Meta here. They are registered as `adapter=None` (legacy) so the registry is complete; a future PR can move one at a time, each guarded by its existing tests.
