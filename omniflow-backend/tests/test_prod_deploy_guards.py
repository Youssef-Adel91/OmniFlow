"""Production deployment guards.

Static (no Docker needed): omniflow-deploy/docker-compose.prod.yml starts every worker exactly once, and every application container (API, workers,
Celery) logs in to PostgreSQL as the ordinary APP_POSTGRES_USER, never the owner/superuser. Behavioural: running as a role that is a superuser or has
BYPASSRLS makes the readiness probe fail and every worker refuse to start; the last class proves it on a real database (OMNIFLOW_TEST_DATABASE_URL).
"""
import os
import re
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import yaml

from src.shared.db import session as db_session

DEPLOY = Path(__file__).resolve().parents[2] / "omniflow-deploy"
COMPOSE = yaml.safe_load((DEPLOY / "docker-compose.prod.yml").read_text(encoding="utf-8"))
SERVICES = COMPOSE["services"]

WORKERS = {                                                    # service -> module/command it must run
    "worker-router": "src.ai_workers.semantic_router.worker",
    "worker-invoker": "src.ai_workers.llm_invoker.worker",
    "worker-dispatcher": "src.ai_workers.outbound_dispatcher.worker",
    "worker-vcard-gatekeeper": "src.ai_workers.vcard_gatekeeper.worker",
    "worker-vault": "src.ai_workers.vault_worker.worker",
    "worker-broadcast": "src.ai_workers.broadcast_worker.worker",
    "celery-worker": "celery -A src.celery_app worker",
    "celery-beat": "celery -A src.celery_app beat",
}
APP_SERVICES = ["fastapi-backend", *WORKERS]


class ComposeWorkersTests(unittest.TestCase):
    def test_every_worker_is_deployed_with_its_entry_point(self):
        for name, cmd in WORKERS.items():
            self.assertIn(name, SERVICES, f"{name} is missing from docker-compose.prod.yml")
            command = SERVICES[name]["command"]
            command = " ".join(command) if isinstance(command, list) else command
            self.assertIn(cmd, command, name)

    def test_the_module_each_worker_runs_exists(self):
        root = Path(__file__).resolve().parents[1]
        for cmd in WORKERS.values():
            if cmd.startswith("src."):
                self.assertTrue((root / (cmd.replace(".", "/") + ".py")).exists(), cmd)

    def test_exactly_one_outbound_dispatcher_and_every_worker_runs_once(self):
        dispatchers = [n for n, s in SERVICES.items() if "outbound_dispatcher" in str(s.get("command", ""))]
        self.assertEqual(dispatchers, ["worker-dispatcher"])      # one consumer group member per partition: the topic has a single partition, so one worker
        for name in WORKERS:
            svc = SERVICES[name]
            self.assertNotIn("scale", svc, name)
            self.assertLessEqual(int((svc.get("deploy") or {}).get("replicas", 1)), 1, f"{name} must not be replicated")

    def test_workers_wait_for_their_infrastructure_and_restart(self):
        for name in WORKERS:
            self.assertEqual(SERVICES[name]["restart"], "always", name)
            self.assertEqual(SERVICES[name]["depends_on"]["postgres"]["condition"], "service_healthy", name)

    def test_the_api_readiness_probe_is_what_docker_checks(self):
        self.assertIn("/health/ready", " ".join(SERVICES["fastapi-backend"]["healthcheck"]["test"]))


class ComposeDatabaseRoleTests(unittest.TestCase):
    def test_every_application_container_uses_the_app_role(self):
        for name in APP_SERVICES:
            env = SERVICES[name]["environment"]
            self.assertTrue(env["POSTGRES_USER"].startswith("${APP_POSTGRES_USER"), f"{name} logs in as {env['POSTGRES_USER']}")
            self.assertTrue(env["POSTGRES_PASSWORD"].startswith("${APP_POSTGRES_PASSWORD"), name)

    def test_only_the_migration_job_uses_the_owner_and_it_is_not_always_on(self):
        owners = [n for n, s in SERVICES.items() if "POSTGRES_USER" in (s.get("environment") or {}) and s["environment"]["POSTGRES_USER"].startswith("${POSTGRES_USER")]
        self.assertEqual(sorted(owners), ["migrate", "postgres"])
        self.assertEqual(SERVICES["migrate"]["profiles"], ["maintenance"])

    def test_pgbouncer_connects_as_the_app_role(self):
        self.assertTrue(SERVICES["pgbouncer"]["environment"]["DB_USER"].startswith("${APP_POSTGRES_USER"))

    def test_the_app_role_must_be_configured(self):
        self.assertIn(":?", COMPOSE["x-backend-base"]["environment"]["POSTGRES_USER"])         # refuses to start without a dedicated role
        example = (DEPLOY / ".env.prod.example").read_text(encoding="utf-8")
        self.assertTrue(re.search(r"(?m)^APP_POSTGRES_USER=\S+", example))                     # a dedicated role name is prefilled ...
        self.assertTrue(re.search(r"(?m)^APP_POSTGRES_PASSWORD=<REQUIRED", example))           # ... its password never is

    def test_the_role_provisioning_script_refuses_a_privileged_role(self):
        sql = (DEPLOY / "provision-app-role.sql").read_text(encoding="utf-8")
        self.assertIn("NOSUPERUSER", sql)
        self.assertIn("NOBYPASSRLS", sql)
        self.assertTrue(re.search(r"rolsuper OR rolbypassrls", sql))
        self.assertIn("Refusing to reuse a privileged application role", sql)


