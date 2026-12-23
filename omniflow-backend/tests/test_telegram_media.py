"""Telegram voice + photo: parsing into references, the download limits, and the on-demand media endpoint. Mock transport only; never real Telegram."""
import asyncio
import io
import logging
import unittest
import uuid
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException
from fastapi import FastAPI
from fastapi.testclient import TestClient

import tests  # noqa: F401
from src.channel_adapters.telegram import media
from src.channel_adapters.telegram import router as tg_router
from src.channel_adapters.telegram.adapter import TelegramAdapter
from src.shared.core.enums import MessageType
from tests.inbox_fake import fake_inbox

TOKEN = ":".join(["123456789", "B" * 35])                 # built, not a literal (detect-secrets)
FID = "AgACAgQAAxkBAAIB" + "x" * 20
T = uuid.uuid4()
HDR = "X-Telegram-Bot-Api-Secret-Token"
SECRET = "-".join(["media", "secret"])


def msg(**extra):
    return {"message": {"message_id": 9, "date": 1760000000, "chat": {"id": 55, "type": "private"}, "from": {"id": 55, "is_bot": False, "first_name": "سالم"}, **extra}}


def telegram(handler):
    """A client that answers getFile and the file endpoint; the handler receives (kind, request)."""
    def fn(req: httpx.Request):
        return handler("file" if "/file/bot" in str(req.url) else "getFile", req)
    return httpx.AsyncClient(transport=httpx.MockTransport(fn))


def ok_get_file(size=100, path="voice/file_1.oga"):
    return httpx.Response(200, json={"ok": True, "result": {"file_id": FID, "file_size": size, "file_path": path}})


class ParseTests(unittest.TestCase):
    a = TelegramAdapter(SECRET)

    def test_voice_and_photo_carry_a_reference_and_the_largest_photo_within_the_limit_wins(self):
        v = self.a.parse(msg(voice={"file_id": FID, "duration": 9, "mime_type": "audio/ogg", "file_size": 5000}), T)[0]
        self.assertEqual((v.message_type, v.media_url, v.media_duration_seconds), (MessageType.AUDIO, f"tgfile:{FID}", 9.0))
        sizes = [{"file_id": "small" + "a" * 8, "width": 90, "height": 90, "file_size": 1000}, {"file_id": "large" + "b" * 8, "width": 1280, "height": 960, "file_size": 400_000},
                 {"file_id": "huge0" + "c" * 8, "width": 4000, "height": 3000, "file_size": media.MAX_PHOTO_BYTES + 1}]
        p = self.a.parse(msg(photo=sizes, caption="تشقق"), T)[0]
        self.assertEqual((p.message_type, p.media_url, p.text_content), (MessageType.IMAGE, "tgfile:large" + "b" * 8, "تشقق"))

    def test_over_limit_or_too_long_or_malformed_media_is_kept_as_a_message_without_a_reference(self):
        for m in ({"voice": {"file_id": FID, "duration": 9, "file_size": media.MAX_VOICE_BYTES + 1}}, {"voice": {"file_id": FID, "duration": media.MAX_VOICE_SECONDS + 1}},
                  {"voice": {"file_id": "bad id!", "duration": 3}}, {"photo": [{"file_id": FID, "file_size": media.MAX_PHOTO_BYTES + 1}]}):
            ev = self.a.parse(msg(**m), T)[0]
            self.assertIsNone(ev.media_url, m)

    def test_file_id_of_accepts_only_our_reference_format(self):
        self.assertEqual(media.file_id_of(f"tgfile:{FID}"), FID)
        for bad in (None, "", "waid:123", "tgfile:", "tgfile:../../x", "https://evil/x", f"tgfile:{FID}/x"):
            self.assertIsNone(media.file_id_of(bad), bad)


