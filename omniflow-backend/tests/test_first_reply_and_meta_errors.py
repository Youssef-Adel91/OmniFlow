"""1) a first reply never starts with a bare type word ("شقة" then the budget question); 2) Meta refusals are logged structured (status / code / subcode / type / fbtrace_id, never the token)
and an invalid token is not retried."""
import asyncio
import json
import unittest
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

import httpx
import structlog

import tests  # noqa: F401
from src.channel_adapters import meta_errors
from src.channel_adapters.instagram import client as ig
from src.channel_adapters.whatsapp.client import WhatsAppAPIError, WhatsAppAuthError, WhatsAppClient
from src.sales import phrasing
from src.sales.finalize import finalize_reply

QUESTION = "وش ميزانيتك تقريبًا؟"
TOKEN = "EAA" + "x" * 8 + "fake" + "y" * 12   # built at runtime: no token-like literal in the source


class FirstReplyFragment(unittest.TestCase):
    def _final(self, raw, customer):
        return finalize_reply(raw, customer_text=customer, context="", first_reply=True)[0]

    def test_apartment_and_villa_first_replies_are_just_the_question(self):
        for noun, customer in (("شقة", "ابغى شقة"), ("فيلا", "ابغى فيلا")):
            for raw in (f"{noun} {QUESTION}", f"{noun}\n{QUESTION}", f"- {noun}\n{QUESTION}", f"ال{noun}. {QUESTION}"):
                out = self._final(raw, customer)
                self.assertEqual(out.strip(), QUESTION, (raw, out))

    def test_the_exact_literal_two_line_output_is_repaired(self):
        self.assertEqual(phrasing.drop_bare_type_fragment(f"شقة\n{QUESTION}").strip(), QUESTION)

    def test_full_sentences_are_untouched(self):
        for text in (f"أبشر، عندنا شقق متنوعة. {QUESTION}", "شقة بغرفتين في حي النرجس بـ 850,000 ريال", f"شقة للإيجار أم للشراء؟ {QUESTION}"):
            self.assertEqual(phrasing.drop_bare_type_fragment(text), text)


class MetaErrorLogging(unittest.TestCase):
    def _resp(self, status=401, code=190):
        body = {"error": {"message": f"Error validating access token: Session has expired. token={TOKEN}", "type": "OAuthException", "code": code, "error_subcode": 463, "fbtrace_id": "AbCdEf123"}}
        return httpx.Response(status, json=body, request=httpx.Request("POST", "https://graph.facebook.com/v20.0/1/messages", headers={"Authorization": f"Bearer {TOKEN}"}))

    def test_parse_graph_error_fields_and_redaction(self):
        err = meta_errors.parse_graph_error(self._resp())
        self.assertEqual((err.status, err.code, err.subcode, err.type, err.fbtrace_id), (401, 190, 463, "OAuthException", "AbCdEf123"))
        self.assertNotIn(TOKEN, err.message)
        self.assertTrue(err.is_token_error())

    def test_whatsapp_401_190_is_logged_structured_without_secrets_and_raises_auth_error(self):
        with structlog.testing.capture_logs() as logs:
            with self.assertRaises(WhatsAppAuthError) as ctx:
                WhatsAppClient._raise_for_status(self._resp(), structlog.get_logger())
        entry = next(e for e in logs if e["event"] == "whatsapp_api_error")
        for key, val in (("http_status", 401), ("error_code", 190), ("error_subcode", 463), ("error_type", "OAuthException"), ("fbtrace_id", "AbCdEf123")):
            self.assertEqual(entry[key], val)
        self.assertNotIn(TOKEN, json.dumps(logs, default=str))
        self.assertNotIn(TOKEN, str(ctx.exception))
        self.assertFalse(ctx.exception.retryable)
        self.assertEqual((ctx.exception.error_code, ctx.exception.error_subcode, ctx.exception.fbtrace_id), (190, 463, "AbCdEf123"))

    def test_code_190_on_http_400_is_still_an_auth_error(self):
        with self.assertRaises(WhatsAppAuthError):
            WhatsAppClient._raise_for_status(self._resp(400, 190), structlog.get_logger())
        with self.assertRaises(ig.MetaAuthError):
            ig._raise_for_status(self._resp(400, 190))

    def test_other_errors_stay_retryable_and_carry_the_fields(self):
        with self.assertRaises(WhatsAppAPIError) as ctx:
            WhatsAppClient._raise_for_status(self._resp(500, 2), structlog.get_logger())
        self.assertTrue(ctx.exception.retryable)
        self.assertEqual(ctx.exception.fbtrace_id, "AbCdEf123")

    def test_send_does_not_retry_an_invalid_token(self):
        client = WhatsAppClient()
        http = MagicMock()
        http.post = AsyncMock(return_value=self._resp())
        with patch.object(WhatsAppClient, "_client", new_callable=PropertyMock, return_value=http):
            with self.assertRaises(WhatsAppAuthError):
                asyncio.run(client._send(phone_number_id="1", payload={"type": "text"}, access_token=TOKEN, recipient="966500000000"))
        self.assertEqual(http.post.await_count, 1)


class ConsumerNonRetryable(unittest.TestCase):
    def _run(self, exc):
        from src.shared.kafka import consumer as c

        class W(c.BaseKafkaConsumer):
            calls = 0

            async def process_message(self, record):
                W.calls += 1
                raise exc

        w = W(topics=["t"], group_id="g", max_retries=3, retry_backoff_ms=1)
        w._publish_to_dlq = AsyncMock()
        w._commit_offset = AsyncMock()
        record = MagicMock(topic="t", partition=0, offset=7, value=b"{}", key=None, headers=[])
        with patch.object(c.redis_mgr, "get_raw", AsyncMock(return_value=None)), patch.object(c.redis_mgr, "set_raw", AsyncMock()):
            asyncio.run(w._handle_record(record))
        return W.calls, w

    def test_an_invalid_token_goes_to_the_dlq_after_one_attempt(self):
        calls, w = self._run(WhatsAppAuthError("token expired", status_code=401, error_code=190))
        self.assertEqual(calls, 1)
        w._publish_to_dlq.assert_awaited_once()
        w._commit_offset.assert_awaited_once()

    def test_a_transient_error_is_still_retried(self):
        calls, w = self._run(WhatsAppAPIError("boom", status_code=500))
        self.assertEqual(calls, 3)
        w._publish_to_dlq.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
