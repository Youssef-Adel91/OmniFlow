"""
Telegram connect + credential lookup. The bot token never leaves this module in plain text except to call api.telegram.org, and is never logged.

`connect_bot` (staff panel or the office admin): getMe proves the token, a fresh webhook secret is generated, setWebhook points the bot at
`{PUBLIC_BASE_URL}/api/v1/webhooks/telegram/{connection_id}`, and only then is the row saved (so a bad token or an unreachable webhook leaves nothing half-linked).
"""
from __future__ import annotations

import re
import secrets
import uuid

import structlog
from sqlalchemy import select

from src.channel_adapters.base import ChannelSendError
from src.channel_adapters.telegram import adapter as tg
from src.shared.core.config import get_settings
from src.shared.db.models import TelegramConnection
from src.shared.db.session import get_system_session
from src.shared.security.crypto import decrypt_secret, encrypt_secret

logger = structlog.get_logger(__name__)

TOKEN_RE = re.compile(r"^\d{5,15}:[A-Za-z0-9_-]{30,60}$")      # shape of every BotFather token: <bot id>:<35 chars>


class TelegramConnectError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


def webhook_url(connection_id: uuid.UUID) -> str:
    base = (get_settings().public_base_url or "").rstrip("/")
    if not base.startswith("https://"):
        raise TelegramConnectError("NO_PUBLIC_URL", "Telegram يشترط رابط HTTPS عامًا. اضبط PUBLIC_BASE_URL على دومين الإنتاج قبل ربط البوت.")
    return f"{base}/api/v1/webhooks/telegram/{connection_id}"


async def connect_bot(session, tenant_id: uuid.UUID, bot_token: str) -> TelegramConnection:
    """Validate the token, register the webhook, save (or replace) the office's bot. `session` must be able to write the row (tenant or system session)."""
    token = (bot_token or "").strip()
    if not TOKEN_RE.match(token):
        raise TelegramConnectError("INVALID_TOKEN_FORMAT", "شكل رمز البوت غير صحيح. انسخه من BotFather كما هو (أرقام ثم : ثم حروف).")
    async with get_system_session() as sys_session:           # the caller's tenant session cannot see other offices' rows (RLS)
        taken_by = await sys_session.scalar(select(TelegramConnection.tenant_id).where(TelegramConnection.bot_id == token.split(":")[0], TelegramConnection.tenant_id != tenant_id))
    if taken_by:
        raise TelegramConnectError("BOT_ALREADY_CONNECTED", "هذا البوت مرتبط بمكتب آخر.")
    existing = await session.scalar(select(TelegramConnection).where(TelegramConnection.tenant_id == tenant_id))
    connection_id = existing.connection_id if existing else uuid.uuid4()
    url = webhook_url(connection_id)
    webhook_secret = secrets.token_urlsafe(32)
    try:
        me = await tg.get_me(token)
        await tg.set_webhook(token, url, webhook_secret)
    except ChannelSendError as exc:
        logger.info("telegram_connect_failed", tenant_id=str(tenant_id), auth=exc.auth, retryable=exc.retryable)
        if exc.auth:
            raise TelegramConnectError("TOKEN_REJECTED", "رفض Telegram هذا الرمز. تأكد أنه رمز البوت الصحيح ولم يُجدَّد في BotFather.") from None
        raise TelegramConnectError("TELEGRAM_UNREACHABLE", "تعذّر الاتصال بـ Telegram أو رفض تسجيل الـ webhook. جرّب بعد قليل.") from None
    row = existing or TelegramConnection(connection_id=connection_id, tenant_id=tenant_id, bot_token_enc="", webhook_secret_enc="")
    row.bot_token_enc, row.webhook_secret_enc = encrypt_secret(token), encrypt_secret(webhook_secret)
    row.bot_id, row.bot_username = str(me.get("id") or token.split(":")[0]), me.get("username")
    session.add(row)
    await session.flush()
    logger.info("telegram_bot_connected", tenant_id=str(tenant_id), bot_username=row.bot_username)
    return row


async def disconnect_bot(session, tenant_id: uuid.UUID) -> bool:
    """Remove the office's bot. Best effort deleteWebhook (a dead token must not block removing the row)."""
    row = await session.scalar(select(TelegramConnection).where(TelegramConnection.tenant_id == tenant_id))
    if row is None:
        return False
    token = decrypt_secret(row.bot_token_enc)
    if token:
        try:
            await tg.delete_webhook(token)
        except ChannelSendError:
            logger.info("telegram_delete_webhook_failed", tenant_id=str(tenant_id))
    await session.delete(row)
    await session.flush()
    return True


async def bot_token_for(session, tenant_id: uuid.UUID) -> str | None:
    row = await session.scalar(select(TelegramConnection).where(TelegramConnection.tenant_id == tenant_id))
    return decrypt_secret(row.bot_token_enc) if row else None