class FetchTests(unittest.IsolatedAsyncioTestCase):
    async def test_downloads_bytes_and_extension_and_uses_the_token_only_in_the_request(self):
        seen = []
        def h(kind, req):
            seen.append((kind, str(req.url)))
            return ok_get_file() if kind == "getFile" else httpx.Response(200, content=b"OggS" + b"\0" * 96)
        data, ext = await media.fetch_media(TOKEN, FID, max_bytes=1000, client=telegram(h))
        self.assertEqual((len(data), ext), (100, "oga"))
        self.assertEqual([k for k, _ in seen], ["getFile", "file"])

    async def test_declared_size_over_limit_is_refused_before_any_download(self):
        calls = []
        def h(kind, req):
            calls.append(kind)
            return ok_get_file(size=5000)
        with self.assertRaises(media.MediaError) as cm:
            await media.fetch_media(TOKEN, FID, max_bytes=1000, client=telegram(h))
        self.assertEqual((cm.exception.reason, calls), ("too_large", ["getFile"]))

    async def test_a_lying_size_is_caught_while_streaming(self):
        def h(kind, req):
            return ok_get_file(size=10) if kind == "getFile" else httpx.Response(200, content=b"x" * 5000)
        with self.assertRaises(media.MediaError) as cm:
            await media.fetch_media(TOKEN, FID, max_bytes=1000, client=telegram(h))
        self.assertEqual(cm.exception.reason, "too_large")

    async def test_bad_paths_and_ids_and_http_errors(self):
        for path in ("../../etc/passwd", "a b.jpg", "voice/file", "http://evil/x.jpg", "x/../y.jpg"):
            with self.assertRaises(media.MediaError) as cm:
                await media.fetch_media(TOKEN, FID, max_bytes=1000, client=telegram(lambda k, r, p=path: ok_get_file(path=p)))
            self.assertEqual(cm.exception.reason, "bad_file", path)
        with self.assertRaises(media.MediaError) as cm:
            await media.fetch_media(TOKEN, "bad id!", max_bytes=10)
        self.assertEqual(cm.exception.reason, "bad_file")
        def dead(kind, req):
            return httpx.Response(401, json={"ok": False, "description": "Unauthorized"})
        with self.assertRaises(media.MediaError) as cm:
            await media.fetch_media(TOKEN, FID, max_bytes=10, client=telegram(dead))
        self.assertEqual(cm.exception.reason, "auth")

    async def test_network_errors_and_the_deadline_never_leak_the_url_or_token(self):
        def boom(kind, req):
            if kind == "getFile":
                return ok_get_file()
            raise httpx.ConnectError("failed to reach https://api.telegram.org/file/bot" + TOKEN)
        with self.assertRaises(media.MediaError) as cm:
            await media.fetch_media(TOKEN, FID, max_bytes=1000, client=telegram(boom))
        self.assertEqual(cm.exception.reason, "network")
        self.assertNotIn(TOKEN, repr(cm.exception) + str(cm.exception.__cause__) + str(cm.exception.__context__ or ""))
        def boom_first(kind, req):
            raise httpx.ConnectError("failed to reach https://api.telegram.org/bot" + TOKEN + "/getFile")
        with self.assertRaises(media.MediaError) as cm:
            await media.fetch_media(TOKEN, FID, max_bytes=1000, client=telegram(boom_first))
        chain, e = [], cm.exception
        while e is not None:
            chain.append(repr(e)); e = e.__cause__ or e.__context__
        self.assertNotIn(TOKEN, " ".join(chain))                                          # nothing in the exception chain holds the token
        async def slow(req):
            await asyncio.sleep(0.5)
            return ok_get_file()
        client = httpx.AsyncClient(transport=httpx.MockTransport(slow))
        with patch.object(media, "OVERALL_DEADLINE_S", 0.05), self.assertRaises(media.MediaError) as cm:
            await media.fetch_media(TOKEN, FID, max_bytes=1000, client=client)
        self.assertEqual(cm.exception.reason, "timeout")

    def test_httpx_does_not_log_request_urls(self):
        self.assertGreaterEqual(logging.getLogger("httpx").level, logging.WARNING)


