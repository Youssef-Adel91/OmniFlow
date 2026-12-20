"""Phase 4 / task 2: every active plan defines every limit explicitly; the new limits (channels on paid plans, voice seconds, X/SMS spend ceiling) are enforced;
the billing snapshot shows what is left and WHY something is blocked, in Arabic and English. All numbers are PROVISIONAL (owner decides)."""
import copy
import unittest
from unittest.mock import AsyncMock, patch

import tests  # noqa: F401
from src.shared.core.config import get_settings
from src.shared.services.billing import catalog, plan_seed, quotas


class PlanConfigTests(unittest.TestCase):
    def test_every_active_plan_defines_every_limit_key(self):
        cfg = plan_seed.load_config()
        retired = set(cfg.get("retired_plans") or [])
        active = [p for p in cfg["plans"] if p["code"] not in retired]
        self.assertGreaterEqual(len(active), 4)
        for p in active:
            missing = [k for k in catalog.REQUIRED_PLAN_LIMIT_KEYS if k not in p["limits"]]
            self.assertEqual(missing, [], f"plan {p['code']} lacks {missing}")

    def test_trial_defines_the_keys_it_needs_and_config_says_provisional(self):
        for k in ("messages_per_month", "seats", "channels", "media_seconds_per_month", "xsms_spend_cap_halalas"):
            self.assertIn(k, catalog.TRIAL_LIMITS)
        self.assertIs(plan_seed.load_config().get("limits_provisional"), True)

    def test_validate_rejects_a_plan_with_a_missing_or_bad_limit(self):
        cfg = copy.deepcopy(plan_seed.load_config())
        del cfg["plans"][0]["limits"]["channels"]
        self.assertTrue(any("missing limit keys" in p and "channels" in p for p in plan_seed.validate(cfg)))
        cfg = copy.deepcopy(plan_seed.load_config())
        cfg["plans"][1]["limits"]["seats"] = -1
        self.assertTrue(any("seats must be a whole number" in p for p in plan_seed.validate(cfg)))
        cfg = copy.deepcopy(plan_seed.load_config())
        cfg["plans"][0]["limits"]["campaigns"] = "yes"
        self.assertTrue(any("campaigns must be true/false" in p for p in plan_seed.validate(cfg)))

    def test_retired_plans_are_not_required_to_carry_the_new_keys(self):
        cfg = copy.deepcopy(plan_seed.load_config())
        cfg["plans"].append({**copy.deepcopy(cfg["plans"][0]), "code": "business", "limits": {"seats": 3}})
        cfg["retired_plans"] = ["business", "enterprise"]
        self.assertEqual([p for p in plan_seed.validate(cfg) if "business" in p], [])

    def test_bigger_plans_never_get_less_than_smaller_ones(self):
        plans = {p["code"]: p["limits"] for p in plan_seed.load_config()["plans"]}
        order = ["starter", "pro", "signature_ahmed", "custom_persona"]
        for k in ("channels", "seats", "media_seconds_per_month", "xsms_spend_cap_halalas", "messages_per_month"):
            vals = [plans[c][k] for c in order]
            self.assertEqual(vals, sorted(vals), k)


class ChannelLimitOnPaidPlanTests(unittest.IsolatedAsyncioTestCase):
    async def test_paid_plan_channel_limit_blocks_the_next_channel_with_a_bilingual_402(self):
        limits = dict(plan_seed.load_config()["plans"][0]["limits"], channels=1)
        with patch.object(quotas, "limits_of", AsyncMock(return_value=limits)), patch.object(quotas, "channels_in_use", AsyncMock(return_value=1)), \
                patch.object(quotas, "_has_connection", AsyncMock(return_value=False)), patch.object(quotas, "count_of", AsyncMock(return_value=1)):
            session = AsyncMock()
            session.scalar = AsyncMock(return_value=None)
            with self.assertRaises(quotas.QuotaExceeded) as cm:
                await quotas.ensure_channel_slot(session, __import__("uuid").uuid4(), "tiktok")
        http = quotas.to_http(cm.exception)
        self.assertEqual(http.status_code, 402)
        self.assertEqual(http.detail["code"], "PLAN_LIMIT_REACHED")
        self.assertIn("القنوات", http.detail["message"])
        self.assertIn("Channels", http.detail["message_en"])


