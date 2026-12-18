"""Migration 0043 on a REAL PostgreSQL that is already at head (alembic upgrade head): the table exists, RLS isolates two offices, the system bypass sees both,
a cross-tenant write is refused, and a channel can belong to one office only. Runs a throwaway non-superuser role (a superuser would bypass RLS)."""
from __future__ import annotations

import os
import unittest
import uuid

DB_URL = os.environ.get("OMNIFLOW_TEST_DATABASE_URL")
SYSTEM = "00000000-0000-0000-0000-000000000000"


@unittest.skipUnless(DB_URL, "needs OMNIFLOW_TEST_DATABASE_URL (a real PostgreSQL at alembic head; superuser connection)")
class YoutubeRls(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from sqlalchemy import text
        from sqlalchemy.ext.asyncio import create_async_engine

        self.text, self.engine = text, create_async_engine(DB_URL)
        self.role = f"yt_rls_{uuid.uuid4().hex[:8]}"
        self.t1, self.t2 = uuid.uuid4(), uuid.uuid4()
        async with self.engine.begin() as c:
            await c.execute(text(f"CREATE ROLE {self.role} NOSUPERUSER NOBYPASSRLS"))
            await c.execute(text(f"GRANT SELECT, INSERT, UPDATE, DELETE ON youtube_connections TO {self.role}"))
            for t in (self.t1, self.t2):
                await c.execute(text("INSERT INTO tenants (tenant_id,business_name,fal_license_number,subscription_tier,status,max_ai_conversations,onboarding_status,created_at,updated_at) "
                                     "VALUES (:t,'T',:f,'economic','active',100,'completed',now(),now())"), {"t": t, "f": f"FAL-{t.hex[:8]}"})

    async def asyncTearDown(self):
        async with self.engine.begin() as c:
            await c.execute(self.text("DELETE FROM youtube_connections WHERE tenant_id IN (:a,:b)"), {"a": self.t1, "b": self.t2})
            await c.execute(self.text("DELETE FROM tenants WHERE tenant_id IN (:a,:b)"), {"a": self.t1, "b": self.t2})
            await c.execute(self.text(f"DROP OWNED BY {self.role}"))
            await c.execute(self.text(f"DROP ROLE {self.role}"))
        await self.engine.dispose()

    async def as_tenant(self, conn, tenant):
        await conn.execute(self.text(f"SET LOCAL ROLE {self.role}"))
        await conn.execute(self.text("SELECT set_config('app.current_tenant_id', :t, true)"), {"t": str(tenant)})

    async def insert(self, conn, tenant, channel):
        await conn.execute(self.text("INSERT INTO youtube_connections (tenant_id, channel_id, refresh_token_enc) VALUES (:t,:c,'enc')"), {"t": tenant, "c": channel})

    async def test_isolation_bypass_check_and_unique_channel(self):
        from sqlalchemy.exc import DBAPIError, IntegrityError

        async with self.engine.begin() as c:
            await self.as_tenant(c, self.t1); await self.insert(c, self.t1, f"UC{uuid.uuid4().hex[:10]}")
        async with self.engine.begin() as c:
            await self.as_tenant(c, self.t2); await self.insert(c, self.t2, f"UC{uuid.uuid4().hex[:10]}")
        for me, other in ((self.t1, self.t2), (self.t2, self.t1)):
            async with self.engine.begin() as c:
                await self.as_tenant(c, me)
                rows = (await c.execute(self.text("SELECT tenant_id FROM youtube_connections WHERE tenant_id IN (:a,:b)"), {"a": self.t1, "b": self.t2})).scalars().all()
                self.assertEqual(rows, [me])                                             # sees only its own row
                self.assertEqual((await c.execute(self.text("DELETE FROM youtube_connections WHERE tenant_id=:o"), {"o": other})).rowcount, 0)   # cannot touch the other's
        async with self.engine.begin() as c:
            await self.as_tenant(c, SYSTEM)
            rows = (await c.execute(self.text("SELECT tenant_id FROM youtube_connections WHERE tenant_id IN (:a,:b)"), {"a": self.t1, "b": self.t2})).scalars().all()
            self.assertEqual(set(rows), {self.t1, self.t2})                               # system bypass (the poller) sees both
        with self.assertRaises(DBAPIError):                                              # WITH CHECK: office 1 cannot write a row for office 2
            async with self.engine.begin() as c:
                await self.as_tenant(c, self.t1); await self.insert(c, self.t2, "UCother")
        with self.assertRaises(IntegrityError):                                          # one channel, one office
            async with self.engine.begin() as c:
                await self.as_tenant(c, SYSTEM)
                await c.execute(self.text("UPDATE youtube_connections SET channel_id='UCsame' WHERE tenant_id=:a"), {"a": self.t1})
                await c.execute(self.text("UPDATE youtube_connections SET channel_id='UCsame' WHERE tenant_id=:a"), {"a": self.t2})
        with self.assertRaises(IntegrityError):                                          # status check
            async with self.engine.begin() as c:
                await self.as_tenant(c, SYSTEM)
                await c.execute(self.text("UPDATE youtube_connections SET status='bogus' WHERE tenant_id=:a"), {"a": self.t1})


if __name__ == "__main__":
    unittest.main()
