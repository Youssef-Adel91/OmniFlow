## الرسائل الصوتية والصور على كل القنوات (Task 1)

### What changed
- `src/shared/services/media/`: provider interface (`MediaProvider`), Groq provider (Whisper `whisper-large-v3-turbo`, Arabic hint; vision only when `MEDIA_VISION_MODEL` is set), safe downloaders (WhatsApp Cloud 2-step with the office token, Telegram via the existing downloader, Instagram/Messenger signed CDN links: https + host allow-list + public-IP check, no redirects), Ogg/Opus + WAV duration measurement (no ffmpeg), and `pipeline.process()`.
- The semantic router calls the pipeline BEFORE routing: a transcript becomes a normal typed message (`transcribed=True`, message stored with the text, default retention drops the file reference). Failures become a fixed polite L0 reply (first time) and a required staff handoff (second consecutive failure). Empty / low-confidence transcripts are never answered from.
- Limits (size, duration) enforced before the provider; timeout + retries with backoff; no token / URL / transcript in logs or exception text (tested).
- Metering: per-office monthly audio seconds and image calls (Redis, flushed to `usage_counters`), per-office cap in new `media` preferences section (+ default env caps), degrade-to-"please type" + one admin notification per month per kind.
- Images: description appended as labelled context (never identifies people); no vision → polite acknowledgement; skipped entirely inside a consultation pack (approved-reply behaviour unchanged).
- Migration `0047_media_pipeline`: `messages.transcribed`, `usage_counters.media_seconds/image_calls`, `tenant_preferences.media`.
- UI: Settings → AI → "Voice notes & images" card (Arabic/English, shows WHY a feature is off, usage bars); inbox label on transcripts.
- Docs: `docs/privacy-media.md` (Arabic + English), `docs/phase4/OWNER_TODO.md`, env docs.

### How tested
- `tests/test_media_pipeline.py` (fake provider, mocked platforms, MockTransport) and `tests/test_media_db.py` (real PostgreSQL). Frontend: `tests/media-status.test.cjs`, `tsc`, `eslint`.
- See the numbers in docs/phase4/REPORT_AR.md.

### NOT verified
- Never called a real Groq endpoint (key not available here): the request shape is tested against a mock only. The model name `whisper-large-v3-turbo` and the vision model name were NOT checked against Groq's current list.
- Never called real WhatsApp / Telegram / Meta media endpoints. The WhatsApp two-step download follows the documented Cloud API flow but is untested against Meta.
- Duration of formats other than Ogg/Opus and WAV (mp3/m4a/amr) cannot be measured: for those only the declared duration (when the platform gives one) and the size limit apply.
- `LiveGroqTest` is skipped unless `GROQ_API_KEY` and `MEDIA_LIVE_TEST_AUDIO` are set.
