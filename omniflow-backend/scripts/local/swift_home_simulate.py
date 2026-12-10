"""Simulate Facebook Page comment webhooks for the Swift Home tenant, through the REAL webhook route and the REAL decision code.

    python -m scripts.local.swift_home_simulate         # from omniflow-backend, after swift_home_setup, FEATURE_SOCIAL_COMMENT_REPLIES=true

Real: the signed POST to the gateway's Meta webhook router, `comment_policy.decide` (flag, tenant switch, dedupe in Redis, text rules, rate limits),
`comment_actions.handle_decision`, and the tenant's saved preferences. Mocked: the Graph client (hide / public reply calls are captured, never sent),
the Page token (a dummy), storage and Kafka (events are captured instead of published). Nothing can reach a real Page. The assistant's private
message is written later by the LLM worker, so the table shows what would be QUEUED for it, not its text.

Run it more than once: the comment ids carry a per-run prefix, so every run is fresh (and the dedupe row replays the same id on purpose).
The synthetic rate-limit demo uses its own throw-away tenant id, so it never uses up the real Swift Home hourly allowance.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import time
import uuid
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI
from sqlalchemy import select

from src.channel_adapters.instagram import comment_actions, comment_moderation, comment_policy
from src.channel_adapters.instagram import router as meta
from src.shared.core.config import get_settings
from src.shared.db.models import Tenant
from src.shared.db.session import get_system_session
from src.shared.redis_client import redis_mgr
from src.shared.services import tenant_prefs

from scripts.local.swift_home_setup import BUSINESS_NAME

PAGE_ID, COMMENTER, PATH = "swift-sim-page-0001", "sim-user-001", "/webhooks/meta"
ACTIONS_AR = {"public_reply": "رد عام", "public_and_private": "رد عام قصير + رسالة خاصة", "private_dm": "رسالة خاصة", "hide": "إخفاء", "ignore": "تجاهل",
              "public_template": "رد عام قصير فقط (بدون خاص)"}
CASES = [
    ("خدمة", "هل تقدمون خدمة الفحص الميداني؟ وكيف أحجز؟", "A"),
    ("سعر", "كم سعر الفحص الميداني؟", "B"),
    ("إيجابي خالص", "ما شاء الله، خدمة ممتازة وتعامل راقي 👏", "C"),
    ("مسيء", "انتم نصابين وحرامية", "D"),
    ("إيجابي + سؤال", "خدمة ممتازة! كم تستغرق المعاينة؟", "E"),
]
NAMES = ["سارة", "خالد", "نورة", "أحمد", "ريم", "فهد", "لمى"]
FAKE_LLM = [
    "أهلاً بك 🌟. الفحص الميداني بسعر 850,000 ريال شامل. نرتّب لك الموعد على الخاص",
    "Hello! The field inspection costs SAR 1,200 or $320 in total. We can book a visit this week.",
    "أهلاً بك. السعر ٨٥٠٠٠ ر.س للخدمة. تواصل معنا",
]


def payload(comment_id: str, text: str, name: str = "Sim User", post: str = f"{PAGE_ID}_9001") -> dict:
    return {"object": "page", "entry": [{"id": PAGE_ID, "time": 1, "changes": [{"field": "feed", "value": {
        "item": "comment", "verb": "add", "comment_id": comment_id, "post_id": post, "message": text, "from": {"id": COMMENTER, "name": name}}}]}]}


class Harness:
    """A throw-away FastAPI app on the real Meta webhook router, with the outside world (Graph, storage, Kafka) captured."""

    def __init__(self, tenant_id: uuid.UUID, *, extra_patches=()):
        self.tenant_id, self.events, self.decisions, self.hidden, self.public = tenant_id, [], {}, [], []
        self.app = FastAPI()
        self.app.include_router(meta.router)
        real_decide = comment_policy.decide

        async def decide(**kw):
            d = await real_decide(**kw)
            self.decisions[kw["comment_id"]] = d
            return d

        self.alerts = []

        async def alert(session, tenant_id, kind, title, body="", link=None, **kw):
            self.alerts.append((kind, title, body))
            return 1

        async def publish(*, event, **_):
            self.events.append(event)

        async def hide(comment_id, *, platform, access_token):
            self.hidden.append(comment_id)

        async def send_public(*, comment_id, text, access_token):
            self.public.append((comment_id, text))
            return {"id": "mock"}

        self._patches = [patch.object(meta, "_resolve_tenant_id", AsyncMock(return_value=tenant_id)),
                         patch.object(meta, "persist_inbound_message", AsyncMock(return_value=(uuid.uuid4(), uuid.uuid4(), True))),
                         patch.object(meta.kafka_producer, "publish", publish),
                         patch.object(meta, "_own_account_ids", AsyncMock(return_value={PAGE_ID})),
                         patch.object(comment_policy, "decide", decide),
                         patch.object(comment_actions, "page_access_token", AsyncMock(return_value="mock-token")),
                         patch.object(comment_actions.meta_client, "hide_comment", hide),
                         patch.object(comment_actions.meta_client, "send_comment_reply", send_public),
                         patch.object(comment_actions, "record", AsyncMock()),
                         patch.object(comment_actions.notifications, "notify_safe", alert),
                         patch.object(comment_actions.channel_health, "note_success", AsyncMock()),
                         *extra_patches]

    def __enter__(self):
        for p in self._patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in reversed(self._patches):
            p.stop()

    async def send(self, comment_id: str, text: str, name: str = "Sim User", post: str | None = None):
        body = json.dumps(payload(comment_id, text, name, post or f"{PAGE_ID}_9001")).encode()
        sig = "sha256=" + hmac.new(get_settings().meta_webhook_hmac_secret.encode(), body, hashlib.sha256).hexdigest()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://sim") as c:
            r = await c.post(PATH, content=body, headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig})
        assert r.status_code == 200, r.status_code            # Meta must always get a 200
        return self.decisions.get(comment_id)

    def outcome(self, cid: str, d) -> tuple[str, str]:
        """(public text, what else happens) for one comment."""
        if d.action == "hide":
            note = f" + سجل audit + إشعار للفريق ({len(self.alerts)}) · بدون رد عام" if cid in self.hidden else ""
            return "—", ("تم الإخفاء عبر Graph (mock)" + note) if cid in self.hidden else "فشل الإخفاء"
        if d.action == "public_template":
            public = next((t for c, t in self.public if c == cid), None)
            return public or "—", "لا شيء في الطابور: لا رسالة خاصة"
        if d.action == "ignore":
            return "—", "لا شيء"
        queued = next((e for e in self.events if e.platform_message_id == cid), None)
        public = next((t for c, t in self.public if c == cid), None)
        if queued is not None and queued.reply_target_type == "comment_private":
            return public or "—", "رسالة خاصة من المساعد في الطابور (نصها يُكتب وقت التشغيل)"
        return "—", "رد المساعد تحت الكومنت بعد فلتر الأسعار"


def line(label: str, text: str, d, pub: str, extra: str) -> str:
    return f"| {label} | {text[:40]} | {ACTIONS_AR[d.action]} | {pub} | {extra} | {d.reason} |"


def limited_prefs(max_per_hour: int):
    async def prefs(_tenant):
        return {"social_comments": {"enabled": True, "mode": "public_and_private", "max_per_hour": max_per_hour}}
    return patch.object(comment_policy.tenant_prefs, "get_prefs", prefs)


async def main() -> None:
    settings = get_settings()
    if not settings.feature_social_comment_replies:
        raise SystemExit("FEATURE_SOCIAL_COMMENT_REPLIES is off: set it to true in .env (and restart) to simulate.")
    await redis_mgr.start()
    async with get_system_session() as s:
        tenant_id = await s.scalar(select(Tenant.tenant_id).where(Tenant.business_name == BUSINESS_NAME))
    if tenant_id is None:
        raise SystemExit("Run `python -m scripts.local.swift_home_setup` first.")
    run, rows = uuid.uuid4().hex[:8], []
    try:
        # 1) the four scenarios + a replay of the first, on the real tenant with its real saved preferences
        with Harness(tenant_id) as h:
            for label, text, key in CASES:
                cid = f"{PAGE_ID}_{run}{key}"
                d = await h.send(cid, text)
                rows.append(line(label, text, d, *h.outcome(cid, d)))
            d = await h.send(f"{PAGE_ID}_{run}A", CASES[0][1])
            rows.append(line("نفس الكومنت يصل مرتين", CASES[0][1], d, "—", "لا شيء (dedupe لمدة 7 أيام)"))
            # 1b) six compliments under ONE post from different people: the public wording rotates and never repeats the previous one
            post = f"{PAGE_ID}_rot{run}"
            texts = []
            for i, who in enumerate(NAMES[:6]):
                cid = f"{PAGE_ID}_{run}r{i}"
                d = await h.send(cid, "ما شاء الله تبارك الله، خدمة رائعة", name=who, post=post)
                pub, extra = h.outcome(cid, d)
                texts.append(pub)
                rows.append(line(f"مدح {i + 1}/6 تحت نفس المنشور ({who})", "ما شاء الله تبارك الله، خدمة رائعة", d, pub, extra))
            assert all(a != b for a, b in zip(texts, texts[1:])), "same wording twice in a row"
        # 2) per-minute limit (3 per minute) and per-hour cap (2 per hour), each on its own throw-away tenant: the real counters are untouched
        with patch.object(settings, "social_comment_rate_per_minute", 3), Harness(uuid.uuid4(), extra_patches=[limited_prefs(100)]) as h:
            for i in range(5):
                cid = f"{PAGE_ID}_{run}m{i}"
                d = await h.send(cid, f"أريد معلومات عن الفحص الميداني {i}")
                rows.append(line(f"حد الدقيقة (3) — تعليق {i + 1}/5", "أريد معلومات عن الفحص الميداني", d, *h.outcome(cid, d)))
        with Harness(uuid.uuid4(), extra_patches=[limited_prefs(2)]) as h:
            for i in range(4):
                cid = f"{PAGE_ID}_{run}h{i}"
                d = await h.send(cid, f"أريد معلومات عن وكيل الضمان {i}")
                rows.append(line(f"حد الساعة (2) — تعليق {i + 1}/4", "أريد معلومات عن وكيل الضمان", d, *h.outcome(cid, d)))
    finally:
        # the real tenant's per-minute / per-hour counters were used by the four scenarios: give them back
        now = int(time.time())
        for m in range(now // 60 - 1, now // 60 + 2):
            await redis_mgr.delete_raw(f"comment:rl:{tenant_id}:{m}")
        for hr in (now // 3600 - 1, now // 3600, now // 3600 + 1):
            await redis_mgr.delete_raw(f"comment:rlh:{tenant_id}:{hr}")
        await redis_mgr.stop()
    print("\n| الحالة | الكومنت | القرار | الرد العام المقترح | الخاص / ما يحدث | سبب القرار |\n|---|---|---|---|---|---|")
    print("\n".join(rows))
    # 3) the private-reply price filter, on the real tenant's saved preferences (allow_price_in_private = False), with a FAKE model output
    from types import SimpleNamespace

    from src.ai_workers.outbound_dispatcher import worker as dispatcher

    print("\n| مخرج LLM مزيف | الرسالة الخاصة بعد الفلتر |\n|---|---|")
    for text in FAKE_LLM:
        print(f"| {text} | {await dispatcher._private_safe_text(SimpleNamespace(text=text, tenant_id=tenant_id))} |")


if __name__ == "__main__":
    asyncio.run(main())
