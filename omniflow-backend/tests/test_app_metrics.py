"""app_metrics: counters + stamps are recorded through Redis helpers and rendered as Prometheus text; the /metrics route is internal-only; recording never raises."""
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

import tests  # noqa: F401
from src.gateway.routers import health
from src.shared.observability import app_metrics as am


class Metrics(unittest.IsolatedAsyncioTestCase):
    async def test_render_and_sanitised_labels_and_no_raise(self):
        store = {"om:c:outbound_failed_total|tiktok": 3, "om:c:quota_exhausted_total|cost_cap_x": 1, "om:t:poll_last_run|x": 1766000000}
        with patch.object(am.redis_mgr, "scan_counters", AsyncMock(side_effect=lambda pat: {k: v for k, v in store.items() if k.startswith(pat[:-1])})):
            text = await am.render()
        self.assertIn('omniflow_outbound_failed_total{label="tiktok"} 3', text)
        self.assertIn('omniflow_poll_last_run_timestamp_seconds{label="x"} 1766000000', text)
        self.assertIn("# TYPE omniflow_quota_exhausted_total counter", text)
        inc = AsyncMock(return_value=1)
        with patch.object(am.redis_mgr, "incr_counter", inc):
            await am.bump("outbound_failed_total", 'x"}\ninjected 1')                 # a label can never break out of the exposition format
        self.assertNotIn("\n", inc.await_args.args[0]); self.assertNotIn('"', inc.await_args.args[0])
        with patch.object(am.redis_mgr, "incr_counter", AsyncMock(side_effect=RuntimeError("redis down"))), patch.object(am.redis_mgr, "set_raw", AsyncMock(side_effect=RuntimeError("down"))):
            await am.bump("a", "b"); await am.stamp("a", "b")                           # swallowed

    def test_route_is_refused_when_it_came_through_a_proxy(self):
        app = FastAPI(); app.include_router(health.router)
        with patch.object(am.redis_mgr, "scan_counters", AsyncMock(return_value={})):
            c = TestClient(app)
            self.assertEqual(c.get("/metrics").status_code, 200)
            self.assertEqual(c.get("/metrics", headers={"X-Real-IP": "1.2.3.4"}).status_code, 404)
            self.assertEqual(c.get("/metrics", headers={"X-Forwarded-For": "1.2.3.4"}).status_code, 404)


if __name__ == "__main__":
    unittest.main()