class WebhookStoresReferenceTests(unittest.TestCase):
    def test_voice_and_photo_are_persisted_with_the_reference_and_published(self):
        fake_inbox(self)
        app = FastAPI()
        app.include_router(tg_router.router, prefix="/api/v1")
        c = TestClient(app)
        for extra, mtype in (({"voice": {"file_id": FID, "duration": 3}}, MessageType.AUDIO), ({"photo": [{"file_id": FID, "width": 10, "height": 10}]}, MessageType.IMAGE)):
            persist = AsyncMock(return_value=(uuid.uuid4(), uuid.uuid4(), True))
            with patch.object(tg_router, "_load", AsyncMock(return_value=(T, SECRET))), patch.object(tg_router, "persist_inbound_message", persist), \
                    patch.object(tg_router.kafka_producer, "publish", AsyncMock()) as publish:
                r = c.post(f"/api/v1/webhooks/telegram/{uuid.uuid4()}", json={"update_id": 1, **msg(message_id=1 if mtype == MessageType.AUDIO else 2, **extra)}, headers={HDR: SECRET})
            self.assertEqual(r.status_code, 200)
            self.assertEqual((persist.await_args.kwargs["message_type"], persist.await_args.kwargs["s3_media_url"]), (mtype, f"tgfile:{FID}"))
            publish.assert_awaited_once()


class EndpointTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from src.gateway.routers import conversations
        self.mod = conversations
        self.user = SimpleNamespace(tenant_id=T)

    def session(self, message, conn):
        s = SimpleNamespace()
        s.scalar = AsyncMock(side_effect=[message, conn])
        return s

    async def call(self, message, conn, fetch):
        with patch.object(media, "fetch_media", fetch), patch("src.shared.security.crypto.decrypt_secret", lambda c: TOKEN):
            return await self.mod.get_message_media(uuid.uuid4(), uuid.uuid4(), self.user, self.session(message, conn))

    async def test_serves_a_photo_inline_with_safe_headers_and_audio_by_its_limit(self):
        msg_ = SimpleNamespace(s3_media_url=f"tgfile:{FID}", message_type=MessageType.IMAGE)
        fetch = AsyncMock(return_value=(b"\xff\xd8\xff", "jpg"))
        r = await self.call(msg_, SimpleNamespace(bot_token_enc="enc"), fetch)
        self.assertEqual((r.media_type, r.headers["content-disposition"], r.headers["x-content-type-options"], r.headers["cache-control"]), ("image/jpeg", "inline", "nosniff", "private, no-store"))
        self.assertEqual(fetch.await_args.kwargs["max_bytes"], media.MAX_PHOTO_BYTES)
        voice = SimpleNamespace(s3_media_url=f"tgfile:{FID}", message_type=MessageType.AUDIO)
        fetch2 = AsyncMock(return_value=(b"OggS", "oga"))
        await self.call(voice, SimpleNamespace(bot_token_enc="enc"), fetch2)
        self.assertEqual(fetch2.await_args.kwargs["max_bytes"], media.MAX_VOICE_BYTES)

    async def test_unknown_types_are_downloads_never_inline_and_errors_map_cleanly(self):
        m = SimpleNamespace(s3_media_url=f"tgfile:{FID}", message_type=MessageType.IMAGE)
        r = await self.call(m, SimpleNamespace(bot_token_enc="e"), AsyncMock(return_value=(b"<html>", "html")))
        self.assertEqual((r.media_type, r.headers["content-disposition"]), ("application/octet-stream", "attachment"))
        for reason, status in (("too_large", 413), ("gone", 404), ("auth", 502), ("timeout", 502)):
            with self.assertRaises(HTTPException) as cm:
                await self.call(m, SimpleNamespace(bot_token_enc="e"), AsyncMock(side_effect=media.MediaError(reason)))
            self.assertEqual(cm.exception.status_code, status, reason)
            self.assertNotIn(TOKEN, str(cm.exception.detail))

    async def test_no_message_no_reference_or_no_bot_is_404(self):
        for message, conn in ((None, None), (SimpleNamespace(s3_media_url="waid:123", message_type=MessageType.IMAGE), None), (SimpleNamespace(s3_media_url=f"tgfile:{FID}", message_type=MessageType.IMAGE), None)):
            with self.assertRaises(HTTPException) as cm:
                await self.call(message, conn, AsyncMock())
            self.assertEqual(cm.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()
