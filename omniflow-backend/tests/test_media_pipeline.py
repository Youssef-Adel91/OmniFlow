"""Phase 4 / task 1: voice notes and images on every channel, with a FAKE provider and mocked platforms (no network, no database, no real Redis).

Covers: each channel's media shape, size / duration limits (enforced before the provider), failures (one retry prompt, then a handoff), empty / low-confidence transcripts,
the monthly cap, retries with backoff, the Groq request shape, and that no token / media URL ever reaches a log line or an exception text.
NOT covered here: a real Groq call (see LiveGroqTest: skipped unless GROQ_API_KEY and MEDIA_LIVE_TEST_AUDIO are set) and real WhatsApp / Telegram / Meta downloads.
"""
import json
import os
import struct
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import structlog

from src.shared.core.config import get_settings
from src.shared.core.enums import Channel, MessageType
from src.shared.events.canonical import CanonicalInboundEvent
from src.shared.services import tenant_prefs
from src.shared.services.media import download, duration, pipeline, replies
from src.shared.services.media.errors import MediaError
from src.shared.services.media.groq import GroqProvider
from src.shared.services.media.provider import Transcript

TENANT = uuid.uuid4()
SECRET_TOKEN = "-".join(["EAAG", "secret", "token", "for", "tests"])        # built, not a literal: detect-secrets flags credential-looking strings
SIGNED_URL = "https://scontent.xx.fbcdn.net/v/voice.ogg?oh=" + "-".join(["signed", "query", "secret"])


def ogg(seconds: float, pre_skip: int = 312) -> bytes:
    head = b"OggS\x00\x02" + struct.pack("<q", 0) + b"\x00" * 13 + b"OpusHead\x01\x01" + struct.pack("<H", pre_skip) + b"\x00" * 12
    last = b"OggS\x00\x04" + struct.pack("<q", int(seconds * 48000) + pre_skip) + b"\x00" * 13
    return head + b"\x00" * 200 + last + b"\x00" * 50


def wav(seconds: float, rate: int = 8000) -> bytes:
    n = int(seconds * rate)
    return b"RIFF" + struct.pack("<I", 36 + n) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate, 1, 8) + b"data" + struct.pack("<I", n) + b"\x00" * n


def event(kind=MessageType.AUDIO, channel=Channel.WHATSAPP, ref="waid:abc123", text=None, dur=None, **kw):
    return CanonicalInboundEvent(tenant_id=TENANT, channel=channel, platform_message_id="wamid.1", platform_conversation_id="966500000001", platform_user_id="966500000001",
                                 message_type=kind, media_url=ref, text_content=text, media_duration_seconds=dur, **kw)


class FakeRedis:
    def __init__(self): self.d = {}
    async def get_raw(self, k): return self.d.get(k)
    async def set_raw(self, k, v, *, ttl=None): self.d[k] = str(v)
    async def delete_raw(self, k): self.d.pop(k, None)
    async def incr_counter(self, k, *, ttl): self.d[k] = str(int(self.d.get(k, 0)) + 1); return int(self.d[k])
    async def incr_by(self, k, n, *, ttl=None): self.d[k] = str(int(self.d.get(k, 0)) + n); return int(self.d[k])
    async def set_if_absent(self, k, v, *, ttl):
        if k in self.d: return False
        self.d[k] = v; return True


class FakeProvider:
    name = "fake"
    def __init__(self, text="ابغى شقة في الرياض", confidence=0.9, seconds=4.0, desc="لقطة شاشة لإعلان شقة", stt=True, vision=True, fail=None):
        self.text, self.confidence, self.seconds, self.desc = text, confidence, seconds, desc
        self._stt, self._vision, self.fail = stt, vision, list(fail or [])
        self.stt_calls = self.vision_calls = 0
    stt_available = property(lambda s: s._stt)
    vision_available = property(lambda s: s._vision)
    async def transcribe(self, audio, *, filename, mime, language):
        self.stt_calls += 1
        if self.fail: raise MediaError(self.fail.pop(0))
        self.language = language
        return Transcript(self.text, self.confidence, self.seconds)
    async def describe_image(self, image, *, mime, language):
        self.vision_calls += 1
        if self.fail: raise MediaError(self.fail.pop(0))
        return self.desc


