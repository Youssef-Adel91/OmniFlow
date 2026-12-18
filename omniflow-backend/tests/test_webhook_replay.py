"""Replay protection where the platform gives a timestamp: Clerk (svix) must refuse an old signed request, TikTok has its own window (tests/test_tiktok_channel.py). Platforms with no timestamp
(Meta, Telegram, SMS, the payment provider) are protected by storing the message / event id once, documented in docs/security-audit.md."""
import time
from datetime import datetime, timezone
import unittest

from svix.webhooks import Webhook, WebhookVerificationError

import tests  # noqa: F401


class SvixReplay(unittest.TestCase):
    def test_a_signed_request_from_an_hour_ago_is_refused_a_fresh_one_passes(self):
        secret = "whsec_" + "dGVzdC1zZWNyZXQtZm9yLXN2aXg="  # pragma: allowlist secret (fake Svix test value)
        wh, body = Webhook(secret), '{"type":"user.created"}'
        def headers(age):
            ts = int(time.time()) - age
            return {"svix-id": "msg_1", "svix-timestamp": str(ts), "svix-signature": wh.sign("msg_1", datetime.fromtimestamp(ts, tz=timezone.utc), body)}
        self.assertEqual(wh.verify(body, headers(0)), {"type": "user.created"})
        with self.assertRaises(WebhookVerificationError):
            wh.verify(body, headers(3600))


if __name__ == "__main__":
    unittest.main()
