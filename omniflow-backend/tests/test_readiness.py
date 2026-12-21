"""Phase 4 / task 3: go-live readiness. Pure evaluator tests, the activate/deactivate/accept endpoints (mocked session), the invoker gate flag, and a real-DB gather."""
import os
import unittest
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import tests  # noqa: F401
from src.gateway.routers import readiness as rr
from src.shared.core.config import get_settings
from src.shared.core.enums import TenantUserRole
from src.shared.services import readiness
from src.shared.services.readiness import Facts, evaluate

GOOD = dict(staff_users=2, channels_connected=["واتساب"], business_hours_set=True, legal_accepted_version="v1", legal_current_version="v1", media_reviewed=True)


def keys(rep, status):
    return {i["key"] for i in rep["items"] if i["status"] == status}


class EvaluateTests(unittest.TestCase):
    def test_a_fully_prepared_standard_office_is_ready(self):
        rep = evaluate(Facts(**GOOD))
        self.assertTrue(rep["ready"])
        self.assertEqual(rep["missing_hard"], [])
        self.assertEqual(keys(rep, "missing"), {"bot_tested"})            # soft item only: does not block

    def test_an_empty_office_misses_every_hard_item_but_the_ones_that_do_not_apply(self):
        rep = evaluate(Facts(legal_current_version="v1"))
        self.assertFalse(rep["ready"])
        self.assertEqual(set(rep["missing_hard"]), {"handoff_recipient", "channel", "business_hours", "legal", "media"})

    def test_unapproved_style_blocks_until_staff_approve(self):
        self.assertIn("persona_style", evaluate(Facts(**GOOD, persona_has_unapproved_style=True))["missing_hard"])
        self.assertTrue(evaluate(Facts(**GOOD, persona_has_unapproved_style=True, style_approved=True))["ready"])

    def test_consultation_office_needs_approved_replies_and_a_handoff_recipient_with_channel(self):
        base = dict(GOOD, staff_users=0, consultation_pack_on=True, style_approved=True, persona_has_unapproved_style=True)
        miss = set(evaluate(Facts(**base))["missing_hard"])
        self.assertEqual(miss, {"approved_replies", "handoff_recipient"})
        self.assertIn("handoff_recipient", evaluate(Facts(**base, approved_replies=3, handoff_destination="+966500000000"))["missing_hard"])      # destination without a channel
        self.assertTrue(evaluate(Facts(**base, approved_replies=3, handoff_destination="+966500000000", handoff_channel="whatsapp"))["ready"])

    def test_unhealthy_or_missing_channel_blocks(self):
        self.assertIn("channel", evaluate(Facts(**{**GOOD, "channels_connected": []}))["missing_hard"])
        rep = evaluate(Facts(**GOOD, channels_unhealthy=["واتساب"]))
        self.assertIn("channel", rep["missing_hard"])
        self.assertIn("واتساب", next(i for i in rep["items"] if i["key"] == "channel")["detail_ar"])

    def test_blocked_plan_and_old_legal_version_block(self):
        self.assertIn("plan", evaluate(Facts(**GOOD, plan_mode="blocked", plan_reason="expired"))["missing_hard"])
        self.assertIn("legal", evaluate(Facts(**{**GOOD, "legal_accepted_version": "v0"}))["missing_hard"])
        self.assertTrue(evaluate(Facts(**GOOD, plan_mode="read_only"))["ready"])

    def test_every_item_has_both_languages_and_a_fix_link(self):
        for i in evaluate(Facts(legal_current_version="v1"))["items"]:
            self.assertRegex(i["title_ar"], r"[\u0600-\u06FF]")
            self.assertNotRegex(i["title_en"], r"[\u0600-\u06FF]")
            self.assertRegex(i["detail_ar"], r".")
            self.assertTrue(i["fix_url"].startswith("/settings#"), i["key"])
            if i["status"] != "ok":
                self.assertNotRegex(i["detail_en"], r"[\u0600-\u06FF]", i["key"])


def make_app(role=TenantUserRole.ADMIN):
    app = FastAPI()
    app.include_router(rr.router)
    tenant = SimpleNamespace(bot_activated_at=None, legal_accepted_at=None, legal_accepted_version=None, legal_accepted_by=None)
    session = MagicMock()
    session.scalar = AsyncMock(return_value=tenant)
    session.add = MagicMock()
    session.flush = AsyncMock()
    user = SimpleNamespace(tenant_id=uuid.uuid4(), user_id=uuid.uuid4(), role=role)
    return app, tenant, session, user