class Base(unittest.IsolatedAsyncioTestCase):
    office = {"voice_enabled": True, "image_enabled": True, "retention": "delete_after_processing", "monthly_seconds_cap": 600, "monthly_image_cap": 5, "reviewed": True}

    def setUp(self):
        self.redis = FakeRedis()
        cfg = get_settings()
        self.patches = [
            patch.object(pipeline, "redis_mgr", self.redis),
            patch.object(pipeline, "_office_cfg", AsyncMock(side_effect=lambda t: dict(self.office))),
            patch.object(pipeline, "_store_transcript", AsyncMock(return_value=True)),
            patch.object(pipeline, "_notify_cap_once", AsyncMock()),
            patch.object(pipeline.asyncio, "sleep", AsyncMock()),
            patch.object(cfg, "feature_multimodal_voice", True), patch.object(cfg, "feature_multimodal_vision", True),
            patch("src.shared.observability.app_metrics.bump", AsyncMock()),
        ]
        for p in self.patches: p.start()
        self.addCleanup(lambda: [p.stop() for p in reversed(self.patches)])

    def fetching(self, data, mime="audio/ogg", ext="ogg"):
        return patch.object(pipeline, "_fetch", AsyncMock(return_value=download.Downloaded(data, mime, ext)))


class AudioHappyPathTests(Base):
    async def test_whatsapp_voice_note_becomes_a_typed_message(self):
        prov = FakeProvider()
        with self.fetching(ogg(4)):
            out = await pipeline.process(event(), TENANT, provider=prov)
        self.assertEqual(out.kind, "continue")
        self.assertEqual((out.event.text_content, out.event.transcribed, out.event.message_type), ("ابغى شقة في الرياض", True, MessageType.TEXT))
        self.assertEqual(prov.language, "ar")
        pipeline._store_transcript.assert_awaited_once()
        self.assertEqual(pipeline._store_transcript.await_args.args[3], "delete_after_processing")
        self.assertEqual(await pipeline.current_usage(TENANT), {"seconds": 4, "images": 0})

    async def test_each_channel_reaches_its_own_downloader(self):
        wa, tg, cdn = AsyncMock(return_value="wa"), AsyncMock(return_value="tg"), AsyncMock(return_value="cdn")
        with patch.object(download, "fetch_whatsapp", wa), patch.object(download, "fetch_telegram", tg), patch.object(download, "fetch_cdn", cdn), \
                patch.object(pipeline, "_token_for", AsyncMock(return_value="tok")):
            self.assertEqual(await pipeline._fetch(event(), TENANT, 100), "wa")
            self.assertEqual(await pipeline._fetch(event(channel=Channel.TELEGRAM, ref="tgfile:" + "A" * 20), TENANT, 100), "tg")
            self.assertEqual(await pipeline._fetch(event(channel=Channel.INSTAGRAM, ref=SIGNED_URL), TENANT, 100), "cdn")
            self.assertEqual(await pipeline._fetch(event(channel=Channel.MESSENGER, ref=SIGNED_URL), TENANT, 100), "cdn")
            with self.assertRaises(MediaError) as cm:
                await pipeline._fetch(event(channel=Channel.INSTAGRAM, ref="http://plain.example/x.ogg"), TENANT, 100)
            self.assertEqual(cm.exception.reason, "bad_media")
        self.assertEqual(wa.await_args.args[0], "tok")
        self.assertEqual(cdn.await_args.args[0], SIGNED_URL)

    async def test_text_and_other_types_are_untouched(self):
        prov = FakeProvider()
        for e in (event(MessageType.TEXT, ref=None, text="مرحبا"), event(MessageType.VIDEO)):
            out = await pipeline.process(e, TENANT, provider=prov)
            self.assertEqual((out.kind, out.event), ("continue", e))
        self.assertEqual(prov.stt_calls, 0)


