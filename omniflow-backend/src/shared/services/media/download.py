"""Fetch the bytes of a customer's voice note / image from each platform, with hard limits and without ever logging a token or a media URL.

* WhatsApp Cloud API: `waid:<media_id>` -> GET graph/<media_id> (JSON with a short-lived url) -> GET that url, both with the office's Bearer token.
* Telegram: `tgfile:<file_id>` -> the existing Bot API downloader (telegram/media.py).
* Instagram / Messenger: the attachment `payload.url` is a signed CDN link: https only, host on an allow-list, resolved to PUBLIC addresses only (no SSRF), no token sent.

Size is checked on the declared length before downloading and again WHILE streaming; there is an overall deadline. Failures raise `MediaError` with a fixed reason.
"""
from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from src.shared.core.config import get_settings
from src.shared.services.media.errors import MediaError

# httpx logs the full request URL at INFO: it holds the signed link / the token-bearing path, so it must stay quiet.
import logging  # noqa: E402

logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

_MEDIA_ID = re.compile(r"^[0-9A-Za-z_\-]{3,100}$")
CDN_SUFFIXES = (".fbcdn.net", ".cdninstagram.com", ".fbsbx.com", ".whatsapp.net", ".facebook.com", ".instagram.com")
OVERALL_DEADLINE_S = 40.0


@dataclass(frozen=True)
class Downloaded:
    data: bytes
    mime: str | None
    ext: str


def _ext_for(mime: str | None, fallback: str) -> str:
    m = (mime or "").split(";")[0].strip().lower()
    return {"audio/ogg": "ogg", "audio/opus": "ogg", "audio/mpeg": "mp3", "audio/mp4": "m4a", "audio/aac": "m4a", "audio/x-m4a": "m4a", "audio/amr": "amr", "audio/wav": "wav",
            "audio/webm": "webm", "image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}.get(m, fallback)


async def _public_host(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        infos = [(None, None, None, None, (host, 0))]
    except ValueError:
        try:
            infos = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        except OSError:
            return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            return False
    return bool(infos)


_resolve_public = _public_host         # tests replace this (no DNS in the sandbox)


async def _stream(client: httpx.AsyncClient, url: str, *, limit: int, headers: dict[str, str] | None = None) -> tuple[bytes, str | None]:
    buf, mime, failed = bytearray(), None, None
    try:
        async with client.stream("GET", url, headers=headers or {}, follow_redirects=False) as r:
            if r.status_code != 200:
                failed = "download_failed"
            else:
                declared = r.headers.get("content-length")
                if declared and declared.isdigit() and int(declared) > limit:
                    failed = "too_large"
                else:
                    mime = r.headers.get("content-type")
                    async for chunk in r.aiter_bytes():
                        buf += chunk
                        if len(buf) > limit:
                            failed = "too_large"
                            break
    except httpx.TimeoutException:
        failed = "timeout"
    except httpx.HTTPError:
        failed = "download_failed"
    if failed:
        raise MediaError(failed) from None
    return bytes(buf), mime


async def fetch_whatsapp(token: str, media_ref: str, *, max_bytes: int, client: httpx.AsyncClient | None = None) -> Downloaded:
    media_id = media_ref[5:] if media_ref.startswith("waid:") else media_ref
    if not _MEDIA_ID.match(media_id or "") or not token:
        raise MediaError("bad_media")
    cfg = get_settings()
    own = client is None
    client = client or httpx.AsyncClient(timeout=httpx.Timeout(cfg.media_http_timeout_seconds, connect=5.0))
    auth = {"Authorization": f"Bearer {token}"}
    failed, out = None, None
    try:
        async with asyncio.timeout(OVERALL_DEADLINE_S):
            try:
                r = await client.get(f"{cfg.graph_base_url}/{cfg.meta_graph_api_version}/{media_id}", headers=auth)
                meta = r.json() if r.status_code == 200 else None
                if r.status_code in (401, 403) or (isinstance(meta, dict) and meta.get("error")):
                    failed = "download_failed"
                elif not isinstance(meta, dict):
                    failed = "download_failed"
            except httpx.TimeoutException:
                failed = "timeout"
            except (httpx.HTTPError, ValueError):
                failed = "download_failed"
            if not failed:
                size, url = meta.get("file_size"), str(meta.get("url") or "")
                parts = urlsplit(url)
                if parts.scheme != "https" or not parts.hostname:
                    failed = "bad_media"
                elif isinstance(size, int) and size > max_bytes:
                    failed = "too_large"
                elif not await _resolve_public(parts.hostname):
                    failed = "bad_media"
                else:
                    try:
                        data, ctype = await _stream(client, url, limit=max_bytes, headers=auth)
                        mime = str(meta.get("mime_type") or ctype or "") or None
                        out = Downloaded(data, mime, _ext_for(mime, "bin"))
                    except MediaError as exc:
                        failed = exc.reason
    except TimeoutError:
        failed = "timeout"
    finally:
        if own:
            await client.aclose()
    if failed or out is None:
        raise MediaError(failed or "download_failed") from None
    return out


async def fetch_cdn(url: str, *, max_bytes: int, client: httpx.AsyncClient | None = None) -> Downloaded:
    parts = urlsplit(url or "")
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host or parts.username or parts.password or not any(host.endswith(s) for s in CDN_SUFFIXES):
        raise MediaError("bad_media")
    if not await _resolve_public(host):
        raise MediaError("bad_media")
    cfg = get_settings()
    own = client is None
    client = client or httpx.AsyncClient(timeout=httpx.Timeout(cfg.media_http_timeout_seconds, connect=5.0))
    failed, out = None, None
    try:
        async with asyncio.timeout(OVERALL_DEADLINE_S):
            try:
                data, ctype = await _stream(client, url, limit=max_bytes)
                out = Downloaded(data, ctype, _ext_for(ctype, "bin"))
            except MediaError as exc:
                failed = exc.reason
    except TimeoutError:
        failed = "timeout"
    finally:
        if own:
            await client.aclose()
    if failed or out is None:
        raise MediaError(failed or "download_failed") from None
    return out


async def fetch_telegram(token: str, media_ref: str, *, max_bytes: int, client: httpx.AsyncClient | None = None) -> Downloaded:
    from src.channel_adapters.telegram import media as tg

    file_id = tg.file_id_of(media_ref)
    if not file_id or not token:
        raise MediaError("bad_media")
    try:
        data, ext = await tg.fetch_media(token, file_id, max_bytes=max_bytes, client=client)
    except tg.MediaError as exc:
        raise MediaError({"too_large": "too_large", "timeout": "timeout", "bad_file": "bad_media"}.get(exc.reason, "download_failed")) from None
    return Downloaded(data, tg.SAFE_TYPES.get(ext), ext)
