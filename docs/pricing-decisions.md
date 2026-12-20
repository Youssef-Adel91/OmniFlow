# قرارات التسعير والحدود / Pricing & limits decisions

**كل الأرقام أدناه مؤقتة (PROVISIONAL).** المالك يقرر الأرقام النهائية؛ لم تُغيَّر الأسعار. / **Every number below is PROVISIONAL.** The owner decides; prices are untouched.

المصدر الوحيد: `omniflow-backend/src/shared/services/billing/plans_config.json` (ثم `python -m src.shared.services.billing.plan_seed seed`).
كل باقة غير مُتقاعَدة **يجب** أن تعرّف كل المفاتيح؛ الاختبار `tests/test_plan_limits.py` والـ `plan_seed.validate` يفشلان إن نقص أحدها.

| Limit key | المعنى / meaning | starter | pro | signature_ahmed | custom_persona | trial |
|---|---|---|---|---|---|---|
| `messages_per_month` | ردود الذكاء الاصطناعي / AI replies | 1500 | 8000 | 25000 | 50000 | 300 |
| `seats` | موظفون (مقاعد) / staff seats | 2 | 5 | 15 | 30 | 2 |
| `whatsapp_numbers` | أرقام واتساب | 1 | 1 | 2 | 4 | – |
| `properties` | عقارات | 200 | 1000 | 10000 | 20000 | 50 |
| `contacts` | جهات اتصال | 1000 | 10000 | 50000 | 100000 | – |
| `campaigns` | حملات | لا | نعم | نعم | نعم | لا |
| `channels` | قنوات متصلة (تيليجرام مجاني) | 2 | 4 | 8 | 12 | 1 |
| `media_seconds_per_month` | ثواني الرسائل الصوتية / voice seconds | 1800 | 7200 | 18000 | 36000 | 300 |
| `xsms_spend_cap_halalas` | سقف إنفاق X/SMS (هللة) | 2000 | 10000 | 30000 | 50000 | 0 |

## كيف تُطبَّق
- `channels`، `seats`: ترفض الإضافة برسالة 402 بالعربية والإنجليزية (`message`, `message_en`).
- `media_seconds_per_month`: سقف الشركة الخاص يمكنه **خفض** حد الباقة فقط؛ عند البلوغ يطلب المساعد الكتابة.
- `xsms_spend_cap_halalas`: يحدّ سقف الإنفاق الذي تضبطه الشركة على قناتي X وSMS؛ القيمة 0 تمنع الإرسال.
- صفحة الفوترة تعرض المتبقي وسبب المنع بلغة الواجهة.

## قرارات تنتظر المالك
- الأرقام النهائية لكل مفتاح، وهل تُحتسب YouTube/TikTok/X/SMS ضمن `channels`.
- بعد القرار: عدّل الملف، شغّل `seed` ثم (بعد الأسعار النهائية) `finalize`. الباقات الموجودة في قاعدة البيانات تتحدث عند تشغيل `seed`.
