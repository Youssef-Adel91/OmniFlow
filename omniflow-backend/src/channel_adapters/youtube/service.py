"""
YouTube connection lifecycle + the periodic poll. Tokens live only in `youtube_connections` (Fernet via encrypt_secret) and are never logged or returned.

  connect_from_code   OAuth callback → tokens + the channel id → saved (a channel already linked to another office is refused)
  disconnect          revoke at Google (best effort) then delete the stored credentials
  access_token        a valid access token (refreshed when near expiry); a revoked refresh token flips the row to `needs_renewal` ONCE and polling stops (no retry storm)
  poll_all            the beat task body: every active connection, one shared Google quota with a fair share per office, polite stop when it is spent

Replies: the existing comment policy (`comment_policy.decide`: own comment, duplicate, spam/abuse → hide, praise → short public thank-you, rate limits, the office's switch)
decides; anything that is a real question or lead gets ONE fixed public sentence asking the person to message the office (no price, no phone collection in public)
and the office is notified for a human to follow up. The assistant does not write free text under a public video.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import structlog
from sqlalchemy import select

from src.channel_adapters.base import ChannelSendError
from src.channel_adapters.comments import CommentHandler
from src.channel_adapters.instagram import comment_actions, comment_moderation, comment_policy
from src.channel_adapters.youtube import oauth
from src.shared.observability import app_metrics
from src.channel_adapters.youtube.adapter import YOUTUBE_COMMENTS, QuotaExhausted, YouTubeAdapter
from src.channel_adapters.youtube.poller import OfficeShareExhausted, QuotaGuard, ReplyPlan, poll_once
from src.channel_adapters.youtube.state import RedisCommentState, RedisUsage
from src.shared.db.models import AuditLog, YoutubeConnection
from src.shared.db.session import get_system_session
from src.shared.security.crypto import decrypt_secret, encrypt_secret
from src.shared.services import channel_health, notifications

logger = structlog.get_logger(__name__)

DAILY_QUOTA, RESERVE = 10_000, 500                      # the Google project's default daily units; RESERVE stays free for the owner's own use
LEAD_REPLY = "شكرًا لاهتمامك! راسلنا على الخاص وفريقنا يخدمك بأسرع وقت."


# ── connect / disconnect ─────────────────────────────────────────────────────────────────────────────────────
async def connect_from_code(session, tenant_id: uuid.UUID, code: str) -> YoutubeConnection:
    """`session` must be able to write the row (tenant session of that office). Errors are `oauth.YouTubeOAuthError` with an Arabic message and no secret."""
    tokens = await oauth.exchange_code(code)
    channel_id, title = await oauth.my_channel(tokens["access_token"])
    async with get_system_session() as sysdb:                       # RLS hides other offices' rows from the tenant session
        taken = await sysdb.scalar(select(YoutubeConnection.tenant_id).where(YoutubeConnection.channel_id == channel_id, YoutubeConnection.tenant_id != tenant_id))
    if taken:
        await oauth.revoke(tokens["refresh_token"])
        raise oauth.YouTubeOAuthError("CHANNEL_TAKEN", "هذه القناة مربوطة بمكتب آخر.")
    row = await session.scalar(select(YoutubeConnection).where(YoutubeConnection.tenant_id == tenant_id))
    row = row or YoutubeConnection(connection_id=uuid.uuid4(), tenant_id=tenant_id, refresh_token_enc="")
    row.channel_id, row.channel_title, row.status = channel_id, title, "active"
    row.refresh_token_enc, row.access_token_enc, row.access_expires_at = encrypt_secret(tokens["refresh_token"]), encrypt_secret(tokens["access_token"]), tokens["expires_at"]
    session.add(row)
    await session.flush()
    await channel_health.clear(tenant_id, "youtube")
    logger.info("youtube_connected", tenant_id=str(tenant_id), channel_id=channel_id)
    return row


async def disconnect(session, tenant_id: uuid.UUID) -> bool:
    row = await session.scalar(select(YoutubeConnection).where(YoutubeConnection.tenant_id == tenant_id))
    if row is None:
        return False
    token = decrypt_secret(row.refresh_token_enc)
    if token and not await oauth.revoke(token):
        logger.info("youtube_revoke_failed", tenant_id=str(tenant_id))      # best effort: the row is deleted either way
    await session.delete(row)
    await session.flush()
    await channel_health.clear(tenant_id, "youtube")
    return True


# ── tokens ───────────────────────────────────────────────────────────────────────────────────────────────────
async def mark_needs_renewal(row: YoutubeConnection) -> None:
    row.status = "needs_renewal"
    await channel_health.mark_auth_failed(row.tenant_id, "youtube", "google refused the token")


async def access_token(row: YoutubeConnection) -> str | None:
    """A usable access token, refreshing when it expires within 2 minutes. None = needs renewal (row flipped) or Google unreachable right now."""
    now = datetime.now(timezone.utc)
    if row.access_token_enc and row.access_expires_at and row.access_expires_at - now > timedelta(minutes=2):
        tok = decrypt_secret(row.access_token_enc)
        if tok:
            return tok
    refresh_token = decrypt_secret(row.refresh_token_enc)
    if not refresh_token:
        await mark_needs_renewal(row)
        return None
    try:
        fresh = await oauth.refresh(refresh_token)
    except oauth.TokenRevoked:
        await mark_needs_renewal(row)
        return None
    except oauth.YouTubeOAuthError:
        return None                                                   # transient: next run tries again, nothing is flipped
    row.access_token_enc, row.access_expires_at = encrypt_secret(fresh["access_token"]), fresh["expires_at"]
    return fresh["access_token"]


# ── reply decision + side effects ────────────────────────────────────────────────────────────────────────────
def make_decider(tenant_id: uuid.UUID, channel_id: str):
    async def decide(comment_id: str, text: str) -> ReplyPlan | None:
        d = await comment_policy.decide(tenant_id=tenant_id, comment_id=f"yt:{comment_id}", sender_id="", own_ids={channel_id}, thread_reply=False, text=text, platform="youtube")
        if d.action == "hide":
            return ReplyPlan("hide")
        if d.action == "public_template":
            return ReplyPlan("public_reply", comment_moderation.pick_public_variant(None, None)[0])
        if d.action in ("public_reply", "private_dm", "public_and_private"):
            return ReplyPlan("public_reply", LEAD_REPLY, lead=True)
        return None
    return decide


def make_on_done(tenant_id: uuid.UUID):
    async def on_done(comment_id: str, text: str, plan: ReplyPlan) -> None:
        await comment_actions.record(tenant_id, platform="youtube", comment_id=comment_id, action="hidden" if plan.action == "hide" else "public_reply",
                                     reason="lead" if plan.lead else "ok", text=text, public_reply=plan.text or None)
        if not (plan.lead or plan.action == "hide"):
            return
        from src.shared.db.session import get_tenant_session
        preview = (text or "").strip().replace("\n", " ")[:120]
        try:
            async with get_tenant_session(tenant_id) as s:
                if plan.lead:
                    await notifications.notify_safe(s, tenant_id, "comment_lead", "عميل محتمل على يوتيوب", f"كتب أحدهم: «{preview}». ردّ المساعد علنًا يطلب منه مراسلة المكتب، تابعه بنفسك.",
                                                    dedupe_key=f"yt_lead:{comment_id}")
                else:
                    s.add(AuditLog(tenant_id=tenant_id, actor_user_id=None, action="comment.hidden", entity_type="comment", entity_id=comment_id[:80],
                                   details={"platform": "youtube", "preview": preview}))
        except Exception as exc:  # noqa: BLE001
            logger.warning("youtube_on_done_failed", error=type(exc).__name__)
    return on_done


# ── the periodic poll ────────────────────────────────────────────────────────────────────────────────────────
async def poll_all(*, adapter: YouTubeAdapter | None = None, usage=None, clock=None) -> dict:
    """Every active connection once. Quota is ONE shared counter (`DAILY_QUOTA - RESERVE`) split evenly between the connected offices; when it is gone everybody stops until the reset."""
    adapter, usage = adapter or YouTubeAdapter(), usage or RedisUsage()
    out = {"offices": 0, "replied": 0, "failed": 0, "needs_renewal": 0, "quota_exhausted": False}
    async with get_system_session() as sysdb:
        ids = list((await sysdb.scalars(select(YoutubeConnection.connection_id).where(YoutubeConnection.status == "active"))).all())
    if not ids:
        return out
    share = (DAILY_QUOTA - RESERVE) // len(ids)
    for cid in ids:
        async with get_system_session() as sysdb:
            row = await sysdb.get(YoutubeConnection, cid)
            if row is None or row.status != "active":
                continue
            tenant, channel_id = row.tenant_id, row.channel_id
            token = await access_token(row)
            if token is None:
                out["needs_renewal"] += int(row.status == "needs_renewal")
                continue
            guard = QuotaGuard(usage, DAILY_QUOTA, RESERVE, **({"clock": clock} if clock else {}), tenant=str(tenant), share=share)
            try:
                stats = await poll_once(adapter=adapter, token=token, channel_id=channel_id, guard=guard, state=RedisCommentState(str(tenant)),
                                        handler=CommentHandler(adapter, YOUTUBE_COMMENTS), decide=make_decider(tenant, channel_id), on_done=make_on_done(tenant))
            except OfficeShareExhausted:
                logger.info("youtube_office_share_spent", tenant_id=str(tenant))
                continue
            except QuotaExhausted:
                await app_metrics.bump("quota_exhausted_total", "youtube")
                logger.info("youtube_quota_spent_stopping")
                out["quota_exhausted"] = True
                break
            except ChannelSendError as exc:
                if exc.auth:
                    await mark_needs_renewal(row)
                    out["needs_renewal"] += 1
                else:
                    out["failed"] += 1
                continue
            row.last_polled_at = datetime.now(timezone.utc)
            out["offices"] += 1
            out["replied"] += stats["replied"]
            out["failed"] += stats["failed"]
    return out
