# الرسائل الصوتية والصور — الخصوصية / Voice notes and images — privacy

> هذا شرح تقني بلغة بسيطة لما يفعله النظام. ليس نصًا قانونيًا؛ صياغة سياسة الخصوصية المنشورة تعود للمحامي (انظر `docs/phase4/OWNER_TODO.md`).
> This is a plain description of what the system does. It is not legal text; the published privacy policy wording is for the lawyer.

## بالعربية

**ماذا يحدث عندما يرسل العميل رسالة صوتية؟**
1. يحمّل النظام الملف من واتساب أو تيليجرام أو إنستجرام أو ماسنجر **في الذاكرة فقط** (لا يُكتب على القرص ولا في التخزين السحابي).
2. قبل أي معالجة يتحقق من الحد الأقصى للحجم والمدة. فوق الحد: لا يُرسل شيء لأي خدمة خارجية، ويُطلب من العميل كتابة طلبه.
3. يرسل الصوت إلى خدمة تحويل الكلام إلى نص (افتراضيًا Groq، بنموذج Whisper) بالعربية. الخدمة طرف خارجي يعالج الصوت لحظيًا؛ راجع شروطها عند اعتمادها.
4. يُحفظ **النص فقط** مع الرسالة ويُوسَم «نص آلي من رسالة صوتية». الملف الصوتي يُحذف من ذاكرة النظام فور انتهاء المعالجة.
5. الإعداد الافتراضي لكل شركة: **حذف مرجع الملف بعد المعالجة** (لا يبقى إلا النص). يمكن للمدير اختيار «إبقاء المرجع 7 أيام»؛ المرجع رابط إلى المنصة (واتساب/تيليجرام)، وليس نسخة من الملف عندنا.

**والصور؟** إن كان فهم الصور مفعّلًا يُرسل النظام الصورة إلى نموذج الرؤية ليكتب وصفًا قصيرًا (مثل: لقطة شاشة لإعلان، مخطط شقة) يُستخدم كسياق للرد فقط. الصورة لا تُحفظ، والوصف لا يُحفظ في سجل الرسائل. النموذج مُعلَّم بعدم التعرّف على هوية أي شخص من ملامحه. وفي حال عدم تفعيل الخدمة يشكر المساعد العميل ويسأله عمّا يحتاج دون «قراءة» الصورة.

**ما لا يفعله النظام:** لا يبني بصمة صوتية، لا يتعرّف على المتحدث، لا يتعرّف على الأشخاص في الصور، ولا يردّ أبدًا بناءً على نص فارغ أو منخفض الثقة.

**التكلفة والحدود:** لكل شركة حد شهري للثواني الصوتية وعدد الصور (الإعداد: الإعدادات ← المساعد ← الرسائل الصوتية والصور). عند بلوغه يطلب المساعد من العميل الكتابة، ويصل مدير الشركة تنبيه واحد.

**الأخطاء:** إن تعذّر فهم الرسالة الصوتية يُطلب من العميل إعادة الإرسال أو الكتابة (مرة واحدة)، وإن تكرر الفشل مرتين متتاليتين يُحوَّل لموظف.

**السجلات:** لا نكتب في السجلات التقنية رموز الدخول ولا روابط الوسائط ولا نص التفريغ؛ فقط كلمات ثابتة مثل `empty` و`too_large`.

## In English

**What happens when a customer sends a voice note?**
1. The system downloads the file from WhatsApp, Telegram, Instagram or Messenger **into memory only** (never written to disk or cloud storage).
2. Before any processing it enforces the size and duration limits. Over the limit: nothing is sent to any external service and the customer is asked to type.
3. The audio is sent to a speech-to-text provider (default: Groq, Whisper model) with Arabic as the language hint. That provider is a third party that processes the audio transiently; review its terms before go-live.
4. **Only the text** is stored with the message, labelled "machine transcript of a voice note". The audio bytes are dropped from memory as soon as processing ends.
5. Default for every office: **delete the file reference after processing** (only the text remains). An admin may choose "keep the reference for 7 days"; the reference is a pointer to the platform (WhatsApp/Telegram), not a copy of the file on our side.

**Images?** When image understanding is on, the image is sent to a vision model to write a short description (e.g. a listing screenshot, a floor plan) used as reply context only. The image is not stored and the description is not saved to the message log. The model is instructed never to identify a person from their appearance. When the service is off, the assistant thanks the customer and asks what they need, without "reading" the picture.

**What the system does not do:** no voiceprints, no speaker identification, no identification of people in photos, and it never answers from an empty or low-confidence transcript.

**Cost control:** each office has a monthly cap on audio seconds and image calls (Settings → AI → Voice notes & images). When it is reached the assistant asks the customer to type, and the office admin gets one notification.

**Failures:** if a voice note cannot be understood the customer is asked once to resend or type; after two failures in a row the conversation is handed to staff.

**Logs:** technical logs never contain access tokens, media URLs or transcript text; only fixed words such as `empty` or `too_large`.

## Settings reference

| Setting | Where | Default |
|---|---|---|
| `FEATURE_MULTIMODAL_VOICE` / `FEATURE_MULTIMODAL_VISION` | server env | off |
| `MEDIA_PROVIDER`, `MEDIA_STT_MODEL`, `MEDIA_VISION_MODEL` | server env | groq, `whisper-large-v3-turbo`, empty (vision off) |
| `MEDIA_MAX_AUDIO_SECONDS` / `MEDIA_MAX_AUDIO_BYTES` / `MEDIA_MAX_IMAGE_BYTES` | server env | 180 s / 5 MB / 4 MB |
| Retention | office settings | delete after processing |
| Monthly caps | office settings | 3600 s audio, 100 images (placeholders) |
