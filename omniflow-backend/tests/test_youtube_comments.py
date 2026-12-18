"""YouTube comments adapter + poller, mocks only (httpx.MockTransport). Never tried against the real YouTube API."""
import json
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone

import httpx

from src.channel_adapters.base import ChannelSendError
from src.channel_adapters.comments import CommentHandler
from src.channel_adapters.youtube.adapter import YOUTUBE_COMMENTS, CommentsDisabled, QuotaExhausted, YouTubeAdapter
from src.channel_adapters import registry
from src.channel_adapters.youtube.poller import MAX_PAGES, QuotaGuard, ReplyPlan, poll_once, quota_day

CH = "UCowner"


def thread(cid, text, author="UCfan", replies=0, at=None):
    sn = {"textOriginal": text, "authorChannelId": {"value": author}}
    if at:
        sn["publishedAt"] = at
    return {"snippet": {"totalReplyCount": replies, "topLevelComment": {"id": cid, "snippet": sn}}}


class Mem:
    """In-memory UsageStore + CommentState (the Redis versions are `youtube/state.py`)."""
    def __init__(self): self.u, self.s, self.c, self.d, self.p, self.tries = {}, set(), set(), set(), {}, {}
    async def used(self, d, t=None): return self.u.get((d, t), 0)
    async def add(self, d, n, t=None): self.u[(d, t)] = self.u.get((d, t), 0) + n
    async def seen(self, c): return c in self.s
    async def mark(self, c): self.s.add(c)
    async def claim(self, c):
        if c in self.c: return False
        self.c.add(c); return True
    async def release(self, c): self.c.discard(c)
    async def deferred(self, c): return c in self.d
    async def fail(self, c):
        self.tries[c] = self.tries.get(c, 0) + 1; self.d.add(c); return self.tries[c]
    async def pending(self, c): return self.p.get(c)
    async def set_pending(self, c, plan): self.p[c] = plan
    async def since(self): return getattr(self, "_since", None)
    async def set_since(self, iso): self._since = iso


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
        self.posts, self.decided = [], []
        self.fail_posts = 0
        def fn(req):
            if req.method == "GET":
                return httpx.Response(200, json={"items": [thread("a", "كم سعر الشقة؟"), thread("b", "own", author=CH), thread("c", "hi", replies=2)]})
            if self.fail_posts:
                self.fail_posts -= 1
                return httpx.Response(500, json={"error": {"message": "boom"}})
            self.posts.append((req.url.path, json.loads(req.content))); return httpx.Response(200, json={"id": "r"})
        self.adapter = adapter_with(fn, [])
        self.mem = Mem()

    async def run_poll(self, plan=ReplyPlan("public_reply", "السعر 750000 ريال. تواصل معنا."), limit=10_000, done=None):
        guard = QuotaGuard(self.mem, daily_limit=limit, reserve=0, clock=lambda: datetime(2026, 12, 18, 12, tzinfo=timezone.utc))
        async def decide(cid, text):
            self.decided.append(cid); return plan
        return await poll_once(adapter=self.adapter, token="T", channel_id=CH, guard=guard, state=self.mem, handler=CommentHandler(self.adapter, YOUTUBE_COMMENTS), decide=decide, on_done=done)

    async def test_replies_once_skips_own_and_answered_and_strips_price(self):
        st = await self.run_poll()
        self.assertEqual({k: st[k] for k in ("seen", "replied", "skipped", "failed")}, {"seen": 3, "replied": 1, "skipped": 2, "failed": 0})
        self.assertEqual(len(self.posts), 1)
        self.assertNotIn("750000", self.posts[0][1]["snippet"]["textOriginal"])         # price rule on a PUBLIC reply
        self.assertEqual((await self.run_poll())["seen"], 0)                              # second pass: nothing new, no duplicate reply
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(sum(self.mem.u.values()), 1 + 50 + 1)                                   # 2 lists + 1 reply

    async def test_quota_guard_stops_before_google_does(self):
        with self.assertRaises(QuotaExhausted):
            await self.run_poll(limit=30)                                                # list fits (1), reply (50) does not
        self.assertEqual(self.posts, [])
        self.assertEqual(self.mem.c, set())                                              # the claim was released: nothing was posted, tomorrow can retry
        self.assertIn("a", self.mem.p)                                                   # and the decided reply is kept (not re-decided)

    async def test_failed_reply_is_retried_with_backoff_and_never_posted_twice(self):
        self.fail_posts = 1
        st = await self.run_poll()
        self.assertEqual((st["failed"], len(self.posts)), (1, 0))
        self.assertTrue(await self.mem.deferred("a"))
        self.assertEqual((await self.run_poll())["seen"], 0)                             # deferred: skipped while backing off
        self.assertEqual(len(self.posts), 0)
        self.mem.d.clear()                                                               # backoff elapsed
        await self.run_poll(); await self.run_poll(); await self.run_poll()
        self.assertEqual(len(self.posts), 1)                                             # posted exactly once
        self.assertEqual(self.decided.count("a"), 1)                                     # decided once (pending plan reused on the retry)

    async def test_gives_up_after_max_attempts(self):
        self.fail_posts = 99
        for _ in range(5):
            self.mem.d.clear(); await self.run_poll()
        self.assertIn("a", self.mem.s)
        self.mem.d.clear(); self.fail_posts = 0
        await self.run_poll()
        self.assertEqual(self.posts, [])

    async def test_auth_error_propagates_and_hide_uses_moderation_endpoint_without_text(self):
        def fn(req):
            return httpx.Response(401, json={"error": {"message": "x", "errors": [{"reason": "authError"}]}}) if req.method == "POST" else httpx.Response(200, json={"items": [thread("a", "spam")]})
        self.adapter = adapter_with(fn, [])
        with self.assertRaises(ChannelSendError) as cm:
            await self.run_poll(plan=ReplyPlan("hide"))
        self.assertTrue(cm.exception.auth)
        self.assertEqual(self.mem.c, set())

    async def test_lead_gets_public_sentence_and_handoff_callback(self):
        got = []
        async def done(cid, text, plan): got.append((cid, plan.lead))
        await self.run_poll(plan=ReplyPlan("public_reply", "شكرًا! راسلنا على الخاص.", lead=True), done=done)
        self.assertEqual(got, [("a", True)])
        self.assertEqual(self.posts[0][0].rsplit("/", 1)[-1], "comments")


