## feat/telegram-media
Base: `fix/youtube-polish` (stack; PR #88 not yet in main).

- Voice notes and photos from private Telegram chats are now stored + published (reference `tgfile:<file_id>`, same idea as WhatsApp `waid:`) instead of being dropped; limits enforced at parse time (voice <=10MB/<=600s, photo <=5MB, largest size that fits).
- `telegram/media.py`: `getFile` + guarded download (declared size checked before, bytes counted while streaming, 5s connect / 15s read / 30s overall, file-path allow-list, safe types inline only). Used by a new on-demand endpoint `GET /conversations/{cid}/messages/{mid}/media`.
- Token safety: the file URL holds the bot token. Never logged, never in an error, and (found by a test) not left in `__context__`: both `media.py` and the existing `adapter._call` now raise outside the `except` block. httpx/httpcore loggers forced to WARNING.
- **Finding:** the "existing WhatsApp audio/media pipeline" only stores references; no Whisper/vision worker exists (flags off). Telegram voice therefore gets WhatsApp's polite "please write" reply; nothing is transcribed. Not built here.
- Tests: `tests/test_telegram_media.py` (parse limits, downloads, lying size, bad paths, timeouts, no token in the exception chain, webhook persistence, endpoint headers/errors). Mock only; frontend not changed.
