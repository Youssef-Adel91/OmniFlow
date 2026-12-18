"""Telegram is free (not counted in the plan's `channels` limit); WhatsApp / Meta pages still are. No database needed."""
import unittest
from unittest.mock import AsyncMock, patch

from src.shared.services.billing import quotas


class UncountedChannelsTest(unittest.IsolatedAsyncioTestCase):
    def test_only_telegram_is_uncounted(self):
        self.assertEqual(quotas.UNCOUNTED_CHANNELS, {"telegram"})

    async def test_telegram_never_hits_the_limit_even_when_plan_is_full(self):
        with patch.object(quotas, "limits_of", AsyncMock(return_value={"channels": 1})), \
             patch.object(quotas, "channels_in_use", AsyncMock(return_value=1)):
            await quotas.ensure_channel_slot(None, None, "telegram")  # session=None: it must return before touching the DB

    async def test_whatsapp_and_meta_page_still_counted(self):
        session = AsyncMock()
        session.scalar.return_value = None  # tenant has neither channel connected yet
        with patch.object(quotas, "limits_of", AsyncMock(return_value={"channels": 1})), \
             patch.object(quotas, "channels_in_use", AsyncMock(return_value=1)):
            for kind in ("whatsapp", "meta_page"):
                with self.assertRaises(quotas.QuotaExceeded, msg=kind):
                    await quotas.ensure_channel_slot(session, None, kind)


if __name__ == "__main__":
    unittest.main()
