"""The channel contract: every registered adapter implements the required methods, declared capabilities match real methods, and every live channel is registered."""
import unittest

from src.channel_adapters import registry
from src.channel_adapters.base import ChannelAdapter, SupportsComments
from src.channel_adapters.registry import ChannelSpec
from src.shared.core.enums import Channel
from src.shared.services import channel_health

LIVE = {Channel.WHATSAPP, Channel.INSTAGRAM, Channel.MESSENGER, Channel.TELEGRAM, Channel.YOUTUBE, Channel.TIKTOK, Channel.X, Channel.SMS}      # channels an office can use (TikTok behind a flag, off by default); Snapchat / Web are out of v1


class RegistryTests(unittest.TestCase):
    def test_every_entry_is_valid(self):
        for spec in registry.REGISTRY.values():
            self.assertEqual(registry.problems(spec), [], spec.channel)

    def test_every_live_channel_is_registered_and_nothing_else_pretends_to_be(self):
        self.assertEqual(set(registry.REGISTRY), LIVE)

    def test_health_keys_exist_in_channel_health(self):
        self.assertEqual(set(registry.HEALTH_KEYS), set(channel_health.CHANNELS))
        for spec in registry.REGISTRY.values():
            self.assertEqual(channel_health.health_channel(spec.channel), spec.health_key, spec.channel)

    def test_registered_adapters_satisfy_the_protocol(self):
        for spec in registry.REGISTRY.values():
            if spec.adapter is not None:
                self.assertIsInstance(registry.adapter_for(spec.channel, webhook_secret="x"), ChannelAdapter)
                self.assertEqual(registry.adapter_for(spec.channel, webhook_secret="x").name, spec.channel.value)

    def test_the_check_really_fails_for_a_broken_adapter(self):
        class NoSend:
            name = "x"
            def verify(self, headers, raw_body): return True
            def parse(self, payload, tenant_id): return []

        class Lies(NoSend):
            async def send_text(self, token, to, text): return None

        broken = ChannelSpec(Channel.WEB, "x", None, "assisted_only", "telegram", frozenset({"text"}), NoSend)
        self.assertTrue(any("send_text" in p for p in registry.problems(broken)))
        lying = ChannelSpec(Channel.WEB, "x", None, "assisted_only", "telegram", frozenset({"text", "comments"}), Lies)
        self.assertTrue(any("comments" in p for p in registry.problems(lying)))
        undeclared = type("Extra", (Lies,), {"reply_to_comment": lambda self, t, c, x: None})
        self.assertTrue(any("not declared" in p for p in registry.problems(ChannelSpec(Channel.WEB, "x", None, "assisted_only", "telegram", frozenset({"text"}), undeclared))))
        self.assertEqual(registry.problems(ChannelSpec(Channel.WEB, "x", None, "assisted_only", "telegram", frozenset({"text"}), Lies)), [])
        self.assertTrue(isinstance(undeclared(), SupportsComments))


if __name__ == "__main__":
    unittest.main()
