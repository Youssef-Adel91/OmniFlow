"""
Channel registry: ONE declarative line per platform, so the answer to "what does this platform support and where does it live" is in one place.

It is METADATA ONLY. WhatsApp, Instagram and Messenger keep their routers and dispatcher branches untouched (no behaviour change); Telegram is the first adapter
that implements the Protocol in base.py. `tests/test_channel_registry.py` fails when a registered adapter lacks a required method, declares a capability it
does not implement, or a channel in the Channel enum with a live webhook is missing here.

Adding a platform = one adapter file + one webhook route registration + one registry entry (+ the card in routers/channel_connect.py) + tests:
see docs/channels-adding-a-platform.md.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from src.channel_adapters.base import ChannelAdapter
from src.channel_adapters.comments import CommentCaps
from src.channel_adapters.telegram.adapter import TelegramAdapter
from src.channel_adapters.sms.adapter import SmsAdapter
from src.channel_adapters.tiktok.adapter import TikTokAdapter
from src.channel_adapters.x.adapter import XAdapter
from src.channel_adapters.youtube.adapter import YOUTUBE_COMMENTS, YouTubeAdapter
from src.shared.core.enums import Channel

Capability = Literal["text", "media", "buttons", "comments"]
ConnectFlow = Literal["embedded_signup", "facebook_oauth", "bot_token", "google_oauth", "oauth", "api_key", "assisted_only"]
HEALTH_KEYS = ("whatsapp", "facebook", "instagram", "telegram", "youtube", "tiktok", "x", "sms")        # keys of shared/services/channel_health.CHANNELS


@dataclass(frozen=True)
class ChannelSpec:
    channel: Channel
    label_ar: str
    webhook_prefix: str | None            # path under /api/v1 (None: no live webhook yet)
    connect_flow: ConnectFlow             # how an office links it (cards in routers/channel_connect.py)
    health_key: str                       # channel_health key: the "needs renewal" state of the card
    capabilities: frozenset[Capability]
    adapter: type | None = None           # a class implementing ChannelAdapter; None = legacy, logic lives in the platform's router (documented, not refactored)
    note: str = ""
    comment_caps: CommentCaps | None = None   # what the platform allows on comments; required exactly when "comments" is a capability


# today's Meta behaviour (public reply, private reply, hide); delete exists in the Graph API but is not used
META_COMMENTS = CommentCaps(receives=True, replies_public=True, replies_private=True, hides=True)

_ALL: tuple[ChannelSpec, ...] = (
    ChannelSpec(Channel.WHATSAPP, "واتساب", "/webhooks/whatsapp", "embedded_signup", "whatsapp", frozenset({"text", "media"}), None,
                "legacy: channel_adapters/whatsapp/router.py + client.py; templates and the 24h window are WhatsApp-only"),
    ChannelSpec(Channel.INSTAGRAM, "إنستجرام", "/webhooks/meta", "facebook_oauth", "instagram", frozenset({"text", "comments"}), None,
                "legacy: channel_adapters/instagram/router.py; shares the Meta webhook and the Page token with Messenger", META_COMMENTS),
    ChannelSpec(Channel.MESSENGER, "ماسنجر", "/webhooks/meta", "facebook_oauth", "facebook", frozenset({"text", "comments"}), None,
                "legacy: same router and Page token as Instagram", META_COMMENTS),
    ChannelSpec(Channel.TELEGRAM, "تيليجرام", None, "bot_token", "telegram", frozenset({"text"}), TelegramAdapter,
                "adapter only on this branch; the webhook route and connect flow are in the Telegram PR (set webhook_prefix='/webhooks/telegram/{connection_id}' there)"),
    ChannelSpec(Channel.YOUTUBE, "يوتيوب", None, "google_oauth", "youtube", frozenset({"text", "comments"}), YouTubeAdapter,
                "comments only, POLLED every 5 min (no webhook, no DMs); shared Google quota, see channel_adapters/youtube/service.py. Mock-tested, never run against real YouTube",
                YOUTUBE_COMMENTS),
    ChannelSpec(Channel.TIKTOK, "تيك توك", "/webhooks/tiktok", "oauth", "tiktok", frozenset({"text"}), TikTokAdapter,
                "Business Messaging (beta): DMs only after the user wrote first. API details UNVERIFIED, flag FEATURE_TIKTOK_CHANNEL off by default; comments not built (see docs/comments-feasibility.md)"),
    ChannelSpec(Channel.X, "X", None, "oauth", "x", frozenset({"text"}), XAdapter,
                "DMs only, POLLED every 5 min (no webhook). PAID per use: hard per-office monthly cost cap checked before each send. Flag FEATURE_X_CHANNEL off by default; token URL and prices UNVERIFIED; mentions/comments not built"),
    ChannelSpec(Channel.SMS, "الرسائل القصيرة", "/webhooks/sms/{connection_id}", "api_key", "sms", frozenset({"text"}), SmsAdapter,
                "Twilio-style provider: the office pastes its account sid + auth token; signed webhook (X-Twilio-Signature, per-office token). PAID per message: hard per-office monthly cap checked before each send; sender ID is an EMPTY setting the office fills (cannot send until then). Flag FEATURE_SMS_CHANNEL off by default; Saudi sender-ID rules and price UNVERIFIED"),
)

REGISTRY: dict[Channel, ChannelSpec] = {s.channel: s for s in _ALL}

REQUIRED_METHODS = ("verify", "parse", "send_text")
CAPABILITY_METHOD: dict[str, str] = {"media": "send_media", "buttons": "send_buttons", "comments": "reply_to_comment"}


COMMENT_FLAG_METHOD: dict[str, str] = {"replies_public": "reply_to_comment", "replies_private": "send_private_reply", "hides": "hide_comment", "deletes": "delete_comment"}


def problems(spec: ChannelSpec) -> list[str]:
    """Everything wrong with one entry (empty = fine). Used by the test, and callable from a startup check."""
    out: list[str] = []
    if "text" not in spec.capabilities:
        out.append("every channel must support text")
    if spec.health_key not in HEALTH_KEYS:
        out.append(f"unknown health_key {spec.health_key!r}")
    if ("comments" in spec.capabilities) != (spec.comment_caps is not None):
        out.append("comment_caps must be set exactly when 'comments' is a declared capability")
    c = spec.comment_caps
    if c and not (c.replies_public or c.replies_private or c.hides or c.deletes):
        out.append("comment_caps declares no action on comments")
    if c and spec.adapter is not None:
        for flag, method in COMMENT_FLAG_METHOD.items():
            if getattr(c, flag) and not callable(getattr(spec.adapter, method, None)):
                out.append(f"comment_caps.{flag} declared but no {method}()")
    if spec.adapter is not None:
        for m in REQUIRED_METHODS:
            if not callable(getattr(spec.adapter, m, None)):
                out.append(f"adapter {spec.adapter.__name__} is missing {m}()")
        if not isinstance(getattr(spec.adapter, "name", None), str):
            out.append(f"adapter {spec.adapter.__name__} needs a `name` string")
        for cap, method in CAPABILITY_METHOD.items():
            declared = cap in spec.capabilities
            has = callable(getattr(spec.adapter, method, None))
            if declared != has:
                out.append(f"capability {cap!r} {'declared but no ' + method + '()' if declared else 'implemented but not declared'}")
    return out


def adapter_for(channel: Channel, **kwargs) -> ChannelAdapter | None:
    """An instance of the channel's adapter, or None for the legacy channels."""
    spec = REGISTRY.get(channel)
    return spec.adapter(**kwargs) if spec and spec.adapter else None