class LimitTests(Base):
    async def test_declared_duration_over_limit_never_reaches_download_or_provider(self):
        prov = FakeProvider()
        with self.fetching(ogg(4)) as fetch, patch.object(get_settings(), "media_max_audio_seconds", 60):
            out = await pipeline.process(event(dur=61), TENANT, provider=prov)
        self.assertEqual((out.kind, out.reply_key, out.reason), ("reply", "type_please", "too_long"))
        fetch.assert_not_awaited(); self.assertEqual(prov.stt_calls, 0)

    async def test_measured_duration_over_limit_is_caught_before_the_provider(self):
        prov = FakeProvider()
        with self.fetching(ogg(95)), patch.object(get_settings(), "media_max_audio_seconds", 60):
            out = await pipeline.process(event(), TENANT, provider=prov)
        self.assertEqual((out.kind, out.reason), ("reply", "too_long"))
        self.assertEqual(prov.stt_calls, 0)
        self.assertEqual(await pipeline.current_usage(TENANT), {"seconds": 0, "images": 0})

    async def test_too_large_download_is_a_failure_not_a_provider_call(self):
        prov = FakeProvider()
        with patch.object(pipeline, "_fetch", AsyncMock(side_effect=MediaError("too_large"))):
            out = await pipeline.process(event(), TENANT, provider=prov)
        self.assertEqual((out.kind, out.reply_key), ("reply", "retry"))
        self.assertEqual(prov.stt_calls, 0)

    async def test_telegram_voice_over_its_limit_has_no_reference_and_gets_the_type_reply(self):
        out = await pipeline.process(event(channel=Channel.TELEGRAM, ref=None), TENANT, provider=FakeProvider())
        self.assertEqual((out.kind, out.reply_key), ("reply", "type_please"))

    def test_duration_measurement(self):
        self.assertAlmostEqual(duration.measure(ogg(12.5)), 12.5, delta=0.05)
        self.assertAlmostEqual(duration.measure(wav(3)), 3.0, delta=0.01)
        self.assertIsNone(duration.measure(b"ID3\x04" + b"\x00" * 100))
        self.assertIsNone(duration.measure(b"OggS"))


class FailureTests(Base):
    async def test_empty_transcript_is_never_answered_first_a_retry_then_a_handoff(self):
        prov = FakeProvider(text="  ")
        with self.fetching(ogg(3)):
            first = await pipeline.process(event(), TENANT, provider=prov)
            second = await pipeline.process(event(), TENANT, provider=prov)
        self.assertEqual((first.kind, first.reply_key, first.reason), ("reply", "retry", "empty"))
        self.assertEqual((second.kind, second.reply_key), ("handoff", "handoff"))
        pipeline._store_transcript.assert_not_awaited()
        self.assertIn(pipeline._fail_key(TENANT, event()), [k for k in self.redis.d] + [pipeline._fail_key(TENANT, event())])   # counter reset after the handoff
        self.assertNotIn(pipeline._fail_key(TENANT, event()), self.redis.d)

    async def test_low_confidence_is_treated_like_empty(self):
        with self.fetching(ogg(3)):
            out = await pipeline.process(event(), TENANT, provider=FakeProvider(confidence=0.05))
        self.assertEqual((out.kind, out.reason), ("reply", "low_confidence"))

    async def test_a_success_resets_the_failure_streak(self):
        with self.fetching(ogg(3)):
            await pipeline.process(event(), TENANT, provider=FakeProvider(text=""))
            ok = await pipeline.process(event(), TENANT, provider=FakeProvider())
            again = await pipeline.process(event(), TENANT, provider=FakeProvider(text=""))
        self.assertEqual((ok.kind, again.kind), ("continue", "reply"))

    async def test_provider_failure_is_retried_with_backoff_then_counted(self):
        prov = FakeProvider(fail=["provider_failed", "provider_failed", "provider_failed"])
        with self.fetching(ogg(3)), patch.object(get_settings(), "media_max_retries", 2):
            out = await pipeline.process(event(), TENANT, provider=prov)
        self.assertEqual((prov.stt_calls, out.kind, out.reason), (3, "reply", "provider_failed"))
        self.assertEqual(pipeline.asyncio.sleep.await_count, 2)

    async def test_a_transient_provider_error_that_recovers_gives_a_normal_answer(self):
        prov = FakeProvider(fail=["timeout"])
        with self.fetching(ogg(3)):
            out = await pipeline.process(event(), TENANT, provider=prov)
        self.assertEqual((prov.stt_calls, out.kind), (2, "continue"))

    async def test_a_bad_key_is_not_retried(self):
        prov = FakeProvider(fail=["disabled"])
        with self.fetching(ogg(3)):
            out = await pipeline.process(event(), TENANT, provider=prov)
        self.assertEqual(prov.stt_calls, 1)
        self.assertEqual(out.kind, "reply")


