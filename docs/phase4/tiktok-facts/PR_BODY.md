## Task 10 — TikTok facts

**Nothing in the TikTok adapter or its documentation was changed.**

The official TikTok Business Messaging documentation could not be reached from this environment (`developers.tiktok.com` and `business-api.tiktok.com` were refused by the network policy, HTTP 403 at the proxy), and the rule for this task was to change facts only from the official docs. No third-party or remembered source was used instead.

State of the code (unchanged): the TikTok channel stays behind `FEATURE_TIKTOK_CHANNEL` (OFF); its webhook answers 404 while off (confirmed again by the Task 7 smoke test) and rejects unauthenticated calls when on. Any statement in the code or docs about TikTok scopes, message types, the 24-hour window or webhook signing remains **unverified** against the official documentation.
