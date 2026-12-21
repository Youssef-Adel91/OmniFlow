"""LLM fallback: circuit breaker, optional second provider, canned reply + handoff. Fake providers only — no real LLM is called."""
import unittest
from unittest.mock import AsyncMock, patch

import tests  # noqa: F401
from src.shared.services import llm_resilience as lr


class Clock:
    def __init__(self): self.t = 0.0
    def __call__(self): return self.t


class BreakerTests(unittest.TestCase):
    def test_opens_after_threshold_then_probes_after_cooldown(self):
        c = Clock(); b = lr.CircuitBreaker(3, 60, c)
        self.assertTrue(b.allow())
        self.assertFalse(b.failure()); self.assertFalse(b.failure())
        self.assertTrue(b.failure())                       # third failure opens it
        self.assertEqual(b.state, "open"); self.assertFalse(b.allow())
        c.t = 61
        self.assertEqual(b.state, "half_open")
        self.assertTrue(b.allow()); self.assertFalse(b.allow())    # exactly one probe
        b.success()
        self.assertEqual(b.state, "closed"); self.assertTrue(b.allow())

    def test_failed_probe_reopens(self):
        c = Clock(); b = lr.CircuitBreaker(1, 10, c)
        b.failure(); c.t = 11; self.assertTrue(b.allow())
        self.assertTrue(b.failure()); self.assertEqual(b.state, "open")
        c.t = 15; self.assertEqual(b.state, "open")


class GenerateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.clock = Clock()
        lr.reset_for_tests(lr.CircuitBreaker(2, 60, self.clock))
        self.addCleanup(lr.reset_for_tests)
        p = patch("src.shared.observability.app_metrics.bump", AsyncMock()); self.bump = p.start(); self.addCleanup(p.stop)

    async def call(self, primary):
        return await lr.generate(primary, messages=[{"role": "user", "parts": ["hi"]}], tier="L1", system_prompt="s")

    async def test_primary_ok(self):
        ok = AsyncMock(return_value="R")
        self.assertEqual(await self.call(ok), ("R", None))

    async def test_retry_once_then_ok(self):
        f = AsyncMock(side_effect=[TimeoutError(), "R"])
        self.assertEqual((await self.call(f))[0], "R"); self.assertEqual(f.await_count, 2)

    async def test_all_fail_without_fallback_returns_none(self):
        f = AsyncMock(side_effect=TimeoutError())
        resp, exc = await self.call(f)
        self.assertIsNone(resp); self.assertIsInstance(exc, TimeoutError)
        self.assertIn(("llm_all_failed_total",), [c.args for c in self.bump.await_args_list])
        self.assertFalse(lr.status()["fallback_enabled"]); self.assertEqual(lr.status()["fallback_reason"], "no_key")

    async def test_breaker_open_skips_primary_instantly(self):
        f = AsyncMock(side_effect=TimeoutError())
        await self.call(f)                               # 2 failures -> breaker opens
        f.reset_mock()
        resp, _ = await self.call(f)
        self.assertIsNone(resp); f.assert_not_awaited()
        self.assertIn(("llm_breaker_open_total",), [c.args for c in self.bump.await_args_list])

    async def test_fallback_used_when_primary_down(self):
        fb = AsyncMock(return_value="FB"); lr.set_fallback(fb)
        resp, exc = await self.call(AsyncMock(side_effect=TimeoutError()))
        self.assertEqual((resp, exc), ("FB", None)); self.assertTrue(lr.status()["fallback_enabled"])
        self.assertIn(("llm_fallback_used_total",), [c.args for c in self.bump.await_args_list])

    async def test_fallback_also_failing_returns_none(self):
        lr.set_fallback(AsyncMock(side_effect=RuntimeError("down")))
        resp, exc = await self.call(AsyncMock(side_effect=TimeoutError()))
        self.assertIsNone(resp); self.assertIsInstance(exc, RuntimeError)

    async def test_fallback_off_with_key_but_no_model(self):
        with patch.object(lr, "get_settings") as gs:
            gs.return_value.llm_fallback_api_key = "k"; gs.return_value.llm_fallback_model = ""
            self.assertFalse(lr.fallback_enabled()); self.assertEqual(lr.status()["fallback_reason"], "no_model")


if __name__ == "__main__":
    unittest.main()
