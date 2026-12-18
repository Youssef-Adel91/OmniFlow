"""YouTube comments adapter + poller, mocks only (httpx.MockTransport). Never tried against the real YouTube API."""
import json
import unittest
from datetime import datetime, timezone

import httpx

from src.channel_adapters.base import ChannelSendError
from src.channel_adapters.comments import CommentHandler
from src.channel_adapters.youtube.adapter import YOUTUBE_COMMENTS, CommentsDisabled, QuotaExhausted, YouTubeAdapter
from src.channel_adapters import registry
from src.channel_adapters.youtube.poller import QuotaGuard, poll_once, quota_day

CH = "UCowner"


def thread(cid, text, author="UCfan", replies=0):
    return {"snippet": {"totalReplyCount": replies, "topLevelComment": {"id": cid, "snippet": {"textOriginal": text, "authorChannelId": {"value": author}}}}}


class Mem:
    def __init__(self): self.u, self.s = {}, set()
    async def used(self, d): return self.u.get(d, 0)
    async def add(self, d, n): self.u[d] = self.u.get(d, 0) + n
    async def seen(self, c): return c in self.s
    async def mark(self, c): self.s.add(c)


def adapter_with(handler_fn, log):
    def h(req: httpx.Request):
        log.append(req)
        return handler_fn(req)
    return YouTubeAdapter(client=httpx.AsyncClient(transport=httpx.MockTransport(h)))


class AdapterTests(unittest.IsolatedAsyncioTestCase):
    async def test_reply_sends_bearer_and_parent_and_never_leaks_token_in_url(self):
        log = []
        a = adapter_with(lambda r: httpx.Response(200, json={"id": "new1"}), log)
        self.assertEqual(await a.reply_to_comment("TOK", "c1", "أهلا"), "new1")
        self.assertEqual(log[0].headers["authorization"], "Bearer TOK")
        self.assertNotIn("TOK", str(log[0].url))
        self.assertEqual(json.loads(log[0].content)["snippet"]["parentId"], "c1")

    async def test_error_mapping(self):
        def err(status, reason):
            return adapter_with(lambda r: httpx.Response(status, json={"error": {"message": "x", "errors": [{"reason": reason}]}}), [])
        with self.assertRaises(ChannelSendError) as cm:
            await err(401, "authError").hide_comment("T", "c")
        self.assertTrue(cm.exception.auth)
        with self.assertRaises(QuotaExhausted):
            await err(403, "quotaExceeded").reply_to_comment("T", "c", "x")
        with self.assertRaises(CommentsDisabled):
            await err(403, "commentsDisabled").list_threads("T", CH)

    def test_registry_style_checks(self):
        self.assertTrue(YOUTUBE_COMMENTS.replies_public and not YOUTUBE_COMMENTS.replies_private)
        from src.channel_adapters.registry import ChannelSpec, COMMENT_FLAG_METHOD
        for flag, m in COMMENT_FLAG_METHOD.items():
            self.assertEqual(callable(getattr(YouTubeAdapter, m, None)), getattr(YOUTUBE_COMMENTS, flag), flag)

    def test_quota_day_is_pacific_ish(self):
        self.assertEqual(quota_day(datetime(2026, 12, 18, 7, 59, tzinfo=timezone.utc)), "2026-12-17")
        self.assertEqual(quota_day(datetime(2026, 12, 18, 8, 0, tzinfo=timezone.utc)), "2026-12-18")


class PollerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.posts = []
        def fn(req):
            if req.method == "GET":
                return httpx.Response(200, json={"items": [thread("a", "كم سعر الشقة؟"), thread("b", "own", author=CH), thread("c", "hi", replies=2)]})
            self.posts.append(json.loads(req.content)); return httpx.Response(200, json={"id": "r"})
        self.adapter = adapter_with(fn, [])
        self.mem = Mem()

    async def run_poll(self, reply, limit=10_000):
        guard = QuotaGuard(self.mem, daily_limit=limit, reserve=0, clock=lambda: datetime(2026, 12, 18, 12, tzinfo=timezone.utc))
        h = CommentHandler(self.adapter, YOUTUBE_COMMENTS)
        async def gen(t): return reply
        return await poll_once(adapter=self.adapter, token="T", channel_id=CH, guard=guard, seen=self.mem, handler=h, generate_reply=gen)

    async def test_replies_once_skips_own_and_answered_and_strips_price(self):
        st = await self.run_poll("السعر 750000 ريال. تواصل معنا.")
        self.assertEqual(st, {"seen": 3, "replied": 1, "skipped": 2})
        self.assertEqual(len(self.posts), 1)
        self.assertNotIn("750000", self.posts[0]["snippet"]["textOriginal"])
        self.assertEqual(await self.run_poll("x"), {"seen": 0, "replied": 0, "skipped": 0})      # second pass: nothing new, no duplicate reply
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(sum(self.mem.u.values()), 1 + 50 + 1)                                   # 2 lists + 1 reply

    async def test_quota_guard_stops_before_google_does(self):
        with self.assertRaises(QuotaExhausted):
            await self.run_poll("رد", limit=30)                                                  # list fits (1), reply (50) does not
        self.assertEqual(self.posts, [])


if __name__ == "__main__":
    unittest.main()
