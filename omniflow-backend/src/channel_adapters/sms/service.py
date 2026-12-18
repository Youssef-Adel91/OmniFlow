"""SMS: connect with the provider's account sid + auth token (no OAuth), the sender ID setting, the credential lookup for the dispatcher, the capped send."""
from __future__ import annotations

import re
import uuid

from sqlalchemy import select

from src.channel_adapters import cost_cap
from src.channel_adapters.base import ChannelSendError
from src.channel_adapters.sms.adapter import SmsAdapter
from src.shared.core.config import get_settings
from src.shared.db.models import SmsConnection
from src.shared.db.session import get_system_session
from src.shared.security.crypto import decrypt_secret, encrypt_secret
from src.shared.services import channel_health

HEALTH, LABEL = "sms", "SMS"
_SID = re.compile(r"^[A-Za-z0-9]{20,64}$")
_SENDER = re.compile(r"^(\+?[0-9]{6,15}|[A-Za-z0-9 ]{1,11})$")        # a phone number, or an alphanumeric sender name (11 characters at most)


class SmsConnectError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


def available() -> bool:
    return bool(get_settings().feature_sms_channel)


def webhook_url(connection_id: uuid.UUID) -> str:
    return f"{(get_settings().public_base_url or '').rstrip('/')}/api/v1/webhooks/sms/{connection_id}"


def clean_sender(value: str | None) -> str:
    v = (value or "").strip()
    if v and not _SENDER.fullmatch(v):
        raise SmsConnectError("BAD_SENDER", "اسم المرسل: رقم هاتف، أو حروف وأرقام إنجليزية حتى 11 حرفًا.")
    return v


async def connect(session, tenant_id: uuid.UUID, account_sid: str, auth_token: str, sender_id: str | None):
    sid, sender = account_sid.strip(), clean_sender(sender_id)
    if not _SID.fullmatch(sid) or len(auth_token.strip()) < 8:
        raise SmsConnectError("BAD_CREDENTIALS", "رقم الحساب أو الرمز السري غير صحيح.")
    try:
        name = await SmsAdapter().check(sid, auth_token.strip())
    except ChannelSendError as exc:
        raise SmsConnectError("BAD_CREDENTIALS" if exc.auth else "UNREACHABLE", "المزوّد رفض بيانات الدخول." if exc.auth else "تعذّر الوصول للمزوّد الآن. حاول بعد قليل.") from None
    async with get_system_session() as sysdb:                     # RLS hides other offices' rows from the tenant session
        taken = await sysdb.scalar(select(SmsConnection.tenant_id).where(SmsConnection.account_id == sid, SmsConnection.tenant_id != tenant_id))
    if taken:
        raise SmsConnectError("ACCOUNT_TAKEN", "هذا الحساب مربوط بمكتب آخر.")
    row = await session.scalar(select(SmsConnection).where(SmsConnection.tenant_id == tenant_id)) or SmsConnection(connection_id=uuid.uuid4(), tenant_id=tenant_id, auth_token_enc="")
    row.account_id, row.account_name, row.status, row.sender_id = sid, name, "active", sender
    row.auth_token_enc = encrypt_secret(auth_token.strip())
    session.add(row)
    await session.flush()
    await channel_health.clear(tenant_id, HEALTH)
    return row


async def set_sender(session, tenant_id: uuid.UUID, sender_id: str) -> str:
    row = await session.scalar(select(SmsConnection).where(SmsConnection.tenant_id == tenant_id))
    if row is None:
        raise SmsConnectError("NOT_CONNECTED", "القناة غير مربوطة.")
    row.sender_id = clean_sender(sender_id)
    return row.sender_id


async def disconnect(session, tenant_id: uuid.UUID) -> bool:
    row = await session.scalar(select(SmsConnection).where(SmsConnection.tenant_id == tenant_id))
    if row is None:
        return False
    await session.delete(row)
    await session.flush()
    await channel_health.clear(tenant_id, HEALTH)
    return True


async def outbound_creds(tenant_id: uuid.UUID):
    """(sid, auth token, sender) for the dispatcher, or None (no active connection / the token cannot be decrypted)."""
    async with get_system_session() as s:
        row = await s.scalar(select(SmsConnection).where(SmsConnection.tenant_id == tenant_id, SmsConnection.status == "active"))
        tok = decrypt_secret(row.auth_token_enc) if row else None
        return (row.account_id, tok, row.sender_id) if row and tok else None


async def send(tenant_id: uuid.UUID, creds, to: str, text: str) -> str | None:
    """No sender -> refused BEFORE anything is reserved; otherwise the cap is reserved BEFORE the provider is called and given back when the call fails."""
    if not creds[2]:
        raise ChannelSendError("sms: لم يُضبط اسم المرسل بعد، أضفه من إعدادات القناة.")
    cost = get_settings().sms_message_cost_halalas
    await cost_cap.reserve(SmsConnection, tenant_id, cost, LABEL)
    try:
        return await SmsAdapter().send_text(creds, to, text)
    except ChannelSendError:
        await cost_cap.release(SmsConnection, tenant_id, cost)
        raise


async def connection_for_webhook(connection_id: uuid.UUID):
    """(tenant_id, decrypted auth token) of an active connection, for the webhook (system session: the provider calls without a user)."""
    async with get_system_session() as s:
        row = await s.scalar(select(SmsConnection).where(SmsConnection.connection_id == connection_id, SmsConnection.status == "active"))
        tok = decrypt_secret(row.auth_token_enc) if row else None
        return (row.tenant_id, tok) if row and tok else None
