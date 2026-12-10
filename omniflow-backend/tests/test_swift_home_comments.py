"""Swift Home (local test tenant): its saved settings are valid and conservative, and its four kinds of Facebook comment take the right path through the real webhook route.

Facebook is not touched: Meta, Redis and the database are simulated, exactly as in the other comment tests.
"""
import re
from unittest.mock import AsyncMock, patch

from src.channel_adapters.instagram import comment_actions, comment_moderation
from src.shared.services import tenant_prefs
from scripts.local import swift_home_setup as setup
from tests.test_comment_replies import IngestionTestCase
from tests.test_instagram_webhook import feed_comment_payload

SAVED = {k: v for k, v in setup.SOCIAL_COMMENTS.items() if k not in ("enabled", "mode")}
AR_OR_LATIN_DIGIT = re.compile(r"[0-9٠-٩]")


class SettingsTests(IngestionTestCase):
    def test_the_saved_settings_pass_the_real_validation_and_are_conservative(self):
        sc = tenant_prefs.validate_section("social_comments", setup.SOCIAL_COMMENTS)
        self.assertEqual((sc["enabled"], sc["mode"], sc["allow_price_in_private"], sc["auto_hide_abusive"]), (True, "public_and_private", False, True))
        self.assertLessEqual(sc["max_per_hour"], 20)
        self.assertNotIn("public_template", setup.SOCIAL_COMMENTS)          # the built-in rotating variants are used, not one fixed text
        self.assertTrue(comment_moderation.is_default_public_template(sc["public_template"]))
        for v in comment_moderation.PUBLIC_VARIANTS:
            self.assertIn("الخاص", v)
            self.assertNotRegex(v, AR_OR_LATIN_DIGIT)

    def test_the_services_knowledge_has_the_five_services_and_no_figure_at_all(self):
        self.assertEqual(setup.PROFILE["services_offered"], ["الفحص الميداني", "الإسكان التنموي", "المطالبة بالإعفاء العقاري", "وكيل الضمان", "عروض الأسعار"])
        texts = [setup.PROFILE["business_description"], setup.PROFILE["pricing_policy"], setup.PROFILE["unique_selling_points"],
                 *[f"{f['question']} {f['answer']}" for f in setup.PROFILE["faq"]]]
        self.assertFalse([t for t in texts if AR_OR_LATIN_DIGIT.search(t)])


class FourCommentsTests(IngestionTestCase):
    def begin(self):
        self.start(mode="public_and_private", extra=SAVED)
        self.hide = AsyncMock(return_value=True)
        self.template = AsyncMock(return_value="تم")
        for p in (patch.object(comment_actions, "hide_comment_for_tenant", self.hide), patch.object(comment_actions, "post_public_template", self.template)):
            p.start()
            self.addCleanup(p.stop)

    async def test_service_and_price_comments_get_the_short_public_line_and_a_private_message(self):
        self.begin()
        for i, text in enumerate(("هل تقدمون الفحص الميداني؟", "كم سعر الفحص الميداني؟")):
            self.assertEqual((await self.post(feed_comment_payload(comment_id=f"9_{i}", text=text))).status_code, 200)
        self.assertEqual([e.reply_target_type for e in self.events()], ["comment_private"] * 2)
        self.assertEqual(self.template.await_count, 2)
        self.hide.assert_not_awaited()

    async def test_a_pure_compliment_gets_only_the_short_public_line_and_no_private_message(self):
        self.begin()
        await self.post(feed_comment_payload(comment_id="9_5", text="ما شاء الله خدمة ممتازة"))
        self.assertEqual((self.events(), self.template.await_count), ([], 1))

    async def test_an_abusive_comment_is_hidden_and_nothing_is_queued_or_answered(self):
        self.begin()
        await self.post(feed_comment_payload(comment_id="9_9", text="انتم نصابين وحرامية"))
        self.hide.assert_awaited_once()
        self.assertEqual((self.events(), self.template.await_count), ([], 0))

    async def test_the_same_comment_twice_is_answered_once(self):
        self.begin()
        for _ in range(2):
            await self.post(feed_comment_payload(comment_id="9_1", text="هل تقدمون الفحص الميداني؟"))
        self.assertEqual((len(self.events()), self.template.await_count), (1, 1))
