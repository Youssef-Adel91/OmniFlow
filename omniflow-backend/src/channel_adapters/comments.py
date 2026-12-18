"""
Comments as a first-class channel capability.

`CommentCaps` is what a platform CAN do with comments on the business's own posts (declared per channel in registry.py); `CommentPolicy` is what we ALLOW.
`CommentHandler` is the shared, platform-agnostic service: given an inbound comment and an adapter that implements the matching Protocols, it applies the
policy (never a price in a public comment: `strip_prices`) and calls the right adapter method. The working Meta path (instagram/comment_actions.py) is NOT
rewritten; it can adopt this later by exposing its Graph calls as `reply_to_comment` / `send_private_reply` / `hide_comment`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Awaitable, Callable, Literal

from src.channel_adapters.base import (SupportsComments, SupportsDeleteComment, SupportsHideComment, SupportsPrivateReply)
from src.channel_adapters.instagram.comment_moderation import strip_prices

Action = Literal["public_reply", "private_reply", "hide", "delete", "ignore"]


@dataclass(frozen=True)
class CommentCaps:
    receives: bool = False             # the platform pushes/lets us poll new comments on the business's own posts
    replies_public: bool = False       # reply under the comment
    replies_private: bool = False      # DM the commenter (Meta "Private Reply": one per comment, short window)
    hides: bool = False
    deletes: bool = False
    max_public_len: int | None = None  # platform limit on a public reply (None: unknown / generous)


@dataclass(frozen=True)
class CommentPolicy:
    """Rules every platform shares. A public comment is visible to everyone, so no price, ever; a private reply may carry one only if the office allows it."""
    price_in_public: bool = False
    price_in_private: bool = False


DEFAULT_POLICY = CommentPolicy()


def sanitize(text: str, *, public: bool, policy: CommentPolicy = DEFAULT_POLICY) -> tuple[str, bool]:
    """(text safe to send, changed). Applies the 'no price in a public comment' rule (and the private one when the office forbids prices there)."""
    allowed = policy.price_in_public if public else policy.price_in_private
    return (text, False) if allowed else strip_prices(text)


def plan(caps: CommentCaps, wanted: Action) -> Action:
    """The action to actually take: the wanted one if the platform supports it, a safe downgrade otherwise (public → private → ignore)."""
    ok = {"public_reply": caps.replies_public, "private_reply": caps.replies_private, "hide": caps.hides, "delete": caps.deletes}
    if wanted == "ignore" or ok.get(wanted):
        return wanted
    if wanted == "public_reply" and caps.replies_private:
        return "private_reply"
    return "ignore"


class CommentHandler:
    """`adapter` implements whichever of the SupportsComments / SupportsPrivateReply / SupportsHideComment / SupportsDeleteComment Protocols the platform has."""

    def __init__(self, adapter: object, caps: CommentCaps, policy: CommentPolicy = DEFAULT_POLICY) -> None:
        self.adapter, self.caps, self.policy = adapter, caps, policy

    async def act(self, token: str, comment_id: str, wanted: Action, text: str = "",
                  *, on_audit: Callable[[Action, str, bool], Awaitable[None]] | None = None) -> tuple[Action, str | None]:
        """Do `wanted` (downgraded if unsupported). Returns (action taken, platform id or None). `on_audit(action, text_sent, price_stripped)` is called for every action."""
        action = plan(self.caps, wanted)
        out: str | None = None
        sent, stripped = text, False
        if action in ("public_reply", "private_reply"):
            sent, stripped = sanitize(text, public=action == "public_reply", policy=self.policy)
            if action == "public_reply" and self.caps.max_public_len:
                sent = sent[: self.caps.max_public_len]
            if not sent.strip():
                action = "ignore"
            elif action == "public_reply":
                out = await self._need(SupportsComments).reply_to_comment(token, comment_id, sent)
            else:
                out = await self._need(SupportsPrivateReply).send_private_reply(token, comment_id, sent)
        elif action == "hide":
            await self._need(SupportsHideComment).hide_comment(token, comment_id)
        elif action == "delete":
            await self._need(SupportsDeleteComment).delete_comment(token, comment_id)
        if on_audit:
            await on_audit(action, sent, stripped)
        return action, out

    def _need(self, proto):
        if not isinstance(self.adapter, proto):
            raise TypeError(f"{type(self.adapter).__name__} declares the capability but does not implement {proto.__name__}")
        return self.adapter
