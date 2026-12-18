# تدقيق الأمان وعزل المستأجرين — الليلة الثانية

## ما أُضيف كاختبارات دائمة (تعمل في CI)
| الاختبار | ماذا يثبت |
|---|---|
| `tests/test_security_audit.py` | كل route في FastAPI (168) إما يتطلب مصادقة (`get_current_user` بعد استبعاد بوابة الاشتراك) أو موجود في قائمة بيضاء صريحة بسبب مكتوب؛ مدخلات قديمة في القائمة تُفشل الاختبار؛ كل route محمي يردّ 401 لمستدعٍ مجهول حتى مع ترويسة `X-Tenant-ID` مزوّرة؛ كل route عام يرفض الطلب بلا سرّه؛ الـ probes لا تسرّب أسرارًا؛ الـ docs معطّلة خارج التطوير |
| `tests/test_tenant_isolation.py` (بنيوي) | كل جدول فيه `tenant_id` (حاليًا 40+) عليه RLS مفعّل ومفروض (`FORCE`) وسياسة `tenant_isolation_policy` بـ `FOR ALL` تعتمد `app.current_tenant_id`؛ دور التطبيق ليس superuser ولا BYPASSRLS؛ جدول مفاتيح الفاتورة الإلكترونية مغلق أمام أي سياق مستأجر |
| `tests/test_tenant_isolation.py` (سلوكي) | لكل جدول: صفّ للمستأجر A وصفّ للمستأجر B؛ بسياق A: لا يرى صفّ B، `UPDATE`/`DELETE` على صفّ B = 0 صفوف، محاولة نقل صفّ A إلى B ممنوعة، وبدون سياق لا شيء مرئي |
| `tests/test_tenant_isolation.py` (API) | لكل route يحمل معرّفًا (`{customer_id}`، `{listing_id}`، `{ticket_id}`، `{invoice_id}`…): مستأجر B بمعرّف مملوك لـ A يحصل على 404/403 دائمًا (أكثر من 40 فحصًا حاسمًا) |

## مشاكل حقيقية وُجدت وأُصلحت
1. **انحدار خطير في main:** `GET /api/v1/integrations/facebook/callback` كان يردّ **401** لكل مستدعٍ لأن بوابة الاشتراك (أُضيفت في P7/P8 على مستوى الـ router) تحلّ المستخدم الحالي، بينما الـ callback هو إعادة توجيه متصفح من Meta بلا ترويسة Authorization. النتيجة: زر «ربط فيسبوك» لا يعمل بعد دمج PR #19/#20. الإصلاح: الـ callback على router مستقل بلا البوابة (يتحقق بالـ `state` أحادي الاستخدام). اختبار انحدار مخصّص.
2. **endpoint ميّت بلا مصادقة:** `POST /api/v1/chat/simulate-mock` (محاكي «Wizard of Oz» يرد نصوصًا جاهزة برابط دفع وهمي بعد `sleep 1.5s`) لا يستخدمه أي كود: حُذف (يصلح مضخّم DoS رخيصًا).
3. وصف `tenant_id` في `/stream/dashboard` كان يوحي بأنه بديل للتطوير؛ هو مُتجاهَل فعليًا في كل البيئات (المستأجر من التوكن فقط) — صُحّح الوصف وأُضيف اختبار.

## تبعيات
- **Python (`pip-audit`):** رُقّيت `pyjwt 2.13.0→2.15.0` (14 ثغرة)، `pypdf 6.16.1→6.19.0` (8)، `urllib3 2.7.0→2.8.0` (3)، `tornado 6.5.8→6.5.9` (3)، `multidict 6.7.1→6.9.1` (1).
  **متبقٍ بلا إصلاح منشور:** `python-jose 3.5.0` (CVE-2026-85394) و`ecdsa 0.19.2` (PYSEC-2026-1325، تبعية لـ jose). التخفيف: jose يُستخدم فقط للتحقق من JWT بـ RS256 من JWKS الخاص بـ Clerk (لا توقيع محلي ولا ECDSA). **توصية:** ترحيل `shared/security/jwt.py` إلى PyJWT (موجود أصلًا) في مهمة مستقلة بمراجعة أمنية.
- **npm (`npm audit --omit=dev`):** كانت 4 ثغرات high (axios، next، sharp، source-map-js) → **0** بعد `npm audit fix` (بدون تغيير major). متبقٍ في أدوات البناء فقط (dev): سلسلة `tailwindcss 3` (تحتاج ترقية major إلى 4) — لا تدخل حزمة الإنتاج.

## أسرار
- `gitleaks` في pre-commit (`.pre-commit-config.yaml`، v8.21.2) ✓. في CI أُضيفت خطوة `gitleaks` تعمل **عند وجود الأداة على الـ runner** وتُنبّه إن لم توجد (حتى لا ينكسر الـ pipeline)؛ `detect-secrets` يعمل دائمًا ويُفشل البناء. لتفعيل gitleaks إلزاميًا ثبّت الـ binary على الـ runner.
- `.secrets.baseline`: تغيّر رقم سطر واحد فقط (إزاحة)؛ لا أسرار جديدة.

