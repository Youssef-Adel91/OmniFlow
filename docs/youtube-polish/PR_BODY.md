## fix/youtube-polish
Base: `chore/env-and-docs-sync` (stack; PR #88 not yet in main).

1. **Pagination + watermark** (`youtube/poller.py`, `state.py`): up to 10 pages x 50 threads per pass, stops at the first thread older than the stored "newest covered" time (Redis `yt:since:<tenant>`); the watermark does not advance while a reply failed/is backing off, so those threads are listed again. First connection answers only the last 24 h. Known ceiling: >500 new threads between two polls loses the oldest (`capped=1` in the stats).
2. **Return to the starting page** (`oauth.py`, `channel_connect.py`, frontend `startYoutubeConnect`): `?next=` stored in the signed one-time state; only plain relative paths (`/en/settings`) pass, validated on save AND on read; everything else -> `/ar/settings`. No open redirect (tests: absolute URL, `//host`, backslash, query, dots, encodings, control chars, planted Redis value).
3. **`poll_all` end-to-end test on real PostgreSQL (RLS role) + Redis** (`tests/test_youtube_poll_all_db.py`): two offices answered, needs_renewal office untouched, `last_polled_at` written, no double reply on the second pass, per-office and global quota counted, global exhaustion stops everyone.
4. **Card hidden when Google OAuth is not configured** (decision: hide, not "قريبًا" - a button that can only fail creates support tickets and promises a feature that is not ready). An office already linked keeps its card so it can disconnect.

Checks run: `test_youtube*` 42 OK; DB test OK against throwaway postgres:16 + redis:7; frontend type-check clean, `channels.test.cjs` 21/21. Full suite result is in the final report. Never tried against real Google/YouTube.
