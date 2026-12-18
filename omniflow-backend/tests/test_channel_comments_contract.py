"""Comments contract: registry declarations match adapter methods; the shared handler enforces 'no price in a public comment' for any platform. Mocks only."""
import unittest

from src.channel_adapters import registry
from src.channel_adapters.comments import CommentCaps, CommentHandler, CommentPolicy, plan, sanitize
from src.channel_adapters.registry import ChannelSpec
from src.shared.core.enums import Channel


class FakeYT:
    name = "fake"
    def __init__(self): self.calls = []
    def verify(self, h, b): return True
    def parse(self, p, t): return []
    async def send_text(self, token, to, text): return None
    async def reply_to_comment(self, token, cid, text): self.calls.append(("public", cid, text)); return "r1"
    async def send_private_reply(self, token, cid, text): self.calls.append(("private", cid, text)); return "d1"
    async def hide_comment(self, token, cid): self.calls.append(("hide", cid))


def spec(caps, adapter=FakeYT, cap=frozenset({"text", "comments"})):
    return ChannelSpec(Channel.WEB, "x", None, "assisted_only", "telegram", cap, adapter, comment_caps=caps)


class RegistryDeclarations(unittest.TestCase):
    def test_meta_channels_declare_todays_behaviour(self):
        for ch in (Channel.INSTAGRAM, Channel.MESSENGER):
            c = registry.REGISTRY[ch].comment_caps
            self.assertTrue(c.receives and c.replies_public and c.replies_private and c.hides and not c.deletes)

    def test_comments_capability_and_caps_must_agree(self):
        self.assertTrue(registry.problems(spec(None)))                                              # comments declared, no caps
        self.assertTrue(registry.problems(spec(CommentCaps(replies_public=True), cap=frozenset({"text"}))))  # caps without capability
        self.assertTrue(registry.problems(spec(CommentCaps(receives=True))))                       # caps that do nothing
        self.assertEqual(registry.problems(spec(CommentCaps(receives=True, replies_public=True, replies_private=True, hides=True))), [])

    def test_declared_flag_without_method_fails(self):
        self.assertTrue(any("delete_comment" in p for p in registry.problems(spec(CommentCaps(replies_public=True, deletes=True)))))


class Policy(unittest.TestCase):
    def test_price_stripped_from_public_but_not_when_policy_allows_private(self):
        t = "الشقة ممتازة. سعرها 500000 ريال."
        self.assertTrue(sanitize(t, public=True)[1])
        self.assertNotIn("500000", sanitize(t, public=True)[0])
        self.assertTrue(sanitize(t, public=False)[1])                                              # default: no price in private either
        self.assertEqual(sanitize(t, public=False, policy=CommentPolicy(price_in_private=True)), (t, False))

    def test_plan_downgrades(self):
        self.assertEqual(plan(CommentCaps(replies_private=True), "public_reply"), "private_reply")
        self.assertEqual(plan(CommentCaps(hides=True), "public_reply"), "ignore")
        self.assertEqual(plan(CommentCaps(hides=True), "hide"), "hide")


class Handler(unittest.IsolatedAsyncioTestCase):
    async def test_public_reply_never_carries_a_price_and_is_audited(self):
        a, audit = FakeYT(), []
        async def on_audit(*x): audit.append(x)
        h = CommentHandler(a, CommentCaps(receives=True, replies_public=True))
        act, rid = await h.act("tok", "c1", "public_reply", "مرحبا. السعر 900 ريال.", on_audit=on_audit)
        self.assertEqual((act, rid), ("public_reply", "r1"))
        self.assertNotIn("900", a.calls[0][2])
        self.assertTrue(audit[0][2])

    async def test_unsupported_action_is_ignored_and_length_capped(self):
        a = FakeYT()
        h = CommentHandler(a, CommentCaps(replies_public=True, max_public_len=5))
        self.assertEqual((await h.act("t", "c", "hide"))[0], "ignore")
        await h.act("t", "c", "public_reply", "مرحبا بك يا صديقي")
        self.assertEqual(len(a.calls[0][2]), 5)
        self.assertEqual(a.calls, a.calls[:1])

    async def test_declared_but_missing_method_raises(self):
        class Bare:  # no delete_comment
            pass
        with self.assertRaises(TypeError):
            await CommentHandler(Bare(), CommentCaps(deletes=True)).act("t", "c", "delete")


if __name__ == "__main__":
    unittest.main()
