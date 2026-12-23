"""One error type for the whole media pipeline. `reason` is a fixed word: it NEVER carries a URL, a token or provider text, so it is always safe to log."""
from __future__ import annotations

REASONS = frozenset({
    "disabled",          # feature flag off / provider "none" / no key
    "too_large",         # over the size limit (declared or while streaming)
    "too_long",          # over the duration limit
    "bad_media",         # unsupported / unsafe / malformed
    "download_failed",   # could not fetch from the platform
    "provider_failed",   # speech/vision provider error after retries
    "timeout",
    "empty",             # the provider returned no usable text
    "low_confidence",
    "cap_reached",       # the office's monthly media cap
})


class MediaError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason if reason in REASONS else "provider_failed"

    def __str__(self) -> str:        # exceptions are logged by str(): keep it to the fixed word
        return self.reason