class SwitchAndCapTests(Base):
    async def test_flag_off_or_no_provider_or_office_off_all_degrade_to_please_type(self):
        e = event()
        with patch.object(get_settings(), "feature_multimodal_voice", False):
            self.assertEqual((await pipeline.process(e, TENANT, provider=FakeProvider())).reply_key, "type_please")
        with patch.object(pipeline, "get_provider", return_value=None):
            self.assertEqual((await pipeline.process(e, TENANT)).reply_key, "type_please")
        self.office = {**self.office, "voice_enabled": False}
        self.assertEqual((await pipeline.process(e, TENANT, provider=FakeProvider())).reply_key, "type_please")
        self.assertEqual((await pipeline.process(e, TENANT, provider=FakeProvider(stt=False))).reply_key, "type_please")

    async def test_cap_reached_degrades_and_notifies_without_calling_the_provider(self):
        self.redis.d[pipeline._sec_key(TENANT)] = "600"
        prov = FakeProvider()
        with self.fetching(ogg(3)) as fetch:
            out = await pipeline.process(event(), TENANT, provider=prov)
        self.assertEqual((out.kind, out.reply_key, out.reason), ("reply", "type_please", "cap_reached"))
        fetch.assert_not_awaited(); self.assertEqual(prov.stt_calls, 0)
        pipeline._notify_cap_once.assert_awaited_once_with(TENANT, "seconds")

    async def test_a_note_that_would_cross_the_cap_is_refused_before_the_provider(self):
        self.redis.d[pipeline._sec_key(TENANT)] = "595"
        prov = FakeProvider()
        with self.fetching(ogg(30)):
            out = await pipeline.process(event(), TENANT, provider=prov)
        self.assertEqual((out.reason, prov.stt_calls), ("cap_reached", 0))


class CapAlertTests(unittest.IsolatedAsyncioTestCase):
    async def test_cap_alert_goes_out_once_a_month_per_kind(self):
        redis, calls = FakeRedis(), []

        async def fake_notify(session, tenant, kind, title, body, link, **kw):
            calls.append(kw["dedupe_key"]); return 1

        class S:
            async def __aenter__(self): return object()
            async def __aexit__(self, *a): return False

        with patch.object(pipeline, "redis_mgr", redis), patch("src.shared.db.session.get_system_session", return_value=S()), \
                patch("src.shared.services.notifications.notify_safe", side_effect=fake_notify):
            await pipeline._notify_cap_once(TENANT, "seconds"); await pipeline._notify_cap_once(TENANT, "seconds")
            await pipeline._notify_cap_once(TENANT, "images")
        self.assertEqual(len(calls), 2)


