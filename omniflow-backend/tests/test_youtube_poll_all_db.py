"""`poll_all` end to end on a REAL PostgreSQL (row-level security as the non-superuser app role) and a real Redis: two offices + one that needs renewal + one revoked
connection, a mocked YouTube (httpx.MockTransport). Proves: every active office is polled and answered, a needs_renewal row is left alone, `last_polled_at` is written,
nothing is answered twice on the next pass, and quota is counted per office. Never talks to Google."""
import json
import os
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx

import tests  # noqa: F401  (test environment)
from src.channel_adapters.youtube import service
from src.channel_adapters.youtube.adapter import YouTubeAdapter
from src.shared.redis_client import redis_mgr
from src.shared.security.crypto import encrypt_secret

DB_URL = os.environ.get("OMNIFLOW_TEST_DATABASE_URL")
RLS_URL = os.environ.get("OMNIFLOW_TEST_RLS_URL")


class MemUsage:
    def __init__(self): self.u = {}
    async def used(self, day, tenant=None): return self.u.get((day, tenant), 0)
    async def add(self, day, units, tenant=None): self.u[(day, tenant)] = self.u.get((day, tenant), 0) + units


@unittest.skipUnless(DB_URL and RLS_URL, "needs OMNIFLOW_TEST_DATABASE_URL + OMNIFLOW_TEST_RLS_URL (non-superuser: RLS is the tenant guard)")
class PollAllDb(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from sqlalchemy import text
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        for attr in ("_started",):
            setattr(redis_mgr, attr, False)
        redis_mgr._conv_pool = redis_mgr._rl_pool = redis_mgr._idem_pool = redis_mgr._cache_pool = None
        await redis_mgr.start()
        if not await redis_mgr.ping():
            await redis_mgr.stop()
            self.skipTest("Redis not reachable")
        self.text = text
        self.admin, self.app_engine = create_async_engine(DB_URL), create_async_engine(RLS_URL)
        self.Admin, self.App = async_sessionmaker(self.admin, expire_on_commit=False), async_sessionmaker(self.app_engine, expire_on_commit=False)
        self.tenants = {k: uuid.uuid4() for k in ("a", "b", "renew")}
        self.comments = {k: f"Ugx{uuid.uuid4().hex[:18]}" for k in ("a", "b")}
        self.channels = {k: f"UC{uuid.uuid4().hex[:20]}" for k in self.tenants}
        far = datetime.now(timezone.utc) + timedelta(hours=1)
        async with self.Admin() as s:
            for k, t in self.tenants.items():
                await s.execute(text("INSERT INTO tenants (tenant_id,business_name,fal_license_number,subscription_tier,status,max_ai_conversations,onboarding_status,created_at,updated_at) "
                                     "VALUES (:t,:n,:f,'starter','active',100,'completed',now(),now())"), {"t": t, "n": f"شركة {k}", "f": f"FAL-{t.hex[:8]}"})
                await s.execute(text("INSERT INTO youtube_connections (tenant_id,channel_id,channel_title,status,refresh_token_enc,access_token_enc,access_expires_at) "
                                     "VALUES (:t,:c,'قناة',:st,:r,:a,:e)"),
                                {"t": t, "c": self.channels[k], "st": "needs_renewal" if k == "renew" else "active", "r": encrypt_secret("refresh-" + k), "a": encrypt_secret("access-" + k), "e": far})
            await s.commit()
        self.gets, self.posts = [], []
        from src.shared.core.config import get_settings
        from src.channel_adapters.instagram import comment_policy
        for p in (patch("src.shared.db.session.AsyncSessionFactory", self.App), patch.object(get_settings(), "feature_social_comment_replies", True),
                  patch.object(comment_policy.tenant_prefs, "get_prefs", self._prefs)):        # the platform flag AND the office's own switch are both ON
            p.start()
            self.addCleanup(p.stop)

    @staticmethod
    async def _prefs(_tenant):
        return {"social_comments": {"enabled": True}}

    async def asyncTearDown(self):
        async with self.Admin() as s:
            ids = list(self.tenants.values())
            for tbl in ("comment_actions", "notifications", "audit_logs", "youtube_connections"):
                try:
                    await s.execute(self.text(f"DELETE FROM {tbl} WHERE tenant_id = ANY(:ids)"), {"ids": ids})
                except Exception:  # noqa: BLE001  (a table this build does not have)
                    await s.rollback()
            await s.execute(self.text("DELETE FROM tenants WHERE tenant_id = ANY(:ids)"), {"ids": ids})
            await s.commit()
        await self.admin.dispose()
        await self.app_engine.dispose()
        await redis_mgr.stop()

    def adapter(self):
        by_token = {f"access-{k}": k for k in ("a", "b")}

        def fn(req: httpx.Request):
            who = by_token.get(req.headers["authorization"].removeprefix("Bearer "))
            if who is None:
                return httpx.Response(401, json={"error": {"message": "x", "errors": [{"reason": "authError"}]}})
            if req.method == "GET":
                self.gets.append(who)
                return httpx.Response(200, json={"items": [{"snippet": {"totalReplyCount": 0, "topLevelComment": {"id": self.comments[who], "snippet": {
                    "textOriginal": "كم سعر الشقة؟", "authorChannelId": {"value": "UCfan"}, "publishedAt": datetime.now(timezone.utc).isoformat()}}}}]})
            self.posts.append((who, json.loads(req.content)["snippet"]["parentId"]))
            return httpx.Response(200, json={"id": "r1"})
        return YouTubeAdapter(client=httpx.AsyncClient(transport=httpx.MockTransport(fn)))

    async def test_polls_every_active_office_once_and_never_answers_twice(self):
        usage = MemUsage()
        out = await service.poll_all(adapter=self.adapter(), usage=usage)
        self.assertEqual((out["offices"], out["replied"], out["failed"], out["quota_exhausted"]), (2, 2, 0, False))
        self.assertEqual(sorted(self.gets), ["a", "b"])                                       # the needs_renewal office was never called
        self.assertEqual(sorted(self.posts), sorted((k, self.comments[k]) for k in ("a", "b")))
        async with self.Admin() as s:
            rows = {r[0]: r[1] for r in (await s.execute(self.text("SELECT tenant_id, last_polled_at FROM youtube_connections WHERE tenant_id = ANY(:i)"), {"i": list(self.tenants.values())})).all()}
        self.assertIsNotNone(rows[self.tenants["a"]])
        self.assertIsNotNone(rows[self.tenants["b"]])
        self.assertIsNone(rows[self.tenants["renew"]])
        # quota: one list (1) + one reply (50) per office, counted for the project and for each office
        for k in ("a", "b"):
            self.assertEqual(sum(v for (d, t), v in usage.u.items() if t == str(self.tenants[k])), 51)
        self.assertEqual(sum(v for (d, t), v in usage.u.items() if t is None), 102)
        again = await service.poll_all(adapter=self.adapter(), usage=usage)
        self.assertEqual((again["offices"], again["replied"]), (2, 0))                        # same comments, no second reply
        self.assertEqual(len(self.posts), 2)

    async def test_global_quota_exhaustion_stops_everybody_politely(self):
        usage = MemUsage()
        from src.channel_adapters.youtube.poller import quota_day
        await usage.add(quota_day(datetime.now(timezone.utc)), 9_900)                         # leaves less than the 500 reserve
        out = await service.poll_all(adapter=self.adapter(), usage=usage)
        self.assertTrue(out["quota_exhausted"])
        self.assertEqual((self.gets, self.posts), ([], []))
