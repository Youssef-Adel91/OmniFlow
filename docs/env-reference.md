# Environment variable reference

Generated from `omniflow-backend/src/shared/core/config.py` (the `Settings` class) and the frontend's `process.env` usage. **Names and types only — no values.** `secret` = never commit, never log, rotate on leak. Flags default to the safe value (off) unless the Notes column says otherwise; defaults live in `config.py` and `.env.example`.

## Backend / workers (`omniflow-backend`)

| Variable | Kind | Required | In `.env.example` | Notes |
|---|---|---|---|---|
| `AI_CONFIDENCE_ESCALATION_THRESHOLD` | float | optional | yes |  |
| `AI_MARGIN_ALERT_PCT` | int | optional | yes |  |
| `ALLOWED_ORIGINS` | str | optional | yes |  |
| `API_BASE_URL` | AnyHttpUrl | optional | yes |  |
| `APP_DEBUG` | flag | optional | yes |  |
| `APP_ENV` | Literal | optional | yes |  |
| `APP_HOST` | str | optional | yes |  |
| `APP_LOG_FORMAT` | Literal | optional | yes |  |
| `APP_LOG_LEVEL` | Literal | optional | yes |  |
| `APP_NAME` | str | optional | yes |  |
| `APP_PORT` | int | optional | yes |  |
| `APP_TIMEZONE` | str | optional | yes |  |
| `APP_VERSION` | str | optional | yes |  |
| `APP_WORKERS` | int | optional | yes |  |
| `AWS_ACCESS_KEY_ID` | str | optional | yes |  |
| `AWS_REGION` | str | optional | yes |  |
| `AWS_SECRET_ACCESS_KEY` | secret | optional | yes |  |
| `BILLING_ADMIN_API_KEY` | secret | optional | yes |  |
| `BILLING_AUTO_TOPUP_MAX_PER_MONTH` | int | optional | yes |  |
| `BILLING_ENFORCE_LIMITS` | flag | optional | yes |  |
| `BILLING_ENFORCE_MESSAGE_LIMIT` | flag | optional | yes |  |
| `BILLING_GATEWAY_FEE_BP` | int | optional | no |  |
| `BILLING_GATEWAY_FEE_FIXED_HALALAS` | int | optional | no |  |
| `BILLING_GATE_ENABLED` | flag | optional | no |  |
| `BILLING_GRACE_DAYS` | int | optional | yes |  |
| `BILLING_REFUND_WINDOW_DAYS` | int | optional | no |  |
| `BILLING_RETRY_INTERVAL_HOURS` | int | optional | no |  |
| `BILLING_RETRY_MAX` | int | optional | no |  |
| `BILLING_SELLER_ADDRESS` | str | optional | yes |  |
| `BILLING_SELLER_BUILDING` | str | optional | no |  |
| `BILLING_SELLER_CITY` | str | optional | no |  |
| `BILLING_SELLER_CR_NUMBER` | str | optional | no |  |
| `BILLING_SELLER_DISTRICT` | str | optional | no |  |
| `BILLING_SELLER_NAME` | str | optional | yes |  |
| `BILLING_SELLER_POSTAL_ZONE` | str | optional | no |  |
| `BILLING_SELLER_STREET` | str | optional | no |  |
| `BILLING_SELLER_TAX_NUMBER` | str | optional | yes |  |
| `BILLING_TRIAL_DAYS` | int | optional | yes |  |
| `BILLING_VAT_RATE_BP` | int | optional | yes |  |
| `CLERK_API_BASE` | str | optional | no |  |
| `CLERK_ISSUER_URL` | str | optional | no |  |
| `CLERK_JWT_LEEWAY_SECONDS` | int | optional | yes | Clock-skew tolerance in seconds for Clerk JWT verification (0-120, default: 30) |
| `CLERK_PUBLISHABLE_KEY` | secret | optional | yes |  |
| `CLERK_SECRET_KEY` | secret | optional | yes |  |
| `CLERK_WEBHOOK_SECRET` | secret | optional | yes | Clerk/Svix webhook signing secret — env: CLERK_WEBHOOK_SECRET |
| `CLICKHOUSE_DB` | str | optional | yes |  |
| `CLICKHOUSE_HOST` | str | optional | yes |  |
| `CLICKHOUSE_HTTP_PORT` | int | optional | yes |  |
| `CLICKHOUSE_NATIVE_PORT` | int | optional | yes |  |
| `CLICKHOUSE_PASSWORD` | secret | required | yes |  |
| `CLICKHOUSE_SECURE` | flag | optional | yes |  |
| `CLICKHOUSE_USER` | str | optional | yes |  |
| `CONVERSATION_CONTEXT_TTL` | int | optional | yes |  |
| `EINVOICE_ALLOW_PRODUCTION_SUBMIT` | flag | optional | no |  |
| `EINVOICE_BASE_URL` | str | optional | no |  |
| `EINVOICE_ENABLED` | flag | optional | no |  |
| `EINVOICE_ENV` | Literal | optional | no |  |
| `EINVOICE_MAX_ATTEMPTS` | int | optional | no |  |
| `ELEVENLABS_API_KEY` | secret | optional | no |  |
| `ELEVENLABS_VOICE_ID` | str | optional | no |  |
| `EMAIL_FROM` | str | optional | yes |  |
| `EMAIL_PROVIDER` | str | optional | yes |  |
| `EMBEDDING_LOCAL_MODEL` | str | optional | no |  |
| `EMBEDDING_LOCAL_MODEL_DIM` | int | optional | no |  |
| `EMBEDDING_MODEL` | str | optional | yes |  |
| `EMBEDDING_MODEL_DIM` | int | optional | no |  |
| `ESCALATION_MANAGER_ALERT_MINUTES` | int | optional | yes |  |
| `ESCALATION_SLA_MINUTES` | int | optional | yes |  |
| `FEATURE_CLICKHOUSE_ANALYTICS` | flag | optional | yes |  |
| `FEATURE_HUMAN_TAKEOVER` | flag | optional | yes |  |
| `FEATURE_MULTIMODAL_VISION` | flag | optional | yes |  |
| `FEATURE_MULTIMODAL_VOICE` | flag | optional | yes |  |
| `FEATURE_REGA_VERIFICATION` | flag | optional | yes |  |
| `FEATURE_REPORTS_VAULT` | flag | optional | yes |  |
| `FEATURE_SEMANTIC_CACHE` | flag | optional | yes |  |
| `FEATURE_SOCIAL_COMMENT_REPLIES` | flag | optional | yes |  |
| `FEATURE_VCARD_GATEKEEPER` | flag | optional | yes |  |
| `FEATURE_VIP_BROADCAST` | flag | optional | yes |  |
| `FEATURE_VOICE_NOTES_ENABLED` | flag | optional | no |  |
| `FEATURE_WHATSAPP_EMBEDDED_SIGNUP` | flag | optional | yes |  |
| `FIELD_ENCRYPTION_KEY` | secret | required | yes |  |
| `FRONTEND_URL` | AnyHttpUrl | optional | yes |  |
| `GEMINI_API_KEY` | secret | optional | yes |  |
| `GEMINI_L1_MODEL` | str | optional | yes |  |
| `GEMINI_L3_MODEL` | str | optional | yes |  |
| `GOOGLE_AI_API_KEY` | secret | optional | yes | Google Gemini API key — env: GOOGLE_AI_API_KEY |
| `GROQ_API_KEY` | secret | optional | no |  |
| `IDEMPOTENCY_KEY_TTL` | int | optional | yes |  |
| `IMPORT_BATCH_SIZE` | int | optional | no |  |
| `IMPORT_MAX_FILE_MB` | int | optional | yes |  |
| `IMPORT_MAX_ROWS` | int | optional | no |  |
| `INBOX_MAX_ATTEMPTS` | int | optional | yes |  |
| `INBOX_PROCESS_CONCURRENCY` | int | optional | yes |  |
| `INBOX_RETENTION_DAYS` | int | optional | yes |  |
| `INBOX_STALE_SECONDS` | int | optional | yes |  |
| `INBOX_WRITE_TIMEOUT_SECONDS` | float | optional | yes |  |
| `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` | int | optional | yes |  |
| `JWT_ALGORITHM` | str | optional | yes |  |
| `JWT_REFRESH_TOKEN_EXPIRE_DAYS` | int | optional | yes |  |
| `JWT_SECRET_KEY` | secret | required | yes |  |
| `KAFKA_BOOTSTRAP_SERVERS` | str | optional | yes |  |
| `KAFKA_CONSUMER_GROUP_AI_WORKERS` | str | optional | yes |  |
| `KAFKA_CONSUMER_GROUP_BROADCAST_WORKERS` | str | optional | yes |  |
| `KAFKA_CONSUMER_GROUP_INGESTION` | str | optional | yes |  |
| `KAFKA_CONSUMER_GROUP_NOTIFICATION_SVC` | str | optional | yes |  |
| `KAFKA_CONSUMER_GROUP_VAULT_WORKERS` | str | optional | yes |  |
| `KAFKA_CONSUMER_GROUP_VCARD_GATEKEEPER` | str | optional | no |  |
| `KAFKA_SECURITY_PROTOCOL` | str | optional | yes |  |
| `KAFKA_TOPIC_ANALYTICS_EVENTS` | str | optional | yes |  |
| `KAFKA_TOPIC_BROADCAST_MARKETING` | str | optional | yes |  |
| `KAFKA_TOPIC_CONVERSATIONS_UPDATES` | str | optional | yes |  |
| `KAFKA_TOPIC_LLM_ROUTING` | str | optional | yes |  |
| `KAFKA_TOPIC_MESSAGES_INCOMING` | str | optional | yes |  |
| `KAFKA_TOPIC_MESSAGES_OUTGOING` | str | optional | yes |  |
| `KAFKA_TOPIC_MESSAGES_OUTGOING_HUMAN` | str | optional | yes |  |
| `KAFKA_TOPIC_MULTIMODAL_AUDIO` | str | optional | yes |  |
| `KAFKA_TOPIC_MULTIMODAL_VISION` | str | optional | yes |  |
| `KAFKA_TOPIC_PAYMENT_EVENTS` | str | optional | yes |  |
| `KAFKA_TOPIC_VAULT_RETRIEVAL` | str | optional | yes |  |
| `KAFKA_TOPIC_VCARD_GATEKEEPER` | str | optional | no |  |
| `KMS_DEV_MOCK_KEY` | secret | optional | yes |  |
| `LLM_API_KEY` | secret | optional | no | API key for the selected provider. Priority: LLM_API_KEY env var → OPENROUTER_API_KEY env  |
| `LLM_BASE_URL` | str | optional | no | Base URL for OpenAI-compatible API (OpenRouter or Groq). Set to https://api.openai.com/v1  |
| `LLM_DEFAULT_COST_SAR_PER_REPLY` | float | optional | yes |  |
| `LLM_FREE_ONLY` | flag | optional | no |  |
| `LLM_HISTORY_MAX_MESSAGES` | int | optional | yes |  |
| `LLM_L1_MODEL` | str | optional | yes |  |
| `LLM_L3_MAX_SHARE_PCT` | int | optional | yes |  |
| `LLM_L3_MODEL` | str | optional | yes |  |
| `LLM_MAX_OUTPUT_TOKENS` | int | optional | yes |  |
| `LLM_PRICES_JSON` | str | optional | yes |  |
| `LLM_PRIMARY_PROVIDER` | Literal | optional | yes |  |
| `LLM_RAG_MAX_CHARS` | int | optional | yes |  |
| `MEDIA_IMAGE_RETENTION_DAYS` | int | optional | yes |  |
| `MEDIA_VOICE_RETENTION_HOURS` | int | optional | yes |  |
| `META_APP_ID` | str | optional | yes |  |
| `META_APP_SECRET` | secret | optional | yes |  |
| `META_ES_CONFIG_ID` | str | optional | yes |  |
| `META_GRAPH_API_VERSION` | str | optional | yes |  |
| `META_GRAPH_BASE_URL` | str | optional | yes | Development only: points outbound Meta calls at a local stub (`python -m scripts.outbound_stub`, e.g. `http://127.0.0.1:9090`) so the bot runs end to end with nothing sent to a real customer. Refused outside `APP_ENV=development` and for non-local hosts. |
| `META_INSTAGRAM_PAGE_ACCESS_TOKEN` | secret | optional | yes | Meta Page Access Token — env: META_INSTAGRAM_PAGE_ACCESS_TOKEN |
| `META_INSTAGRAM_PAGE_ID` | str | optional | yes |  |
| `META_INSTAGRAM_VERIFY_TOKEN` | secret | optional | yes |  |
| `META_OAUTH_REDIRECT_URI` | str | optional | yes | OAuth callback URL — env: META_OAUTH_REDIRECT_URI. Must be registered in the Meta App's Fa |
| `META_OAUTH_SCOPES` | str | optional | yes |  |
| `META_SYSTEM_USER_TOKEN` | secret | optional | yes | Fallback send token, only for numbers under META_WHATSAPP_BUSINESS_ACCOUNT_ID |
| `META_WEBHOOK_HMAC_SECRET` | secret | required | yes |  |
| `META_WHATSAPP_ACCESS_TOKEN` | secret | optional | yes |  |
| `META_WHATSAPP_BROADCAST_RATE_LIMIT` | int | optional | yes |  |
| `META_WHATSAPP_BUSINESS_ACCOUNT_ID` | str | optional | yes |  |
| `META_WHATSAPP_PHONE_NUMBER_ID` | str | optional | yes |  |
| `META_WHATSAPP_RATE_LIMIT_PER_SECOND` | int | optional | yes |  |
| `META_WHATSAPP_WEBHOOK_VERIFY_TOKEN` | secret | optional | yes |  |
| `MINIO_ACCESS_KEY` | secret | optional | no |  |
| `MINIO_BUCKET_NAME` | str | optional | no |  |
| `MINIO_ENDPOINT` | str | optional | no |  |
| `MINIO_SECRET_KEY` | secret | optional | no |  |
| `MODEL_L1` | str | optional | no | L1 triage model — simple FAQs / greetings. |
| `MODEL_L1_OVERRIDE` | str | optional | no | Override L1 model identifier. |
| `MODEL_L2` | str | optional | no | L2 RAG-augmented model — moderate complexity. |
| `MODEL_L2_OVERRIDE` | str | optional | no | Override L2 model identifier. |
| `MODEL_L3` | str | optional | no | L3 master agent model — deep consultation / legal. |
| `MODEL_L3_OVERRIDE` | str | optional | no | Override L3 model identifier. |
| `MODEL_ROUTER` | str | optional | no | Default model for intent classification / router tier. |
| `MOYASAR_API_KEY` | secret | optional | yes |  |
| `MOYASAR_BASE_URL` | str | optional | no |  |
| `MOYASAR_PUBLISHABLE_KEY` | secret | optional | yes |  |
| `MOYASAR_SECRET_KEY` | secret | optional | yes |  |
| `MOYASAR_WEBHOOK_SECRET` | secret | optional | yes |  |
| `OPENAI_API_BASE` | str | optional | yes |  |
| `OPENAI_API_KEY` | secret | optional | yes |  |
| `OPENAI_MAX_RETRIES` | int | optional | yes |  |
| `OPENAI_TIMEOUT` | int | optional | yes |  |
| `OPENROUTER_API_KEY` | secret | optional | no |  |
| `OTEL_ENABLED` | flag | optional | yes |  |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | str | optional | yes |  |
| `OTEL_SERVICE_NAME` | str | optional | yes |  |
| `PAYMENT_PROVIDER` | str | optional | yes |  |
| `PGBOUNCER_HOST` | str | optional | yes |  |
| `PGBOUNCER_PORT` | int | optional | yes |  |
| `POSTGRES_DB` | str | optional | yes |  |
| `POSTGRES_HOST` | str | optional | yes |  |
| `POSTGRES_MAX_POOL_SIZE` | int | optional | yes |  |
| `POSTGRES_MIN_POOL_SIZE` | int | optional | yes |  |
| `POSTGRES_PASSWORD` | secret | required | yes |  |
| `POSTGRES_PORT` | int | optional | yes |  |
| `POSTGRES_SSL_MODE` | str | optional | yes |  |
| `POSTGRES_USER` | str | optional | yes |  |
| `PROMETHEUS_ENABLED` | flag | optional | yes |  |
| `PUBLIC_BASE_URL` | str | optional | yes |  |
| `QDRANT_API_KEY` | secret | required | yes |  |
| `QDRANT_GRPC_PORT` | int | optional | yes |  |
| `QDRANT_HOST` | str | optional | yes |  |
| `QDRANT_PORT` | int | optional | yes |  |
| `QDRANT_SEMANTIC_CACHE_COLLECTION` | str | optional | yes |  |
| `QDRANT_SHARED_KNOWLEDGE_COLLECTION` | str | optional | yes |  |
| `QDRANT_TIMEOUT` | int | optional | yes |  |
| `QDRANT_USE_GRPC` | flag | optional | yes |  |
| `RAG_DENSE_TOP_K` | int | optional | yes |  |
| `RAG_MAX_CONTEXT_TOKENS` | int | optional | yes |  |
| `RAG_RERANKED_TOP_K` | int | optional | yes |  |
| `RAG_SPARSE_TOP_K` | int | optional | yes |  |
| `RATE_LIMIT_API_PER_MIN` | int | optional | yes |  |
| `RATE_LIMIT_ENABLED` | flag | optional | yes |  |
| `RATE_LIMIT_LLM_PER_MIN` | int | optional | yes |  |
| `RATE_LIMIT_WEBHOOK_PER_MIN` | int | optional | yes |  |
| `RATE_LIMIT_WINDOW` | int | optional | yes |  |
| `REDIS_DB_CACHE` | int | optional | yes |  |
| `REDIS_DB_CELERY_BROKER` | int | optional | yes |  |
| `REDIS_DB_CELERY_RESULTS` | int | optional | yes |  |
| `REDIS_DB_CONVERSATIONS` | int | optional | yes |  |
| `REDIS_DB_IDEMPOTENCY` | int | optional | yes |  |
| `REDIS_DB_RATE_LIMITING` | int | optional | yes |  |
| `REDIS_HOST` | str | optional | yes |  |
| `REDIS_MAX_CONNECTIONS` | int | optional | yes |  |
| `REDIS_PASSWORD` | secret | required | yes |  |
| `REDIS_PORT` | int | optional | yes |  |
| `REDIS_SSL` | flag | optional | yes |  |
| `REGA_API_BASE_URL` | str | optional | yes |  |
| `REGA_API_KEY` | secret | optional | yes |  |
| `REGA_API_TIMEOUT` | int | optional | yes |  |
| `REGA_VERIFICATION_CACHE_TTL` | int | optional | yes |  |
| `REPORT_DEED_CHECK_PRICE_SAR` | float | optional | yes |  |
| `REPORT_MUNICIPAL_CONSULTING_PRICE_SAR` | float | optional | yes |  |
| `RESEND_API_KEY` | secret | optional | yes |  |
| `RETENTION_API_USAGE_DAYS` | int | optional | yes |  |
| `RETENTION_AUDIT_LOG_DAYS` | int | optional | yes |  |
| `RETENTION_BATCH_LIMIT` | int | optional | yes |  |
| `RETENTION_DELETION_REQUEST_DAYS` | int | optional | yes |  |
| `RETENTION_DRY_RUN` | flag | optional | yes |  |
| `RETENTION_ENABLED` | flag | optional | yes |  |
| `RETENTION_INACTIVE_CUSTOMER_DAYS` | int | optional | yes |  |
| `RETENTION_WARNING_DAYS` | int | optional | yes |  |
| `RETENTION_WEBHOOK_DELIVERY_DAYS` | int | optional | yes |  |
| `S3_ASSETS_BUCKET` | str | optional | yes |  |
| `S3_ENDPOINT_URL` | str | None | optional | yes |  |
| `S3_IMPORTS_BUCKET` | str | optional | yes |  |
| `S3_KNOWLEDGE_BUCKET` | str | optional | yes |  |
| `S3_MEDIA_TEMP_BUCKET` | str | optional | yes |  |
| `S3_SUPPORT_BUCKET` | str | optional | yes |  |
| `S3_USE_PATH_STYLE` | flag | optional | yes |  |
| `S3_VAULT_BUCKET` | str | optional | yes |  |
| `SECRET_KEY` | secret | required | yes |  |
| `SEMANTIC_CACHE_HIT_THRESHOLD` | float | optional | yes |  |
| `SEMANTIC_CACHE_NEAR_HIT_THRESHOLD` | float | optional | yes |  |
| `SENTRY_DSN` | secret | optional | yes |  |
| `SENTRY_ENVIRONMENT` | str | optional | yes |  |
| `SENTRY_PROFILES_SAMPLE_RATE` | float | optional | yes |  |
| `SENTRY_TRACES_SAMPLE_RATE` | float | optional | yes |  |
| `SESSION_STATE_TTL` | int | optional | yes |  |
| `SMTP_HOST` | str | optional | yes |  |
| `SMTP_PASSWORD` | secret | optional | yes |  |
| `SMTP_PORT` | int | optional | yes |  |
| `SMTP_STARTTLS` | flag | optional | no |  |
| `SMTP_USER` | str | optional | yes |  |
| `SOCIAL_COMMENT_RATE_PER_MINUTE` | int | optional | yes |  |
| `SUPPORT_ADMIN_API_KEY` | secret | optional | yes |  |
| `SUPPORT_DOCS_URL` | str | optional | yes |  |
| `SUPPORT_STAFF_EMAILS` | str | optional | yes |  |
| `SUPPORT_TICKETS_PER_HOUR` | int | optional | no |  |
| `SUPPORT_WHATSAPP_NUMBER` | str | optional | yes |  |
| `SUPPORT_ZOOM_URL` | str | optional | yes |  |
| `TAP_SECRET_KEY` | secret | optional | yes |  |
| `TAP_WEBHOOK_SECRET` | secret | optional | yes |  |
| `TEAM_INVITE_TTL_DAYS` | int | optional | no |  |
| `TTS_MAX_CONCURRENT_REQUESTS` | int | optional | no |  |
| `TTS_VOICE_TRIGGER_KEYWORDS` | str | optional | no |  |
| `VAULT_PRESIGNED_URL_TTL_SECONDS` | int | optional | yes |  |
| `VCARD_DORMANT_DELAY_DAYS` | int | optional | yes |  |
| `VCARD_REMINDER_2_DELAY_HOURS` | int | optional | yes |  |
| `VCARD_VALIDATION_TIMEOUT_HOURS` | int | optional | yes |  |
| `VIP_ENGAGEMENT_SCORE_THRESHOLD` | int | optional | yes |  |
| `VIP_MAX_MESSAGES_PER_WEEK` | int | optional | yes |  |
| `VIP_RESUBSCRIBE_COOLDOWN_DAYS` | int | optional | yes |  |
| `VISION_LLM_MODEL` | str | optional | yes |  |
| `WHISPER_API_MODEL` | str | optional | yes |  |
| `WHISPER_MAX_AUDIO_DURATION_SECONDS` | int | optional | yes |  |
| `WHISPER_SELF_HOSTED_ENABLED` | flag | optional | yes |  |
| `WHISPER_SELF_HOSTED_MODEL_SIZE` | str | optional | yes |  |
| `WHISPER_SHORT_AUDIO_THRESHOLD` | int | optional | yes |  |

