"""
ai_workers/outbound_dispatcher/worker.py — Outbound Message Dispatcher

The final worker in the pipeline: consumes AI responses from
`messages.outgoing.v1` and delivers them to customers via the
appropriate channel adapter (currently WhatsApp).

Pipeline position:
    Kafka: messages.outgoing.v1
        └─► OutboundDispatcherWorker (THIS FILE)
              ├─► Deserialize OutboundMessage
              ├─► Resolve tenant credentials (Redis → Settings)
              ├─► Send read receipt for original message
              ├─► Dispatch via WhatsAppClient
              ├─► Log wamid + latency
              └─► (Placeholder) Update DB message status → DELIVERED

Guarantees:
    - At-least-once delivery (Kafka manual offsets)
    - Idempotency: wamid-based deduplication via Redis SET NX
    - Never drops a message: DLQ routing after max_retries
    - Auth failures are NOT retried (token revoked → alert and move on)

Consumer group: omniflow.notification-svc.v1
Input topic:    messages.outgoing.v1
DLQ topic:      messages.outgoing.v1.dlq  (automatic via BaseKafkaConsumer)

References: SRS §5 — Channel Adapters, Sprint 9 spec
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import structlog
from aiokafka.structs import ConsumerRecord

from src.ai_workers.vcard_gatekeeper import vcard_builder
from src.shared.events.outbound import OutboundMessage
from src.channel_adapters.whatsapp.client import (
    WhatsAppAuthError,
    WhatsAppInvalidRecipientError,
    whatsapp_client,
)
from src.channel_adapters.base import ChannelSendError
from src.channel_adapters.instagram.client import MetaAuthError, MetaInvalidRecipientError
from src.shared.core.config import get_settings
from src.shared.core.enums import Channel
from src.shared.db.persistence import persist_outbound_message, update_message_delivery_status
from src.shared.kafka.consumer import BaseKafkaConsumer
from src.shared.redis_client.client import redis_mgr
from src.shared.security.crypto import decrypt_secret
from src.shared.services.conversation_state import load_conversation_state
from src.shared.db.session import get_tenant_session
from src.shared.db.models import Tenant, Message, CompanyProfile, Conversation
from sqlalchemy import func, select, update

logger = structlog.get_logger(__name__)
settings = get_settings()

# ── Delivered-message idempotency prefix ──────────────────────────────────────
# Key: "sent:{wamid}" → TTL 7 days
# Prevents duplicate sends if the worker crashes after sending but before commit
_SENT_KEY_PREFIX = "sent:"
_SENT_KEY_TTL = 60 * 60 * 24 * 7   # 7 days


# ══════════════════════════════════════════════════════════════════════════════
# Tenant Credentials Resolver
# ══════════════════════════════════════════════════════════════════════════════

class TenantCredentials:
    """Holds resolved per-tenant Meta API credentials (`source`: "tenant" = the office's own token, "platform" = our system-user token)."""
    __slots__ = ("phone_number_id", "access_token", "tenant_id", "source")

    def __init__(
        self,
        phone_number_id: str,
        access_token: str,
        tenant_id: str,
        source: str = "tenant",
    ) -> None:
        self.phone_number_id = phone_number_id
        self.access_token = access_token
        self.tenant_id = tenant_id
        self.source = source


async def _resolve_whatsapp_credentials(
    tenant_id: uuid.UUID,
) -> TenantCredentials | None:
    """
    The WhatsApp credentials this tenant sends with — read from the database on EVERY call (no cache, so a token fixed or replaced in Settings /
    the staff panel is used by the very next message), and ONLY these two sources (see shared/services/whatsapp_credentials.py):

      1. the office's own token (Fernet-encrypted `Tenant.meta_access_token`),
      2. otherwise META_SYSTEM_USER_TOKEN, if the office's number sits under OUR WhatsApp Business Account.

    There is no shared/environment/"dev tenant" fallback and no Redis copy of the credentials any more: a stale cached token was a way to keep sending
    with a revoked credential after the real one had been replaced. Returns None when nothing usable exists (the message goes to the DLQ).
    """
    from src.shared.services import channel_health, whatsapp_credentials

    async with get_tenant_session(tenant_id) as session:
        tenant = await session.scalar(select(Tenant).where(Tenant.tenant_id == tenant_id))
    creds = whatsapp_credentials.resolve(tenant)
    if creds is not None:
        return TenantCredentials(creds.phone_number_id, creds.access_token, str(tenant_id), creds.source)

    why = whatsapp_credentials.problem(tenant)
    logger.error("whatsapp_creds_unavailable", tenant_id=str(tenant_id), reason=why,
                 tip="Connect WhatsApp from Settings > Channels, or ask staff to link the number")
    if why == "token_undecryptable":      # the stored token cannot be read (key changed?): the office has to reconnect, so say so on the channel card
        await channel_health.mark_auth_failed(tenant_id, "whatsapp", "token_undecryptable")
    return None


def _auth_failure_reason(exc: BaseException) -> str:
    """`failure_reason` of a message that failed on authentication: the HTTP status and Meta's own error code first (what support needs), then the
    scrubbed message. Never the token."""
    from src.channel_adapters.meta_errors import fields_from_exception, redact

    f = fields_from_exception(exc)
    return f"auth_failed: HTTP {f['http_status'] or '?'} · Graph code {f['error_code'] or '?'} — {redact(exc, 300)}"[:500]


async def _resolve_instagram_page_id(tenant_id: uuid.UUID) -> str | None:
    """The tenant's connected Facebook Page id (the sender of a private reply to a comment)."""
    async with get_tenant_session(tenant_id) as session:
        return await session.scalar(select(Tenant.instagram_page_id).where(Tenant.tenant_id == tenant_id))


async def _private_safe_text(msg: OutboundMessage) -> str:
    """The first private reply to a comment follows the price rule too, applied AFTER the model wrote it: unless the office allowed prices, every sentence with a number
    or a currency is removed and "السعر يحدده الفريق بعد معرفة التفاصيل" says it instead."""
    from src.channel_adapters.instagram import comment_moderation
    from src.shared.services import tenant_prefs

    pref = tenant_prefs.with_defaults("social_comments", (await tenant_prefs.get_prefs(msg.tenant_id)).get("social_comments"))
    if pref["allow_price_in_private"]:
        return msg.text
    cleaned, changed = comment_moderation.strip_prices(msg.text)
    if changed:
        logger.info("outbound_comment_private_price_removed")
    return cleaned


async def _public_safe_text(msg: OutboundMessage) -> tuple[str, str | None]:
    """(text to post publicly, text to send as a private follow-up or None). Pure policy lives in comment_moderation."""
    from src.channel_adapters.instagram import comment_moderation
    from src.shared.services import tenant_prefs

    violation = comment_moderation.violates_public_policy(msg.text)
    if violation is None:
        return msg.text, None
    pref = tenant_prefs.with_defaults("social_comments", (await tenant_prefs.get_prefs(msg.tenant_id)).get("social_comments"))
    if pref["allow_price_in_private"]:
        return comment_moderation.render_public_template(pref["public_template"], name=None), msg.text
    return comment_moderation.PUBLIC_FALLBACK_NO_DM, None


async def _resolve_instagram_credentials(tenant_id: uuid.UUID) -> str | None:
    """
    Resolve the tenant's own Instagram/Messenger Page access token.

    Real, per-tenant DB lookup only -- deliberately no settings/dev fallback
    here (unlike WhatsApp's resolver): a shared fallback token was exactly
    the real safety bug found and removed from the Instagram webhook earlier
    in this P0 pass (one Page token serving every tenant). A tenant with
    nothing configured simply cannot send yet, which is the correct, honest
    failure mode until real per-tenant onboarding for this channel exists.

    The column holds a Fernet-encrypted token when written by the "Connect
    with Facebook" OAuth flow (gateway/routers/facebook_oauth.py) -- try to
    decrypt first. A token written by hand through the onboarding PATCH
    schema's instagram_page_access_token field predates that flow and is
    still plaintext, so a decrypt failure falls back to using the raw
    column value as-is rather than treating it as broken.
    """
    async with get_tenant_session(tenant_id) as session:
        tenant = await session.scalar(select(Tenant).where(Tenant.tenant_id == tenant_id))
        if tenant and tenant.instagram_page_access_token:
            decrypted = decrypt_secret(tenant.instagram_page_access_token)
            return decrypted if decrypted is not None else tenant.instagram_page_access_token
    return None


# ══════════════════════════════════════════════════════════════════════════════
# OutboundDispatcherWorker
# ══════════════════════════════════════════════════════════════════════════════

class OutboundDispatcherWorker(BaseKafkaConsumer):
    """
    Consumes OutboundMessage from messages.outgoing.v1 and delivers
    them to customers via the channel-specific adapter.

    Current channels: WhatsApp (Cloud API)
    Planned channels: TikTok DM, Instagram DM, SMS (Sprint 11)

    Scale: Run 1 replica per Kafka partition (each partition handles one
    tenant's messages in order). Horizontal scaling = add partitions.
    """

    def __init__(self) -> None:
        super().__init__(
            topics=[settings.kafka_topic_messages_outgoing],
            group_id=settings.kafka_consumer_group_notification_svc,
            max_retries=4,       # Retry up to 4 times before DLQ
            retry_backoff_ms=2000,
            batch_size=20,       # Outbound is slower than inbound
        )

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    async def on_startup(self) -> None:
        await redis_mgr.start()
        await whatsapp_client.start()
        logger.info(
            "outbound_dispatcher_ready",
            topic=settings.kafka_topic_messages_outgoing,
            group=settings.kafka_consumer_group_notification_svc,
        )

    async def on_shutdown(self) -> None:
        await whatsapp_client.stop()
        await redis_mgr.stop()
        logger.info("outbound_dispatcher_shutdown")

    # ── Core processing ───────────────────────────────────────────────────────

    async def process_message(self, record: ConsumerRecord) -> None:
        """
        Process a single OutboundMessage from Kafka.

        Steps:
          1. Deserialize OutboundMessage
          2. Route by channel (currently only WhatsApp)
          3. Resolve tenant credentials
          4. Check outbound idempotency (wamid already sent?)
          5. Send via WhatsAppClient
          6. Record wamid in Redis (idempotency guard)
          7. (Placeholder) Update DB message status
        """
        start_ns = asyncio.get_event_loop().time()

        # ── 1. Deserialize ────────────────────────────────────────────────────
        raw = record.value
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")

        try:
            msg = OutboundMessage.model_validate_json(raw)
        except Exception as exc:
            raise ValueError(f"Cannot deserialize OutboundMessage: {exc}") from exc

        log = logger.bind(
            message_id=str(msg.message_id),
            tenant_id=str(msg.tenant_id),
            channel=msg.channel,
            tier=msg.routing_tier_used,
        )

        # ── 2. Channel routing ────────────────────────────────────────────────
        # Instagram DM / Messenger real delivery added in a P0 channel-parity
        # pass; page/feed comment replies wired in the same pass via
        # msg.reply_target_type (see step 6 below). TikTok/Snapchat/X remain
        # fully unbuilt.
        from src.channel_adapters import outbound as generic_out

        if msg.channel not in (Channel.WHATSAPP, Channel.INSTAGRAM, Channel.MESSENGER, Channel.TELEGRAM) and not generic_out.is_generic(msg.channel):
            log.warning(
                "outbound_unsupported_channel",
                channel=msg.channel,
                tip="Only WhatsApp and Instagram/Messenger DMs are wired today",
            )
            raise ValueError(f"Unsupported outbound channel: {msg.channel}")

        if msg.sender_type == "ai_bot" and msg.conversation_id:
            state = await load_conversation_state(msg.tenant_id, msg.conversation_id)
            if state["is_human_active"] or state["is_processing_restricted"]:
                log.info("outbound_ai_cancelled_after_takeover")
                return

        async with get_tenant_session(msg.tenant_id) as session:
            existing = await session.scalar(select(Message).where(Message.message_id == msg.message_id))
            if existing and existing.delivery_status in ("SENT", "DELIVERED", "READ"):
                return

        # ── 3. Resolve tenant credentials ─────────────────────────────────────
        creds: TenantCredentials | None = None
        instagram_access_token: str | None = None
        telegram_token: str | None = None
        generic_creds = None
        if generic_out.is_generic(msg.channel):
            generic_creds = await generic_out.credentials(msg.channel, msg.tenant_id)
            if not generic_creds:
                raise RuntimeError(f"No usable {msg.channel} connection for tenant {msg.tenant_id}. Message routed to DLQ.")
        elif msg.channel == Channel.TELEGRAM:
            async with get_tenant_session(msg.tenant_id) as tg_session:
                from src.channel_adapters.telegram import service as telegram_service

                telegram_token = await telegram_service.bot_token_for(tg_session, msg.tenant_id)
            if not telegram_token:
                raise RuntimeError(f"No Telegram bot for tenant {msg.tenant_id}. Message routed to DLQ.")
        elif msg.channel == Channel.WHATSAPP:
            creds = await _resolve_whatsapp_credentials(msg.tenant_id)
            if not creds:
                raise RuntimeError(
                    f"No Meta credentials for tenant {msg.tenant_id}. "
                    "Message routed to DLQ."
                )
        else:  # Channel.INSTAGRAM / Channel.MESSENGER (same Meta Page token)
            instagram_access_token = await _resolve_instagram_credentials(msg.tenant_id)
            if not instagram_access_token:
                raise RuntimeError(
                    f"No Instagram/Messenger Page token for tenant {msg.tenant_id}. "
                    "Message routed to DLQ."
                )

        # ── 4. Outbound idempotency — prevent double-sends ────────────────────
        idem_key = f"{_SENT_KEY_PREFIX}{msg.tenant_id}:{msg.message_id}"
        already_sent = await redis_mgr.get_raw(idem_key)
        if already_sent:
            await update_message_delivery_status(
                tenant_id=msg.tenant_id, message_id=msg.message_id,
                delivery_status="SENT", platform_message_id=str(already_sent),
            )
            log.warning(
                "outbound_duplicate_suppressed",
                source_event_id=str(msg.source_event_id),
                idem_key=idem_key,
            )
            return  # Already delivered — skip silently

        # ── 5. Optimistic Persistence ─────────────────────────────────────────
        persisted_msg_id = await persist_outbound_message(
            tenant_id=msg.tenant_id,
            conversation_id=msg.conversation_id,
            text=msg.text,
            platform_message_id=None,
            llm_routing_tier=msg.routing_tier_used,
            tokens_used=msg.output_tokens or None,
            latency_ms=None,
            delivery_status="PENDING",
            message_id=msg.message_id,
            sender_type=msg.sender_type,
            agent_id=msg.agent_id,
            message_type=msg.message_type,
            media_url=msg.media_url,
        )

        # ── 5b. Re-check takeover immediately before the network call ──────────
        # The plain `is_human_active` check below (status != AI_ACTIVE) is
        # blind to one real scenario: a human takes over, acts, and returns
        # the conversation to AI (return_to_ai) -- all while this reply was
        # generating. By now `status` reads AI_ACTIVE again, so that check
        # alone would wave it through, even though a human already saw/acted
        # on this conversation with context this reply never had.
        #
        # Fix (migration 0017_conv_ai_reply_epoch): msg.ai_reply_epoch is the
        # live Conversation.ai_reply_epoch value llm_invoker captured right
        # before calling the LLM. Unlike `status`, assign_agent's atomic
        # bump to this column is never reset by return_to_ai -- so an atomic
        # `UPDATE ... WHERE ai_reply_epoch = :captured` correctly fails (0
        # rows) if a takeover happened at any point since capture, whatever
        # the current status now reads.
        #
        # What this does NOT close: the smaller gap between this exact check
        # and the actual network call a few lines below. No DB-only
        # mechanism can make an HTTP request to WhatsApp/Instagram
        # conditional on a database row in one atomic step, and neither
        # provider supports recalling an already-sent message -- that sliver
        # is inherent to building on these providers, not specific to this
        # implementation.
        #
        # Falls back to the plain status check when ai_reply_epoch is None
        # (messages published before this migration shipped, or any sender
        # type where a fencing token was never captured) rather than
        # silently skipping the safety check.
        if msg.sender_type == "ai_bot" and msg.conversation_id:
            # PDPL processing-restriction is a Customer-level admin flag, not
            # something bumped by assign_agent's fencing token -- still needs
            # its own live read regardless of which branch below runs.
            state = await load_conversation_state(msg.tenant_id, msg.conversation_id)
            takeover_detected = state["is_processing_restricted"]

            if not takeover_detected and msg.ai_reply_epoch is not None:
                async with get_tenant_session(msg.tenant_id) as fence_session:
                    claim = await fence_session.execute(
                        update(Conversation)
                        .where(
                            Conversation.conversation_id == msg.conversation_id,
                            Conversation.ai_reply_epoch == msg.ai_reply_epoch,
                        )
                        .values(updated_at=func.now())
                    )
                takeover_detected = claim.rowcount == 0
                if takeover_detected:
                    log.info(
                        "outbound_ai_cancelled_after_takeover_late_fenced",
                        captured_epoch=msg.ai_reply_epoch,
                    )
            elif not takeover_detected:
                takeover_detected = state["is_human_active"]
                if takeover_detected:
                    log.info("outbound_ai_cancelled_after_takeover_late_unfenced")

            if takeover_detected:
                if persisted_msg_id:
                    await update_message_delivery_status(
                        tenant_id=msg.tenant_id,
                        message_id=persisted_msg_id,
                        delivery_status="FAILED",
                        failure_reason=(
                            "Cancelled: a human agent took over this conversation "
                            "before this AI reply could be sent."
                        ),
                    )
                return

        # ── 5c. WhatsApp 24-hour customer-service window ──────────────────────
        # Free-form messages are rejected by Meta (131047) once the customer's last message is older than 24 h; fail fast with a readable
        # reason instead of a mystery delivery failure. Template sends (approved templates) are exempt. Retrying cannot help -> acknowledge.
        if msg.channel == Channel.WHATSAPP and msg.conversation_id and not getattr(msg, "template_name", None):
            from src.channel_adapters.whatsapp import service_window

            async with get_tenant_session(msg.tenant_id) as window_session:
                last_inbound = await service_window.last_inbound_at(window_session, msg.conversation_id)
            if not service_window.is_open(last_inbound):
                if persisted_msg_id:
                    await update_message_delivery_status(
                        tenant_id=msg.tenant_id,
                        message_id=persisted_msg_id,
                        delivery_status="FAILED",
                        failure_reason=service_window.FAILURE_REASON,
                    )
                log.warning("outbound_whatsapp_window_closed", last_inbound=last_inbound.isoformat() if last_inbound else None)
                return

        # ── 6. Dispatch (── route by channel, then by message_type) ─────────────
        try:
            if generic_out.is_generic(msg.channel):
                gid = await generic_out.send(msg.channel, msg.tenant_id, generic_creds, msg.customer_phone, msg.text)
                result = SimpleNamespace(wamid=gid or "")
                log.info("outbound_generic_dispatched", channel=str(msg.channel), platform_message_id=gid)
            elif msg.channel == Channel.TELEGRAM:
                from src.channel_adapters.telegram.adapter import TelegramAdapter

                tg_id = await TelegramAdapter(None).send_text(telegram_token or "", msg.customer_phone, msg.text)
                result = SimpleNamespace(wamid=tg_id or "")
                log.info("outbound_telegram_dispatched", platform_message_id=tg_id)
            elif msg.channel in (Channel.INSTAGRAM, Channel.MESSENGER):
                if msg.reply_target_type == "comment_private":
                    # Private reply to a comment (per-tenant "private_dm" mode): the comment_id goes in recipient.comment_id of
                    # POST /{page-id}/messages. Needs the connected Page id of this tenant.
                    from src.channel_adapters.instagram.client import send_private_reply

                    _page_id = await _resolve_instagram_page_id(msg.tenant_id)
                    if not _page_id:
                        raise RuntimeError("private reply needs a connected Facebook Page")
                    private_result = await send_private_reply(
                        _page_id, msg.platform_conversation_id, await _private_safe_text(msg), access_token=instagram_access_token)
                    result = SimpleNamespace(wamid=str(private_result.get("message_id", "")))
                    log.info("outbound_comment_private_reply_dispatched", comment_id=msg.platform_conversation_id)
                elif msg.reply_target_type in ("comment", "instagram_comment"):
                    # Reply to a public comment: a different Graph API
                    # endpoint than DMs -- platform_conversation_id holds the
                    # comment_id itself, not a PSID/IGSID (see router.py's
                    # comment processors and
                    # CanonicalInboundEvent.reply_target_type). Facebook Page
                    # comments reply via POST /{id}/comments, Instagram
                    # comments via POST /{id}/replies.
                    from src.channel_adapters.instagram.client import (
                        send_comment_reply,
                        send_instagram_comment_reply,
                    )

                    reply_fn = (
                        send_instagram_comment_reply
                        if msg.reply_target_type == "instagram_comment"
                        else send_comment_reply
                    )
                    # Public-safety filter: an answer under a post is visible to everyone, so one that quotes a price or promises a
                    # return is never posted. It is replaced by the tenant's short template; the full answer goes privately only if
                    # the tenant allowed it (`allow_price_in_private`).
                    public_text, private_text = await _public_safe_text(msg)
                    comment_result = await reply_fn(
                        comment_id=msg.platform_conversation_id,
                        text=public_text,
                        access_token=instagram_access_token,
                    )
                    if private_text:
                        from src.channel_adapters.instagram.client import send_private_reply

                        _page = await _resolve_instagram_page_id(msg.tenant_id)
                        if _page:
                            try:
                                await send_private_reply(_page, msg.platform_conversation_id, private_text, access_token=instagram_access_token)
                            except Exception as exc:  # noqa: BLE001 -- the public reply already went out; do not retry it
                                log.warning("outbound_comment_private_followup_failed", error=type(exc).__name__)
                    result = SimpleNamespace(wamid=str(comment_result.get("id", "")))
                    log.info(
                        "outbound_instagram_comment_dispatched",
                        comment_id=msg.platform_conversation_id,
                        reply_id=result.wamid,
                    )
                else:
                    # DM -- msg.customer_phone actually holds the IGSID/PSID
                    # for this channel (llm_invoker publishes
                    # event.customer_phone or event.platform_user_id into that
                    # field; Instagram events never have a real phone number).
                    from src.channel_adapters.instagram.client import send_message as ig_send_message

                    ig_result = await ig_send_message(
                        recipient_id=msg.customer_phone,
                        text=msg.text,
                        access_token=instagram_access_token,
                    )
                    result = SimpleNamespace(wamid=ig_result.message_id)
                    log.info("outbound_instagram_dispatched", message_id=ig_result.message_id)
            elif msg.message_type == "vcard":
                # VCard Gatekeeper (SRS §5.5): attach a real .vcf contact
                # card, not just the instructional text. Uploaded to Meta's
                # Media API rather than linked by URL — no public storage
                # dependency (item 16 isn't done yet), and the file is
                # generated fresh from the tenant's own DB row every time.
                async with get_tenant_session(msg.tenant_id) as session:
                    tenant = await session.scalar(select(Tenant).where(Tenant.tenant_id == msg.tenant_id))
                    profile = await session.scalar(
                        select(CompanyProfile).where(CompanyProfile.tenant_id == msg.tenant_id)
                    )
                if not tenant:
                    raise RuntimeError(f"Cannot build VCard: tenant {msg.tenant_id} not found")

                # A real live test caught this: with only business_name, the
                # resulting card had a name and nothing else — no phone
                # number defeats the whole point. Pull whatever real
                # business info onboarding actually collected.
                category = (profile.services_offered or [None])[0] if profile else None
                vcf_bytes = vcard_builder.build_tenant_vcard(
                    business_name=tenant.business_name,
                    phone=tenant.whatsapp_display_phone_number,
                    category=category,
                    note=profile.business_description if profile else None,
                    email=profile.contact_email if profile else None,
                    website=(profile.social_links or {}).get("website") if profile else None,
                )
                if not tenant.whatsapp_display_phone_number:
                    log.warning(
                        "vcard_missing_display_phone",
                        tip="Tenant.whatsapp_display_phone_number is unset — "
                        "the VCard will have no TEL field and won't let the "
                        "customer actually call/message the saved contact.",
                    )
                media_id = await whatsapp_client.upload_media(
                    phone_number_id=creds.phone_number_id,
                    file_bytes=vcf_bytes,
                    filename="contact.vcf",
                    # Meta's Media API rejects "text/vcard" outright (real,
                    # documented whitelist — confirmed via a real live send:
                    # 400 "(#100) Param file must be a file with one of the
                    # following types: ... text/plain ..."). "text/plain" is
                    # accepted and WhatsApp still renders it as a contact
                    # card client-side, keyed off the ".vcf" filename below,
                    # not this upload-time MIME type.
                    mime_type="text/plain",
                    access_token=creds.access_token,
                )
                result = await whatsapp_client.send_document_message(
                    phone_number_id=creds.phone_number_id,
                    to=msg.customer_phone,
                    media_id=media_id,
                    filename="contact.vcf",
                    access_token=creds.access_token,
                    caption=msg.text or None,
                )
                log.info("outbound_vcard_dispatched", wamid=result.wamid, media_id=media_id)
            elif msg.template_name:
                # Pre-approved template: the only kind of business-initiated message WhatsApp allows outside the 24-hour window
                # (automatic follow-ups, viewing reminders). `msg.text` is kept for the inbox transcript only.
                components = ([{"type": "body", "parameters": [{"type": "text", "text": str(p)[:1024]} for p in msg.template_params]}]
                              if msg.template_params else None)
                result = await whatsapp_client.send_template_message(
                    phone_number_id=creds.phone_number_id,
                    to=msg.customer_phone,
                    template_name=msg.template_name,
                    language_code=msg.template_language,
                    components=components,
                    access_token=creds.access_token,
                )
                log.info("outbound_template_dispatched", template=msg.template_name, wamid=result.wamid)
            elif msg.message_type == "audio" and msg.media_url:
                # Sprint 14: Dispatch as WhatsApp Voice Note ──────────────────
                # Send the synthesised audio URL as a WhatsApp audio message.
                # WhatsApp fetches the MP3 from the URL and renders it as a
                # voice note with a waveform bar.
                result = await whatsapp_client.send_audio_message(
                    phone_number_id=creds.phone_number_id,
                    to=msg.customer_phone,
                    audio_url=msg.media_url,
                    access_token=creds.access_token,
                )
                log.info(
                    "outbound_audio_dispatched",
                    wamid=result.wamid,
                    audio_url=msg.media_url,
                    mock=not settings.elevenlabs_api_key
                    or settings.elevenlabs_api_key.strip().lower() == "mock",
                )
            else:
                # Default path: plain text message ───────────────────────────
                result = await whatsapp_client.send_text_message(
                    phone_number_id=creds.phone_number_id,
                    to=msg.customer_phone,
                    text=msg.text,
                    access_token=creds.access_token,
                )

        except (WhatsAppAuthError, MetaAuthError) as exc:
            # Token revoked / expired — do NOT retry (it won't self-heal)
            # Move to DLQ and alert; ops team must rotate token
            if persisted_msg_id:
                await update_message_delivery_status(
                    tenant_id=msg.tenant_id,
                    message_id=persisted_msg_id,
                    delivery_status="FAILED",
                    failure_reason=_auth_failure_reason(exc),
                )
            # Tell the tenant (once a day) instead of failing silently: the channel needs to be reconnected from Settings.
            from src.shared.services import channel_health

            await channel_health.mark_auth_failed(
                msg.tenant_id, "whatsapp" if msg.channel == Channel.WHATSAPP else ("facebook" if msg.channel == Channel.MESSENGER else "instagram"), str(exc))
            from src.channel_adapters.meta_errors import fields_from_exception, redact

            token_label = "WHATSAPP_TOKEN_INVALID" if msg.channel == Channel.WHATSAPP else "META_TOKEN_INVALID"
            log.warning(token_label, channel=str(msg.channel), tenant_id=str(msg.tenant_id), phone_number_id=creds.phone_number_id if creds else None,
                        action="no_retry_reconnect_the_channel_or_rotate_the_token", **fields_from_exception(exc))
            log.error(
                "outbound_auth_failure_no_retry",
                error=redact(exc),
                phone_number_id=creds.phone_number_id if creds else None,
                action="message_sent_to_dlq_rotate_token",
            )
            raise  # the consumer sees retryable=False on the auth errors: straight to the DLQ, no retries

        except ChannelSendError as exc:
            # Telegram. Dead token -> FAILED + "needs renewal" card, no retry. Blocked bot / unknown chat -> FAILED, acknowledged. 429/5xx -> let the consumer retry.
            from src.shared.observability import app_metrics

            await app_metrics.bump("outbound_failed_total", str(msg.channel))
            if exc.retryable:
                raise
            if persisted_msg_id:
                await update_message_delivery_status(tenant_id=msg.tenant_id, message_id=persisted_msg_id, delivery_status="FAILED",
                                                     failure_reason=(f"auth_failed: {exc}" if exc.auth else str(exc))[:500])
            if exc.auth:
                from src.shared.services import channel_health

                await channel_health.mark_auth_failed(msg.tenant_id, generic_out.health_key(msg.channel) if generic_out.is_generic(msg.channel) else "telegram", str(exc))
                log.warning("CHANNEL_CREDENTIAL_INVALID", channel=str(msg.channel), action="no_retry_reconnect")
                raise            # ChannelSendError.retryable is False: the consumer sends it straight to the DLQ, like the Meta auth errors
            log.warning("outbound_channel_refused", channel=str(msg.channel), error=str(exc))
            return

        except (WhatsAppInvalidRecipientError, MetaInvalidRecipientError) as exc:
            # Recipient not on WhatsApp — permanent failure, don't retry
            if persisted_msg_id:
                await update_message_delivery_status(
                    tenant_id=msg.tenant_id,
                    message_id=persisted_msg_id,
                    delivery_status="FAILED",
                    failure_reason=str(exc)[:500],
                )
            log.warning(
                "outbound_invalid_recipient",
                recipient=msg.customer_phone,
                error=str(exc),
            )
            # Acknowledge (don't DLQ) — retrying won't help
            return

        except Exception as exc:
            # Transient error — BaseKafkaConsumer will retry with backoff
            from src.channel_adapters.meta_errors import fields_from_exception, redact
            from src.shared.observability import app_metrics

            await app_metrics.bump("outbound_failed_total", str(msg.channel))

            log.error(
                "outbound_send_error",
                error=redact(exc),
                exc_type=type(exc).__name__,
                **fields_from_exception(exc),
            )
            if persisted_msg_id:
                await update_message_delivery_status(
                    tenant_id=msg.tenant_id,
                    message_id=persisted_msg_id,
                    delivery_status="FAILED",
                    failure_reason=f"{type(exc).__name__}: {exc}"[:500],
                )
            raise  # Triggers retry logic in BaseKafkaConsumer

        # A send just worked: a stale "needs reconnect" alarm (fixed outside the app, or a one-off) must not keep nagging the tenant.
        from src.shared.services import channel_health as _health

        await _health.note_success(msg.tenant_id, _health.health_channel(msg.channel))
        from src.shared.observability import app_metrics as _am

        await _am.bump("outbound_sent_total", str(msg.channel))

        # ── 6. Record wamid for traceability ──────────────────────────────────
        if result.wamid:
            await redis_mgr.set_raw(idem_key, result.wamid, ttl=_SENT_KEY_TTL)
            wamid_key = f"wamid:{result.wamid}"
            await redis_mgr.set_raw(
                wamid_key,
                str(msg.message_id),
                ttl=_SENT_KEY_TTL,
            )

        latency_ms = int((asyncio.get_event_loop().time() - start_ns) * 1000)

        log.info(
            "outbound_message_delivered",
            wamid=result.wamid,
            recipient=msg.customer_phone,
            tier=msg.routing_tier_used,
            model=msg.model_used,
            total_latency_ms=latency_ms,
            llm_latency_ms=msg.latency_ms,
        )

        # ── 7. Update DB message status + fire SSE ──────────────────────
        # Meta acceptance means SENT. Delivery is confirmed by a later webhook.
        # Finish persistence before committing the Kafka offset.
        if persisted_msg_id:
            await update_message_delivery_status(
                    tenant_id=msg.tenant_id,
                    message_id=persisted_msg_id,
                    delivery_status="SENT",
                    platform_message_id=result.wamid,
            )

    async def _send_whatsapp_with_typing(
        self,
        *,
        creds: TenantCredentials,
        msg: OutboundMessage,
    ) -> None:
        """
        Optional: Add a natural typing delay before sending.
        Makes the bot feel more human (configurable, off by default).
        """
        typing_delay = min(len(msg.text) * 0.015, 3.0)  # ~67 words/sec cap at 3s
        if typing_delay > 0.5:
            await asyncio.sleep(typing_delay)




# ══════════════════════════════════════════════════════════════════════════════
# Worker entrypoint
# ══════════════════════════════════════════════════════════════════════════════

async def _main() -> None:
    worker = OutboundDispatcherWorker()
    await worker.run()


def run() -> None:
    """
    Synchronous entrypoint.

    Usage:
        python -m src.ai_workers.outbound_dispatcher.worker

    This is the exact command docker-compose.prod.yml's worker-dispatcher
    service runs (see `command:` there) -- there is no run_worker.py
    launcher script in this repo.
    """
    asyncio.run(_main())


if __name__ == "__main__":
    run()
