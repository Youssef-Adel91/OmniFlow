"""Migration 0038 on a real PostgreSQL: messages.platform_message_id is unique PER TENANT.

Each test builds its own throw-away database at revision 0037 (never the shared test database), seeds rows, runs alembic through a subprocess and
drops the database again. Needs OMNIFLOW_TEST_DATABASE_URL (a superuser: it creates and drops the scratch database).
"""
import os
import subprocess
import sys
import unittest
import uuid

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

DB_URL = os.environ.get("OMNIFLOW_TEST_DATABASE_URL")
BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BEFORE, AFTER = "0037_channel_requests", "0038_msg_tenant_unique"


@unittest.skipUnless(DB_URL, "needs OMNIFLOW_TEST_DATABASE_URL (superuser)")
class MessagesTenantUniqueMigrationTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        """One template database at revision 0037 (the slow part: ~30 s of migrations); every test clones it."""
        import asyncio

        cls.url = make_url(DB_URL)
        cls.template = f"omni_mig_tpl_{uuid.uuid4().hex[:10]}"
        asyncio.run(cls._admin(f'CREATE DATABASE "{cls.template}"'))
        cls.addClassCleanup(lambda: asyncio.run(cls._admin(f'DROP DATABASE IF EXISTS "{cls.template}"')))
        cls.run_alembic(cls.template, "upgrade", BEFORE)

    @classmethod
    async def _admin(cls, sql):
        admin = create_async_engine(cls.url.set(database="postgres"), isolation_level="AUTOCOMMIT")
        async with admin.connect() as c:
            await c.execute(text(sql))
        await admin.dispose()

    async def asyncSetUp(self):
        self.name = f"omni_mig_{uuid.uuid4().hex[:10]}"
        await self._admin(f'CREATE DATABASE "{self.name}" TEMPLATE "{self.template}"')
        self.engine = create_async_engine(self.url.set(database=self.name))

    async def asyncTearDown(self):
        await self.engine.dispose()
        await self._admin(f'DROP DATABASE IF EXISTS "{self.name}" WITH (FORCE)')

    @classmethod
    def run_alembic(cls, database, *args, check=True):
        dummy = {k: "ci-placeholder" for k in ("SECRET_KEY", "JWT_SECRET_KEY", "META_WEBHOOK_HMAC_SECRET", "FIELD_ENCRYPTION_KEY", "REDIS_PASSWORD", "QDRANT_API_KEY", "CLICKHOUSE_PASSWORD")}
        env = {**dummy, **os.environ, "APP_ENV": "development", "POSTGRES_USER": cls.url.username, "POSTGRES_PASSWORD": cls.url.password or "", "POSTGRES_DB": database,
               "PGBOUNCER_HOST": cls.url.host or "localhost", "PGBOUNCER_PORT": str(cls.url.port or 5432)}
        return subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env, capture_output=True, text=True, check=check)

    def alembic(self, *args, check=True):
        return self.run_alembic(self.name, *args, check=check)

    async def scalar(self, sql, **p):
        async with self.engine.connect() as c:
            return (await c.execute(text(sql), p)).scalar()

    async def execute(self, sql, **p):
        async with self.engine.begin() as c:
            await c.execute(text(sql), p)

    async def seed_office(self, label):
        t, cust, conv = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        await self.execute("INSERT INTO tenants (tenant_id,business_name,fal_license_number,subscription_tier,status,max_ai_conversations,onboarding_status,created_at,updated_at) "
                       "VALUES (:t,:n,:f,'starter','active',100,'completed',now(),now())", t=t, n=label, f=f"FAL-{t.hex[:8]}")
        await self.execute("INSERT INTO customers (customer_id,tenant_id,unified_phone,is_processing_restricted,is_vip,vcard_state,created_at,updated_at) "
                       "VALUES (:c,:t,:p,false,false,'NEW',now(),now())", c=cust, t=t, p=f"+9665{t.int % 10**8:08d}")
        await self.execute("INSERT INTO conversations (conversation_id,tenant_id,customer_id,channel,status,message_count,created_at,updated_at) "
                       "VALUES (:v,:t,:c,'whatsapp','ai_active',0,now(),now())", v=conv, t=t, c=cust)
        return t, conv

    async def add_message(self, conv, platform_id, **extra):
        cols = "message_id,conversation_id,sender_type,message_type,platform_message_id,created_at,updated_at" + (",tenant_id" if "tenant_id" in extra else "")
        vals = ":m,:c,'customer','text',:p,now(),now()" + (",:tenant_id" if "tenant_id" in extra else "")
        await self.execute(f"INSERT INTO messages ({cols}) VALUES ({vals})", m=uuid.uuid4(), c=conv, p=platform_id, **extra)

    # ── the upgrade ──────────────────────────────────────────────────────────
    async def test_upgrade_backfills_and_scopes_the_unique_rule_to_the_tenant(self):
        (ta, ca), (tb, cb) = await self.seed_office("A"), await self.seed_office("B")
        await self.add_message(ca, "wamid.ONE")
        await self.add_message(ca, None)
        await self.add_message(ca, None)                                               # NULL ids stay unlimited
        self.alembic("upgrade", AFTER)

        self.assertEqual(await self.scalar("SELECT count(*) FROM messages WHERE tenant_id = :t", t=ta), 3)       # back-filled from the conversation
        await self.add_message(cb, "wamid.ONE")                                          # same id, other office: now allowed
        await self.add_message(ca, None)
        with self.assertRaises(DBAPIError):                                              # same id, same office: still a duplicate
            await self.add_message(ca, "wamid.ONE")
        self.assertEqual(await self.scalar("SELECT tenant_id FROM messages WHERE conversation_id = :c AND platform_message_id = 'wamid.ONE'", c=cb), tb)   # trigger filled it

    async def test_a_tenant_id_that_disagrees_with_the_conversation_is_rejected(self):
        (_ta, ca), (tb, _cb) = await self.seed_office("A"), await self.seed_office("B")
        self.alembic("upgrade", AFTER)
        with self.assertRaises(DBAPIError):
            await self.add_message(ca, "wamid.X", tenant_id=tb)

    async def test_duplicates_inside_one_tenant_stop_the_migration_before_any_change(self):
        _ta, ca = await self.seed_office("A")
        await self.execute("ALTER TABLE messages DROP CONSTRAINT messages_platform_message_id_key")        # a database that drifted from the model
        await self.add_message(ca, "wamid.DUP")
        await self.add_message(ca, "wamid.DUP")
        result = self.alembic("upgrade", AFTER, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("wamid.DUP", result.stderr)
        self.assertEqual(await self.scalar("SELECT count(*) FROM information_schema.columns WHERE table_name = 'messages' AND column_name = 'tenant_id'"), 0)
        self.assertEqual(await self.scalar("SELECT count(*) FROM messages"), 2)         # nothing deleted

    # ── the downgrade ────────────────────────────────────────────────────────
    async def test_downgrade_refuses_while_two_tenants_share_an_id_then_restores_the_old_rule(self):
        (_ta, ca), (_tb, cb) = await self.seed_office("A"), await self.seed_office("B")
        self.alembic("upgrade", AFTER)
        await self.add_message(ca, "wamid.SHARED")
        await self.add_message(cb, "wamid.SHARED")
        refused = self.alembic("downgrade", BEFORE, check=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("wamid.SHARED", refused.stderr)
        await self.execute("UPDATE messages SET platform_message_id = 'wamid.SHARED.B' WHERE conversation_id = :c", c=cb)
        self.alembic("downgrade", BEFORE)
        self.assertEqual(await self.scalar("SELECT count(*) FROM information_schema.columns WHERE table_name = 'messages' AND column_name = 'tenant_id'"), 0)
        with self.assertRaises(DBAPIError):
            await self.add_message(cb, "wamid.SHARED")


if __name__ == "__main__":
    unittest.main()