## Frontend (`omniflow-frontend`)
Build-time variables (`NEXT_PUBLIC_*`) are baked into the bundle: change them → rebuild the image.

| Variable | Kind | Used for |
|---|---|---|
| `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY` | public key | Clerk browser SDK (use the **live** instance key in production) |
| `CLERK_SECRET_KEY` | secret | Clerk middleware / server (never `NEXT_PUBLIC_`) |
| `NEXT_PUBLIC_API_URL` | URL | backend API base, e.g. `https://DOMAIN/api/v1` (also drives the CSP `connect-src`) |
| `PUBLIC_BASE_URL` / `NEXT_PUBLIC_BASE_URL` | URL | site origin for `sitemap.xml`, `robots.txt`, Open Graph/canonical links; empty = relative URLs |

Test-only (Playwright): `E2E_BASE_URL`, `E2E_CLERK_EMAIL`, `E2E_CLERK_PASSWORD`, `PW_CHROMIUM_PATH`, `PW_NO_PROXY`, `HEADED`.

## Ops scripts
`DRILL_SOURCE_URL` (restore drill), `META_HMAC_SECRET` + `WA_PHONE_NUMBER_ID` + `LOADTEST_ALLOW_REMOTE` (load test), `OMNIFLOW_TEST_DATABASE_URL` + `OMNIFLOW_TEST_RLS_URL` (DB-backed tests, scratch DB only).

