"""Meta data deletion, the customer side: a valid signed_request really erases the matching customer (identity, messages) in EVERY workspace, nobody else is
touched, a wrong signature does nothing, and the status can be followed with ?code=.

Runs through the application role (non-superuser, RLS enforced) like production; the cross-workspace work uses the system scope.
Requests are signed locally with a fake app secret: this is not a real Meta callback.
"""
import hashlib
import os
import unittest
import uuid
from unittest.mock import AsyncMock, patch

from src.gateway.main import create_app
from src.gateway.routers import meta_data_deletion as mdd
from src.shared.core.config import get_settings
from tests.test_meta_data_deletion import SECRET, sign
from tests.test_property_import_flow import client_for

DB_URL, RLS_URL = os.environ.get("OMNIFLOW_TEST_DATABASE_URL"), os.environ.get("OMNIFLOW_TEST_RLS_URL")
NEW = "/api/v1/webhooks/meta/data-deletion"


@unittest.skipUnless(DB_URL and RLS_URL, "needs OMNIFLOW_TEST_DATABASE_URL + OMNIFLOW_TEST_RLS_URL")
class CustomerDeletionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from sqlalchemy import text
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        self.text = text
        self.admin, self.app_engine = create_async_engine(DB_URL), create_async_engine(RLS_URL)
        self.Admin, self.App = async_sessionmaker(self.admin, expire_on_commit=False), async_sessionmaker(self.app_engine, expire_on_commit=False)
        self.fb = f"asid{uuid.uuid4().int % 10**12}"
        self.t0, self.t1 = uuid.uuid4(), uuid.uuid4()
        self.shared_mid = f"mid.{uuid.uuid4().hex[:12]}"            # the same platform message id lives in both workspaces (unique per tenant since 0038)
        self.ids = {}
        async with self.Admin() as s:
            for i, t in enumerate((self.t0, self.t1)):
                await s.execute(text("INSERT INTO tenants (tenant_id,business_name,fal_license_number,subscription_tier,status,max_ai_conversations,onboarding_status,created_at,updated_at) "
                                     "VALUES (:t,:n,:f,'starter','active',100,'completed',now(),now())"), {"t": t, "n": f"شركة {i}", "f": f"FAL-{t.hex[:8]}"})
            # (key, tenant, unified_phone, channel_user_ids): a contact keyed by the id, a contact holding it inside channel_user_ids, and a bystander
            for key, tenant, phone, chans in (("by_key", self.t0, self.fb, "{}"), ("by_channel", self.t1, f"x{uuid.uuid4().hex[:10]}", f'{{"instagram": "{self.fb}"}}'),
                                              ("bystander", self.t1, f"y{uuid.uuid4().hex[:10]}", '{"instagram": "someone-else"}')):
                cid, conv = uuid.uuid4(), uuid.uuid4()
                self.ids[key] = (cid, conv, tenant)
                await s.execute(text("INSERT INTO customers (customer_id,tenant_id,unified_phone,display_name,source,channel_user_ids,tags,vcard_state,marketing_opt_in,is_vip,is_processing_restricted,created_at,updated_at) "
                                     "VALUES (:c,:t,:p,:n,'messenger',CAST(:ch AS jsonb),CAST('[]' AS jsonb),'STATE_NEW',true,false,false,now(),now())"),
                                {"c": cid, "t": tenant, "p": phone, "n": f"اسم {key}", "ch": chans})
                await s.execute(text("INSERT INTO conversations (conversation_id,tenant_id,customer_id,channel,status,message_count,ai_reply_epoch,created_at,updated_at) "
                                     "VALUES (:c,:t,:cu,'messenger','ai_active',0,0,now(),now())"), {"c": conv, "t": tenant, "cu": cid})
                for n in range(2):
                    await s.execute(text("INSERT INTO messages (message_id,conversation_id,sender_type,message_type,text_content,delivery_status,platform_message_id,created_at,updated_at) "
                                         "VALUES (:m,:c,'customer','text',:x,'SENT',:pm,now(),now())"),
                                    {"m": uuid.uuid4(), "c": conv, "x": f"نص {key} {n}", "pm": self.shared_mid if (n == 0 and key != "bystander") else None})
            await s.commit()
        for target, name, value in ((get_settings(), "meta_app_secret", SECRET), (get_settings(), "public_base_url", "https://app.example.test")):
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = patch("src.shared.db.session.AsyncSessionFactory", self.App)           # production role: not a superuser, no BYPASSRLS
        p.start()
        self.addCleanup(p.stop)

    async def asyncTearDown(self):
        async with self.Admin() as s:
            await s.execute(self.text("DELETE FROM data_deletion_requests WHERE fb_user_hash = :h"), {"h": hashlib.sha256(self.fb.encode()).hexdigest()})
            for t in (self.t0, self.t1):
                for stmt in ("DELETE FROM messages WHERE tenant_id=:t", "DELETE FROM conversations WHERE tenant_id=:t", "DELETE FROM customers WHERE tenant_id=:t",
                             "DELETE FROM audit_logs WHERE tenant_id=:t", "DELETE FROM tenants WHERE tenant_id=:t"):
                    await s.execute(self.text(stmt), {"t": t})
            await s.commit()
        await self.admin.dispose()
        await self.app_engine.dispose()

    async def rows(self, sql, **p):
        async with self.Admin() as s:
            return (await s.execute(self.text(sql), p)).mappings().all()

    async def state(self, key):
        cid, conv, _ = self.ids[key]
        c = (await self.rows("SELECT display_name, erased_at, unified_phone FROM customers WHERE customer_id=:c", c=cid))[0]
        texts = [r["text_content"] for r in await self.rows("SELECT text_content FROM messages WHERE conversation_id=:c", c=conv)]
        return c, texts

    def request(self, **kw):
        return {"signed_request": sign({"algorithm": "HMAC-SHA256", "user_id": self.fb}, **kw)}

    async def test_a_valid_request_erases_the_matching_customers_in_every_workspace_and_nobody_else(self):
        self.assertIn(self.shared_mid, [r["platform_message_id"] for r in await self.rows("SELECT platform_message_id FROM messages WHERE platform_message_id=:m", m=self.shared_mid)])
        async with client_for(create_app()) as c:
            r = await c.post(NEW, data=self.request())
            self.assertEqual(r.status_code, 200, r.text)
            code = r.json()["confirmation_code"]
            self.assertEqual(r.json()["url"], f"https://app.example.test/ar/data-deletion/status?code={code}")
            st = await c.get(f"{NEW}/status", params={"code": code})
            self.assertEqual((st.status_code, st.json()["status"]), (200, "completed"))
            self.assertIsNotNone(st.json()["completed_at"])
        for key in ("by_key", "by_channel"):
            cust, texts = await self.state(key)
            self.assertIsNotNone(cust["erased_at"], key)
            self.assertNotIn(key, cust["display_name"])
            self.assertEqual(texts, [None, None], key)
        cust, texts = await self.state("bystander")                                    # someone else in the same workspace: untouched
        self.assertEqual((cust["erased_at"], cust["display_name"]), (None, "اسم bystander"))
        self.assertEqual(sorted(texts), ["نص bystander 0", "نص bystander 1"])
        audit = await self.rows("SELECT tenant_id FROM audit_logs WHERE action='privacy.anonymize' AND tenant_id = ANY(:t)", t=[self.t0, self.t1])
        self.assertEqual(sorted(str(a["tenant_id"]) for a in audit), sorted([str(self.t0), str(self.t1)]))          # one audit row per erased customer, in its own workspace
        req = (await self.rows("SELECT tenants_affected, status, fb_user_hash FROM data_deletion_requests WHERE confirmation_code=:c", c=code))[0]
        self.assertEqual((req["status"], req["tenants_affected"]), ("completed", 2))
        self.assertNotIn(self.fb, req["fb_user_hash"])

    async def test_a_wrong_signature_or_secret_erases_nothing_and_stores_no_request(self):
        async with client_for(create_app()) as c:
            for bad in (self.request(tamper_sig=True), self.request(secret="not-the-app-secret")):   # pragma: allowlist secret
                self.assertEqual((await c.post(NEW, data=bad)).status_code, 400)
        for key in ("by_key", "by_channel", "bystander"):
            cust, texts = await self.state(key)
            self.assertIsNone(cust["erased_at"])
            self.assertTrue(all(texts))
        self.assertEqual(await self.rows("SELECT 1 FROM data_deletion_requests WHERE fb_user_hash=:h", h=hashlib.sha256(self.fb.encode()).hexdigest()), [])

    async def test_asking_again_is_harmless_and_honest(self):
        async with client_for(create_app()) as c:
            await c.post(NEW, data=self.request())
            second = (await c.post(NEW, data=self.request())).json()["confirmation_code"]
            self.assertEqual((await c.get(f"{NEW}/status", params={"code": second})).json()["status"], "no_data")          # already erased: nothing left to remove

    async def test_one_customer_that_cannot_be_erased_makes_the_status_partial_and_does_not_stop_the_others(self):
        real = mdd.privacy.anonymize_customer

        async def flaky(session, tenant_id, customer_id, *a, **k):
            if customer_id == self.ids["by_key"][0]:
                raise mdd.privacy.PrivacyError("FILES_NOT_DELETED", "x", 502)
            return await real(session, tenant_id, customer_id, *a, **k)

        with patch.object(mdd.privacy, "anonymize_customer", flaky):
            async with client_for(create_app()) as c:
                code = (await c.post(NEW, data=self.request())).json()["confirmation_code"]
                st = (await c.get(f"{NEW}/status", params={"code": code})).json()
        self.assertEqual((st["status"], st["completed_at"]), ("partial", None))
        self.assertIsNone((await self.state("by_key"))[0]["erased_at"])                    # rolled back as a whole, retried by the next request
        self.assertIsNotNone((await self.state("by_channel"))[0]["erased_at"])

    async def test_the_status_lookup_needs_a_valid_code(self):
        async with client_for(create_app()) as c:
            self.assertEqual((await c.get(f"{NEW}/status", params={"code": "ZZZZZZZZZZZZ"})).status_code, 404)
            self.assertEqual((await c.get(f"{NEW}/status", params={"code": "no"})).status_code, 422)
            self.assertEqual((await c.get(f"{NEW}/status")).status_code, 422)
