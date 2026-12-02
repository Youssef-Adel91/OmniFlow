"""Smoke test of EVERY worker: the module imports, its pydantic models are complete, the models round-trip, the module can be launched the way production launches it
(`python -m` / runpy as __main__), and the main handler runs one sample event end to end (I/O patched). A model that is "not fully defined" fails this file — the current unit
tests only ever imported the worker through the test package, which hid exactly that class of failure.
"""
import importlib
import inspect
import json
import os
import subprocess
import sys
import unittest
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from pydantic import BaseModel

import tests  # noqa: F401  (the test environment variables)
from src.shared.core.enums import Channel, MessageType
from src.shared.events.canonical import CanonicalInboundEvent
from src.shared.kafka.consumer import BaseKafkaConsumer

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORKERS = [
    "src.ai_workers.semantic_router.worker",
    "src.ai_workers.llm_invoker.worker",
    "src.ai_workers.outbound_dispatcher.worker",
    "src.ai_workers.vcard_gatekeeper.worker",
    "src.ai_workers.broadcast_worker.worker",
    "src.ai_workers.vault_worker.worker",
    "src.ai_workers.vault_worker.generator",
]
TENANT = uuid.uuid4()


def event(text="ابغى شقة", **kw):
    return CanonicalInboundEvent(tenant_id=TENANT, channel=Channel.WHATSAPP, platform_message_id=f"wamid.{uuid.uuid4().hex[:8]}", platform_conversation_id="966500000999",
                                 platform_user_id="966500000999", message_type=MessageType.TEXT, text_content=text, **kw)


def record(payload):
    return SimpleNamespace(value=payload if isinstance(payload, bytes) else payload.encode(), topic="t", offset=0, partition=0, key=b"k", headers=[])


def all_models():
    """Every pydantic model defined in the worker / event modules that are loaded."""
    out = []
    for name, module in list(sys.modules.items()):
        if module is None or not (name.startswith("src.ai_workers") or name.startswith("src.shared.events")):
            continue
        for obj in vars(module).values():
            if inspect.isclass(obj) and issubclass(obj, BaseModel) and obj is not BaseModel and obj.__module__ == name:
                out.append(obj)
    return out


class ModelsAreComplete(unittest.TestCase):
    def test_every_worker_module_imports_and_every_model_is_fully_defined(self):
        for name in WORKERS:
            importlib.import_module(name)
        models = all_models()
        self.assertGreaterEqual(len(models), 5)                                         # RoutingDecision, OutboundMessage, BroadcastEvent, CanonicalInboundEvent, PaymentEvent, …
        incomplete = [f"{m.__module__}.{m.__name__}" for m in models if not m.__pydantic_complete__]
        self.assertEqual(incomplete, [], "pydantic models that are not fully defined")

    def test_every_worker_class_can_be_created(self):
        for name in WORKERS:
            module = importlib.import_module(name)
            workers = [o for o in vars(module).values() if inspect.isclass(o) and issubclass(o, BaseKafkaConsumer) and o is not BaseKafkaConsumer and o.__module__ == name]
            for cls in workers:
                self.assertIsNotNone(cls(), name)

    def test_the_models_round_trip_through_json(self):
        from src.ai_workers.vault_worker.generator import PaymentEvent
        from src.shared.events.broadcast import BroadcastEvent
        from src.shared.events.outbound import OutboundMessage
        from src.shared.events.routing import RoutingDecision

        e = event()
        rd = RoutingDecision(event=e, tenant_id=TENANT)
        self.assertEqual(RoutingDecision.model_validate_json(rd.to_kafka_bytes()).event.event_id, e.event_id)
        om = OutboundMessage(tenant_id=TENANT, customer_phone="966500000999", channel="whatsapp", platform_conversation_id="966500000999", text="x", source_event_id=e.event_id,
                             routing_tier_used="L1", model_used="m")
        self.assertEqual(OutboundMessage.model_validate_json(om.model_dump_json()).text, "x")
        be = BroadcastEvent(campaign_id=uuid.uuid4(), tenant_id=TENANT)
        self.assertEqual(BroadcastEvent.model_validate_json(be.model_dump_json()).tenant_id, TENANT)
        pe = PaymentEvent(transaction_id=uuid.uuid4(), tenant_id=TENANT, customer_id=uuid.uuid4(), transaction_type="x", amount=1.0, status="ok")
        self.assertEqual(PaymentEvent.model_validate_json(pe.model_dump_json()).status, "ok")

    def test_the_old_import_path_still_works_and_is_the_same_class(self):
        from src.ai_workers.semantic_router.worker import RoutingDecision as via_worker
        from src.shared.events.routing import RoutingDecision as via_events
        self.assertIs(via_worker, via_events)


