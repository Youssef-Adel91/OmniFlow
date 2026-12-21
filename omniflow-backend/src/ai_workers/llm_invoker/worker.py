"""
ai_workers/llm_invoker/worker.py — LLM Invoker Worker

Consumes RoutingDecision payloads from `llm.routing.v1`, calls the
appropriate Gemini model tier, and publishes the AI response to
`messages.outgoing.v1`.

Pipeline position:
    Kafka: llm.routing.v1
        └─► LLMInvokerWorker (THIS FILE)
              ├─► Deserialize RoutingDecision
              ├─► Guard: skip if tier=HUMAN or tier=L0
              ├─► Fetch conversation history (Redis)
              ├─► Fetch tenant persona (Redis → DB)
              ├─► Inject RAG context if tier=L2 (Qdrant — Sprint 7)
              ├─► Call GeminiLLMClient.generate_response()
              ├─► Append AI message to Redis history
              ├─► Publish OutboundMessage to messages.outgoing.v1
              └─► Publish analytics event to analytics.events.v1

Outbound message schema is a Pydantic model published to Kafka.
The WhatsApp Sender Worker (Sprint 8) will consume it and call the
Meta Graph API to deliver it to the customer's phone.

Consumer group: omniflow.ai-workers.v1  (same group as SemanticRouterWorker)
Input topic:    llm.routing.v1          (settings.kafka_topic_llm_routing)
Output topics:  messages.outgoing.v1    (settings.kafka_topic_messages_outgoing)
                analytics.events.v1     (settings.kafka_topic_analytics_events)

References: SRS §2.3 Steps 5-7 — LLM Invocation & Outbound Dispatch
"""
from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timezone
from typing import Any

import structlog
from aiokafka.structs import ConsumerRecord
from pydantic import BaseModel, Field
from sqlalchemy import update

from src.ai_engine import prompt_layers
from src.ai_engine.company_context import compose_system_prompt, get_company_context, get_tenant_persona
from src.ai_workers.llm_invoker.client import LLMResponse, gemini_client
from src.shared.services.consultation import flow, service as consultation_service
from src.shared.services.personas.seed_data import KEY as PERSONA_KEY
from src.ai_workers.llm_invoker.persona import DEFAULT_SYSTEM_PROMPT, get_system_prompt
from src.ai_workers.rag_engine.retriever import rag_retriever
from src.ai_workers.semantic_router.worker import RoutingDecision
from src.shared.core.config import get_settings
from src.shared.core.enums import RoutingTier, MessageType, ConversationStatus
from src.shared.db.models import Conversation
from src.shared.db.session import get_tenant_session
from src.shared.kafka.consumer import BaseKafkaConsumer
from src.shared.kafka.producer import KafkaProducerManager
from src.shared.redis_client.client import redis_mgr
from src.shared.services.tts_client import TTSGenerationError, tts_client
from src.shared.services.conversation_state import load_conversation_state

logger = structlog.get_logger(__name__)
settings = get_settings()

# ─────────────────────────────────────────────────────────────────────────────
# Sprint 15: Persona is now fully managed by persona.py.
# DEFAULT_SYSTEM_PROMPT imported above is the pre-built Ahmad Al-Sayegh prompt.
# ─────────────────────────────────────────────────────────────────────────────

# L0 deterministic responses (no LLM needed).
# "greeting" is a template, not a literal string -- see _get_l0_response().
# Found via a real end-to-end test (non-real-estate tenant): this used to be
# a hardcoded "أنا مساعدك العقاري الذكي" ("I'm your real-estate assistant")
# for every tenant regardless of actual business, contradicting the same
# fix already made for the LLM-driven tiers' persona (tenants.py's
# _generic_persona) -- that fix only covered the LLM path, not this
# deterministic one.
_L0_GREETING_TEMPLATE = "أهلاً وسهلاً! 😊 أنا مساعد {business_name} الذكي. كيف يمكنني مساعدتك اليوم؟"
_L0_GREETING_FALLBACK = "أهلاً وسهلاً! 😊 أنا مساعدك الذكي. كيف يمكنني مساعدتك اليوم؟"

_L0_RESPONSES: dict[str, str] = {
    "vcard_confirmation": "ممتاز! شكراً لحفظ رقمنا 🎉 يسعدنا خدمتك في أي وقت.",
    # Item 14: no Whisper/Vision worker exists yet (see multimodal/__init__.py
    # stub) — sent instead of letting the LLM answer a placeholder string
    # like "[audio message — media: ...]" as if it understood the content.
    "multimodal_unsupported": (
        "عذرًا، لا يمكنني حاليًا الاستماع للرسائل الصوتية أو تحليل الصور تلقائيًا. "
        "يسعدني مساعدتك إذا كتبت طلبك نصيًا 🙏"
    ),
    # Sent when the LLM call fails twice in a row (see process_message) —
    # never leave the customer with total silence just because the model
    # provider had a bad moment.
    "llm_unavailable_fallback": (
        "عذرًا، حصل تأخير بسيط في الرد. سيتواصل معك فريقنا في أقرب وقت 🙏"
    ),
}


def sales_lang_en(text: str | None) -> bool:
    from src.sales import lang

    return lang.is_english(text)


_VCARD_AWAITING = {"STATE_VCARD_SENT", "STATE_AWAITING_VALIDATION", "STATE_REMINDER_1", "STATE_REMINDER_2"}


def _vcard_thanks_applies(decision: "RoutingDecision") -> bool:
    """The «شكراً لحفظ رقمنا» template is only right when we actually asked the customer to save our contact card and he has not confirmed yet."""
    state = (decision.session_state or {}).get("vcard_state") or getattr(decision.event, "vcard_state", None)
    return str(getattr(state, "value", state) or "") in _VCARD_AWAITING