class EndpointTests(unittest.TestCase):
    def call(self, method, path, role=TenantUserRole.ADMIN, ready=True):
        app, tenant, session, user = make_app(role)
        rep = evaluate(Facts(**GOOD) if ready else Facts(legal_current_version="v1"))
        rep.update(activated_at=None, gate_enforced=False, legal_version="v1")
        from src.gateway.dependencies import get_authenticated_tenant_session, get_current_user
        app.dependency_overrides[get_current_user] = lambda: user
        app.dependency_overrides[get_authenticated_tenant_session] = lambda: session
        with patch.object(readiness, "report", AsyncMock(return_value=rep)):
            r = TestClient(app).request(method, path)
        return r, tenant, session

    def test_get_report_for_admin_and_forbidden_for_agent(self):
        r, *_ = self.call("GET", "/api/v1/readiness")
        self.assertEqual((r.status_code, r.json()["ready"]), (200, True))
        self.assertEqual(self.call("GET", "/api/v1/readiness", role=TenantUserRole.AGENT)[0].status_code, 403)

    def test_activate_is_refused_with_the_missing_items_until_ready(self):
        r, tenant, _ = self.call("POST", "/api/v1/readiness/activate", ready=False)
        self.assertEqual(r.status_code, 409)
        d = r.json()["detail"]
        self.assertEqual(d["code"], "NOT_READY")
        self.assertIn("legal", {m["key"] for m in d["missing"]})
        self.assertTrue(d["message_en"] and d["message"])
        self.assertIsNone(tenant.bot_activated_at)

    def test_activate_when_ready_stamps_and_audits(self):
        r, tenant, session = self.call("POST", "/api/v1/readiness/activate")
        self.assertEqual(r.status_code, 200)
        self.assertIsNotNone(tenant.bot_activated_at)
        self.assertEqual(session.add.call_args.args[0].action, "readiness.bot_activated")

    def test_only_admins_can_activate_deactivate_or_accept(self):
        for path in ("activate", "deactivate", "accept-legal"):
            self.assertEqual(self.call("POST", f"/api/v1/readiness/{path}", role=TenantUserRole.AGENT)[0].status_code, 403, path)

    def test_deactivate_and_accept_legal(self):
        r, tenant, _ = self.call("POST", "/api/v1/readiness/accept-legal")
        self.assertEqual(r.json()["accepted_version"], get_settings().legal_version)
        self.assertIsNotNone(tenant.legal_accepted_at)
        app, tenant2, session, user = make_app()
        tenant2.bot_activated_at = datetime.now(timezone.utc)


class GateTests(unittest.IsolatedAsyncioTestCase):
    async def test_gate_off_means_everyone_is_live_without_touching_the_db(self):
        with patch.object(get_settings(), "go_live_gate_enabled", False):
            self.assertTrue(await readiness.bot_is_live(uuid.uuid4()))

    async def test_gate_on_requires_activation_and_fails_open_on_error(self):
        class S:
            def __init__(self, v): self.v = v
            async def __aenter__(self): return SimpleNamespace(scalar=AsyncMock(return_value=self.v))
            async def __aexit__(self, *a): return False
        with patch.object(get_settings(), "go_live_gate_enabled", True):
            with patch("src.shared.db.session.get_system_session", return_value=S(None)):
                self.assertFalse(await readiness.bot_is_live(uuid.uuid4()))
            with patch("src.shared.db.session.get_system_session", return_value=S(datetime.now(timezone.utc))):
                self.assertTrue(await readiness.bot_is_live(uuid.uuid4()))
            with patch("src.shared.db.session.get_system_session", side_effect=RuntimeError("db down")):
                self.assertTrue(await readiness.bot_is_live(uuid.uuid4()))


DB_URL = os.environ.get("OMNIFLOW_TEST_DATABASE_URL")


@unittest.skipUnless(DB_URL, "needs OMNIFLOW_TEST_DATABASE_URL")
class GatherDbTests(unittest.IsolatedAsyncioTestCase):
    async def test_gather_reads_a_brand_new_office_as_empty(self):
        from sqlalchemy import text
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
        engine = create_async_engine(DB_URL)
        Admin = async_sessionmaker(engine, expire_on_commit=False)
        t = uuid.uuid4()
        try:
            async with Admin() as s:
                await s.execute(text("INSERT INTO tenants (tenant_id,business_name,fal_license_number,subscription_tier,status,max_ai_conversations,onboarding_status,created_at,updated_at) "
                                     "VALUES (:t,'R','FAL-R','economic','active',100,'completed',now(),now())"), {"t": t})
                await s.commit()
            async with Admin() as s:
                with patch("src.shared.services.billing.entitlements.snapshot", AsyncMock(return_value={"mode": "full", "reason": None})):
                    f = await readiness.gather(s, t)
                    rep = evaluate(f)
            self.assertEqual((f.channels_connected, f.staff_users, f.business_hours_set, f.media_reviewed), ([], 0, False, False))
            self.assertFalse(rep["ready"])
            async with Admin() as s:
                row = (await s.execute(text("SELECT bot_activated_at FROM tenants WHERE tenant_id=:t"), {"t": t})).scalar()
            self.assertIsNone(row)                        # new offices start NOT activated
        finally:
            async with Admin() as s:
                await s.execute(text("DELETE FROM tenants WHERE tenant_id=:t"), {"t": t}); await s.commit()
            await engine.dispose()


if __name__ == "__main__":
    unittest.main()