LAUNCH = r"""
import tests, asyncio, runpy, sys, uuid
from pydantic import BaseModel
asyncio.run = lambda coro, **k: coro.close()          # never start Kafka
import src.shared.kafka.consumer as c
async def _noop(self): return None
c.BaseKafkaConsumer.run = _noop
ns = runpy.run_module(%(module)r, run_name="__main__")  # the module executes AS __main__, exactly like `python -m`
bad = [n for n, o in ns.items() if isinstance(o, type) and issubclass(o, BaseModel) and o is not BaseModel and not o.__pydantic_complete__]
from src.shared.events.routing import RoutingDecision
from src.shared.events.canonical import CanonicalInboundEvent
from src.shared.core.enums import Channel, MessageType
t = uuid.uuid4()
e = CanonicalInboundEvent(tenant_id=t, channel=Channel.WHATSAPP, platform_message_id="w", platform_conversation_id="1", platform_user_id="1", message_type=MessageType.TEXT, text_content="x")
RD = ns.get("RoutingDecision", RoutingDecision)
RD(event=e, tenant_id=t)
assert not bad, "incomplete models: %%s" %% bad
print("LAUNCH_OK")
"""


class LaunchedLikeProduction(unittest.TestCase):
    def test_every_worker_starts_as_main_without_an_incomplete_model(self):
        for name in WORKERS:
            proc = subprocess.run([sys.executable, "-c", LAUNCH % {"module": name}], cwd=BACKEND, capture_output=True, text=True, timeout=180)
            self.assertIn("LAUNCH_OK", proc.stdout, f"{name}\n{proc.stdout[-500:]}\n{proc.stderr[-1500:]}")


class FakeSession:
    """A tenant session that finds nothing: enough to run a handler up to its first decision."""
    async def scalar(self, *a, **k):
        return None

    async def execute(self, *a, **k):
        result = MagicMock()
        result.scalars.return_value.all.return_value = []
        result.scalar_one_or_none.return_value = None
        result.rowcount = 0
        return result

    async def flush(self): ...
    async def commit(self): ...


@asynccontextmanager
async def fake_session(*a, **k):
    yield FakeSession()


