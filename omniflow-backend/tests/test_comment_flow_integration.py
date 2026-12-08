"""Comment replies, end to end (Meta, Redis and the database simulated):

    comment webhook  ->  queued event  ->  outbound dispatcher  ->  Graph calls

Facebook and Instagram, both: the public reply never carries a price, the price reaches the commenter privately only when the office allowed it,
and nothing at all happens while the platform flag FEATURE_SOCIAL_COMMENT_REPLIES is off or the office has not switched comment replies on.
"""
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from src.ai_workers.outbound_dispatcher import worker as dispatcher
from src.channel_adapters.instagram import client as ig_client
from src.channel_adapters.instagram import comment_moderation as mod
from src.shared.events.outbound import OutboundMessage
from tests import test_instagram_webhook as igw          # module import: the test classes inside must not be collected a second time
from tests.test_comment_replies import IngestionTestCase
from tests.test_instagram_webhook import feed_comment_payload, ig_comment_payload

PRICE_ANSWER = "السعر 850,000 ريال والمعاينة متاحة"
FB_COMMENT, IG_COMMENT = "123_456", "17858893269000001"


class CommentFlowTests(IngestionTestCase):
    setUp = igw.OutboundInstagramTests.setUp
    patches = igw.OutboundInstagramTests.patches

    async def run_flow(self, payload, answer=PRICE_ANSWER, *, flag=True, enabled=True, mode="public_reply", **pref):
        """Webhook -> (queued event) -> dispatcher. Returns (events, graph calls, private-reply mock)."""
        self.start(flag=flag, enabled=enabled, mode=mode, extra=pref)
        self.assertEqual((await self.post(payload)).status_code, 200)          # Meta must always get 200
        events = self.events()
        graph = {"send_comment_reply": AsyncMock(return_value={"id": "fb-reply"}), "send_instagram_comment_reply": AsyncMock(return_value={"id": "ig-reply"}),
                 "send_message": AsyncMock()}
        private = AsyncMock(return_value={"message_id": "pm1"})
        if not events:
            return events, graph, private
        ev = events[0]
        out = OutboundMessage(tenant_id=ev.tenant_id, channel=ev.channel.value, customer_phone=ev.platform_user_id, platform_conversation_id=ev.platform_conversation_id,
                              reply_target_type=ev.reply_target_type, text=answer, source_event_id=uuid.uuid4(), routing_tier_used="L1", model_used="m")
        await self.dispatch_out(out, graph, private)
        return events, graph, private

    async def dispatch_out(self, msg, graph, private):
        record = SimpleNamespace(value=msg.to_kafka_bytes(), key=b"k", topic="out", partition=0, offset=1)
        ctx = list(self.patches(self.tenant)) + [patch.object(ig_client, n, m) for n, m in graph.items()] + [patch.object(ig_client, "send_private_reply", private)]
        for p in ctx:
            p.start()
        try:
            await dispatcher.OutboundDispatcherWorker().process_message(record)
        finally:
            for p in ctx:
                p.stop()

    def public_text(self, graph):
        for name in ("send_comment_reply", "send_instagram_comment_reply"):
            if graph[name].await_count:
                return graph[name].await_args.kwargs["text"]
        return None

    # ── the happy path, both platforms ───────────────────────────────────────
    async def test_facebook_comment_public_reply_has_no_price_and_nothing_goes_private_by_default(self):
        events, graph, private = await self.run_flow(feed_comment_payload(comment_id=FB_COMMENT))
        self.assertEqual([e.reply_target_type for e in events], ["comment"])
        graph["send_comment_reply"].assert_awaited_once()
        self.assertEqual(self.public_text(graph), mod.PUBLIC_FALLBACK_NO_DM)
        self.assertNotIn("850", self.public_text(graph))
        private.assert_not_awaited()

    async def test_instagram_comment_public_reply_has_no_price_and_nothing_goes_private_by_default(self):
        events, graph, private = await self.run_flow(ig_comment_payload(comment_id=IG_COMMENT))
        self.assertEqual([e.reply_target_type for e in events], ["instagram_comment"])
        graph["send_instagram_comment_reply"].assert_awaited_once()
        graph["send_comment_reply"].assert_not_awaited()
        self.assertNotIn("850", self.public_text(graph))
        private.assert_not_awaited()

    async def test_facebook_price_goes_privately_when_the_office_allowed_it(self):
        _events, graph, private = await self.run_flow(feed_comment_payload(comment_id=FB_COMMENT), allow_price_in_private=True, public_template="شكراً {name}، التفاصيل على الخاص")
        self.assertNotIn("850", self.public_text(graph))
        self.assertIn("الخاص", self.public_text(graph))
        private.assert_awaited_once()
        self.assertEqual(private.await_args.args[1], FB_COMMENT)
        self.assertIn("850,000", private.await_args.args[2])

    async def test_instagram_price_goes_privately_when_the_office_allowed_it(self):
        _events, graph, private = await self.run_flow(ig_comment_payload(comment_id=IG_COMMENT), allow_price_in_private=True)
        self.assertNotIn("850", self.public_text(graph))
        private.assert_awaited_once()
        self.assertEqual(private.await_args.args[1], IG_COMMENT)
        self.assertIn("850,000", private.await_args.args[2])

    async def test_a_price_free_answer_is_posted_publicly_as_written(self):
        _events, graph, private = await self.run_flow(feed_comment_payload(comment_id=FB_COMMENT), answer="أهلاً بك، راسلنا للتفاصيل")
        self.assertEqual(self.public_text(graph), "أهلاً بك، راسلنا للتفاصيل")
        private.assert_not_awaited()

    async def test_private_dm_mode_never_posts_publicly(self):
        for payload in (feed_comment_payload(comment_id=FB_COMMENT), ig_comment_payload(comment_id=IG_COMMENT)):
            events, graph, private = await self.run_flow(payload, mode="private_dm")
            self.assertEqual([e.reply_target_type for e in events], ["comment_private"])
            private.assert_awaited_once()
            self.assertIsNone(self.public_text(graph))

    # ── the switches ─────────────────────────────────────────────────────────
    async def test_platform_flag_off_means_no_event_and_no_graph_call_on_either_platform(self):
        for payload in (feed_comment_payload(comment_id=FB_COMMENT), ig_comment_payload(comment_id=IG_COMMENT)):
            events, graph, private = await self.run_flow(payload, flag=False, allow_price_in_private=True)
            self.assertEqual(events, [])
            self.assertEqual(self.persist.await_count, 0)
            self.assertTrue(all(m.await_count == 0 for m in graph.values()))
            private.assert_not_awaited()

    async def test_office_not_switched_on_means_no_event_and_no_graph_call_on_either_platform(self):
        for payload in (feed_comment_payload(comment_id=FB_COMMENT), ig_comment_payload(comment_id=IG_COMMENT)):
            events, graph, private = await self.run_flow(payload, enabled=False)
            self.assertEqual(events, [])
            self.assertEqual(self.persist.await_count, 0)
            self.assertTrue(all(m.await_count == 0 for m in graph.values()))
            private.assert_not_awaited()

    # ── the price rule also holds for the private reply ──────────────────────
    async def test_a_private_reply_carries_no_price_unless_the_office_allowed_it(self):
        for payload, cid in ((feed_comment_payload(comment_id=FB_COMMENT), FB_COMMENT), (ig_comment_payload(comment_id=IG_COMMENT), IG_COMMENT)):
            _events, graph, private = await self.run_flow(payload, mode="private_dm")
            private.assert_awaited_once()
            self.assertEqual(private.await_args.args[1], cid)
            self.assertIn(mod.PRICE_NOTICE, private.await_args.args[2])
            self.assertNotIn("850", private.await_args.args[2])
            self.assertNotRegex(private.await_args.args[2], r"[0-9٠-٩]|ريال")
            self.assertIsNone(self.public_text(graph))

    async def test_a_private_reply_keeps_the_full_answer_when_the_office_allowed_prices_privately(self):
        _events, _graph, private = await self.run_flow(feed_comment_payload(comment_id=FB_COMMENT), mode="private_dm", allow_price_in_private=True)
        self.assertIn("850,000", private.await_args.args[2])

    async def test_a_price_free_private_reply_is_sent_as_written(self):
        _events, _graph, private = await self.run_flow(feed_comment_payload(comment_id=FB_COMMENT), answer="أهلاً بك، حدّثنا عن طلبك", mode="private_dm")
        self.assertEqual(private.await_args.args[2], "أهلاً بك، حدّثنا عن طلبك")