class SnapshotTests(unittest.IsolatedAsyncioTestCase):
    async def snap(self, limits, media_used=0, spent=0, counts=None):
        import uuid
        from src.shared.services.media import pipeline
        counts = counts or {}
        with patch.object(quotas, "limits_of", AsyncMock(return_value=limits)), patch.object(quotas, "count_of", AsyncMock(side_effect=lambda s, t, k: counts.get(k, 0))), \
                patch.object(pipeline, "current_usage", AsyncMock(return_value={"seconds": media_used, "images": 0})), patch.object(quotas, "_xsms_spent", AsyncMock(return_value=spent)):
            return await quotas.snapshot(AsyncMock(), uuid.uuid4())

    async def test_remaining_and_no_blocks_when_under_limits(self):
        s = await self.snap({"seats": 5, "channels": 2, "media_seconds_per_month": 1800, "xsms_spend_cap_halalas": 2000, "campaigns": True}, media_used=600, spent=500, counts={"seats": 1})
        self.assertEqual(s["blocks"], [])
        self.assertEqual(s["resources"]["seats"]["remaining"], 4)
        self.assertEqual((s["extras"]["media_seconds_per_month"]["remaining"], s["extras"]["xsms_spend_cap_halalas"]["remaining"]), (1200, 1500))
        self.assertEqual(s["resources"]["seats"]["label_en"], "Team seats")

    async def test_each_block_has_a_reason_in_both_languages(self):
        s = await self.snap({"seats": 2, "channels": 1, "media_seconds_per_month": 300, "xsms_spend_cap_halalas": 2000, "campaigns": False},
                            media_used=300, spent=2000, counts={"seats": 2, "channels": 1})
        by = {b["resource"]: b for b in s["blocks"]}
        self.assertEqual(set(by), {"seats", "channels", "campaigns", "media_seconds_per_month", "xsms_spend_cap_halalas"})
        for b in by.values():
            self.assertTrue(b["message_ar"] and b["message_en"])
            self.assertRegex(b["message_ar"], r"[\u0600-\u06FF]")
            self.assertNotRegex(b["message_en"], r"[\u0600-\u06FF]")
        self.assertEqual(by["campaigns"]["code"], "not_in_plan")

    async def test_unlimited_tenants_show_nothing(self):
        s = await self.snap(None)
        self.assertEqual((s["unlimited"], s["blocks"]), (True, []))

    async def test_zero_xsms_ceiling_is_not_reported_as_a_block_but_stops_sending(self):
        s = await self.snap({"xsms_spend_cap_halalas": 0})
        self.assertEqual(s["blocks"], [])
        self.assertTrue(s["extras"]["xsms_spend_cap_halalas"]["over"])


class EnforcementTests(unittest.IsolatedAsyncioTestCase):
    async def test_plan_limit_reads_the_snapshot_and_respects_exempt_and_gate(self):
        import uuid
        snap = {"exempt": False, "limits": {"media_seconds_per_month": 1800}}
        with patch.object(quotas, "enforcement_on", return_value=True), patch("src.shared.services.billing.entitlements.snapshot", AsyncMock(return_value=snap)):
            self.assertEqual(await quotas.plan_limit(uuid.uuid4(), "media_seconds_per_month"), 1800)
            self.assertIsNone(await quotas.plan_limit(uuid.uuid4(), "nope"))
        with patch.object(quotas, "enforcement_on", return_value=True), patch("src.shared.services.billing.entitlements.snapshot", AsyncMock(return_value={"exempt": True, "limits": {}})):
            self.assertIsNone(await quotas.plan_limit(uuid.uuid4(), "media_seconds_per_month"))
        with patch.object(quotas, "enforcement_on", return_value=False):
            self.assertIsNone(await quotas.plan_limit(uuid.uuid4(), "media_seconds_per_month"))

    async def test_media_cap_is_the_lower_of_office_and_plan(self):
        import uuid
        from src.shared.services.media import pipeline
        with patch.object(quotas, "plan_limit", AsyncMock(return_value=1800)):
            self.assertEqual(await pipeline._effective_cap(uuid.uuid4(), 3600, "media_seconds_per_month"), 1800)
            self.assertEqual(await pipeline._effective_cap(uuid.uuid4(), 600, "media_seconds_per_month"), 600)
        with patch.object(quotas, "plan_limit", AsyncMock(return_value=None)):
            self.assertEqual(await pipeline._effective_cap(uuid.uuid4(), 3600, "media_seconds_per_month"), 3600)
        with patch.object(quotas, "plan_limit", AsyncMock(side_effect=RuntimeError("down"))):
            self.assertEqual(await pipeline._effective_cap(uuid.uuid4(), 3600, "media_seconds_per_month"), 3600)

    async def test_cost_cap_ceiling_lookup_failure_means_no_ceiling(self):
        import uuid
        from src.channel_adapters import cost_cap
        with patch.object(quotas, "plan_limit", AsyncMock(side_effect=RuntimeError("down"))):
            self.assertIsNone(await cost_cap._plan_ceiling(uuid.uuid4()))
        with patch.object(quotas, "plan_limit", AsyncMock(return_value=2000)):
            self.assertEqual(await cost_cap._plan_ceiling(uuid.uuid4()), 2000)


if __name__ == "__main__":
    unittest.main()
