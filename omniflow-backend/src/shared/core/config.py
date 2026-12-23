"""
shared/core/config.py — Pydantic Settings (Sprint 0 placeholder)

All application configuration is loaded from environment variables here.
This module is the single source of truth for configuration.
Business logic will be added in Sprint 1+.
"""
from functools import lru_cache
from typing import Literal

from pydantic import AnyHttpUrl, Field, computed_field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


# fastembed models we know the output size of (the Qdrant collection must be created with exactly this size). Multilingual ones are the candidates for Arabic text.
LOCAL_EMBEDDING_DIMS: dict[str, int] = {
    "BAAI/bge-small-en-v1.5": 384,
    "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2": 384,
    "sentence-transformers/paraphrase-multilingual-mpnet-base-v2": 768,
    "intfloat/multilingual-e5-large": 1024,
    "minishlab/potion-multilingual-128M": 256,
}


class Settings(BaseSettings):
    """
    OmniFlow AI — Unified Application Settings.

    Loaded from environment variables with .env file fallback.
    All fields are validated by Pydantic v2 at startup.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",  # Ignore unknown env vars
    )

    # ── Application ───────────────────────────────────────────────────────────
    app_name: str = "OmniFlow AI"
    app_env: Literal["development", "staging", "production"] = "development"
    app_version: str = "2.0.0"
    app_debug: bool = False
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    app_log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    app_log_format: Literal["json", "text"] = "json"
    app_workers: int = 4
    app_timezone: str = "Asia/Riyadh"
    api_base_url: AnyHttpUrl = Field(default="http://localhost:8000")
    frontend_url: AnyHttpUrl = Field(default="http://localhost:3000")
    allowed_origins: str = "http://localhost:3000,http://localhost:8000"

    # ── Security ──────────────────────────────────────────────────────────────
    secret_key: str
    jwt_secret_key: str
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = 30
    jwt_refresh_token_expire_days: int = 7
    meta_webhook_hmac_secret: str
    field_encryption_key: str
    clerk_secret_key: str = ""
    clerk_publishable_key: str = ""
    clerk_issuer_url: str = ""
    clerk_jwt_leeway_seconds: int = Field(
        default=30,
        ge=0,
        le=120,
        description="Clock-skew tolerance in seconds for Clerk JWT verification (0-120)",
    )
    # Svix signing secret for the Clerk webhook (env: CLERK_WEBHOOK_SECRET).
    # MANDATORY in production — see validate_production_settings below.
    clerk_webhook_secret: str = Field(
        default="",
        description="Clerk/Svix webhook signing secret — env: CLERK_WEBHOOK_SECRET",
    )

    # ── PostgreSQL ────────────────────────────────────────────────────────────
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "omniflow_db"
    postgres_user: str = "omniflow"
    postgres_password: str
    postgres_ssl_mode: str = "disable"
    postgres_min_pool_size: int = 5
    postgres_max_pool_size: int = 20
    pgbouncer_host: str = "localhost"
    pgbouncer_port: int = 6432

    @computed_field  # type: ignore[misc]
    @property
    def database_url(self) -> str:
        from sqlalchemy import URL
        return URL.create(
            "postgresql+asyncpg", username=self.postgres_user,
            password=self.postgres_password, host=self.pgbouncer_host,
            port=self.pgbouncer_port, database=self.postgres_db,
        ).render_as_string(hide_password=False)

    # ── Redis ─────────────────────────────────────────────────────────────────
    redis_host: str = "localhost"
    redis_port: int = 6379
    redis_password: str
    redis_ssl: bool = False
    redis_max_connections: int = 100
    redis_db_conversations: int = 0
    redis_db_rate_limiting: int = 1
    redis_db_idempotency: int = 2
    redis_db_celery_broker: int = 3
    redis_db_celery_results: int = 4
    redis_db_cache: int = 5
    conversation_context_ttl: int = 86400
    session_state_ttl: int = 3600
    rate_limit_window: int = 60
    idempotency_key_ttl: int = 604800
    rega_verification_cache_ttl: int = 604800

    @computed_field  # type: ignore[misc]
    @property
    def redis_url(self) -> str:
        scheme = "rediss" if self.redis_ssl else "redis"
        return f"{scheme}://:{self.redis_password}@{self.redis_host}:{self.redis_port}/{self.redis_db_conversations}"

    @computed_field  # type: ignore[misc]
    @property
    def celery_broker_url(self) -> str:
        scheme = "rediss" if self.redis_ssl else "redis"
        return f"{scheme}://:{self.redis_password}@{self.redis_host}:{self.redis_port}/{self.redis_db_celery_broker}"

    # ── Kafka ─────────────────────────────────────────────────────────────────
    kafka_bootstrap_servers: str = "localhost:9092"
    kafka_security_protocol: str = "PLAINTEXT"
    kafka_consumer_group_ingestion: str = "omniflow.ingestion.v1"
    kafka_consumer_group_ai_workers: str = "omniflow.ai-workers.v1"
    kafka_consumer_group_vault_workers: str = "omniflow.vault-workers.v1"
    kafka_consumer_group_broadcast_workers: str = "omniflow.broadcast-workers.v1"
    kafka_consumer_group_notification_svc: str = "omniflow.notification-svc.v1"
    kafka_consumer_group_vcard_gatekeeper: str = "omniflow.vcard-gatekeeper.v1"
    kafka_topic_messages_incoming: str = "messages.incoming.v1"
    kafka_topic_messages_outgoing: str = "messages.outgoing.v1"
    kafka_topic_messages_outgoing_human: str = "messages.outgoing.human.v1"
    kafka_topic_llm_routing: str = "llm.routing.v1"
    kafka_topic_multimodal_audio: str = "multimodal.audio.v1"
    kafka_topic_multimodal_vision: str = "multimodal.vision.v1"
    kafka_topic_broadcast_marketing: str = "broadcast.marketing.v1"
    kafka_topic_analytics_events: str = "analytics.events.v1"
    kafka_topic_conversations_updates: str = "conversations.updates.v1"
    kafka_topic_vault_retrieval: str = "vault.retrieval.v1"
    kafka_topic_payment_events: str = "payment.events.v1"
    kafka_topic_vcard_gatekeeper: str = "vcard.gatekeeper.v1"

    # ── Qdrant ────────────────────────────────────────────────────────────────
    qdrant_host: str = "localhost"
    qdrant_port: int = 6333
    qdrant_grpc_port: int = 6334
    qdrant_api_key: str
    qdrant_use_grpc: bool = True
    qdrant_timeout: int = 30
    qdrant_shared_knowledge_collection: str = "omniflow_shared_knowledge"
    qdrant_semantic_cache_collection: str = "omniflow_semantic_cache"
    semantic_cache_hit_threshold: float = 0.95
    semantic_cache_near_hit_threshold: float = 0.85
    rag_dense_top_k: int = 20
    rag_sparse_top_k: int = 20
    rag_reranked_top_k: int = 5
    rag_max_context_tokens: int = 4096

    # ── ClickHouse ────────────────────────────────────────────────────────────
    clickhouse_host: str = "localhost"
    clickhouse_http_port: int = 8123
    clickhouse_native_port: int = 9000
    clickhouse_db: str = "omniflow_analytics"
    clickhouse_user: str = "omniflow"
    clickhouse_password: str
    clickhouse_secure: bool = False

    # ── AWS / S3 ──────────────────────────────────────────────────────────────
    aws_region: str = "me-south-1"
    aws_access_key_id: str = ""
    aws_secret_access_key: str = ""
    s3_vault_bucket: str = "omniflow-reports-vault"
    s3_media_temp_bucket: str = "omniflow-media-temp"
    s3_assets_bucket: str = "omniflow-public-assets"
    # Knowledge Base uploads (SRS §4.2). MUST stay private — these are the
    # tenant's internal documents, unlike s3_assets_bucket which is public.
    s3_knowledge_bucket: str = "omniflow-knowledge-docs"
    # Private bucket for bulk-import uploads (property/customer sheets) and their
    # error reports. Created on first use if missing; NEVER anonymous-readable.
    s3_imports_bucket: str = "omniflow-imports"
    s3_support_bucket: str = "omniflow-support"      # private bucket for support-ticket attachments
    s3_endpoint_url: str | None = None        # Set for MinIO in dev
    s3_use_path_style: bool = True
    vault_presigned_url_ttl_seconds: int = 900
    kms_dev_mock_key: bool = True

    # ── MinIO / S3 Media Storage (Sprint 16 — Voice Notes Storage) ───────────
    # For local dev: MinIO runs on port 9020 (API) / 9021 (Console) in Docker.
    # For production: leave MINIO_ENDPOINT empty and set AWS_* keys above.
    #
    # MINIO_ENDPOINT=http://localhost:9020
    # MINIO_ACCESS_KEY=minioadmin
    # MINIO_SECRET_KEY=minioadmin
    # MINIO_BUCKET_NAME=omniflow-media
    minio_endpoint: str = ""          # e.g. http://localhost:9020 (blank = use AWS S3)
    minio_access_key: str = ""        # MinIO root user (minioadmin in dev)
    minio_secret_key: str = ""        # MinIO root password
    minio_bucket_name: str = "omniflow-media"   # Bucket for TTS audio + media

    # ── Support (all optional: an empty value hides/disables the feature; never a made-up default) ──
    support_whatsapp_number: str = ""        # E.164 of the real support WhatsApp line
    support_zoom_url: str = ""               # real scheduling link (Calendly/Zoom)
    support_docs_url: str = ""               # public documentation site
    support_admin_api_key: str = ""          # enables the staff reply endpoint (header X-Support-Key); empty = disabled

    # ── Billing (payments + subscriptions) ───────────────────────────────────
    # Sandbox vs live is decided ONLY by which keys are supplied (Moyasar: sk_test_… vs sk_live_…).
    payment_provider: str = "moyasar"
    moyasar_secret_key: str = ""
    moyasar_publishable_key: str = ""
    moyasar_webhook_secret: str = ""         # the `secret_token` configured on the Moyasar webhook; compared in constant time
    moyasar_base_url: str = "https://api.moyasar.com/v1"
    billing_gate_enabled: bool = True        # emergency kill-switch: False = never gate on subscription state
    billing_trial_days: int = 14             # PLACEHOLDER — owner decides
    billing_grace_days: int = 7              # past_due → suspended after this many days
    billing_retry_max: int = 3               # token-charge attempts before past_due
    billing_retry_interval_hours: int = 24
    billing_vat_rate_bp: int = 1500          # 15.00 % (basis points)
    billing_seller_name: str = ""            # shown on invoices
    billing_seller_tax_number: str = ""      # VAT registration number — PLACEHOLDER until the owner supplies it
    billing_seller_address: str = ""
    billing_seller_cr_number: str = ""
    billing_admin_api_key: str = ""          # enables staff manual activation (header X-Billing-Key); empty = disabled
    billing_enforce_message_limit: bool = True    # hard cap: no LLM call once the plan quota + top-up credits are spent (exempt tenants: never)
    # ── ZATCA e-invoicing (Phase 2). OFF by default; production submission needs BOTH einvoice_env=production and the explicit allow flag ──
    einvoice_enabled: bool = False
    einvoice_env: Literal["sandbox", "simulation", "production"] = "sandbox"
    einvoice_allow_production_submit: bool = False
    einvoice_base_url: str = ""                  # optional override (tests / proxies); empty = ZATCA's documented URL for the env
    einvoice_max_attempts: int = 8
    billing_seller_street: str = ""
    billing_seller_building: str = ""
    billing_seller_district: str = ""
    billing_seller_city: str = ""
    billing_seller_postal_zone: str = ""
    billing_refund_window_days: int = 14          # money-back window on a tenant's FIRST payment only
    billing_gateway_fee_bp: int = 0               # gateway fee deducted from a refund (basis points of the payment) — owner supplies the real rate
    billing_gateway_fee_fixed_halalas: int = 0    # …plus a fixed fee per transaction, if the gateway charges one
    billing_auto_topup_max_per_month: int = 3     # safety: automatic recharges per tenant per calendar month
    billing_enforce_limits: bool = True           # seats / properties / contacts / campaigns / channels (exempt tenants: never)

    # ── AI cost control (P10-C) ───────────────────────────────────────────────
    llm_default_cost_sar_per_reply: float = 0.02  # used for the margin view when a reply has no measured tokens / no price entry
    llm_prices_json: str = ""                     # {"model-name": {"in_per_1k": SAR, "out_per_1k": SAR}} — owner-maintained; empty = default cost
    llm_max_output_tokens: int = 1024             # hard ceiling on every reply (tier caps are lower or equal)
    llm_history_max_messages: int = 12            # conversation turns sent to the model (was a fixed 20)
    llm_rag_max_chars: int = 6000                 # retrieved context injected into the prompt
    llm_l3_max_share_pct: int = 15                # most expensive tier: max share of a tenant's monthly AI replies
    ai_margin_alert_pct: int = 40                 # platform alert when a tenant's AI cost exceeds this % of its revenue

    # ── Email (all optional: with no provider configured, email notifications are simply off) ──
    email_provider: str = ""                 # "resend" | "smtp" | "" (disabled)
    email_from: str = ""                     # e.g. "OmniFlow <no-reply@your-domain>"
    resend_api_key: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_starttls: bool = True
    support_staff_emails: str = ""           # comma-separated emails of OmniFlow staff allowed to use the support console
    team_invite_ttl_days: int = 7
    support_tickets_per_hour: int = 10       # per-tenant ticket creation limit
    clerk_api_base: str = "https://api.clerk.com/v1"

    # ── Bulk import (properties / customers) ─────────────────────────────────
    import_max_file_mb: int = 20
    import_max_rows: int = 20_000
    import_batch_size: int = 500


    # ── Meta WhatsApp ─────────────────────────────────────────────────────────
    public_base_url: str = ""                     # public website origin used in links we hand out (e.g. https://app.example.com); no trailing slash
    # YouTube comments (Google OAuth 2.0 web-server flow). Empty = "not configured": the connect endpoint answers a clear error. Never put real values in code.
    google_oauth_client_id: str = ""
    google_oauth_client_secret: str = ""
    # TikTok Business Messaging (OFF until the owner has TikTok's approval; the API is beta and its details are UNVERIFIED: docs/channels.md). Empty client key/secret = not configured.
    feature_tiktok_channel: bool = False
    tiktok_client_key: str = ""
    tiktok_client_secret: str = ""
    tiktok_scopes: str = "user.info.basic"        # add the messaging scope TikTok grants after approval (comma separated)
    tiktok_api_base: str = "https://business-api.tiktok.com"      # UNVERIFIED host of the Business Messaging API
    # X (Twitter) DMs, polled. OFF by default. PAID per use: every send is checked against the office's own monthly cap (halalas) BEFORE the call. The prices below are PLACEHOLDER estimates,
    # UNVERIFIED against X's current price list: set them from the owner's real X bill before turning the flag on (docs/channels.md).
    feature_x_channel: bool = False
    x_client_id: str = ""
    x_client_secret: str = ""
    x_scopes: str = "dm.read dm.write tweet.read users.read offline.access"
    x_api_base: str = "https://api.x.com"
    x_dm_send_cost_halalas: int = 20
    # (every office starts with a SAR 20 / 2000 halalas monthly cap: the column default of x_connections, editable per office on its card)
    # SMS (Twilio-style API: X-Twilio-Signature webhooks, Basic-auth sends). OFF by default. PAID per message: the per-office monthly cap (default 2000 halalas) is checked before every send.
    # The price is a PLACEHOLDER (UNVERIFIED; Saudi SMS is dearer than the USD price lists suggest): set it from the real provider bill. The sender name (sender ID) is NOT set here: each office
    # enters its own (an empty setting means "cannot send yet"); registering a sender ID with Saudi carriers takes about two weeks and is the owner's task.
    feature_sms_channel: bool = False
    sms_api_base: str = "https://api.twilio.com"
    sms_message_cost_halalas: int = 75
    meta_app_id: str = ""
    meta_app_secret: str = ""
    meta_graph_api_version: str = "v21.0"
    # Where outbound Meta calls go. ONLY for local testing: in development it may point at a local stub (`python -m scripts.outbound_stub`, http://127.0.0.1:9090) so the whole
    # bot can run end to end with nothing sent to a real customer. Any other value is refused outside development and for a non-local host.
    meta_graph_base_url: str = "https://graph.facebook.com"
    feature_whatsapp_embedded_signup: bool = False   # OFF until Meta App Review / Tech Provider status is granted; endpoints answer 404 while off
    meta_es_config_id: str = ""                      # Embedded Signup configuration id (Facebook Login for Business); not a secret
    meta_whatsapp_phone_number_id: str = ""
    meta_whatsapp_business_account_id: str = ""    # OUR WhatsApp Business Account: numbers registered under it are sent with META_SYSTEM_USER_TOKEN
    # System-user token of OUR business: the only fallback when an office has no token of its own, and ONLY for a number that sits under
    # META_WHATSAPP_BUSINESS_ACCOUNT_ID (see shared/services/whatsapp_credentials.py). Never used for another office's WABA.
    meta_system_user_token: str = ""
    meta_whatsapp_access_token: str = ""
    meta_whatsapp_webhook_verify_token: str = ""
    meta_whatsapp_rate_limit_per_second: int = 80
    meta_whatsapp_broadcast_rate_limit: int = 50

    # ── Meta Instagram / Facebook Messenger ───────────────────────────────────
    # PAGE_ACCESS_TOKEN for the connected Facebook Page (covers both Messenger
    # and Instagram DMs when the IG account is linked to the Page).
    # SECURITY: never hard-code a real token here — it is read from the
    # META_INSTAGRAM_PAGE_ACCESS_TOKEN environment variable only.
    meta_instagram_page_access_token: str = Field(
        default="",
        description="Meta Page Access Token — env: META_INSTAGRAM_PAGE_ACCESS_TOKEN",
    )
    # Token you enter in the Meta App Dashboard under Webhooks → Verify Token
    meta_instagram_verify_token: str = ""
    # Facebook Page ID (numeric string) for tenant resolution
    meta_instagram_page_id: str = ""

    # ── Meta OAuth ("Connect with Facebook") ─────────────────────────────────
    # Must exactly match a "Valid OAuth Redirect URI" configured in the Meta
    # App Dashboard under Facebook Login → Settings. Not yet a real domain in
    # dev -- left as a plain string (not AnyHttpUrl) so a bare localhost value
    # with a non-standard port doesn't need extra validation ceremony.
    meta_oauth_redirect_uri: str = Field(
        default="",
        description="OAuth callback URL — env: META_OAUTH_REDIRECT_URI. "
        "Must be registered in the Meta App's Facebook Login settings.",
    )
    # Scopes requested by the "Connect with Facebook" flow (Messenger +
    # Instagram only for now -- WhatsApp Embedded Signup is a later phase).
    # Most of these only work for the app's own Admins/Developers/Testers
    # until the app passes Meta App Review for each permission.
    meta_oauth_scopes: str = (
        "pages_show_list,pages_messaging,instagram_basic,"
        "instagram_manage_messages,instagram_manage_comments,"
        "pages_manage_engagement,pages_manage_metadata,pages_read_engagement"
    )

    # ── LLM Providers ────────────────────────────────────────────────────────
    openai_api_key: str = ""
    openai_api_base: str = "https://api.openai.com/v1"
    openai_timeout: int = 60
    openai_max_retries: int = 3
    # ── Free/OpenAI-Compatible AI Provider Configuration ───────────────────
    # Switch between openrouter.ai, groq, or direct openai.
    llm_primary_provider: Literal["openai", "openrouter", "groq", "gemini"] = "openai"
    openrouter_api_key: str = ""
    groq_api_key: str = ""
    llm_free_only: bool = False
    # ── Second LLM provider (fallback) — OFF unless a key AND model are set ─────────────────────────────────
    llm_fallback_api_key: str = ""
    llm_fallback_base_url: str = "https://api.groq.com/openai/v1"
    llm_fallback_model: str = ""
    llm_fallback_timeout_seconds: float = 20.0
    llm_breaker_failure_threshold: int = 5
    llm_breaker_cooldown_seconds: float = 60.0
    llm_base_url: str = Field(
        default="https://openrouter.ai/api/v1",
        description="Base URL for OpenAI-compatible API (OpenRouter or Groq). "
        "Set to https://api.openai.com/v1 for direct OpenAI.",
    )
    llm_api_key: str = Field(
        default="",
        description=(
            "API key for the selected provider. Priority: LLM_API_KEY env var → "
            "OPENROUTER_API_KEY env var → GROQ_API_KEY env var. "
            "Leave blank if using mock mode or direct OpenAI with OPENAI_API_KEY."
        ),
    )
    # Model identifiers per routing tier — all should be valid for the selected provider.
    MODEL_ROUTER: str = Field(
        default="meta-llama/llama-3.1-8b-instruct:free",
        description="Default model for intent classification / router tier.",
    )
    MODEL_L1: str = Field(
        default="meta-llama/llama-3.1-8b-instruct:free",
        description="L1 triage model — simple FAQs / greetings.",
    )
    MODEL_L2: str = Field(
        default="qwen/qwen-2.5-72b-instruct:free",
        description="L2 RAG-augmented model — moderate complexity.",
    )
    MODEL_L3: str = Field(
        default="deepseek/deepseek-r1:free",
        description="L3 master agent model — deep consultation / legal.",
    )
    # Optional per-provider overrides (leave blank to use MODEL_* defaults above).
    model_l1_override: str = Field(default="", description="Override L1 model identifier.")
    model_l2_override: str = Field(default="", description="Override L2 model identifier.")
    model_l3_override: str = Field(default="", description="Override L3 model identifier.")
    # Legacy names remain available while the workers share this configuration.
    llm_l1_model: str = "gpt-4o-mini"
    llm_l3_model: str = "gpt-4o"
    llm_rate_limit_fallback_model: str = ""       # used when the provider keeps answering 429 after one wait+retry; empty = no fallback model
    embedding_model: str = "text-embedding-3-small"
    embedding_model_dim: int = 1536
    # Local, no-API-key embedding fallback (ONNX via fastembed) — used
    # whenever no real OpenAI key is configured, instead of the previous
    # semantically-meaningless random-vector mock. See embedder.py.
    embedding_local_model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"      # multilingual (Arabic) — was the English-only BAAI/bge-small-en-v1.5
    embedding_local_model_dim: int = 384          # only used for a model that is NOT in LOCAL_EMBEDDING_DIMS below
    # Appended to every tenant's listings collection name. Changing the embedding model makes old vectors incompatible (a different space, often a different size): point the app at a
    # NEW collection with a suffix (e.g. "_ml") and fill it with `python -m scripts.reindex_listings`; the old collection is left untouched until you decide to drop it.
    # "_ml" = the multilingual MiniLM space. The pre-existing collections (English bge vectors, no suffix) are NOT touched: the app reads/writes the "_ml" ones, which are filled by
    # `python -m scripts.reindex_listings --all --documents --shared-knowledge`. Until that runs, retrieval over them is simply empty (sales answers come from the SQL match anyway).
    qdrant_collection_suffix: str = "_ml"
    whisper_api_model: str = "whisper-1"
    google_ai_api_key: str = Field(
        default="",
        description="Google Gemini API key — env: GOOGLE_AI_API_KEY",
    )
    gemini_api_key: str = ""
    gemini_l1_model: str = "gemini-2.0-flash-lite"
    gemini_l3_model: str = "gemini-2.0-pro"
    ai_confidence_escalation_threshold: float = 0.70

    # ── Multimodal ────────────────────────────────────────────────────────────
    whisper_self_hosted_enabled: bool = False
    whisper_self_hosted_model_size: str = "large-v3"
    whisper_max_audio_duration_seconds: int = 600
    whisper_short_audio_threshold: int = 30
    vision_llm_model: str = "gpt-4o"
    media_voice_retention_hours: int = 24
    media_image_retention_days: int = 7

    # ── Media pipeline: voice notes -> text, images -> short description (phase 4) ──
    # Both need FEATURE_MULTIMODAL_VOICE / FEATURE_MULTIMODAL_VISION = true AND a provider key. Otherwise the customer gets the polite "please type" reply.
    media_provider: Literal["groq", "none"] = "groq"           # which speech-to-text / vision backend (key: GROQ_API_KEY). "none" = never call an external service
    media_stt_model: str = "whisper-large-v3-turbo"            # Groq speech model (NOT verified against Groq's current list from this environment: change here if Groq renames it)
    media_vision_model: str = ""                               # empty = image understanding is not configured (images are acknowledged politely, never "read")
    media_max_audio_bytes: int = 5_000_000                     # checked BEFORE the provider call (declared size) and while streaming the download
    media_max_audio_seconds: int = 180                         # checked BEFORE the provider call (declared or measured duration)
    media_max_image_bytes: int = 4_000_000
    media_http_timeout_seconds: float = 20.0                   # per provider / download request
    media_max_retries: int = 2                                 # extra attempts after the first, with exponential backoff
    media_min_transcript_chars: int = 2                        # a transcript shorter than this is treated as empty
    media_min_confidence: float = 0.35                         # 0..1 (from Whisper's avg_logprob / no_speech_prob); below it the transcript is NOT used
    media_failure_threshold: int = 2                           # consecutive media failures for one customer before a staff handoff
    media_monthly_seconds_cap: int = 3600                      # default per-office cap on transcribed audio seconds per month (an office can lower it in its media settings)
    media_monthly_image_cap: int = 100                         # default per-office cap on image-understanding calls per month
    # ── Go-live readiness (phase 4) ──
    go_live_gate_enabled: bool = False                         # OFF: the bot answers whatever the readiness page says. ON: an office's bot stays silent until it was activated there.
    legal_version: str = "placeholder-1"                       # bump when the lawyer approves new terms/privacy text: offices must accept again
    media_retention_default: Literal["delete_after_processing", "keep_7_days"] = "delete_after_processing"

    # ── ElevenLabs TTS (Sprint 14 — Voice Notes) ─────────────────────────────
    # Set ELEVENLABS_API_KEY=mock (or leave blank) to enable Mock Mode.
    # Mock Mode returns a static royalty-free MP3 URL with zero API calls,
    # making it safe for local dev and CI without any ElevenLabs account.
    elevenlabs_api_key: str = "mock"
    # ElevenLabs voice ID to use for synthesis.
    # Default: multilingual Adam voice (supports Arabic natively).
    # Override with a tenant-specific cloned voice in production.
    elevenlabs_voice_id: str = "pNInz6obpgDQGcFmaJgB"   # Adam (ElevenLabs)
    # Max concurrent TTS requests per worker process.
    # Starter plan: 2 concurrent; Creator plan: 5; Scale: 10+
    tts_max_concurrent_requests: int = 2
    # Keywords that trigger voice-note replies (comma-separated, Arabic/English).
    # Checked against the *customer's* message (case-insensitive contains).
    tts_voice_trigger_keywords: str = "صوت,voice note,voice,رسالة صوتية,اسمعني"

    # ── REGA ─────────────────────────────────────────────────────────────────
    rega_api_base_url: str = "https://api.rega.gov.sa"
    rega_api_key: str = ""
    rega_api_timeout: int = 15

    # ── Payment ───────────────────────────────────────────────────────────────
    moyasar_api_key: str = ""
    moyasar_webhook_secret: str = ""
    tap_secret_key: str = ""
    tap_webhook_secret: str = ""
    report_deed_check_price_sar: float = 29.00
    report_municipal_consulting_price_sar: float = 15.00

    # ── VCard & VIP ───────────────────────────────────────────────────────────
    vcard_validation_timeout_hours: int = 1
    vcard_reminder_2_delay_hours: int = 24
    vcard_dormant_delay_days: int = 7
    vip_max_messages_per_week: int = 3
    vip_resubscribe_cooldown_days: int = 90
    vip_engagement_score_threshold: int = 50

    # ── Escalation SLA ────────────────────────────────────────────────────────
    escalation_sla_minutes: int = 15
    escalation_manager_alert_minutes: int = 20

    # ── Observability ─────────────────────────────────────────────────────────
    otel_enabled: bool = True
    otel_service_name: str = "omniflow-backend"
    otel_exporter_otlp_endpoint: str = "http://localhost:4317"
    prometheus_enabled: bool = True
    sentry_dsn: str = ""
    # .env's SENTRY_ENVIRONMENT=${APP_ENV} is resolved by python-dotenv's own
    # ${VAR} interpolation (verified) -- empty here is just a safety default
    # for a .env-less environment (e.g. the test suite, which sets
    # env_file=None); setup_sentry() falls back to settings.app_env either way.
    sentry_environment: str = ""
    sentry_traces_sample_rate: float = 0.1
    sentry_profiles_sample_rate: float = 0.1

    # ── Feature Flags ─────────────────────────────────────────────────────────
    # Item 14 (launch readiness): no Whisper/Vision worker was ever built
    # (the docstring-only ai_workers/multimodal stub has been removed; nothing
    # consumes multimodal.audio.v1 / multimodal.vision.v1). Explicitly
    # disabled for v1 rather than left as a silent gap; flipping either flag
    # to True requires a real STT/vision pipeline to exist, not just a key.
    feature_multimodal_voice: bool = False
    feature_multimodal_vision: bool = False
    feature_reports_vault: bool = True
    feature_vcard_gatekeeper: bool = True          # the contact card is AVAILABLE; an office must still opt in (ai_behavior.contact_card_enabled, default off)
    feature_vcard_reminders: bool = False          # the old «send "تم"» reminder state machine: off — nothing asks the customer for a keyword any more
    feature_vip_broadcast: bool = True
    feature_human_takeover: bool = True
    feature_social_comment_replies: bool = False   # OFF: Facebook/Instagram post comments are ignored until this is on AND the tenant enables it
    social_comment_rate_per_minute: int = 30       # max comment replies per tenant per minute (public or private)
    feature_sales_closing: bool = False            # OFF: qualification questions, viewing booking, hand-off rules and follow-ups run only when this is on AND the tenant enables Settings → Sales

    # ── Durable inbox (services/inbox.py): a webhook answers 200 only after the message is committed ──
    inbox_write_timeout_seconds: float = 5.0       # the insert takes longer -> 503, the platform retries
    inbox_process_concurrency: int = 10            # messages one gateway process handles at once after answering
    inbox_stale_seconds: int = 120                 # a row untouched this long (x attempts) is re-run by omniflow.inbox_recovery
    inbox_max_attempts: int = 8                    # then it is dead-lettered (kept, alerted). 8 attempts at 120 s span about an hour
    inbox_retention_days: int = 30                 # done rows are deleted after this (0 = never); dead rows are never deleted automatically

    # ── Data retention (night 2 #7). OFF and DRY-RUN by default; the numbers are conservative placeholders pending legal review ──
    retention_enabled: bool = False                # master switch for the scheduled job (it does nothing while False)
    retention_dry_run: bool = True                 # report only; set False explicitly to let the job delete / anonymise
    retention_inactive_customer_days: int = 1095   # anonymise customers with no conversation activity for this long (0 = never)
    retention_warning_days: int = 14               # warn the workspace admins this many days before anything is anonymised
    retention_audit_log_days: int = 1825           # delete audit-log rows older than this (0 = never)
    retention_api_usage_days: int = 90             # API usage log
    retention_webhook_delivery_days: int = 30      # outgoing-webhook delivery log (delivered/failed rows only)
    retention_deletion_request_days: int = 365     # Meta data-deletion request receipts
    retention_batch_limit: int = 200               # customers anonymised per tenant per run
    feature_rega_verification: bool = True
    feature_clickhouse_analytics: bool = True
    feature_semantic_cache: bool = True
    # Sprint 14: Enable AI voice-note replies via ElevenLabs TTS.
    # Requires ELEVENLABS_API_KEY to be set (or "mock" for dev).
    feature_voice_notes_enabled: bool = True

    # ── Rate Limiting ─────────────────────────────────────────────────────────
    rate_limit_enabled: bool = True
    rate_limit_webhook_per_min: int = 300
    rate_limit_channel_hook_per_min: int = 600   # TikTok / SMS / Telegram webhooks per client IP: only a flood stops, providers share IP pools
    rate_limit_api_per_min: int = 300         # per bearer token per minute (generous: an import wizard alone polls 40/min); nginx limit_req is the strict layer
    rate_limit_llm_per_min: int = 60

    @model_validator(mode="after")
    def validate_graph_base_url(self) -> "Settings":
        """The Graph base URL carries every tenant's access token: it may differ from Meta's only in development and only for a local host."""
        base = self.meta_graph_base_url.strip().rstrip("/")
        if base != "https://graph.facebook.com":
            from urllib.parse import urlparse

            host = (urlparse(base).hostname or "").lower()
            if self.app_env != "development" or host not in ("localhost", "127.0.0.1", "::1"):
                raise ValueError("META_GRAPH_BASE_URL may only be changed in development, to a local stub (localhost / 127.0.0.1)")
        return self

    @property
    def graph_base_url(self) -> str:
        return self.meta_graph_base_url.strip().rstrip("/")

    @model_validator(mode="after")
    def validate_production_settings(self) -> "Settings":
        """Enforce strict settings in production."""
        if self.app_env == "production":
            # Explicit errors remain active when Python runs with -O.
            checks = {
                "APP_DEBUG must be false": not self.app_debug,
                "SENTRY_DSN is required": bool(self.sentry_dsn),
                "KMS mock must be disabled": not self.kms_dev_mock_key,
                "OpenTelemetry must be enabled": self.otel_enabled,
                "CLERK_SECRET_KEY is required": bool(self.clerk_secret_key),
                "CLERK_WEBHOOK_SECRET is required": bool(self.clerk_webhook_secret),
                "Clerk issuer or publishable key is required": bool(self.clerk_issuer_url or self.clerk_publishable_key),
                "ALLOWED_ORIGINS must contain explicit HTTPS origins": all(
                    origin.startswith("https://") and "*" not in origin
                    for origin in self.allowed_origins_list
                ),
            }
            for message, valid in checks.items():
                if not valid:
                    raise ValueError(message + " in production")
            for name in ("secret_key", "jwt_secret_key", "meta_webhook_hmac_secret", "field_encryption_key",
                         "clerk_secret_key", "clerk_webhook_secret", "postgres_password", "redis_password"):
                value = getattr(self, name).strip()
                if not value or value.lower() in {"mock", "changeme", "change_me"} or "<REQUIRED" in value.upper():
                    raise ValueError(name.upper() + " must not be a placeholder in production")
            if self.feature_voice_notes_enabled and self.elevenlabs_api_key.strip().lower() in {"", "mock"}:
                raise ValueError("Disable voice notes or configure ELEVENLABS_API_KEY in production")
            provider_keys = {"openai": self.openai_api_key, "openrouter": self.openrouter_api_key, "groq": self.groq_api_key}
            if self.llm_primary_provider not in provider_keys:
                raise ValueError("The gateway requires an OpenAI-compatible chat provider in production")
            chat_key = (self.llm_api_key or provider_keys[self.llm_primary_provider]).strip()
            if not chat_key or chat_key.lower() == "mock" or "<REQUIRED" in chat_key.upper():
                raise ValueError("A real key for the selected chat provider is required in production")
        return self

    @property
    def effective_gemini_api_key(self) -> str:
        """
        Resolve the Gemini credential.

        Preference order:
          1. GEMINI_API_KEY   (canonical)
          2. GOOGLE_AI_API_KEY (legacy name still used by the LLM-invoker worker)

        The literal value "mock" is treated as *not configured* so that mock
        mode never attempts a live API call.
        """
        for candidate in (self.gemini_api_key, self.google_ai_api_key):
            value = (candidate or "").strip()
            if value and value.lower() != "mock":
                return value
        return ""

    @property
    def embedding_provider(self) -> str:
        """"openai" when a real key is configured, else "fastembed" (local,
        no API key, no network dependency beyond the one-time model download)."""
        key = (self.openai_api_key or "").strip().lower()
        return "openai" if key and key != "mock" else "fastembed"

    @property
    def embedding_dim(self) -> int:
        """Vector size for the active embedding provider — Qdrant collections
        must be created with this size, and it changes if the provider does."""
        if self.embedding_provider == "openai":
            return self.embedding_model_dim
        return LOCAL_EMBEDDING_DIMS.get(self.embedding_local_model, self.embedding_local_model_dim)

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def is_development(self) -> bool:
        return self.app_env == "development"

    @property
    def allowed_origins_list(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",")]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """
    Return the singleton Settings instance.
    Cached for the lifetime of the process.
    Use dependency injection in FastAPI: Depends(get_settings).
    """
    return Settings()