## Production file
`omniflow-deploy/.env.prod.example` is the template for the server; every variable introduced in night 2 was added to it with the safe default.

## Remaining variables (generated; all optional unless the Where column says otherwise)

| Variable | Default | Where to get it / what it does |
|---|---|---|
| `FEATURE_SALES_CLOSING` | `false` | tuning or provider setting; the default is safe, change only when you know why |
| `FEATURE_VCARD_REMINDERS` | `false` | tuning or provider setting; the default is safe, change only when you know why |
| `GOOGLE_OAUTH_CLIENT_ID` | `` | YouTube channel: Google Cloud Console > APIs & Services > Credentials > OAuth client (Web). See docs/youtube-comments-setup.md. Empty = the YouTube card is hidden from offices. |
| `GOOGLE_OAUTH_CLIENT_SECRET` | `` | same OAuth client as above. SECRET. |
| `LLM_RATE_LIMIT_FALLBACK_MODEL` | `` | tuning or provider setting; the default is safe, change only when you know why |
| `QDRANT_COLLECTION_SUFFIX` | `_ml` | tuning or provider setting; the default is safe, change only when you know why |
| `FEATURE_TIKTOK_CHANNEL` | `false` | TikTok channel switch. OFF by default; the card stays hidden until it is on AND the keys below are set. |
| `TIKTOK_CLIENT_KEY` | `` | TikTok developer-app client key (public). |
| `TIKTOK_CLIENT_SECRET` | `` | TikTok developer-app client secret. SECRET. |
| `TIKTOK_SCOPES` | `user.info.basic` | comma-separated OAuth scopes; the messaging scope name is UNVERIFIED - confirm in TikTok's console. |
| `TIKTOK_API_BASE` | `https://business-api.tiktok.com` | TikTok API host; endpoint paths are UNVERIFIED. |
| `FEATURE_X_CHANNEL` | `false` | X (Twitter) DM channel switch. OFF by default; the card stays hidden until it is on AND the client id/secret are set. PAID per use: read docs/channels.md first. |
| `X_CLIENT_ID` | `` | X developer-app OAuth 2.0 client id. |
| `X_CLIENT_SECRET` | `` | X developer-app OAuth 2.0 client secret. SECRET. |
| `X_SCOPES` | `dm.read dm.write tweet.read users.read offline.access` | space-separated OAuth scopes (offline.access = refresh token; UNVERIFIED name). |
| `X_API_BASE` | `https://api.x.com` | X API host. |
| `X_DM_SEND_COST_HALALAS` | `20` | PLACEHOLDER estimate of what one sent DM costs, in halalas; counted against the office's monthly cap. Set it from the real X bill before enabling. |
| `FEATURE_SMS_CHANNEL` | `false` | SMS channel switch (Twilio-style provider). OFF by default. PAID per message: each office has its own monthly cap. Read docs/channels.md first. |
| `SMS_API_BASE` | `https://api.twilio.com` | SMS provider API host. |
| `SMS_MESSAGE_COST_HALALAS` | `75` | PLACEHOLDER estimate of one SMS in halalas, counted against the office's monthly cap. UNVERIFIED: set it from the real provider bill. The sender ID is NOT an env var: each office enters its own (empty = cannot send). |
| `RATE_LIMIT_CHANNEL_HOOK_PER_MIN` | `600` | TikTok / SMS / Telegram webhooks per client IP per minute. Generous on purpose (providers share IP pools): only a flood is stopped. |
| `MEDIA_PROVIDER` | `groq` | Speech-to-text / image-understanding backend: groq (uses GROQ_API_KEY) or none. Needs FEATURE_MULTIMODAL_VOICE / FEATURE_MULTIMODAL_VISION=true to take effect. |
| `MEDIA_STT_MODEL` | `whisper-large-v3-turbo` | Groq speech model. Not verified against Groq's current model list from the build environment: check console.groq.com before enabling. |
| `MEDIA_VISION_MODEL` | `` | Groq vision model id. EMPTY = image understanding is not configured (images are acknowledged politely, never read). Set a vision-capable model from Groq's current list to turn it on. |
| `MEDIA_MAX_AUDIO_BYTES` | `5000000` | Largest voice note downloaded/transcribed (bytes), checked before the provider call and while streaming. |
| `MEDIA_MAX_AUDIO_SECONDS` | `180` | Longest voice note transcribed (seconds), checked before the provider call. |
| `MEDIA_MAX_IMAGE_BYTES` | `4000000` | Largest image sent to the vision provider (bytes). |
| `MEDIA_HTTP_TIMEOUT_SECONDS` | `20` | Timeout per download / provider request. |
| `MEDIA_MAX_RETRIES` | `2` | Extra attempts after the first for a provider timeout / 5xx, with exponential backoff. |
| `MEDIA_MIN_TRANSCRIPT_CHARS` | `2` | A transcript shorter than this counts as empty (the customer is asked to resend or type). |
| `MEDIA_MIN_CONFIDENCE` | `0.35` | 0..1. A transcript scoring below this is NOT used (derived from Whisper avg_logprob / no_speech_prob). |
| `MEDIA_FAILURE_THRESHOLD` | `2` | Consecutive media failures for one customer before a staff handoff is created. |
| `MEDIA_MONTHLY_SECONDS_CAP` | `3600` | Default per-office monthly cap on transcribed audio seconds (an office can lower/raise it in Settings -> AI -> media). Conservative placeholder: the owner decides the real number. |
| `MEDIA_MONTHLY_IMAGE_CAP` | `100` | Default per-office monthly cap on image-understanding calls. Placeholder. |
| `MEDIA_RETENTION_DEFAULT` | `delete_after_processing` | delete_after_processing (keep only the text) or keep_7_days. |
| `GO_LIVE_GATE_ENABLED` | `false` | OFF: the bot answers regardless of the readiness page. ON: an office's bot stays silent until an admin activates it on the go-live readiness page (existing offices are treated as already activated by migration 0048). |
| `LEGAL_VERSION` | `placeholder-1` | Version label of the terms/privacy text offices accept on the readiness page. Bump it when the lawyer approves new text: offices must accept again. |
| `LLM_FALLBACK_API_KEY` | `` | Second LLM provider key (OpenAI-compatible). Empty = fallback OFF. |
| `LLM_FALLBACK_BASE_URL` | `https://api.groq.com/openai/v1` | Base URL of the fallback provider. |
| `LLM_FALLBACK_MODEL` | `` | Model id used on the fallback provider (required to enable it). |
| `LLM_FALLBACK_TIMEOUT_SECONDS` | `20` | Timeout for one fallback call. |
| `LLM_BREAKER_FAILURE_THRESHOLD` | `5` | Consecutive primary failures that open the circuit breaker. |
| `LLM_BREAKER_COOLDOWN_SECONDS` | `60` | How long the breaker stays open before one probe call. |