async def _office_allows_voice(tenant_id: uuid.UUID) -> bool:
    """Voice-note replies are an explicit opt-in of the OFFICE (settings -> AI behaviour). Default off: a customer who typed gets text, never a «🎙 رسالة صوتية»."""
    try:
        from src.shared.services import tenant_prefs

        prefs = await tenant_prefs.get_prefs(tenant_id)
        return bool((prefs.get("ai_behavior") or {}).get("voice_replies_enabled"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("voice_prefs_unavailable", error=type(exc).__name__)
        return False


# ── Sprint 14: Voice-note trigger decision ────────────────────────────────────

def _should_use_voice_note(decision: "RoutingDecision", ai_text: str) -> bool:
    """
    Decide whether to synthesise a voice-note reply for this conversation turn.

    Returns True if ANY of the following conditions are met:

    1. **VIP customer** — session_state.is_vip is True.
       VIP clients receive premium personalised voice responses.

    2. **L3 routing tier** — deep RAG + premium model used.
       L3 implies complex consultation; voice makes the reply feel more personal.

    3. **Voice keyword** — the customer's own message contains a voice-request
       keyword from settings.tts_voice_trigger_keywords (e.g. "رسالة صوتية").

    Args:
        decision  — The routing decision carrying session state and tier info.
        ai_text   — The generated AI response text (reserved for future
                    length-based heuristics, e.g. skip TTS for very short text).
    """
    session = decision.session_state or {}
    event = decision.event

    # Condition 1: VIP customer
    if session.get("is_vip"):
        return True

    # Condition 2: Premium L3 tier
    if decision.target_tier == RoutingTier.L3_MASTER:
        return True

    # Condition 3: Customer explicitly asked for a voice note
    customer_text = (event.text_content or "").lower()
    voice_keywords = [
        kw.strip().lower()
        for kw in settings.tts_voice_trigger_keywords.split(",")
        if kw.strip()
    ]
    if any(kw in customer_text for kw in voice_keywords):
        return True

    return False


# ══════════════════════════════════════════════════════════════════════════════
# Outbound Message Model — published to messages.outgoing.v1
# ══════════════════════════════════════════════════════════════════════════════

# Re-exported for existing worker imports.
from src.shared.events.outbound import OutboundMessage


# ══════════════════════════════════════════════════════════════════════════════
# LLMInvokerWorker
# ══════════════════════════════════════════════════════════════════════════════

class LLMInvokerWorker(BaseKafkaConsumer):
    """
    Consumes RoutingDecision from llm.routing.v1 and invokes Gemini.

    Inherits from BaseKafkaConsumer:
      - Manual offset commits
      - Retry with exponential backoff
      - DLQ routing on persistent failure
      - Redis idempotency guard

    Concurrency: runs as a single asyncio coroutine per process.
    Scale horizontally by deploying multiple replicas (K8s HPA).
    All replicas share the same consumer group → Kafka partitions distribute load.
    """

    def __init__(self) -> None:
        super().__init__(
            topics=[settings.kafka_topic_llm_routing],
            group_id=settings.kafka_consumer_group_ai_workers,
            max_retries=3,
            retry_backoff_ms=1000,  # LLM errors may be transient (rate limits)
            batch_size=5,            # Small batch — LLM calls are slow
        )
        self._outbound_producer = KafkaProducerManager()
        self._analytics_producer = KafkaProducerManager()
        self._replied_events: set = set()          # event ids that got a real reply (bounded below) — the contact card only ever follows a reply

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    async def on_startup(self) -> None:
        await redis_mgr.start()
        await self._outbound_producer.start()
        await self._analytics_producer.start()
        gemini_client.configure()
        # RAG pipeline (embedder + Qdrant). Always enabled — a real embedding
        # provider is always available: OpenAI when a real key is configured,
        # otherwise the local fastembed model (no API key, no network
        # dependency beyond a one-time model download). See embedder.py.
        self._rag_enabled = True
        rag_retriever.configure()
        logger.info("rag_enabled", embedding_provider=settings.embedding_provider)
        from src.shared.qdrant_client.client import qdrant_mgr
        await qdrant_mgr.start()
        logger.info(
            "llm_invoker_worker_ready",
            input_topic=settings.kafka_topic_llm_routing,
            output_topic=settings.kafka_topic_messages_outgoing,
        )

    async def on_shutdown(self) -> None:
        await gemini_client.close()
        await self._outbound_producer.stop()
        await self._analytics_producer.stop()
        from src.shared.qdrant_client.client import qdrant_mgr
        await qdrant_mgr.stop()
        await redis_mgr.stop()
        logger.info("llm_invoker_worker_shutdown")

    # ── Core processing ───────────────────────────────────────────────────────

    async def process_message(self, record: ConsumerRecord) -> None:
        """Answer the customer; then, only if the office opted in, send the contact card as a separate message AFTER the real reply."""
        await self._process_message(record)
        await self._maybe_send_contact_card(record)

    async def _maybe_send_contact_card(self, record: ConsumerRecord) -> None:
        try:
            raw = record.value.decode("utf-8") if isinstance(record.value, bytes) else record.value
            decision = RoutingDecision.model_validate_json(raw)
            event = decision.event
            if event.event_id not in self._replied_events:                        # nothing was sent to this customer for this message: no card either
                return
            self._replied_events.discard(event.event_id)
            if not (settings.feature_vcard_gatekeeper and str(event.channel) == "whatsapp"):
                return
            state = (decision.session_state or {}).get("vcard_state") or getattr(event, "vcard_state", None)
            if str(getattr(state, "value", state) or "STATE_NEW") != "STATE_NEW":
                return                                                              # already sent once: never repeat it
            from src.shared.services import tenant_prefs

            prefs = await tenant_prefs.get_prefs(decision.tenant_id)
            if not (prefs.get("ai_behavior") or {}).get("contact_card_enabled"):
                return
            card = decision.model_copy(update={"target_tier": RoutingTier.VCARD_GATEKEEPER, "route_reason": "contact_card_after_reply", "skip_llm": True})
            await self._outbound_producer.publish(topic=settings.kafka_topic_vcard_gatekeeper, event=card,
                                                  key=RoutingDecision.kafka_key(decision.tenant_id, event.platform_user_id),
                                                  headers={"tenant_id": str(decision.tenant_id), "channel": str(event.channel), "tier": "VCARD"})
        except Exception as exc:  # noqa: BLE001 — the card is a courtesy: never fail (or retry) the customer's message because of it
            logger.warning("contact_card_after_reply_failed", error=type(exc).__name__)

    async def _process_message(self, record: ConsumerRecord) -> None:
        """
        Process a single RoutingDecision from Kafka.

        Steps:
          1. Deserialize RoutingDecision
          2. Handle L0 / HUMAN / VAULT tiers without LLM
          3. Fetch conversation history from Redis
          4. Build system prompt (tenant persona)
          5. Inject RAG context if L2 (Sprint 7: Qdrant)
          6. Call Gemini with retry
          7. Publish OutboundMessage to messages.outgoing.v1
          8. Append AI response to Redis history
          9. Publish analytics event
        """
        start_ns = asyncio.get_event_loop().time()

        # ── 1. Deserialize RoutingDecision ────────────────────────────────────
        raw = record.value
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")

        try:
            decision = RoutingDecision.model_validate_json(raw)
        except Exception as exc:
            raise ValueError(f"Cannot deserialize RoutingDecision: {exc}") from exc

        event = decision.event
        tenant_id = decision.tenant_id
        customer_phone = event.customer_phone or event.platform_user_id
        tier = decision.target_tier

        # ── 1b. Subscription gate: a suspended / expired tenant's bot stays silent (messages still land in the inbox) ──
        from src.shared.services.billing import entitlements

        bot_ok, block_reason = await entitlements.bot_allowed(tenant_id)
        if not bot_ok:
            logger.info("llm_invoker_skipped_subscription_blocked", tenant_id=str(tenant_id), reason=block_reason)
            return

        from src.shared.services import readiness

        if not await readiness.bot_is_live(tenant_id):          # only when GO_LIVE_GATE_ENABLED: the office never activated its bot on the readiness page
            logger.info("llm_invoker_skipped_not_activated", tenant_id=str(tenant_id))
            return

        if decision.conversation_id:
            state = await load_conversation_state(tenant_id, decision.conversation_id)
            if state["is_human_active"] or state["is_processing_restricted"]:
                return
            # Fencing token for outbound_dispatcher's pre-send check (see
            # migration 0017_conv_ai_reply_epoch): a live read, captured now
            # so a later takeover-then-return-to-AI cycle still gets caught
            # even after `status` itself has reverted to AI_ACTIVE.
            decision.ai_reply_epoch = state["ai_reply_epoch"]

        log = logger.bind(
            event_id=str(event.event_id),
            tenant_id=str(tenant_id),
            tier=tier,
        )

        # ── 1c-pre. Consultation pack (signature plan + Ahmed persona). While it is on the assistant never writes a free answer: it replaces sales closing and RAG.
        canned = tier == RoutingTier.L0_SEMANTIC_CACHE and "vcard" not in (decision.route_reason or "").lower() and not settings.feature_sales_closing
        pack = None if canned else await consultation_service.load_pack(tenant_id)      # a canned greeting needs no database

        # ── 1c. Sales closing (OFF unless FEATURE_SALES_CLOSING and the tenant's Settings → Sales switch) ──────────────
        # Deterministic guards run first and never reach the model: opt-out, prompt-injection, other customers' data, complaints, price negotiation,
        # the viewing-booking dialogue. Otherwise the qualification + matching listings + hard rules are appended to the system prompt below.
        sales_addendum: str | None = None
        sales_match = None
        sales_has_ap, sales_requested, sales_service_mode, sales_english = False, None, "", False
        sales_show_ad = False
        sales_followups = False
        if pack is None and settings.feature_sales_closing and tier != RoutingTier.HUMAN_ESCALATION:
            from src.sales import hook as sales_hook

            sres = await sales_hook.before_llm(decision, qualify=tier != RoutingTier.L0_SEMANTIC_CACHE)
            if sres.duplicate:                  # the same inbound message was already answered: no second reply, no canned template, no second pass through any rule
                log.info("llm_invoker_duplicate_message_skipped")
                return
            if sres.reply:
                await self._publish_outbound(decision=decision, text=sres.reply, llm_response=None, latency_ms=0)
                await sales_hook.mark_replied(decision)
                if sres.handoff_reason and decision.conversation_id:
                    await self._handoff_to_human(decision, sres.handoff_reason, log, send_text=False)
                elif sres.event in ("booking_offer", "booking_clarify"):
                    asyncio.create_task(sales_hook.after_reply(decision))
                log.info("llm_invoker_sales_fixed_reply", sales_event=sres.event, handoff=sres.handoff_reason)       # NOT event=: structlog reserves that name (TypeError after the reply was sent)
                return
            sales_addendum = sres.system_addendum
            sales_match, sales_show_ad, sales_has_ap, sales_requested = sres.match, sres.show_ad_number, sres.has_appointment, sres.requested
            sales_service_mode = sres.service_mode
            sales_english = sres.english
            if sres.failed:                    # the hook failed twice: never fall back to "model + semantic retrieval alone" — the model is told the inventory is unavailable
                log.error("llm_invoker_sales_hook_failed_safe_context")
                sales_addendum = sales_hook.INVENTORY_UNAVAILABLE_ADDENDUM
            sales_followups = True

        # ── 2. Non-LLM fast paths ─────────────────────────────────────────────
        if tier == RoutingTier.HUMAN_ESCALATION or (decision.skip_llm and tier != RoutingTier.L0_SEMANTIC_CACHE):
            log.info("llm_invoker_skipped_human_route", reason=decision.route_reason)
            # Human routing — do NOT call LLM. The conversation is handed to a person per the tenant's handoff
            # preferences (status -> ESCALATED, round-robin assignment, handoff / out-of-hours message). Previously
            # this was a bare `return`: the conversation stayed AI_ACTIVE and the customer got no reply at all.
            if decision.target_tier == RoutingTier.HUMAN_ESCALATION and decision.conversation_id:
                if pack is not None:                  # the employee still gets the case so far
                    case = await consultation_service.load_case(tenant_id, decision.conversation_id) or {"client": [event.text_content or ""]}
                    await self._consultation_handoff(decision, flow.package_of(case, "unsettled"))
                    return
                fallback = None
                if (decision.route_reason or "").startswith("media:handoff"):
                    from src.shared.services.media import replies as media_replies

                    fallback = media_replies.HANDOFF        # the office's own handoff message wins (perform_handoff); this is only the fallback
                if (decision.route_reason or "").startswith("tenant_handoff_keyword"):
                    from src.sales import intents

                    fallback = intents.REPLIES_AR["human_request"]          # the customer ASKED for a person: he always gets an answer, even if the office configured no handoff message
                await self._handoff_to_human(decision, decision.route_reason or "", log, fallback_text=fallback)
            return

        if tier == RoutingTier.L0_SEMANTIC_CACHE and "vcard" in (decision.route_reason or "").lower() and not _vcard_thanks_applies(decision):
            tier = RoutingTier.L1_TRIAGE        # «تم»/«ok» when no contact-card prompt is pending is an ordinary message (e.g. after a viewing was booked): never the "thanks for saving our number" template

        if tier == RoutingTier.L0_SEMANTIC_CACHE:
            # Deterministic response — no LLM, instant reply
            response_text = await self._get_l0_response(decision)
            await self._publish_outbound(
                decision=decision,
                text=response_text,
                llm_response=None,
                latency_ms=0,
            )
            log.info("llm_invoker_l0_response_sent", chars=len(response_text))
            return

        # ── 2b. Item 14: explicit v1 decision — no STT/vision pipeline exists ──
        # Whisper/vision workers were never built (multimodal/__init__.py is a
        # stub; nothing consumes multimodal.audio.v1 / multimodal.vision.v1).
        # Without this guard, a captionless audio/image/video message would
        # fall through to _build_current_message()'s "[audio message — media:
        # ...]" placeholder and the LLM would generate a confident-sounding
        # reply to content it never actually saw. Fail visibly to the
        # customer instead, gated by the same feature flags a future real
        # implementation would flip on.
        if not event.text_content and event.message_type in (
            MessageType.AUDIO, MessageType.IMAGE, MessageType.VIDEO,
        ) and not (pack is not None and event.message_type == MessageType.IMAGE):      # in a consultation a photo is evidence to collect, not something to "read"
            flag_enabled = (
                settings.feature_multimodal_voice
                if event.message_type == MessageType.AUDIO
                else settings.feature_multimodal_vision
            )
            if not flag_enabled:
                await self._publish_outbound(
                    decision=decision,
                    text=_L0_RESPONSES["multimodal_unsupported"],
                    llm_response=None,
                    latency_ms=0,
                )
                log.info("llm_invoker_multimodal_unsupported_fallback", message_type=str(event.message_type))
                return

        # ── 2c. Hard AI-reply cap (P10-B): plan quota → top-up credits → stop, decided atomically BEFORE the LLM is called ──
        from src.shared.services.billing import credits, llm_cost

        quota_snap = await entitlements.snapshot(tenant_id)
        quota = await credits.reserve(tenant_id, quota_snap)
        if not quota.allowed:
            await self._on_quota_exhausted(decision, quota_snap, log)
            return
        if tier == RoutingTier.L3_MASTER and not await credits.l3_allowed(tenant_id):
            log.info("llm_invoker_l3_share_cap_downgrade")
            tier = RoutingTier.L2_RAG                # the most expensive tier is capped at a share of the tenant's replies

        if pack is not None:
            await self._consult(decision, pack, quota, log)
            return

        # ── 3. Fetch conversation history from Redis ──────────────────────────
        conversation_id = decision.conversation_id
        history: list[dict[str, Any]] = []
        if conversation_id:
            history = await redis_mgr.get_conversation_history(
                tenant_id, conversation_id, last_n=settings.llm_history_max_messages
            )

        # Ensure current customer message is the last in history for Gemini
        current_message = self._build_current_message(event)
        gemini_messages = self._history_to_gemini_format(history) + [current_message]

        # ── 4. Build system prompt ────────────────────────────────────────────
        # Real bug fixed here (P0 persona-regression investigation): this used
        # to call ONLY _build_persona(tenant_context), where tenant_context
        # came from Redis session_state["business_name"] — a key nothing in
        # the entire pipeline ever writes (confirmed by a full-repo grep), so
        # that branch was permanently dead and EVERY tenant's real message
        # fell back to DEFAULT_SYSTEM_PROMPT, the hardcoded "Ahmad Al-Sayegh,
        # Elite Properties" real-estate persona — regardless of their real,
        # correctly-onboarded Tenant.ai_system_prompt/CompanyProfile, which
        # this code path never read at all. Not a cache/race/cross-tenant
        # leak: a 100%-reproducible, always-on structural gap that affected
        # every tenant equally. ai_engine/llm_orchestrator.py already had the
        # correct pattern (tenant.ai_system_prompt + get_company_context) —
        # this now uses the same real per-tenant DB-backed persona.
        tenant_context = await self._get_tenant_context(tenant_id, decision.session_state)
        real_persona = await get_tenant_persona(tenant_id)
        base_prompt = real_persona.strip() if real_persona and real_persona.strip() else self._generic_assistant_prompt(tenant_context)
        company_block = await get_company_context(tenant_id)
        office_context = compose_system_prompt(base_prompt, company_block)
        if sales_addendum:
            office_context = f"{office_context}\n\n{sales_addendum}"
        # Three layers in a fixed order: system rules -> bot persona (style only, only on a plan that includes it) -> the office's own context. See ai_engine/prompt_layers.py.
        system_prompt = await self._layered_prompt(tenant_id, office_context, event)

        # ── 5. RAG context injection (L2) ────────────────────────────────────
        rag_context: str | None = None
        if tier == RoutingTier.L2_RAG and getattr(self, "_rag_enabled", False):
            user_text = event.text_content or ""
            if event.location_latitude:
                user_text = (
                    f"{user_text} الموقع: {event.location_latitude}, "
                    f"{event.location_longitude}"
                ).strip()

            # Derive intent hint from route_reason for knowledge topic filter
            intent_hint: str | None = None
            route_reason = decision.route_reason.lower()
            if "deed" in route_reason or "صك" in route_reason:
                intent_hint = "rega_regulations"
            elif "location" in route_reason or "neighborhood" in route_reason:
                intent_hint = "neighborhoods"

            if user_text:
                try:
                    rag_context = await asyncio.wait_for(rag_retriever.get_rag_context(
                        tenant_id=str(tenant_id),
                        user_message=user_text,
                        include_shared_knowledge=True,
                        intent_hint=intent_hint,
                        include_properties=sales_addendum is None,      # a sales tenant's property list comes ONLY from the deterministic database match (type + budget + district + rooms), never from semantic retrieval
                        priority_listings=sales_match.listings if sales_match is not None else None,   # …and that match is the FIRST thing in the retrieval context
                    ), timeout=8.0)
                except Exception as exc:  # noqa: BLE001  — retrieval failing or timing out is NOT "no property": the answer never depends on it (the inventory comes from the database match)
                    log.warning("rag_retrieval_failed_continuing_without", error=type(exc).__name__)
                    rag_context = None

            if rag_context and len(rag_context) > settings.llm_rag_max_chars:
                rag_context = rag_context[: settings.llm_rag_max_chars]          # bound the prompt (and the bill)
            log.info(
                "rag_context_injected" if rag_context else "rag_context_empty",
                chars=len(rag_context) if rag_context else 0,
                tier=tier,
            )

        # ── 6. Call Gemini, with one immediate retry before giving up ──────────
        # Previously: a timeout silently escalated to human with no message to
        # the customer, and any other exception was re-raised for Kafka's
        # redelivery/DLQ machinery — also customer-silent, and (per a real
        # live-test finding) indistinguishable from the bot just not working.
        # One retry absorbs a transient blip; if that also fails, the customer
        # gets a real natural-language reply instead of nothing, and the
        # conversation is still escalated so a human follows up.
        from src.shared.services import llm_resilience

        # primary (behind a circuit breaker, 2 attempts) -> optional second provider -> None (canned reply + handoff below)
        llm_response, last_exc = await llm_resilience.generate(
            gemini_client.generate_response, messages=gemini_messages, tier=tier, system_prompt=system_prompt,
            tenant_context=tenant_context, rag_context=rag_context)

        if llm_response is None and sales_match is not None and sales_match.listings:
            # The model failed (timeout, rate limit, outage) but the deterministic database match has the answer: send THAT — the customer gets his properties, not an apology.
            from src.sales import matcher as sales_matcher

            await credits.release(tenant_id, quota)
            log.warning("llm_invoker_model_failed_answering_from_inventory", error=str(last_exc)[:200] if last_exc else None)
            await self._publish_outbound(decision=decision, text=sales_matcher.render_reply(sales_match, show_ad_number=sales_show_ad, lang="en" if sales_lang_en(event.text_content) else "ar"), llm_response=None,
                                         latency_ms=int((asyncio.get_event_loop().time() - start_ns) * 1000))
            return

        if llm_response is None:
            await credits.release(tenant_id, quota)             # no AI answer was produced → no quota spent
            log.error("llm_invoker_fallback_after_retry", tier=tier, error=str(last_exc)[:200] if last_exc else None)
            await self._publish_outbound(
                decision=decision,
                text=_L0_RESPONSES["llm_unavailable_fallback"],
                llm_response=None,
                latency_ms=int((asyncio.get_event_loop().time() - start_ns) * 1000),
            )
            # every provider failed: the canned reply above told the customer someone will follow up; make that true (assign + notify staff)
            try:
                from src.shared.services.handoff import perform_handoff

                await perform_handoff(decision.tenant_id, decision.conversation_id, reason="llm_unavailable", required=True)
            except Exception as exc:  # noqa: BLE001
                log.warning("llm_unavailable_handoff_failed", error=type(exc).__name__)
                await self._publish_escalation_event(decision)
            return

        # Handle safety block
        if llm_response.was_blocked:
            log.warning("llm_invoker_response_blocked_by_safety")
            llm_response.text = (
                "أعتذر، لا يمكنني الإجابة على هذا الاستفسار بشكل مباشر. "
                "يرجى التواصل مع فريقنا للمساعدة. 🤝"
            )

        handoff_after_reply: str | None = None
        # ── 6b. Output guard (sales-closing tenants): never send an invented price / listing number / discount promise / stray phone number / prompt leak ──
        if sales_addendum is not None and not llm_response.was_blocked:
            from src.sales import output_guard

            customer_said = [event.text_content] + [str(m.get("content") or "") for m in history if m.get("role") not in ("model",) and m.get("sender_type") not in ("ai_bot", "model")]
            findings = output_guard.vet_answer(llm_response.text, context=f"{system_prompt}\n{rag_context or ''}\n{gemini_messages}", customer_texts=customer_said)
            from src.sales import matcher as sales_matcher

            from src.sales import lang as sales_lang

            customer_en = sales_lang.is_english(event.text_content) if sales_lang.has_letters(event.text_content) else sales_english   # an English customer is answered in English (rules + prompt + this check)
            L = "en" if customer_en else "ar"
            deterministic = sales_matcher.render_reply(sales_match, show_ad_number=sales_show_ad, lang=L) if sales_match is not None and sales_match.listings else ""
            if findings:
                log.warning("llm_invoker_output_guard_blocked", findings=findings)
                llm_response.text = deterministic or (sales_lang.SAFE_FALLBACK_EN if customer_en else output_guard.SAFE_FALLBACK_AR)   # the database match answers when it can
            elif deterministic and self._contradicts_inventory(llm_response.text, sales_match):
                log.warning("llm_invoker_answer_contradicts_inventory", tier=sales_match.tier)
                llm_response.text = deterministic
            else:
                # deterministic manners: no unprompted salam, no sentence repeated word for word from earlier turns of this conversation
                from src.sales import phrasing

                office_info = compose_system_prompt(base_prompt, company_block)                 # persona + company profile, WITHOUT the sales brief: what the office has actually said it offers
                claimed = phrasing.unverified_service_claims(llm_response.text, office_info)
                from src.sales import matcher as sales_matcher

                earlier = [str(m.get("content") or "") for m in history if m.get("role") == "model"]
                from src.sales import finalize as sales_finalize

                # every deterministic rule on the model's answer lives in finalize_reply (polish, English tidy-up, the fixed "nothing in that district" sentence, ad number, trailing spaces);
                # scripts/eval_bot.py --live calls the SAME function, so the evaluation sees what the customer receives
                llm_response.text, language_mismatch = sales_finalize.finalize_reply(
                    llm_response.text, customer_text=event.text_content, context=office_info, previous=earlier, districts=sales_matcher.districts_in_block(sales_addendum),
                    first_reply=not earlier, keep_ad_numbers=bool(sales_match is not None and sales_show_ad), has_appointment=sales_has_ap,
                    only_one_ok=bool(sales_match is not None and sales_match.tier == 1 and len(sales_match.listings) == 1),
                    match=sales_match, requested=sales_requested, english=customer_en)
                if language_mismatch:                                                           # the model answered an English customer in Arabic: never send that
                    log.warning("llm_invoker_reply_language_mismatch")
                    llm_response.text = deterministic or sales_lang.SAFE_FALLBACK_EN
                if claimed:
                    log.warning("llm_invoker_unverified_service_claim", services=claimed)
                    handoff_after_reply = "unverified_service"

            if sales_addendum is not None and not sales_show_ad and not sales_has_ap:
                # last line of defence, on EVERY path (model answer, safe fallback, deterministic reply): the Hai'a ad number is only for a customer who asks for it or for the viewing confirmation
                from src.sales import phrasing as _ph

                if not _ph.asks_for_ad_number(event.text_content):
                    llm_response.text = _ph.strip_ad_numbers(llm_response.text, [c.get("rega_ad_number") for c in (sales_match.listings if sales_match is not None else [])])

        total_latency_ms = int((asyncio.get_event_loop().time() - start_ns) * 1000)

        # ── 7. Publish OutboundMessage ────────────────────────────────────────
        await self._publish_outbound(
            decision=decision,
            text=llm_response.text,
            llm_response=llm_response,
            latency_ms=total_latency_ms,
        )
        if handoff_after_reply and conversation_id:                                         # the reply said an employee will confirm the service: make that true
            if sales_service_mode == "handoff_and_stop":
                await self._handoff_to_human(decision, handoff_after_reply, log, send_text=False)
            else:                                                                           # default: tell the employee, keep the assistant active
                from src.sales import hook as _hook

                await _hook.notify_service_question_for(decision, claimed or ["service"])

        # ── 7b. Real cost of this reply (idempotent on the source event; never blocks the reply) ──
        asyncio.create_task(llm_cost.record(
            tenant_id=tenant_id, event_id=event.event_id, model=llm_response.model_used, tier=str(tier),
            input_tokens=llm_response.input_tokens, output_tokens=llm_response.output_tokens, quota_source=quota.source))

        # ── 8. Append AI response to Redis conversation history ───────────────
        if conversation_id:
            await redis_mgr.append_message_to_history(
                tenant_id,
                conversation_id,
                {
                    "role": "model",
                    "content": llm_response.text,
                    "sender_type": "ai_bot",
                    "timestamp": datetime.now(tz=timezone.utc).isoformat(),
                    "message_type": "text",
                    "tokens": llm_response.output_tokens,
                    "model": llm_response.model_used,
                },
            )

        # ── 9. Analytics event (fire-and-forget) ─────────────────────────────
        asyncio.create_task(
            self._publish_analytics(decision, llm_response, total_latency_ms)
        )

        # ── 9a. Arm the automatic follow-ups (cancelled again the moment the customer writes) ──────────────────────
        if sales_followups:
            from src.sales import hook as sales_hook

            asyncio.create_task(sales_hook.after_reply(decision))

        # ── 9b. Generic explicit-profile extraction (fire-and-forget) ─────────
        # Runs for every tenant/vertical, not just real estate — see
        # shared/services/customer_profile_extractor.py. Feeds lead_scoring's
        # explicit-profile-data component. Never blocks the reply.
        if decision.customer_id and event.text_content:
            asyncio.create_task(
                self._extract_customer_profile_background(decision)
            )

        log.info(
            "llm_invoker_response_published",
            model=llm_response.model_used,
            input_tokens=llm_response.input_tokens,
            output_tokens=llm_response.output_tokens,
            latency_ms=total_latency_ms,
            truncated=llm_response.was_truncated,
        )

    # ── Helpers ───────────────────────────────────────────────────────────────

    async def _consultation_handoff(self, decision: RoutingDecision, package: dict) -> None:
        text = await consultation_service.hand_over(decision.tenant_id, decision.conversation_id, package)
        if text is None:
            return
        await redis_mgr.publish_sse(tenant_id=decision.tenant_id, event_type="conversation_update",
                                    data={"id": str(decision.conversation_id), "status": ConversationStatus.ESCALATED.value, "is_ai_active": False})
        await self._publish_outbound(decision=decision, text=text, llm_response=None, latency_ms=0)

    async def _consult(self, decision: RoutingDecision, pack, quota, log) -> None:
        """One turn of the consultation flow (shared/services/consultation). The model only classifies; the text sent is approved, fixed or guarded."""
        from src.shared.services.billing import credits, llm_cost

        event, tenant_id, conversation_id = decision.event, decision.tenant_id, decision.conversation_id
        used: list[LLMResponse] = []
        if not conversation_id:
            await credits.release(tenant_id, quota)
            return

        if event.reply_target_type in ("comment", "instagram_comment"):       # nothing about a case is ever written in public: a person takes it
            await credits.release(tenant_id, quota)
            await consultation_service.hand_over(tenant_id, conversation_id, flow.package_of({"client": [event.text_content or ""]}, "unsettled"))
            return

        async def analyze(payload: dict) -> dict:
            persona = prompt_layers.persona_layer(pack.persona_name, pack.style_guide) + "\n\n" + flow.PACK_RULES
            base = (await get_tenant_persona(tenant_id) or "").strip() or self._generic_assistant_prompt({})
            office = compose_system_prompt(base, await get_company_context(tenant_id))
            prompt = prompt_layers.compose_layers(prompt_layers.system_rules(), persona, office) + "\n\n" + flow.analysis_block(pack.replies)
            resp = await gemini_client.generate_response(messages=[{"role": "user", "parts": [json.dumps(payload, ensure_ascii=False)]}],
                                                         tier=RoutingTier.L2_RAG, system_prompt=prompt, tenant_context={}, rag_context=None)
            used.append(resp)
            if resp.was_blocked:
                raise ValueError("analysis blocked")
            return flow.parse_analysis(resp.text)

        outcome = await flow.step(await consultation_service.load_case(tenant_id, conversation_id), text=event.text_content,
                                  photo=event.media_url if event.message_type == MessageType.IMAGE else None,
                                  replies=pack.replies, analyze=analyze, persona_name=pack.persona_name)
        if used:
            asyncio.create_task(llm_cost.record(tenant_id=tenant_id, event_id=event.event_id, model=used[0].model_used, tier=str(RoutingTier.L2_RAG),
                                                input_tokens=used[0].input_tokens, output_tokens=used[0].output_tokens, quota_source=quota.source))
        else:
            await credits.release(tenant_id, quota)
        if outcome.package is not None:
            log.info("consultation_handoff", reason=outcome.package["reason"])
            await self._consultation_handoff(decision, outcome.package)
            return
        await consultation_service.save_case(tenant_id, conversation_id, outcome.case)
        if not outcome.text:
            return
        await self._publish_outbound(decision=decision, text=outcome.text, llm_response=None, latency_ms=0)
        await redis_mgr.append_message_to_history(tenant_id, conversation_id, {
            "role": "model", "content": outcome.text, "sender_type": "ai_bot", "timestamp": datetime.now(tz=timezone.utc).isoformat(), "message_type": "text"})

    async def _publish_outbound(
        self,
        *,
        decision: RoutingDecision,
        text: str,
        llm_response: LLMResponse | None,
        latency_ms: int,
    ) -> None:
        """Publish the AI response as an OutboundMessage to Kafka.

        Sprint 14: If voice-note conditions are met, call TTSClient to
        synthesise audio and attach the resulting URL to the message.
        The text transcript is always preserved for Smart Inbox display.
        """
        event = decision.event
        if len(self._replied_events) > 1000:
            self._replied_events.clear()
        self._replied_events.add(event.event_id)

        # ── Sprint 14: TTS / Voice Note synthesis ─────────────────────────────
        final_message_type = "text"
        final_media_url: str | None = None

        if settings.feature_voice_notes_enabled and llm_response is not None and not tts_client.is_mock and await _office_allows_voice(decision.tenant_id):
            if _should_use_voice_note(decision, text):
                try:
                    audio_url = await asyncio.wait_for(
                        tts_client.synthesize(
                            text,
                            tenant_id=str(decision.tenant_id),
                        ),
                        timeout=10.0,   # Hard cap — never block Kafka pipeline > 10s
                    )
                    final_message_type = "audio"
                    final_media_url = audio_url
                    logger.info(
                        "tts_voice_note_generated",
                        tenant_id=str(decision.tenant_id),
                        tier=decision.target_tier,
                        mock=tts_client.is_mock,
                        audio_url=audio_url,
                    )
                except (asyncio.TimeoutError, TTSGenerationError, Exception) as exc:
                    # Graceful fallback: send as plain text — never drop the message
                    logger.warning(
                        "tts_synthesis_failed_falling_back_to_text",
                        error=str(exc),
                        exc_type=type(exc).__name__,
                        tenant_id=str(decision.tenant_id),
                    )

        outbound = OutboundMessage(
            tenant_id=decision.tenant_id,
            conversation_id=decision.conversation_id,
            customer_phone=event.customer_phone or event.platform_user_id,
            channel=str(event.channel),
            platform_conversation_id=event.platform_conversation_id,
            reply_target_type=event.reply_target_type,
            ai_reply_epoch=decision.ai_reply_epoch,
            text=text,
            message_type=final_message_type,
            media_url=final_media_url,
            source_event_id=event.event_id,
            routing_tier_used=decision.target_tier,
            model_used=llm_response.model_used if llm_response else "L0_deterministic",
            input_tokens=llm_response.input_tokens if llm_response else 0,
            output_tokens=llm_response.output_tokens if llm_response else 0,
            latency_ms=latency_ms,
        )

        await self._outbound_producer.publish(
            topic=settings.kafka_topic_messages_outgoing,
            event=outbound,
            key=OutboundMessage.kafka_key(decision.tenant_id, outbound.customer_phone),
            headers={
                "tenant_id": str(decision.tenant_id),
                "channel": str(event.channel),
                "tier": decision.target_tier,
                "message_type": final_message_type,   # Sprint 14: propagate to dispatcher
            },
        )

    async def _handoff_to_human(self, decision: RoutingDecision, reason: str, log, *, send_text: bool = True, fallback_text: str | None = None) -> None:
        """Escalate per the tenant's handoff preferences (status, assignment, handoff / out-of-hours message to the customer)."""
        if not decision.conversation_id:
            return
        try:
            from src.shared.services.handoff import perform_handoff

            result = await perform_handoff(decision.tenant_id, decision.conversation_id, reason=reason, required=reason.startswith("media:handoff"))      # a customer whose voice notes failed twice MUST reach a person, whatever the auto-escalate setting
            if result.applied:
                await redis_mgr.publish_sse(
                    tenant_id=decision.tenant_id, event_type="conversation_update",
                    data={"id": str(decision.conversation_id), "status": ConversationStatus.ESCALATED.value, "is_ai_active": False,
                          "assigned_agent_id": str(result.agent_id) if result.agent_id else None})
                text = result.text or fallback_text
                if text and send_text:
                    await self._publish_outbound(decision=decision, text=text, llm_response=None, latency_ms=0)
        except Exception as exc:  # noqa: BLE001 - a handoff problem must not poison the Kafka message
            log.error("llm_invoker_handoff_failed", error=str(exc)[:200])

    async def _on_quota_exhausted(self, decision: RoutingDecision, snap: dict, log) -> None:
        """Plan quota and top-up credits are spent: no LLM call. Alert the owner once a month, optionally auto-recharge, then hand the
        conversation to a person (default) or stay silent — the tenant's choice (`quota_exhausted_action`)."""
        from src.shared.services.billing import credits

        tenant_id = decision.tenant_id
        log.warning("llm_invoker_quota_exhausted", action=snap.get("quota_action"))
        try:
            if await credits.exhausted_alert_once(tenant_id):
                from src.shared.db.session import get_system_session
                from src.shared.services.notifications import notify_safe

                async with get_system_session() as ns:
                    await notify_safe(ns, tenant_id, "usage_threshold", "نفدت ردود الذكاء الاصطناعي",
                                      "استهلكت حصة باقتك الشهرية ورصيد الردود الإضافية، فلن يردّ المساعد الذكي حتى التجديد أو شراء باقة ردود إضافية.",
                                      "/settings#billing", dedupe_key=f"quota_exhausted:{credits.usage.period_of()}")
                if snap.get("auto_topup"):
                    from src.shared.services.billing import service

                    asyncio.create_task(service.auto_topup(tenant_id))
        except Exception as exc:  # noqa: BLE001
            log.warning("llm_invoker_quota_alert_failed", error=type(exc).__name__)
        if snap.get("quota_action") != "stop":
            await self._handoff_to_human(decision, "ai_quota_exhausted", log)

    async def _publish_escalation_event(self, decision: RoutingDecision) -> None:
        """Persist human escalation when LLM times out, then notify the inbox."""
        if not decision.conversation_id:
            raise ValueError("Cannot escalate without a persisted conversation")
        async with get_tenant_session(decision.tenant_id) as session:
            result = await session.execute(
                update(Conversation).where(
                    Conversation.conversation_id == decision.conversation_id,
                    Conversation.status == ConversationStatus.AI_ACTIVE,
                ).values(status=ConversationStatus.ESCALATED)
            )
            changed = result.rowcount
        # A human takeover or closure while the model ran must be preserved.
        if not changed:
            return
        await redis_mgr.publish_sse(
            tenant_id=decision.tenant_id,
            event_type="conversation_update",
            data={
                "id": str(decision.conversation_id),
                "status": ConversationStatus.ESCALATED.value,
                "is_ai_active": False,
            },
        )

    async def _publish_analytics(
        self,
        decision: RoutingDecision,
        llm_response: LLMResponse,
        latency_ms: int,
    ) -> None:
        """Publish an analytics event for ClickHouse ingestion."""
        from pydantic import BaseModel as _BM

        class _AnalyticsEvent(_BM):
            event_type: str = "llm_invocation"
            tenant_id: str
            tier: str
            model: str
            input_tokens: int
            output_tokens: int
            latency_ms: int
            channel: str
            ts: str

        evt = _AnalyticsEvent(
            tenant_id=str(decision.tenant_id),
            tier=decision.target_tier,
            model=llm_response.model_used,
            input_tokens=llm_response.input_tokens,
            output_tokens=llm_response.output_tokens,
            latency_ms=latency_ms,
            channel=str(decision.event.channel),
            ts=datetime.now(tz=timezone.utc).isoformat(),
        )
        try:
            await self._analytics_producer.publish(
                topic=settings.kafka_topic_analytics_events,
                event=evt,
            )
        except Exception as exc:
            logger.warning("analytics_publish_failed", error=str(exc))

    async def _extract_customer_profile_background(
        self, decision: RoutingDecision
    ) -> None:
        """Fire-and-forget: extract generic buying signals onto Customer.extracted_profile.

        Pulls the customer's own recent messages from real Postgres rather
        than the Redis conversation-history cache — that cache is only ever
        written with the AI's own replies (see append_message_to_history's
        one call site), never the customer's inbound text, so it would
        always be empty here.

        Never raises into the caller — a failure here must not affect the
        real reply that already went out.
        """
        from sqlalchemy import select
        from src.shared.db.models import Message
        from src.shared.services.customer_profile_extractor import extract_and_persist_customer_profile

        try:
            async with get_tenant_session(decision.tenant_id) as session:
                customer_texts: list[str] = []
                if decision.conversation_id:
                    rows = (
                        await session.execute(
                            select(Message.text_content)
                            .where(
                                Message.conversation_id == decision.conversation_id,
                                Message.conversation_id.in_(select(Conversation.conversation_id).where(Conversation.tenant_id == decision.tenant_id)),
                                Message.sender_type == "customer",
                                Message.text_content.is_not(None),
                            )
                            .order_by(Message.created_at.desc())
                            .limit(8)
                        )
                    ).scalars().all()
                    customer_texts = list(reversed(rows))
                if not customer_texts and decision.event.text_content:
                    customer_texts = [decision.event.text_content]

                merged = await extract_and_persist_customer_profile(
                    session=session,
                    customer_id=decision.customer_id,
                    customer_texts=customer_texts,
                )
            logger.info(
                "customer_profile_extraction_updated",
                tenant_id=str(decision.tenant_id),
                customer_id=str(decision.customer_id),
                has_budget=merged.get("budget_min") is not None or merged.get("budget_max") is not None,
                has_location=merged.get("location") is not None,
                has_need=merged.get("stated_need") is not None,
                urgency=merged.get("urgency"),
            )
        except Exception as exc:
            logger.warning("customer_profile_extraction_background_failed", error=str(exc))

    @staticmethod
    def _contradicts_inventory(text: str, match) -> bool:
        """The answer must agree with the deterministic match: no «غير متوفرة» when the exact property was found (tier 1), and no price that is not one of the matched listings'
        (a villa at 2,400,000 for an apartment under 1,000,000)."""
        import re as _re

        from src.sales import matcher as sales_matcher, phrasing

        if match.tier in (1, 5) and sales_matcher.says_unavailable(text):          # tier 5 = the cheapest of the asked type, above the budget: «no villa matching your criteria» would be false
            return True
        allowed = sales_matcher.allowed_prices(match)
        for m in _re.finditer(r"(\d[\d,.]*)\s*(?:ريال|ر\.?\s?س|sar|riyal)", (text or "").translate(phrasing._AR_DIGITS), _re.I):
            digits = _re.sub(r"[^\d]", "", m.group(1))
            if len(digits) >= 5 and int(digits) not in allowed:          # an amount in riyals that is not one of the matched listings' prices (ad numbers / phone numbers are not amounts)
                return True
        return False

    @staticmethod
    async def _get_l0_response(decision: RoutingDecision) -> str:
        """Return the pre-configured L0 deterministic response, tenant-aware."""
        from src.shared.services.media import replies as media_replies

        media_text = media_replies.text_for_route_reason(decision.route_reason)
        if media_text:                                  # a voice note / image the bot could not use: fixed polite text, never a greeting
            return media_text
        if "vcard" in decision.route_reason.lower():
            return _L0_RESPONSES["vcard_confirmation"]

        from src.ai_engine.company_context import get_tenant_business_name  # noqa: PLC0415

        business_name = await get_tenant_business_name(decision.tenant_id)
        if business_name:
            return _L0_GREETING_TEMPLATE.format(business_name=business_name)
        return _L0_GREETING_FALLBACK

    @staticmethod
    def _build_current_message(event: Any) -> dict[str, Any]:
        """Build the Gemini-format dict for the current customer message."""
        if event.text_content:
            content = event.text_content
        elif event.media_url:
            content = f"[{event.message_type} message — media: {event.media_url}]"
        elif event.location_latitude:
            content = f"[Location: {event.location_latitude}, {event.location_longitude}]"
        elif event.interactive_payload:
            payload = event.interactive_payload
            content = payload.get("title") or payload.get("body") or "[Interactive]"
        else:
            content = "[رسالة غير نصية]"

        return {"role": "user", "parts": [content]}

    @staticmethod
    def _history_to_gemini_format(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Convert Redis history entries to Gemini message format."""
        result = []
        for msg in history:
            role = "model" if msg.get("sender_type") in ("ai_bot", "model") else "user"
            content = msg.get("content", "")
            if content:
                result.append({"role": role, "parts": [content]})
        return result

    async def _get_tenant_context(
        self,
        tenant_id: uuid.UUID,
        session_state: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """
        Build the tenant context dict injected into the system prompt.

        Fast path: session_state already contains tenant metadata.
        Cold path: query DB (Sprint 7 — for now return minimal context).
        """
        if session_state and session_state.get("business_name"):
            return {
                "business_name": session_state.get("business_name"),
                "city": session_state.get("city"),
                "fal_license_number": session_state.get("fal_license_number"),
                "agent_name": session_state.get("agent_name"),
            }
        # Fallback: minimal context (will be enriched in Sprint 7 with DB lookup)
        return {"tenant_id": str(tenant_id)}

    @staticmethod
    def _generic_assistant_prompt(tenant_context: dict[str, Any]) -> str:
        """The office's own prompt is empty: a neutral assistant for THIS office. (It used to fall back to the hard-coded "Ahmed Al-Sayegh, Elite Properties" prompt,
        i.e. every office without a prompt answered as another person's company.)"""
        name = (tenant_context or {}).get("business_name")
        who = f"مساعد {name} الذكي" if name else "المساعد الذكي لهذا المكتب"
        return (f"أنت {who}. تتحدث بأسلوب مهني ودافئ وموجز مناسب لرسائل واتساب (فقرات قصيرة، رمز تعبيري واحد على الأكثر)، وتردّ بلغة العميل. "
                "تساعده في استفساراته عن خدمات المكتب وعقاراته من المعلومات المتاحة لك فقط.")

    async def _layered_prompt(self, tenant_id: uuid.UUID, office_context: str, event: Any) -> str:
        """system rules -> persona (only if the plan includes it and it is usable now) -> office context. Never raises: a persona lookup problem means the standard style."""
        persona_text: str | None = None
        try:
            from src.shared.db.session import get_tenant_session
            from src.shared.services import personas as persona_service

            async with get_tenant_session(tenant_id) as session:
                persona = await persona_service.effective_persona(session, tenant_id)
                if persona is not None:
                    persona_text = prompt_layers.persona_layer(persona.display_name, persona.style_guide, persona.few_shot_examples)
                    if getattr(persona, "key", None) == PERSONA_KEY:
                        persona_text = f"{persona_text}\n\n{flow.PACK_RULES}"
        except Exception as exc:  # noqa: BLE001
            logger.warning("persona_lookup_failed", error=type(exc).__name__)
        is_comment = getattr(event, "reply_target_type", None) in ("comment", "instagram_comment", "comment_private")
        allow_price = False
        if is_comment:
            try:
                from src.shared.services import tenant_prefs

                pref = tenant_prefs.with_defaults("social_comments", (await tenant_prefs.get_prefs(tenant_id)).get("social_comments"))
                allow_price = bool(pref.get("allow_price_in_private"))
            except Exception:  # noqa: BLE001
                allow_price = False
        rules = prompt_layers.system_rules(comment_reply=is_comment, allow_price_in_private=allow_price)
        return prompt_layers.compose_layers(rules, persona_text, office_context)

    @staticmethod
    def _build_persona(tenant_context: dict[str, Any]) -> str:
        """
        Build the Ahmad Al-Sayegh system prompt from tenant context.

        Sprint 15: Delegates fully to persona.get_system_prompt() which
        assembles the 6-section structured prompt:
            Identity → Tenant slot → Tone → Capabilities →
            Guardrails → Escape patterns → Format contract

        The resulting string is injected as Gemini's system_instruction
        via GenerateContentConfig — the highest-priority instruction channel
        in the google-genai SDK.

        Falls back to DEFAULT_SYSTEM_PROMPT (pre-built at import time)
        when tenant_context contains no usable business data, ensuring
        zero latency overhead on the fast path.
        """
        # Fast path: no business metadata — use pre-built default
        if not tenant_context or not any(
            tenant_context.get(k)
            for k in ("business_name", "city", "fal_license_number")
        ):
            return DEFAULT_SYSTEM_PROMPT

        # Slow path: assemble with tenant-specific slot
        return get_system_prompt(tenant_context)


# ══════════════════════════════════════════════════════════════════════════════
# Worker entrypoint
# ══════════════════════════════════════════════════════════════════════════════

async def _main() -> None:
    worker = LLMInvokerWorker()
    await worker.run()


def run() -> None:
    """
    Synchronous entrypoint for process managers.

    Usage:
        python -m src.ai_workers.llm_invoker.worker

    This is the exact command docker-compose.prod.yml's worker-invoker
    service runs (see `command:` there) -- there is no run_worker.py
    launcher script in this repo.
    """
    asyncio.run(_main())


if __name__ == "__main__":
    run()