class ImageTests(Base):
    async def test_image_with_vision_gets_a_labelled_description_and_is_counted(self):
        prov = FakeProvider()
        with self.fetching(b"\xff\xd8jpeg", "image/jpeg", "jpg"):
            out = await pipeline.process(event(MessageType.IMAGE, ref="waid:img1", text="كم السعر؟"), TENANT, provider=prov)
        self.assertEqual(out.kind, "continue")
        self.assertIn("كم السعر؟", out.event.text_content)
        self.assertIn("لقطة شاشة لإعلان شقة", out.event.text_content)
        self.assertIn("للسياق فقط", out.event.text_content)
        self.assertEqual(out.event.message_type, MessageType.IMAGE)
        self.assertEqual((await pipeline.current_usage(TENANT))["images"], 1)

    async def test_no_vision_configured_acknowledges_politely(self):
        prov = FakeProvider(vision=False)
        out = await pipeline.process(event(MessageType.IMAGE, ref="waid:img1"), TENANT, provider=prov)
        self.assertEqual((out.kind, out.reply_key), ("reply", "image_ack"))
        self.assertEqual(prov.vision_calls, 0)

    async def test_no_vision_but_a_caption_is_answered_as_text(self):
        out = await pipeline.process(event(MessageType.IMAGE, ref="waid:img1", text="كم السعر؟"), TENANT, provider=FakeProvider(vision=False))
        self.assertEqual((out.kind, out.event.text_content), ("continue", "كم السعر؟"))

    async def test_non_image_mime_is_refused_and_the_image_cap_applies(self):
        prov = FakeProvider()
        with self.fetching(b"%PDF", "application/pdf", "pdf"):
            out = await pipeline.process(event(MessageType.IMAGE, ref="waid:img1"), TENANT, provider=prov)
        self.assertEqual((out.reply_key, prov.vision_calls), ("image_ack", 0))
        self.redis.d[pipeline._img_key(TENANT)] = "5"
        with self.fetching(b"\xff\xd8", "image/jpeg", "jpg") as fetch:
            out = await pipeline.process(event(MessageType.IMAGE, ref="waid:img1"), TENANT, provider=prov)
        self.assertEqual(out.reason, "cap_reached"); fetch.assert_not_awaited()
        pipeline._notify_cap_once.assert_awaited_with(TENANT, "images")

    async def test_the_vision_prompt_forbids_identifying_people(self):
        from src.shared.services.media.groq import _VISION_PROMPT
        self.assertIn("لا تحاول معرفة هوية", _VISION_PROMPT["ar"])
        self.assertIn("Never identify", _VISION_PROMPT["en"])


def mock_client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


class DownloadTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        p = patch.object(download, "_resolve_public", AsyncMock(return_value=True)); p.start(); self.addCleanup(p.stop)

    async def test_whatsapp_two_step_download_uses_the_bearer_token_and_returns_bytes(self):
        seen = []
        def handler(req):
            seen.append((str(req.url), req.headers.get("authorization")))
            if "graph.facebook.com" in str(req.url):
                return httpx.Response(200, json={"url": "https://lookaside.fbsbx.com/whatsapp_business/attachments/?mid=1", "mime_type": "audio/ogg; codecs=opus", "file_size": 100})
            return httpx.Response(200, content=b"x" * 100, headers={"content-type": "audio/ogg"})
        got = await download.fetch_whatsapp(SECRET_TOKEN, "waid:abc123", max_bytes=1000, client=mock_client(handler))
        self.assertEqual((len(got.data), got.ext), (100, "ogg"))
        self.assertTrue(all(a == f"Bearer {SECRET_TOKEN}" for _, a in seen))
        self.assertEqual(len(seen), 2)

    async def test_declared_size_over_limit_is_refused_before_the_second_request(self):
        calls = []
        def handler(req):
            calls.append(1)
            return httpx.Response(200, json={"url": "https://lookaside.fbsbx.com/x", "file_size": 9999})
        with self.assertRaises(MediaError) as cm:
            await download.fetch_whatsapp(SECRET_TOKEN, "waid:abc123", max_bytes=1000, client=mock_client(handler))
        self.assertEqual((cm.exception.reason, len(calls)), ("too_large", 1))

    async def test_undeclared_oversize_is_cut_off_while_streaming(self):
        def handler(req):
            if "graph.facebook.com" in str(req.url):
                return httpx.Response(200, json={"url": "https://lookaside.fbsbx.com/x"})
            return httpx.Response(200, content=b"x" * 5000)
        with self.assertRaises(MediaError) as cm:
            await download.fetch_whatsapp(SECRET_TOKEN, "waid:abc123", max_bytes=1000, client=mock_client(handler))
        self.assertEqual(cm.exception.reason, "too_large")

    async def test_unsafe_urls_are_refused(self):
        def handler(req):
            return httpx.Response(200, json={"url": "http://lookaside.fbsbx.com/x"})
        with self.assertRaises(MediaError) as cm:
            await download.fetch_whatsapp(SECRET_TOKEN, "waid:abc123", max_bytes=1000, client=mock_client(handler))
        self.assertEqual(cm.exception.reason, "bad_media")
        for bad in ("http://scontent.fbcdn.net/a", "https://evil.example.com/a", "https://user:" + "pw@scontent.fbcdn.net/a", "https://169.254.169.254/latest", ""):
            with self.assertRaises(MediaError) as cm:
                await download.fetch_cdn(bad, max_bytes=1000, client=mock_client(lambda r: httpx.Response(200, content=b"x")))
            self.assertEqual(cm.exception.reason, "bad_media", bad)

    async def test_a_host_that_resolves_to_a_private_address_is_refused(self):
        with patch.object(download, "_resolve_public", AsyncMock(return_value=False)), self.assertRaises(MediaError) as cm:
            await download.fetch_cdn(SIGNED_URL, max_bytes=1000, client=mock_client(lambda r: httpx.Response(200, content=b"x")))
        self.assertEqual(cm.exception.reason, "bad_media")

    async def test_the_real_resolver_rejects_private_and_loopback_literals(self):
        for host in ("127.0.0.1", "10.0.0.5", "192.168.1.9", "169.254.169.254", "::1"):
            self.assertFalse(await download._public_host(host), host)

    async def test_cdn_download_and_redirects_are_not_followed(self):
        got = await download.fetch_cdn(SIGNED_URL, max_bytes=1000, client=mock_client(lambda r: httpx.Response(200, content=b"abc", headers={"content-type": "audio/mp4"})))
        self.assertEqual((got.data, got.ext), (b"abc", "m4a"))
        with self.assertRaises(MediaError):
            await download.fetch_cdn(SIGNED_URL, max_bytes=1000, client=mock_client(lambda r: httpx.Response(302, headers={"location": "http://169.254.169.254/"})))

    async def test_errors_and_logs_never_contain_the_token_or_the_signed_url(self):
        def boom(req):
            raise httpx.ConnectError(f"cannot reach {req.url}", request=req)
        with structlog.testing.capture_logs() as logs:
            for coro in (download.fetch_whatsapp(SECRET_TOKEN, "waid:abc123", max_bytes=1000, client=mock_client(boom)),
                         download.fetch_cdn(SIGNED_URL, max_bytes=1000, client=mock_client(boom))):
                with self.assertRaises(MediaError) as cm:
                    await coro
                self.assertEqual(cm.exception.reason, "download_failed")
                self.assertNotIn(SECRET_TOKEN, str(cm.exception) + repr(cm.exception))
                self.assertIsNone(cm.exception.__cause__)
                self.assertTrue(cm.exception.__suppress_context__ or cm.exception.__context__ is None)
        self.assertNotIn(SECRET_TOKEN, json.dumps(logs, default=str))
        self.assertNotIn("signed-query-secret", json.dumps(logs, default=str))