## ملاحظات منخفضة الخطورة (لم تُغيَّر)
- `POST /auth/logout` يفكّ التوكن دون التحقق من التوقيع ليستخرج `jti` (مقصود: لا يمنح وصولًا). من يعرف `sid` ضحية قد يُسجّل خروجها (إزعاج فقط). يمكن التحقق من التوقيع (مع تجاهل الانتهاء) لاحقًا.
- لم يُختبر: فحص ديناميكي (ZAP/Burp) ضد نشر حقيقي، nginx/CSP على جلسة Clerk حقيقية، إعدادات أمان خارج الكود.

---

# تحديث المرحلة الثالثة (فرع `chore/hardening`)

## ما كان موجودًا قبل هذه المرحلة (تحقّقتُ منه ولم أغيّره)
- ترويسات الأمان على كل ردّ (`SecurityHeadersMiddleware`)، HSTS في الإنتاج، `Cache-Control: no-store` على `/api/`.
- CORS: في الإنتاج قائمة `ALLOWED_ORIGINS` الصريحة فقط (HTTPS، تُتحقَّق عند الإقلاع) مع `allow_credentials`، وأصول localhost للتطوير فقط. الـ methods والـ headers قائمة بيضاء. اختبار `test_security_middleware` يثبت أن ردّ 429 يحمل ترويسات CORS.
- حدّ معدّل بـ Redis: لكل توكن (API)، ولكل IP لـ webhooks الدفع وClerk. **قنوات Meta معفاة عمدًا** (رسائل العملاء لا تُسقَط؛ محميّة بتوقيع HMAC وMeta تتصل من مجموعة IP مشتركة).
- تنقية السجلات (`logging_config.redact_processor`): مفاتيح الأسرار، نصوص الرسائل، الهواتف والبريد، وأشكال المفاتيح المعروفة.

## ما أُضيف في هذا الفرع
| البند | التغيير | الدليل |
|---|---|---|
| حدّ معدّل لـ webhooks القنوات الجديدة | فئة `channel_hook` (TikTok، SMS، Telegram) لكل IP بسقف سخي `RATE_LIMIT_CHANNEL_HOOK_PER_MIN=600` (المزوّدون يشتركون في IPs فلا نسقط رسائل عملاء)؛ وروابط OAuth callback العامة `/api/v1/channels/*/callback` بحد الـ webhook الصارم (300) | `test_security_middleware` (classify + 429 على الفيضان) |
| حجم جسم الـ webhook | رفض `413` إن زاد `Content-Length` عن 256KB لأي `POST /api/v1/webhooks/*` (يعمل حتى لو الحد معطّل). **حدّ معروف:** جسم chunked بلا طول لا يُلتقط هنا (التوقيع يرفضه، وnginx يحدّه عند الحافة) | نفس الملف |
| CSP لـ API | `default-src 'none'; frame-ancestors 'none'` على ردود `/api/` (JSON/ملفات فقط)، وصفحات `/docs` مستثناة | نفس الملف |
| سجلات httpx | `httpx`/`httpcore` على WARNING عالميًا في `setup_logging` (INFO يطبع الرابط الكامل وفيه توكن بوت تيليجرام)، وشكل توكن تيليجرام (`123456789:AAAA…`) أُضيف لمُنقّي النصوص | `LogRedactionTests` |
| حماية إعادة الإرسال (replay) | **حيث يوجد ختم زمني:** TikTok (نافذة 5 دقائق، اختبار في `test_tiktok_channel`)، وClerk/Svix (مكتبة svix ترفض أقدم من 5 دقائق؛ أضفتُ اختبارًا `test_webhook_replay`). **حيث لا يوجد:** Meta، Telegram، SMS (توقيع Twilio بلا ختم)، موفّر الدفع (سرّ مشترك) ← الحماية بأن معرّف الرسالة/الحدث يُخزَّن مرة واحدة فتُتجاهل المكرّرة (`persist_inbound_message`، `MessageSid`، `event_id` للدفع). لا يمكن إضافة نافذة زمنية لما لا يرسل ختمًا | الملفات المذكورة |
| `GET /metrics` داخلي | عدّادات الأعمال فقط (لا بيانات مستأجرين) لتنبيهات Prometheus؛ nginx لا يوجّهه للخارج (`location /` يذهب للواجهة) وأي طلب فيه `X-Real-IP`/`X-Forwarded-For` يُردّ 404 | `test_app_metrics`، وسجلّ الاستثناءات في `test_security_audit` |