class HandlersRunOneEvent(unittest.IsolatedAsyncioTestCase):
    async def test_semantic_router_routes_a_first_message_to_the_model_not_to_a_canned_card(self):
        from src.ai_workers.semantic_router import worker as mod
        w = mod.SemanticRouterWorker()
        w._routing_producer = MagicMock(publish=AsyncMock())
        state = {"customer_id": str(uuid.uuid4()), "conversation_id": str(uuid.uuid4()), "is_human_active": False, "is_processing_restricted": False, "vcard_state": "STATE_NEW", "ai_reply_epoch": 0}
        prefs = {"handoff": {"keywords": [], "auto_escalate": False}}
        with patch.object(w._resolver, "resolve_from_event", AsyncMock(return_value=TENANT)), patch.object(mod, "load_conversation_state", AsyncMock(return_value=state)), \
                patch.object(mod.redis_mgr, "get_session_state", AsyncMock(return_value={})), patch.object(mod.redis_mgr, "patch_session_state", AsyncMock()), \
                patch.object(mod.redis_mgr, "get_conversation_history", AsyncMock(return_value=[])), patch("src.shared.services.tenant_prefs.get_prefs", AsyncMock(return_value=prefs)):
            await w.process_message(record(event("السلام عليكم ابغى شقة في النرجس").model_dump_json()))
        sent = w._routing_producer.publish.await_args.kwargs
        decision = sent["event"]
        self.assertIsInstance(decision, mod.RoutingDecision)
        self.assertTrue(decision.__class__.__pydantic_complete__)
        self.assertNotEqual(decision.target_tier, "VCARD")                              # the first message is answered, never swallowed by the contact-card gate
        self.assertEqual(sent["topic"], mod.settings.kafka_topic_llm_routing)

    async def test_vault_worker_answers(self):
        from src.ai_workers.vault_worker import worker as mod
        from src.shared.events.routing import RoutingDecision
        w = mod.VaultWorker()
        w._outbound_producer = MagicMock(publish=AsyncMock())
        await w.process_message(record(RoutingDecision(event=event("تقريري"), tenant_id=TENANT).to_kafka_bytes()))
        self.assertEqual(w._outbound_producer.publish.await_count, 1)                    # no customer id -> the polite fallback reply

    async def test_broadcast_worker_handles_an_unknown_campaign(self):
        from src.ai_workers.broadcast_worker import worker as mod
        from src.shared.events.broadcast import BroadcastEvent
        w = mod.BroadcastWorker()
        with patch.object(mod, "get_tenant_session", fake_session):
            await w.process_message(record(BroadcastEvent(campaign_id=uuid.uuid4(), tenant_id=TENANT).model_dump_json()))

    async def test_outbound_dispatcher_stays_silent_after_a_takeover(self):
        from src.ai_workers.outbound_dispatcher import worker as mod
        from src.shared.events.outbound import OutboundMessage
        w = mod.OutboundDispatcherWorker()
        msg = OutboundMessage(tenant_id=TENANT, conversation_id=uuid.uuid4(), customer_phone="966500000999", channel="whatsapp", platform_conversation_id="966500000999", text="x",
                              source_event_id=uuid.uuid4(), sender_type="ai_bot", routing_tier_used="L1", model_used="m")
        with patch.object(mod, "load_conversation_state", AsyncMock(return_value={"is_human_active": True, "is_processing_restricted": False})):
            await w.process_message(record(msg.model_dump_json()))                      # returns without sending

    async def test_vcard_gatekeeper_publishes_one_message(self):
        from src.ai_workers.vcard_gatekeeper import worker as mod
        from src.shared.events.routing import RoutingDecision
        w = mod.VCardGatekeeperWorker()
        w._outbound_producer = MagicMock(publish=AsyncMock())
        decision = RoutingDecision(event=event("hi"), tenant_id=TENANT, customer_id=uuid.uuid4(), conversation_id=uuid.uuid4(), target_tier="VCARD")
        with patch("src.shared.db.session.get_tenant_session", fake_session), patch.object(mod.redis_mgr, "patch_session_state", AsyncMock()):
            await w.process_message(record(decision.to_kafka_bytes()))
        self.assertEqual(w._outbound_producer.publish.await_count, 1)
        text = w._outbound_producer.publish.await_args.kwargs["event"].text
        self.assertNotIn("لتفعيل", text)                                                 # no «activate the assistant» wording, no required «تم»
        self.assertNotIn("تم", text)


try:
    from tests.test_credits import CreditsBase, InvokerQuotaTests
    HAVE_DB = True
except Exception:                                                                       # pragma: no cover
    CreditsBase = unittest.IsolatedAsyncioTestCase
    InvokerQuotaTests = None
    HAVE_DB = False


@unittest.skipUnless(HAVE_DB, "needs the credits test fixtures (PostgreSQL + Redis)")
class LlmInvokerRunsOneEvent(CreditsBase):
    make = InvokerQuotaTests.make if InvokerQuotaTests else None
    run_one = InvokerQuotaTests.run_one if InvokerQuotaTests else None

    async def test_llm_invoker_answers_one_event(self):
        worker, decision = self.make()
        await self.run_one(worker, decision)
        self.llm.assert_awaited_once()
        worker._publish_outbound.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
