"""RLS of the per-office channel connection tables added after YouTube (tiktok_connections; x/sms append to TABLES). Real PostgreSQL at alembic head, non-superuser role."""
from __future__ import annotations

import os
import unittest
import uuid

DB_URL = os.environ.get("OMNIFLOW_TEST_DATABASE_URL")
SYSTEM = "00000000-0000-0000-0000-000000000000"
_ROW = "(tenant_id, account_id, refresh_token_enc) VALUES (:t,:a,'enc')"
TABLES = {"tiktok_connections": _ROW, "x_connections": _ROW, "sms_connections": "(tenant_id, account_id, auth_token_enc) VALUES (:t,:a,'enc')"}


@unittest.skipUnless(DB_URL, "needs OMNIFLOW_TEST_DATABASE_URL (a real PostgreSQL at alembic head; superuser connection)")
class ConnectionTablesRls(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from sqlalchemy import text
        from sqlalchemy.ext.asyncio import create_async_engine

        self.text, self.engine = text, create_async_engine(DB_URL)
        self.role = f"cc_rls_{uuid.uuid4().hex[:8]}"
        self.t1, self.t2 = uuid.uuid4(), uuid.uuid4()
        async with self.engine.begin() as c:
            await c.execute(text(f"CREATE ROLE {self.role} NOSUPERUSER NOBYPASSRLS"))
            for tb in TABLES:
                await c.execute(text(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {tb} TO {self.role}"))
            for t in (self.t1, self.t2):
                await c.execute(text("INSERT INTO tenants (tenant_id,business_name,fal_license_number,subscription_tier,status,max_ai_conversations,onboarding_status,created_at,updated_at) "
                                     "VALUES (:t,'T',:f,'economic','active',100,'completed',now(),now())"), {"t": t, "f": f"FAL-{t.hex[:8]}"})

    async def asyncTearDown(self):
        async with self.engine.begin() as c:
            for tb in TABLES:
                await c.execute(self.text(f"DELETE FROM {tb} WHERE tenant_id IN (:a,:b)"), {"a": self.t1, "b": self.t2})
            await c.execute(self.text("DELETE FROM tenants WHERE tenant_id IN (:a,:b)"), {"a": self.t1, "b": self.t2})
            await c.execute(self.text(f"DROP OWNED BY {self.role}"))
            await c.execute(self.text(f"DROP ROLE {self.role}"))
        await self.engine.dispose()

    async def as_tenant(self, conn, tenant):
        await conn.execute(self.text(f"SET LOCAL ROLE {self.role}"))
        await conn.execute(self.text("SELECT set_config('app.current_tenant_id', :t, true)"), {"t": str(tenant)})

    async def test_isolation_bypass_and_with_check(self):
        from sqlalchemy.exc import DBAPIError

        for tb, cols in TABLES.items():
            ins = f"INSERT INTO {tb} {cols}"
            for t in (self.t1, self.t2):
                async with self.engine.begin() as c:
                    await self.as_tenant(c, t)
                    await c.execute(self.text(ins), {"t": t, "a": f"acc-{uuid.uuid4().hex[:8]}"})
            async with self.engine.begin() as c:
                await self.as_tenant(c, self.t1)
                rows = (await c.execute(self.text(f"SELECT tenant_id FROM {tb} WHERE tenant_id IN (:a,:b)"), {"a": self.t1, "b": self.t2})).scalars().all()
                self.assertEqual(rows, [self.t1], tb)
                self.assertEqual((await c.execute(self.text(f"DELETE FROM {tb} WHERE tenant_id=:o"), {"o": self.t2})).rowcount, 0, tb)
            async with self.engine.begin() as c:
                await self.as_tenant(c, SYSTEM)
                rows = (await c.execute(self.text(f"SELECT tenant_id FROM {tb} WHERE tenant_id IN (:a,:b)"), {"a": self.t1, "b": self.t2})).scalars().all()
                self.assertEqual(set(rows), {self.t1, self.t2}, tb)
            with self.assertRaises(DBAPIError):
                async with self.engine.begin() as c:
                    await self.as_tenant(c, self.t1)
                    await c.execute(self.text(ins), {"t": self.t2, "a": "other"})


if __name__ == "__main__":
    unittest.main()
