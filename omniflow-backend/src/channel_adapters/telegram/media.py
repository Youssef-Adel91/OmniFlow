"""
Telegram voice / photo download (Bot API `getFile`, then the file endpoint). Used ON DEMAND (the inbox "show the photo / play the voice note" endpoint), the same way
WhatsApp media is kept as a reference (`waid:<id>`) and not copied into our storage: erasure of a customer (PDPL) stays "nothing to delete" because we store only `tgfile:<file_id>`.

Hard limits so one customer cannot make us fetch or hold something huge: declared size checked BEFORE the download and the byte count enforced WHILE streaming, a connect/read
timeout plus an overall deadline, and an allow-list of file-path characters. The file URL contains the bot token: it is never logged and never put in an error message
(httpx is told to log nothing below WARNING; errors carry only a fixed reason).
"""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass

import httpx

from src.channel_adapters.base import ChannelSendError
from src.channel_adapters.telegram.adapter import _API, _call

logging.getLogger("httpx").setLevel(logging.WARNING)       # its INFO line prints the full request URL, which holds the bot token
logging.getLogger("httpcore").setLevel(logging.WARNING)

MAX_VOICE_BYTES = 10 * 1024 * 1024
MAX_PHOTO_BYTES = 5 * 1024 * 1024
BOT_API_DOWNLOAD_CAP = 20 * 1024 * 1024               # Telegram refuses getFile above this for bots
MAX_VOICE_SECONDS = 600
OVERALL_DEADLINE_S = 30.0
_TIMEOUT = httpx.Timeout(15.0, connect=5.0)
_PATH = re.compile(r"^[A-Za-z0-9_\-]+(/[A-Za-z0-9_\-]+)*\.[A-Za-z0-9]{1,5}$")
_FILE_ID = re.compile(r"^[A-Za-z0-9_\-]{10,200}$")

# only these are ever served inline; anything else is sent as an opaque download
SAFE_TYPES = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp", "oga": "audio/ogg", "ogg": "audio/ogg", "mp3": "audio/mpeg", "m4a": "audio/mp4"}


class MediaError(Exception):
    """`reason`: too_large | bad_file | network | timeout | auth | gone. Never carries a URL or a token."""
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class MediaRef:
    file_id: str
    kind: str            # voice | photo
    size: int | None
    mime: str | None
    duration: float | None


def media_ref(msg: dict) -> MediaRef | None:
    """The downloadable voice/photo of a Telegram `message`, or None when there is none OR it is over our limits (such a message is still stored, without a reference)."""
    voice = msg.get("voice") or msg.get("audio")
    if isinstance(voice, dict) and voice.get("file_id"):
        size, dur = voice.get("file_size"), voice.get("duration")
        if (isinstance(size, int) and size > MAX_VOICE_BYTES) or (isinstance(dur, (int, float)) and dur > MAX_VOICE_SECONDS) or not _FILE_ID.match(str(voice["file_id"])):
            return None
        return MediaRef(voice["file_id"], "voice", size if isinstance(size, int) else None, voice.get("mime_type"), float(dur) if isinstance(dur, (int, float)) else None)
    photos = msg.get("photo")
    if isinstance(photos, list):
        ok = [p for p in photos if isinstance(p, dict) and p.get("file_id") and _FILE_ID.match(str(p["file_id"])) and not (isinstance(p.get("file_size"), int) and p["file_size"] > MAX_PHOTO_BYTES)]
        if ok:
            best = max(ok, key=lambda p: (p.get("width") or 0) * (p.get("height") or 0))      # the largest size that is still within the limit
            return MediaRef(best["file_id"], "photo", best.get("file_size") if isinstance(best.get("file_size"), int) else None, "image/jpeg", None)
    return None


def file_id_of(media_url: str | None) -> str | None:
    """`tgfile:<file_id>` (what the webhook stores in messages.s3_media_url) -> the id, else None."""
    if media_url and media_url.startswith("tgfile:") and _FILE_ID.match(media_url[7:]):
        return media_url[7:]
    return None


async def fetch_media(token: str, file_id: str, *, max_bytes: int, client: httpx.AsyncClient | None = None) -> tuple[bytes, str]:
    """(bytes, extension). Raises MediaError."""
    if not _FILE_ID.match(file_id or ""):
        raise MediaError("bad_file")
    limit = min(max_bytes, BOT_API_DOWNLOAD_CAP)
    own, timed_out = client is None, False
    client = client or httpx.AsyncClient(timeout=_TIMEOUT)
    try:
        async with asyncio.timeout(OVERALL_DEADLINE_S):
            try:
                info = await _call(token, "getFile", {"file_id": file_id}, client=client)
            except ChannelSendError as exc:
                raise MediaError("auth" if exc.auth else "gone" if "file" in str(exc).lower() else "network") from None
            path, declared = info.get("file_path"), info.get("file_size")
            if not isinstance(path, str) or not _PATH.match(path) or ".." in path:
                raise MediaError("bad_file")
            if isinstance(declared, int) and declared > limit:
                raise MediaError("too_large")
            buf, net_error = bytearray(), False
            try:
                async with client.stream("GET", f"{_API}/file/bot{token}/{path}") as r:
                    if r.status_code != 200:
                        raise MediaError("auth" if r.status_code in (401, 404) else "network")
                    async for chunk in r.aiter_bytes():
                        buf += chunk
                        if len(buf) > limit:
                            raise MediaError("too_large")
            except httpx.HTTPError:
                net_error = True
            if net_error:
                raise MediaError("network")                           # raised OUTSIDE the except block: the httpx error (its text holds the URL + token) must not stay in __context__
            return bytes(buf), path.rsplit(".", 1)[1].lower()
    except TimeoutError:
        timed_out = True
    finally:
        if own:
            await client.aclose()
    if timed_out:
        raise MediaError("timeout")