class FakeConn:
    def __init__(self, value):
        self.scalar = AsyncMock(return_value=value)


def fake_engine(value):
    conn = FakeConn(value)
    engine = MagicMock()
    engine.connect.return_value.__aenter__ = AsyncMock(return_value=conn)
    engine.connect.return_value.__aexit__ = AsyncMock(return_value=False)
    return engine


class RoleGuardTests(unittest.IsolatedAsyncioTestCase):
    async def test_superuser_bypassrls_or_unknown_all_count_as_privileged(self):
        for value in (True, None):
            self.assertTrue(await db_session.role_is_privileged(FakeConn(value)), value)
        self.assertFalse(await db_session.role_is_privileged(FakeConn(False)))

    async def test_in_production_a_privileged_role_stops_the_worker(self):
        with patch.object(db_session, "settings", SimpleNamespace(is_production=True)), patch.object(db_session, "engine", fake_engine(True)):
            with self.assertRaises(RuntimeError) as ctx:
                await db_session.assert_app_role_unprivileged()
        self.assertIn("BYPASSRLS", str(ctx.exception))

    async def test_in_production_the_ordinary_role_passes(self):
        with patch.object(db_session, "settings", SimpleNamespace(is_production=True)), patch.object(db_session, "engine", fake_engine(False)):
            await db_session.assert_app_role_unprivileged()

    async def test_outside_production_nothing_is_checked(self):
        engine = fake_engine(True)
        with patch.object(db_session, "settings", SimpleNamespace(is_production=False)), patch.object(db_session, "engine", engine):
            await db_session.assert_app_role_unprivileged()
        engine.connect.assert_not_called()

    async def test_the_readiness_probe_fails_for_a_privileged_role_in_production(self):
        from src.gateway.routers import health

        with patch.object(health, "settings", SimpleNamespace(is_production=True)):
            conn = FakeConn(True)
            conn.execute = AsyncMock()
            engine = MagicMock()
            engine.connect.return_value.__aenter__ = AsyncMock(return_value=conn)
            engine.connect.return_value.__aexit__ = AsyncMock(return_value=False)
            with patch.object(health, "engine", engine):
                self.assertFalse(await health._database_ready())
            conn.scalar = AsyncMock(return_value=False)
            with patch.object(health, "engine", engine):
                self.assertTrue(await health._database_ready())

    async def test_every_kafka_worker_runs_the_guard_before_consuming(self):
        from src.shared.kafka import consumer

        class W(consumer.BaseKafkaConsumer):
            async def process_message(self, record):
                pass

        w = W(topics=["t"], group_id="g")
        with patch("src.shared.db.session.assert_app_role_unprivileged", AsyncMock(side_effect=RuntimeError("privileged"))), \
                patch.object(consumer, "AIOKafkaConsumer", MagicMock()) as kc:
            with self.assertRaises(RuntimeError):
                await w.start()
            kc.return_value.start.assert_not_called()


DB_URL = os.environ.get("OMNIFLOW_TEST_DATABASE_URL")
RLS_URL = os.environ.get("OMNIFLOW_TEST_RLS_URL")


@unittest.skipUnless(DB_URL and RLS_URL, "needs OMNIFLOW_TEST_DATABASE_URL + OMNIFLOW_TEST_RLS_URL")
class RealRoleTests(unittest.IsolatedAsyncioTestCase):
    """The same guard against real PostgreSQL roles: the RLS application role passes, a BYPASSRLS login (and a superuser) fail."""

    async def check(self, url, production=True):
        from sqlalchemy.ext.asyncio import create_async_engine

        engine = create_async_engine(url)
        try:
            with patch.object(db_session, "settings", SimpleNamespace(is_production=production)), patch.object(db_session, "engine", engine):
                await db_session.assert_app_role_unprivileged()
        finally:
            await engine.dispose()

    async def test_the_application_role_is_accepted(self):
        await self.check(RLS_URL)

    async def test_a_superuser_login_is_refused(self):
        with self.assertRaises(RuntimeError):
            await self.check(DB_URL)

    async def test_a_login_with_bypassrls_is_refused(self):
        from sqlalchemy import text
        from sqlalchemy.engine import make_url
        from sqlalchemy.ext.asyncio import create_async_engine

        role, password = f"omni_bypass_{uuid.uuid4().hex[:8]}", uuid.uuid4().hex
        assert re.fullmatch(r"[a-z0-9_]+", role)
        admin = create_async_engine(DB_URL, isolation_level="AUTOCOMMIT")
        async with admin.connect() as c:
            await c.execute(text(f"CREATE ROLE {role} LOGIN NOSUPERUSER BYPASSRLS PASSWORD '{password}'"))
        try:
            with self.assertRaises(RuntimeError):
                await self.check(make_url(DB_URL).set(username=role, password=password))
            await self.check(make_url(DB_URL).set(username=role, password=password), production=False)       # development is not blocked
        finally:
            async with admin.connect() as c:
                await c.execute(text(f"DROP ROLE IF EXISTS {role}"))
            await admin.dispose()


if __name__ == "__main__":
    unittest.main()