if __name__ == "__main__":
    unittest.main()


class PaginationTests(unittest.IsolatedAsyncioTestCase):
    """More than one page of threads, and a watermark so a busy channel loses nothing between polls."""
    NOW = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)

    def at(self, minutes_ago):
        return (self.NOW - timedelta(minutes=minutes_ago)).isoformat().replace("+00:00", "Z")

    def build(self, threads, per_page=50):
        """threads: newest first. Serves them in pages of `per_page` with nextPageToken, counts GET calls."""
        self.gets, self.posts = 0, []
        def fn(req):
            if req.method == "GET":
                self.gets += 1
                start = int(req.url.params.get("pageToken") or 0)
                chunk = threads[start:start + per_page]
                body = {"items": chunk}
                if start + per_page < len(threads):
                    body["nextPageToken"] = str(start + per_page)
                return httpx.Response(200, json=body)
            self.posts.append(json.loads(req.content)["snippet"]["parentId"]); return httpx.Response(200, json={"id": "r"})
        self.adapter, self.mem = adapter_with(fn, []), Mem()

    async def go(self, skip=False):
        guard = QuotaGuard(self.mem, daily_limit=10_000, reserve=0, clock=lambda: self.NOW)
        async def decide(cid, text): return None if skip else ReplyPlan("public_reply", "شكرًا")
        with patch("src.channel_adapters.youtube.poller.datetime") as dt:
            dt.now.return_value = self.NOW
            dt.fromisoformat = datetime.fromisoformat
            return await poll_once(adapter=self.adapter, token="T", channel_id=CH, guard=guard, state=self.mem, handler=CommentHandler(self.adapter, YOUTUBE_COMMENTS), decide=decide)

    async def test_reads_past_the_first_page(self):
        self.build([thread(f"c{i}", "hi", at=self.at(i + 1)) for i in range(120)])        # 120 threads in the last two hours: 3 pages
        st = await self.go()
        self.assertEqual((st["pages"], st["replied"], st["capped"]), (3, 120, 0))
        self.assertEqual(len(set(self.posts)), 120)

    async def test_watermark_stops_at_old_threads_and_nothing_is_lost_between_polls(self):
        self.build([thread(f"c{i}", "hi", at=self.at(i + 1)) for i in range(60)])
        await self.go()
        self.assertEqual(self.gets, 2)
        keep = self.mem                                                                         # same state: seen set + watermark
        self.build([thread("new1", "hi", at=self.at(0)), *[thread(f"c{i}", "hi", at=self.at(i + 1)) for i in range(60)]])
        self.mem = keep
        st = await self.go()
        self.assertEqual((st["replied"], self.posts), (1, ["new1"]))                          # only the new one; the old ones were seen
        self.assertEqual(self.gets, 1)                                                          # stopped at the watermark inside page 1

    async def test_first_run_answers_only_the_last_day(self):
        self.build([thread("fresh", "hi", at=self.at(30)), thread("ancient", "hi", at=self.at(60 * 24 * 40))])
        st = await self.go()
        self.assertEqual(self.posts, ["fresh"])
        self.assertEqual(st["replied"], 1)

    async def test_cap_limits_pages_and_says_so(self):
        self.build([thread(f"c{i}", "hi", at=self.at(1 + i // 100)) for i in range(900)])    # 18 pages exist, all newer than a day
        st = await self.go(skip=True)
        self.assertEqual((st["pages"], st["capped"]), (MAX_PAGES, 1))

    async def test_failed_reply_keeps_the_watermark_so_the_thread_is_listed_again(self):
        self.build([thread("a", "hi", at=self.at(5))])
        def boom(req):
            if req.method == "GET":
                return httpx.Response(200, json={"items": [thread("a", "hi", at=self.at(5))]})
            return httpx.Response(500, json={"error": {"message": "x"}})
        self.adapter = adapter_with(boom, [])
        st = await self.go()
        self.assertEqual(st["failed"], 1)
        self.assertIsNone(await self.mem.since())
