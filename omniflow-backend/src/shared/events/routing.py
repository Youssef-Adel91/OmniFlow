"""shared/events/routing.py — the RoutingDecision event (llm.routing.v1).

It lives HERE, not in `ai_workers/semantic_router/worker.py`, on purpose: a pydantic model resolves its string annotations (`from __future__ import annotations`) in the namespace of
`sys.modules[cls.__module__]`. When the router is launched as a script (`python -m ...worker`, `runpy`, a supervisor, an IDE "run module"), the class used to be created with
`__module__ == "__main__"` and, depending on the launcher, that namespace did not contain `CanonicalInboundEvent`: the first message failed with
«`RoutingDecision` is not fully defined; you should define `CanonicalInboundEvent`, then call `RoutingDecision.model_rebuild()`». A model in a plain importable module can never
hit that. `semantic_router.worker` re-exports it, so every existing `from ...worker import RoutingDecision` keeps working.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field

from src.shared.events.canonical import CanonicalInboundEvent


class RoutingDecision(BaseModel):
    """
    Enriched event published to llm.routing.v1 after pre-processing.

    Contains the original CanonicalInboundEvent plus routing metadata
    determined by this worker.
    """
    # Original event (embedded, not referenced by ID, for consumer independence)
    event: CanonicalInboundEvent

    # Resolved identity
    tenant_id: uuid.UUID
    customer_id: uuid.UUID | None = None          # Resolved by IdentityResolver
    conversation_id: uuid.UUID | None = None      # Active conversation UUID

    # Routing decision
    target_tier: str = Field(
        default="L1",
        description="Target LLM tier: L0 | L1 | L2 | L3 | VAULT | HUMAN",
    )
    route_reason: str = Field(
        default="triage",
        description="Human-readable reason for this routing decision",
    )
    skip_llm: bool = Field(
        default=False,
        description="True if the message should bypass LLM entirely",
    )

    # Session state snapshot (to avoid repeated Redis reads downstream)
    session_state: dict[str, Any] | None = None

    # Fencing token (see Conversation.ai_reply_epoch / repository.assign_agent).
    # Never set by this router -- semantic_router doesn't call the LLM, so
    # there's nothing to fence yet. llm_invoker sets this in-memory (on its
    # own deserialized copy, right before starting the LLM call) with a
    # fresh live read, then reads it back off `decision` when publishing the
    # OutboundMessage. Deliberately not part of what this worker publishes.
    ai_reply_epoch: int | None = None

    # Timing
    router_latency_ms: int = 0
    routed_at: datetime = Field(default_factory=lambda: datetime.now(tz=timezone.utc))

    def to_kafka_bytes(self) -> bytes:
        return self.model_dump_json().encode("utf-8")

    @classmethod
    def kafka_key(cls, tenant_id: uuid.UUID, platform_user_id: str) -> bytes:
        return f"{tenant_id!s}:{platform_user_id}".encode("utf-8")


# Explicit and idempotent: whatever order the modules were imported in, the model is complete before the first message.
RoutingDecision.model_rebuild(_types_namespace={"CanonicalInboundEvent": CanonicalInboundEvent, "uuid": uuid, "datetime": datetime, "timezone": timezone, "Any": Any})