## أسرار في السجلات: بحث الشيفرة
بحثتُ (grep) في `src/` عن سطور سجلّ تمرّر قيمة token/secret/password/authorization، وعن f-strings تحقن أسرارًا في رسائل الأخطاء، وعن `str(exc)` في القنوات الجديدة (TikTok، X، SMS، `oauth2`، `oauth_connection`، `cost_cap`، `inbound`) ← **لا نتائج**. القنوات الجديدة تُرفع أخطاء الشبكة خارج كتلة `except` فلا يبقى الرابط/الرمز في `__context__`، وكل قناة لها اختبار يثبت أن الرمز لا يظهر في `repr` ولا `__context__` ولا `__cause__` للاستثناء. **لم أفحص** سجلات مكتبات الطرف الثالث غير httpx/httpcore.

## تبعيات (`pip-audit` على `requirements-lock.txt` — 271 حزمة، و`npm audit`)
- **npm:** 1 ثغرة متوسطة (`semver` ReDoS، تبعية انتقالية) ← `npm audit fix` رقّى `semver 7.8.5→7.8.6` و5 حزم فرعية patch → **0 ثغرات** (`--omit=dev` وبدونه). tsc + اختبارات الواجهة 113/113 بعدها.
- **Python:** 14 حزمة بها ثغرات معروفة (عدد الـ advisories 142 لأن بعض الحزم تتكرر فيها). **رقّيتُ 4 patch فقط:** `aiohttp 3.14.3→3.14.4`، `brotli 1.2.0→1.2.1`، `certifi 2026.7.22→2026.10.18`، `pyasn1 0.6.4→0.6.5`. **لم أثبّتها محليًا ولم أشغّل الاختبارات عليها** (لا أغيّر بيئة الجهاز)؛ ستُجرَّب أول مرة في CI، فانتبه لأي فشل تثبيت.
- **متبقٍ (لم أرقِّه عمدًا: قفزات رئيسية أو بلا إصلاح منشور):** `pillow 12.3.0` (إصلاح في 13.0.0)، `filelock 3.32.2` (4.3.0)، `soupsieve 2.9.2` (4.0.0)، `pypdf 6.19.0` (6.21.4)، `dnspython 2.8.0` (2.9.2)، `opentelemetry-api 1.44.0` (1.45.2 — يتطلب رفع الـ sdk معه)، `tornado 6.5.9` (6.6.1)، وبلا إصلاح منشور: `ecdsa`، `python-jose` (مستخدم للتحقق فقط كما في التقييم أعلاه)، `orjson`. **الخطوة المقترحة:** جلسة ترقية مخصّصة تُشغَّل فيها الحزمة الكاملة؛ الأخطر عمليًا `pillow` و`pypdf` (يعالجان ملفات يرفعها المستخدم).

## تنبيهات Prometheus الجديدة (`monitoring/rules/omniflow-alerts.yml`، مجموعة `omniflow-channels`)
`PollTaskStale` (مهمة استطلاع X/YouTube لم تعمل 20 دقيقة)، `OutboundFailuresHigh` و`OutboundMostlyFailing` (فشل الردود حسب القناة)، `QuotaOrCostCapExhausted` (حصة يوتيوب أو سقف تكلفة X/SMS)، `ChannelAuthFailed` (مكتب يحتاج إعادة ربط)، `AppMetricsDown`. المقاييس تُسجَّل في Redis من العامل/المهمة وتُعرض من `GET /metrics` في البوابة (job جديد `omniflow-app` في `prometheus.yml`). **ملاحظتان:** (1) أول ظهور لسلسلة عدّاد لا تحسبه `increase()` فقد لا يُطلق أول فشل بعد شهر هادئ. (2) الـ job القديم `fastapi-backend:9090` ميّت (لا شيء في الشيفرة يفتح ذلك المنفذ) ولم أحذفه.
**ما جُرِّب:** `promtool check rules` ← 20 قاعدة سليمة، و`promtool check config` سليم (حاوية `prom/prometheus` مؤقتة حُذفت بعد الفحص)، و`validate_deploy_files.sh` ← كل الفحوص الثابتة نجحت. **لم يُجرَّب:** وصول التنبيه فعليًا إلى مستلم (لا مستلم مضبوط في `alertmanager.yml`: إجراء من المالك).

## سكربت التحقق من ملفات النشر
`omniflow-deploy/tests/validate_deploy_files.sh` فشل على ويندوز لأن بايثون فتح ملفًا عربيًا بترميز cp1252. أصلحتُ فتح الملفات بـ `encoding="utf-8"` داخل السكربت، وبعدها نجح على ويندوز مباشرة (مع PyYAML في venv مؤقت)، فلم تلزم حاوية Linux.

## لم يُغطَّ
فحص ديناميكي (ZAP/Burp) على نشر حقيقي؛ nginx `-t` (لا daemon)؛ أي من القنوات الجديدة مقابل منصاتها الحقيقية.
