# ما يحتاج قرارًا أو مفتاحًا من المالك (OWNER_TODO)

> قائمة واحدة تتراكم عبر مهام المرحلة الرابعة. لا قيم مخترَعة هنا: كل بند يقول بالضبط ماذا تفعل وأين تضغط.

## ١) الرسائل الصوتية والصور (المهمة 1)
- [ ] تأكد أن `GROQ_API_KEY` موجود في `.env.prod` (موجود أصلًا للنموذج اللغوي). لا حاجة لمفتاح جديد.
- [ ] في [console.groq.com](https://console.groq.com) → Models: تأكد أن النموذج `whisper-large-v3-turbo` متاح لحسابك. لم أستطع التحقق من قائمة Groq الحالية من بيئة العمل؛ إن كان الاسم تغيّر ضع الاسم الجديد في `MEDIA_STT_MODEL`.
- [ ] لتفعيل الصور: اختر نموذج رؤية من قائمة Groq الحالية وضعه في `MEDIA_VISION_MODEL`، ثم `FEATURE_MULTIMODAL_VISION=true`. بدون ذلك يكتفي المساعد بشكر العميل وسؤاله عمّا يحتاج.
- [ ] لتفعيل الصوت: `FEATURE_MULTIMODAL_VOICE=true` في `.env.prod` ثم أعد تشغيل الـ workers. (الافتراضي مُطفأ.)
- [ ] قرّر الحدود الشهرية (الحالية مؤقتة: 3600 ثانية صوت و100 صورة لكل شركة) من «الإعدادات ← المساعد ← الرسائل الصوتية والصور».
- [ ] اعرض `docs/privacy-media.md` على المحامي: فقرة «معالجة الصوت لدى طرف خارجي (Groq)» يجب أن تظهر في سياسة الخصوصية.

## ٢) حدود الباقات (المهمة 2)
- [ ] افتح `docs/pricing-decisions.md` وحدّد الأرقام النهائية لكل حد (كلها مؤقتة الآن). ثم عدّل `plans_config.json` وشغّل `python -m src.shared.services.billing.plan_seed seed` على الخادم.
- [ ] قرّر هل قنوات YouTube / TikTok / X / SMS تُحتسب ضمن حد «القنوات» (الآن تُحتسب، وتيليجرام مجاني).

## ٣) جاهزية التشغيل (المهمة 3)
- [ ] أعطِ المحامي نصوص الشروط والخصوصية؛ عند اعتمادها غيّر `LEGAL_VERSION` في `.env.prod` ليقبلها كل مكتب من جديد.
- [ ] بعد أن يمر كل مكتب على صفحة «جاهزية التشغيل» (القائمة الجانبية ← جاهزية التشغيل) فعّل `GO_LIVE_GATE_ENABLED=true` ليصمت البوت لدى أي مكتب لم يفعّله. (المكاتب الحالية تُعتبر مفعّلة تلقائيًا.)

## 4) تسليم التحويل لموظف
- [ ] من الإعدادات ← الدوام والتحويل: اختر قناة إشعار الموظف (واتساب / تيليجرام / بريد) وأدخل الوجهة.
- [ ] واتساب: الموظف لازم يراسل رقم المكتب خلال آخر 24 ساعة، وإلا يرفض واتساب الرسالة. الحل الدائم: قالب رسائل معتمد من Meta (غير منفّذ حاليًا).
- [ ] تيليجرام: الموظف يفتح بوت المكتب ويضغط Start، وخذ الـ chat id الرقمي.
- [ ] جرّب بتحويل حقيقي واحد من رقمك وتأكد أن الرسالة وصلت (لم نختبر ذلك على المنصات الحقيقية).

## 5) مزود ذكاء اصطناعي احتياطي (اختياري)
- [ ] أنشئ حسابًا عند مزود ثانٍ (مثلاً Groq أو OpenRouter) وخذ مفتاح API.
- [ ] في `.env.prod` ضع: `LLM_FALLBACK_API_KEY` و`LLM_FALLBACK_MODEL` (اسم النموذج) و`LLM_FALLBACK_BASE_URL` إن لم يكن Groq. بدون المفتاح يبقى الاحتياطي مطفأ.
- [ ] اربط تنبيه `LlmAllProvidersFailing` بقناة Telegram/إيميل في Alertmanager (مهمة 7).

## 6) الخصوصية والامتثال (PDPL)
- [ ] اعرض على مستشارك القانوني: نص إشعار الموافقة (الإعدادات ← الخصوصية)، سياسة الخصوصية والشروط، ومدد الاحتفاظ. النص الحالي مؤقت.
- [ ] بعد الاعتماد: فعّل إشعار الموافقة من الإعدادات، وحدّد مدد الاحتفاظ لكل مكتب.
- [ ] لتفعيل الحذف التلقائي على الخادم: `RETENTION_ENABLED=true` ثم راقب تقرير الوضع التجريبي أسبوعًا، ثم `RETENTION_DRY_RUN=false`.
- [ ] في لوحة مطوّري Meta ← إعدادات التطبيق: ضع رابط Data Deletion Request Callback: `https://<نطاقك>/api/v1/webhooks/meta/data-deletion` (لم نجرّبه مع Meta الحقيقية).

## 7) شبكة أمان النشر
- [ ] على الخادم بعد كل نشر: `cd omniflow-deploy && ./smoke.sh --base-url https://نطاقك` وتأكد أن كل السطور PASS.
- [ ] أسبوعيًا (cron أو systemd timer): `./restore-test.sh`.
- [ ] نسخة خارج الخادم (مطفأة الآن): أنشئ remote في rclone (Backblaze/Google Drive/…)، ثم ضع في `.env.prod`: `OFFHOST_COMMAND='rclone copy "$BACKUP_ROOT" remote:omniflow-backups --max-age 2d'`.
- [ ] وصول التنبيهات: أنشئ بوت تيليجرام من @BotFather، أضفه لمجموعة، خذ chat id، ضع `ALERT_TELEGRAM_BOT_TOKEN` و`ALERT_TELEGRAM_CHAT_ID` (أو متغيرات البريد) في `.env.prod`، ثم `./monitoring/render-alertmanager.sh` وضع `ALERTMANAGER_CONFIG=./monitoring/alertmanager.generated.yml` وأعد تشغيل alertmanager، وتأكد أن رسالة اختبار وصلت.

## 8) فحص الحمل
- [ ] قبل أول عميل كبير: شغّل `loadtest/run_local.sh` على الخادم الحقيقي ضد قاعدة بيانات مؤقتة (ليس الإنتاج) وقارن بالأرقام في `docs/capacity.md`.
- [ ] قرّر مع المطوّر: (أ) كاش لبحث رقم الواتساب ← المكتب، (ب) حفظ الرسالة قبل الرد 200، (ج) رفع `max_connections` في PostgreSQL إلى 200. الأسباب في `docs/capacity.md`.

## 9) اختبارات المتصفح مع Clerk
- [ ] أنشئ (أو افتح) نسخة **Development** من Clerk للـstaging، وأضف مستخدم اختبار (إيميل + كلمة سر) واجعله ADMIN لمكتب تجريبي.
- [ ] ضع هذه المتغيرات في البيئة التي تشغّل الاختبارات (لا ترفعها للـGit): `CLERK_SECRET_KEY` (sk_test_…)، `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY` (pk_test_…)، `E2E_CLERK_EMAIL`، `E2E_CLERK_PASSWORD`، `E2E_BASE_URL`.
- [ ] شغّل: `cd omniflow-frontend && npx playwright test --trace off`. الخطوات التفصيلية في `docs/e2e-clerk.md`.

## 10) تيك توك
- [ ] قناة تيك توك مطفأة (`FEATURE_TIKTOK_CHANNEL=false`) ولم نتحقق من تفاصيلها من وثائق TikTok Business Messaging الرسمية (لم نستطع فتح الموقع). قبل التفعيل: افتح الوثائق الرسمية، أو اسمح لنا بالوصول إلى `developers.tiktok.com` و`business-api.tiktok.com` لنراجع الحقائق في الكود.
