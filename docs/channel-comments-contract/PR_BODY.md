## ما تغيّر
- `channel_adapters/comments.py`: `CommentCaps` (يستقبل/يردّ علنًا/يردّ خاصًا/يخفي/يحذف)، `CommentPolicy` (لا سعر في تعليق علني افتراضيًا)، `CommentHandler` خدمة مشتركة، `plan` للتخفيض الآمن.
- `base.py`: بروتوكولات `SupportsPrivateReply` و`SupportsHideComment` و`SupportsDeleteComment`.
- `registry.py`: حقل `comment_caps` + فحص التطابق؛ إنستجرام وماسنجر مسجّلان بسلوكهما الحالي. **مسار Meta الشغّال لم يُلمس.**
- `docs/channels-adding-a-platform.md` محدَّث.

## الفحوصات
`test_channel_comments_contract.py` + `test_channel_registry.py` + `test_comment_replies.py` + `test_swift_comment_rules.py`: كلها تمرّ (mocks فقط، لم يُجرَّب مع منصة حقيقية).

مبني فوق `refactor/channel-adapter-contract` لأنه لم يُدمج بعد.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