class GroqProviderTests(unittest.IsolatedAsyncioTestCase):
    KEY = "-".join(["gsk", "test", "key", "not", "real"])

    def make(self, handler, vision=""):
        cfg = get_settings()
        self.p1, self.p2, self.p3 = patch.object(cfg, "groq_api_key", self.KEY), patch.object(cfg, "media_vision_model", vision), patch.object(cfg, "media_stt_model", "whisper-large-v3-turbo")
        for p in (self.p1, self.p2, self.p3): p.start(); self.addCleanup(p.stop)
        return GroqProvider(client=mock_client(handler))

    async def test_transcription_request_shape_and_confidence(self):
        seen = {}
        def handler(req):
            seen.update(url=str(req.url), auth=req.headers["authorization"], body=req.content)
            return httpx.Response(200, json={"text": " ابغى فيلا ", "duration": 7.4, "segments": [{"avg_logprob": -0.1, "no_speech_prob": 0.01}]})
        tr = await self.make(handler).transcribe(b"audio", filename="voice.ogg", mime="audio/ogg", language="ar")
        self.assertEqual((tr.text, tr.seconds), ("ابغى فيلا", 7.4))
        self.assertGreater(tr.confidence, 0.8)
        self.assertTrue(seen["url"].endswith("/openai/v1/audio/transcriptions"))
        self.assertEqual(seen["auth"], f"Bearer {self.KEY}")
        for needle in (b"whisper-large-v3-turbo", b'name="language"', b"\r\nar\r\n", b"verbose_json"):
            self.assertIn(needle, seen["body"])

    async def test_silence_scores_low(self):
        tr = await self.make(lambda r: httpx.Response(200, json={"text": "شكرا", "segments": [{"avg_logprob": -0.05, "no_speech_prob": 0.95}]})).transcribe(b"a", filename="v.ogg", mime=None, language="ar")
        self.assertLess(tr.confidence, 0.2)

    async def test_error_mapping_and_the_key_never_leaks(self):
        for status, reason in ((401, "disabled"), (413, "too_large"), (429, "provider_failed"), (503, "provider_failed"), (400, "bad_media")):
            with self.assertRaises(MediaError) as cm:
                await self.make(lambda r, s=status: httpx.Response(s, json={"error": {"message": f"bad key {self.KEY}"}})).transcribe(b"a", filename="v.ogg", mime=None, language="ar")
            self.assertEqual(cm.exception.reason, reason)
            self.assertNotIn(self.KEY, str(cm.exception) + repr(cm.exception))
        def boom(req): raise httpx.ReadTimeout("slow " + str(req.url), request=req)
        with self.assertRaises(MediaError) as cm:
            await self.make(boom).transcribe(b"a", filename="v.ogg", mime=None, language="ar")
        self.assertEqual(cm.exception.reason, "timeout")

    async def test_vision_is_off_without_a_model_and_on_with_one(self):
        self.assertFalse(self.make(lambda r: httpx.Response(200, json={})).vision_available)
        with self.assertRaises(MediaError):
            await self.make(lambda r: httpx.Response(200, json={})).describe_image(b"x", mime="image/jpeg", language="ar")
        sent = {}
        def handler(req):
            sent["body"] = json.loads(req.content)
            return httpx.Response(200, json={"choices": [{"message": {"content": "مخطط شقة"}}]})
        p = self.make(handler, vision="some-vision-model")
        self.assertTrue(p.vision_available)
        self.assertEqual(await p.describe_image(b"x", mime="image/png", language="ar"), "مخطط شقة")
        self.assertEqual(sent["body"]["model"], "some-vision-model")
        self.assertTrue(sent["body"]["messages"][0]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,"))


class RouterAndInvokerWiringTests(unittest.IsolatedAsyncioTestCase):
    def worker(self):
        from src.ai_workers.semantic_router.worker import SemanticRouterWorker
        w = SemanticRouterWorker.__new__(SemanticRouterWorker)
        return w

    async def run_media(self, outcome, e=None):
        w = self.worker()
        with patch.object(pipeline, "process", AsyncMock(return_value=outcome)), \
                patch("src.shared.services.consultation.service.load_pack", AsyncMock(return_value=None)):
            return await w._handle_media(e or event(), TENANT, {"conversation_id": str(uuid.uuid4())})

    async def test_continue_returns_the_transcribed_event_and_no_forced_decision(self):
        e = event()
        ev, decision = await self.run_media(pipeline.Outcome("continue", e.model_copy(update={"text_content": "مرحبا", "transcribed": True})))
        self.assertEqual((ev.text_content, decision), ("مرحبا", None))

    async def test_failure_becomes_an_l0_polite_reply_and_second_failure_a_human_handoff(self):
        _, d1 = await self.run_media(pipeline.Outcome("reply", event(), "retry", "empty"))
        self.assertEqual((d1.target_tier, d1.route_reason, d1.skip_llm), ("L0", "media:retry", True))
        _, d2 = await self.run_media(pipeline.Outcome("handoff", event(), "handoff", "empty"))
        self.assertEqual(d2.target_tier, "HUMAN")
        self.assertTrue(d2.route_reason.startswith("media:handoff"))

    async def test_a_pipeline_crash_never_reaches_the_ai_as_a_placeholder(self):
        w = self.worker()
        with patch.object(pipeline, "process", AsyncMock(side_effect=RuntimeError("boom"))), patch("src.shared.services.consultation.service.load_pack", AsyncMock(return_value=None)):
            _, d = await w._handle_media(event(), TENANT, None)
        self.assertEqual(d.route_reason, "media:type_please")

    async def test_in_a_consultation_a_photo_is_left_alone_and_the_pipeline_is_not_called(self):
        w = self.worker()
        with patch.object(pipeline, "process", AsyncMock()) as proc, patch("src.shared.services.consultation.service.load_pack", AsyncMock(return_value=object())):
            ev, d = await w._handle_media(event(MessageType.IMAGE, ref="waid:i"), TENANT, None)
        proc.assert_not_awaited(); self.assertIsNone(d)

    async def test_invoker_sends_the_fixed_media_texts(self):
        from src.ai_workers.llm_invoker.worker import LLMInvokerWorker
        d = SimpleNamespace(route_reason="media:retry", tenant_id=TENANT)
        self.assertEqual(await LLMInvokerWorker._get_l0_response(d), replies.RETRY)
        self.assertEqual(replies.text_for_route_reason("media:image_ack"), replies.IMAGE_ACK)
        self.assertIsNone(replies.text_for_route_reason("default_triage"))


class PrefsTests(unittest.TestCase):
    def test_media_section_defaults_are_conservative_and_unknown_fields_rejected(self):
        d = tenant_prefs.all_defaults()["media"]
        self.assertEqual((d["retention"], d["reviewed"], d["voice_enabled"]), ("delete_after_processing", False, True))
        self.assertEqual(d["monthly_seconds_cap"], get_settings().media_monthly_seconds_cap)
        with self.assertRaises(ValueError):
            tenant_prefs.validate_section("media", {"retention": "forever"})
        with self.assertRaises(ValueError):
            tenant_prefs.validate_section("media", {"nope": 1})


@unittest.skipUnless(os.environ.get("GROQ_API_KEY") and os.environ.get("MEDIA_LIVE_TEST_AUDIO"), "needs GROQ_API_KEY and MEDIA_LIVE_TEST_AUDIO=<path to a tiny real audio file>")
class LiveGroqTest(unittest.IsolatedAsyncioTestCase):
    async def test_a_real_audio_sample_is_transcribed(self):
        with patch.object(get_settings(), "groq_api_key", os.environ["GROQ_API_KEY"]):
            data = open(os.environ["MEDIA_LIVE_TEST_AUDIO"], "rb").read()
            tr = await GroqProvider().transcribe(data, filename=os.path.basename(os.environ["MEDIA_LIVE_TEST_AUDIO"]), mime=None, language="ar")
        self.assertTrue(tr.text.strip())


if __name__ == "__main__":
    unittest.main()
