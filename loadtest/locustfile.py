"""Load / abuse check for the OmniFlow gateway (Locust). Kept OUT of the production images (not under omniflow-backend/ or omniflow-frontend/).

Run through loadtest/run_local.sh (local throw-away stack) — never point it at a server you do not own, never at production customers' traffic.

Classes (pick with --class-picker or run all):
  WebhookTraffic   realistic signed WhatsApp inbound texts for ONE seeded test office (signature from LOADTEST_HMAC_SECRET)
  ApiBrowsing      health + readiness + anonymous API calls (what monitoring and scanners do)
  AbuseTraffic     forged signatures, 2 MB bodies, malformed JSON, unknown webhook ids: every answer must be a clean 4xx — a 5xx or a hang is a bug
"""
import hashlib
import hmac
import json
import os
import random
import time
import uuid

from locust import HttpUser, between, task

SECRET = os.environ.get("LOADTEST_HMAC_SECRET", "test-webhook-secret").encode()
PHONE_ID = os.environ.get("LOADTEST_PHONE_NUMBER_ID", "loadtest-phone-id")
TEXTS = ["السلام عليكم", "كم سعر الشقة في حي النرجس؟", "أبغى معاينة بكرة", "هل يوجد تقسيط؟", "Hello, do you have villas?", "ممكن موقع المكتب"]


def sign(body: bytes) -> str:
    return "sha256=" + hmac.new(SECRET, body, hashlib.sha256).hexdigest()


def wa_payload(text: str, phone_id: str = PHONE_ID) -> bytes:
    sender = "9665" + "".join(random.choice("0123456789") for _ in range(8))
    return json.dumps({"object": "whatsapp_business_account", "entry": [{"id": "1", "changes": [{"field": "messages", "value": {
        "messaging_product": "whatsapp", "metadata": {"display_phone_number": "966500000000", "phone_number_id": phone_id},
        "contacts": [{"profile": {"name": "Load"}, "wa_id": sender}],
        "messages": [{"from": sender, "id": "wamid." + uuid.uuid4().hex, "timestamp": str(int(time.time())), "type": "text", "text": {"body": text}}]}}]}]},
        ensure_ascii=False).encode()


class WebhookTraffic(HttpUser):
    weight = 6
    wait_time = between(0.05, 0.3)

    @task
    def inbound_text(self):
        body = wa_payload(random.choice(TEXTS))
        self.client.post("/api/v1/webhooks/whatsapp", data=body, headers={"X-Hub-Signature-256": sign(body), "Content-Type": "application/json"}, name="POST webhook (signed)")


class ApiBrowsing(HttpUser):
    weight = 3
    wait_time = between(0.2, 1.0)

    @task(5)
    def health(self):
        self.client.get("/health", name="GET /health")

    @task(1)
    def ready(self):
        with self.client.get("/health/ready", name="GET /health/ready", catch_response=True) as r:
            if r.status_code in (200, 503):          # 503 is the honest answer while Kafka is absent locally
                r.success()

    @task(3)
    def anonymous_api(self):
        with self.client.get("/api/v1/settings/preferences", name="GET api (anonymous)", catch_response=True) as r:
            if r.status_code in (401, 403, 429):
                r.success()


class AbuseTraffic(HttpUser):
    weight = 1
    wait_time = between(0.1, 0.5)
    ok = (400, 401, 403, 404, 405, 413, 422, 429)        # any clean client-error is a pass; 5xx / 200 on forged input is not

    def _expect(self, r, allowed=None):
        allowed = allowed or self.ok
        if r.status_code in allowed:
            r.success()
        else:
            r.failure(f"unexpected {r.status_code}")

    @task(3)
    def forged_signature(self):
        body = wa_payload("forged")
        with self.client.post("/api/v1/webhooks/whatsapp", data=body, headers={"X-Hub-Signature-256": "sha256=" + "0" * 64}, name="ABUSE forged signature", catch_response=True) as r:
            self._expect(r, (401, 403, 429))

    @task(1)
    def no_signature(self):
        with self.client.post("/api/v1/webhooks/whatsapp", data=b"{}", name="ABUSE missing signature", catch_response=True) as r:
            self._expect(r, (401, 403, 429))

    @task(1)
    def huge_body_signed(self):
        body = b'{"object":"x","pad":"' + b"A" * (2 * 1024 * 1024) + b'"}'
        with self.client.post("/api/v1/webhooks/whatsapp", data=body, headers={"X-Hub-Signature-256": sign(body), "Content-Type": "application/json"}, name="ABUSE 2MB signed body", catch_response=True) as r:
            self._expect(r, (200, 400, 413, 429))           # signed + wrong object type: accepted and ignored is fine, a crash is not

    @task(1)
    def malformed_json_signed(self):
        body = b'{"object": "whatsapp_business_account", "entry": [' * 50
        with self.client.post("/api/v1/webhooks/whatsapp", data=body, headers={"X-Hub-Signature-256": sign(body), "Content-Type": "application/json"}, name="ABUSE malformed JSON", catch_response=True) as r:
            self._expect(r, (200, 400, 422, 429))

    @task(1)
    def telegram_guess(self):
        with self.client.post(f"/api/v1/webhooks/telegram/{uuid.uuid4()}", json={"update_id": 1}, headers={"X-Telegram-Bot-Api-Secret-Token": "guess"}, name="ABUSE telegram wrong secret", catch_response=True) as r:
            self._expect(r, (401, 403, 404, 429))

    @task(1)
    def bad_bearer(self):
        with self.client.get("/api/v1/users/me", headers={"Authorization": "Bearer not-a-token"}, name="ABUSE bad bearer", catch_response=True) as r:
            self._expect(r, (401, 403, 429))
