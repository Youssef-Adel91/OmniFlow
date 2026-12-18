/**
 * lib/channelsCopy.ts — every sentence of the "ربط القنوات" experience, plus the two small decisions the cards make (which buttons, what a Facebook result means).
 * No imports on purpose: it is unit-tested by transpiling this file alone, and a test scans it for technical words that must never reach an office
 * (Phone Number ID, WABA, token…). Plain Arabic only.
 */

export type ChannelKey = "whatsapp" | "instagram" | "messenger" | "telegram" | "youtube";
export type CardState = "connected" | "not_connected" | "needs_renewal" | "pending";

/** The YouTube card, in both languages (plain words: no "API", "token", "OAuth"). It only answers public comments under the office's own videos; it never sends private messages. */
export const YOUTUBE_COPY = {
  ar: {
    label: "يوتيوب",
    blurb: "المساعد يردّ بأدب على تعليقات الناس تحت فيديوهات قناتك، ويحوّل الجادّين منهم إلى فريقك.",
    prereqs: [
      "قناة يوتيوب خاصة بشركتك، وأنت مالكها أو مديرها.",
      "حساب جوجل المرتبط بالقناة (ستسجّل الدخول به عند الربط).",
      "المساعد يردّ علنًا تحت التعليق فقط، ولا يذكر أسعارًا، ويطلب من الجادّين مراسلة المكتب.",
    ],
    connect: "ربط قناة يوتيوب", renew: "جدّد ربط يوتيوب", disconnect: "فصل القناة",
    confirmDisconnect: "فصل قناة يوتيوب؟ سيتوقف الرد على التعليقات وسنحذف إذن الوصول المحفوظ.",
    unavailable: "ربط يوتيوب غير مفعّل بعد. تواصل مع الدعم وسنفعّله لك.",
    states: {
      connected: "شغّال: المساعد يتابع تعليقات قناتك ويردّ عليها.",
      not_connected: "غير مربوطة بعد. اضغط الزر وسجّل الدخول بحساب القناة.",
      needs_renewal: "انتهت صلاحية الربط أو أُلغي. جدّده ليعود الرد على التعليقات.",
      pending: "جارٍ الربط…",
    },
    outcomes: {
      connected: "تم ربط قناة يوتيوب.", denied: "لم تكتمل الموافقة. يمكنك المحاولة مرة أخرى.",
      error_state: "انتهت صلاحية رابط الربط. ابدأ من جديد.", error_channel_taken: "هذه القناة مربوطة بمكتب آخر.",
      error_no_channel: "حساب جوجل هذا ليس عليه قناة يوتيوب. اختر الحساب الذي يملك قناة المكتب.",
      other: "تعذّر إكمال الربط. حاول مرة أخرى.",
    },
  },
  en: {
    label: "YouTube",
    blurb: "The assistant politely replies to comments under your channel's videos and hands serious enquiries to your team.",
    prereqs: [
      "Your company's YouTube channel, and you own or manage it.",
      "The Google account linked to the channel (you will sign in with it).",
      "Replies are public under the comment only, never mention prices, and ask serious enquiries to message your office.",
    ],
    connect: "Connect YouTube channel", renew: "Renew YouTube connection", disconnect: "Disconnect channel",
    confirmDisconnect: "Disconnect YouTube? Replies to comments will stop and the saved access will be deleted.",
    unavailable: "YouTube linking is not switched on yet. Contact support and we will enable it.",
    states: {
      connected: "Active: the assistant follows your channel's comments and replies.",
      not_connected: "Not connected yet. Press the button and sign in with the channel's account.",
      needs_renewal: "The connection expired or was removed. Renew it so replies to comments resume.",
      pending: "Connecting…",
    },
    outcomes: {
      connected: "YouTube channel connected.", denied: "Approval was not completed. You can try again.",
      error_state: "The connection link expired. Please start again.", error_channel_taken: "This channel is connected to another office.",
      error_no_channel: "This Google account has no YouTube channel. Choose the account that owns your office's channel.",
      other: "We could not finish connecting. Please try again.",
    },
  },
} as const;

export function youtubeOutcome(code: string | null, lang: "ar" | "en"): { ok: boolean; text: string } | null {
  if (!code) return null;
  const o = YOUTUBE_COPY[lang].outcomes as Record<string, string>;
  return { ok: code === "connected", text: o[code] ?? o.other };
}


export const CHANNEL_ORDER: ChannelKey[] = ["whatsapp", "instagram", "messenger", "telegram", "youtube"];

export const STATE_COPY: Record<CardState, { label: string; tone: "ok" | "warn" | "wait" | "idle"; line: string }> = {
  connected: { label: "متصل", tone: "ok", line: "شغّال وبيستقبل الرسائل." },
  not_connected: { label: "غير متصل", tone: "idle", line: "لسه مربوطش. اضغط الزر تحت وهنوصّلك." },
  needs_renewal: { label: "الربط محتاج تجديد", tone: "warn", line: "الربط وقف شغله. جدّده عشان الردود توصل للعملاء تاني." },
  pending: { label: "طلبك قيد التنفيذ", tone: "wait", line: "فريقنا شغال على الربط وهنبلغك أول ما يخلص." },
};

/** "قبل ما تبدأ جهّز" — what the office needs in hand, per channel. */
export const PREREQS: Record<ChannelKey, string[]> = {
  whatsapp: [
    "رقم جوال تقدر تستقبل عليه رسالة أو مكالمة تفعيل.",
    "الرقم ده مايكونش شغّال على تطبيق واتساب العادي. لو شغّال، امسح الحساب منه الأول.",
    "حساب فيسبوك بتاعك إنت مدير فيه على صفحة شركتك.",
    "اسم شركتك زي ما هو مكتوب في السجل التجاري.",
  ],
  instagram: [
    "حساب إنستجرام «احترافي» (تجاري) مش حساب شخصي.",
    "الحساب ده مربوط بصفحة فيسبوك بتاعة شركتك.",
    "إنت مدير الصفحة على فيسبوك.",
  ],
  messenger: [
    "صفحة فيسبوك لشركتك.",
    "إنت مدير الصفحة، مش مجرد متابع.",
    "رسائل الصفحة مفتوحة (من إعدادات الصفحة).",
  ],
  telegram: [
    "بوت تيليجرام خاص بشركتك: أنشئه من حساب BotFather الرسمي (أمر /newbot).",
    "رمز البوت اللي بيديهولك BotFather (اتعامل معاه ككلمة سر، ماتبعتوش لحد).",
    "تيليجرام بيشتغل مع المحادثات الخاصة بس، مش المجموعات.",
  ],
  youtube: [...YOUTUBE_COPY.ar.prereqs],
};

export const CHANNEL_INFO: Record<ChannelKey, { label: string; blurb: string }> = {
  whatsapp: { label: "واتساب", blurb: "العملاء يكلموك على رقمك والمساعد يرد عليهم." },
  instagram: { label: "إنستجرام", blurb: "رسائل حسابك على إنستجرام توصل لصندوق الوارد." },
  messenger: { label: "ماسنجر", blurb: "رسائل صفحتك على فيسبوك توصل لصندوق الوارد." },
  telegram: { label: "تيليجرام", blurb: "العملاء يكلموا بوت شركتك على تيليجرام والمساعد يرد عليهم." },
  youtube: { label: YOUTUBE_COPY.ar.label, blurb: YOUTUBE_COPY.ar.blurb },
};

export const COPY = {
  sectionTitle: "ربط القنوات",
  sectionHint: "اربط واتساب وإنستجرام وماسنجر عشان رسائل عملائك توصل هنا ويرد عليها المساعد.",
  prereqTitle: "قبل ما تبدأ جهّز",
  connectWhatsapp: "ربط واتساب",
  connectFacebook: "ربط بفيسبوك",
  connectTelegram: "ربط البوت",
  renewTelegram: "جدّد ربط البوت",
  telegramField: "رمز البوت (من BotFather)",
  telegramConnected: "اتربط البوت وبقى بيستقبل الرسائل.",
  renewWhatsapp: "جدّد ربط واتساب",
  renewFacebook: "جدّد الربط بفيسبوك",
  request: "اطلب الربط",
  requestHelp: "محتاج مساعدة؟ اطلب الربط",
  cancelRequest: "إلغاء الطلب",
  testMessage: "ابعت رسالة تجربة",
  testConnection: "اختبر الربط",
  disconnect: "فصل",
  help: "شرح الربط خطوة بخطوة",
  adminOnly: "الربط وطلب الربط لمدير الحساب فقط.",
  fallbackSoon: "الربط الذاتي هيتاح قريب. اطلب الربط وهنربطه لك.",
  denied: "لغيت الربط. تقدر تحاول تاني أو تطلب الربط وهنساعدك.",
  genericFail: "ماقدرناش نكمل الربط. حاول تاني أو اطلب الربط وهنساعدك.",
  requestSent: "وصلنا طلبك. هنتواصل معاك ونبلغك أول ما الربط يخلص.",
  requestTitle: "اطلب الربط",
  requestIntro: "سيب بياناتك وفريقنا يربط القناة لك ويبلغك.",
  fieldPhone: "رقم نتواصل معاك عليه",
  fieldName: "الاسم اللي يظهر للعملاء",
  fieldTime: "أنسب وقت نتصل فيه",
  fieldNotes: "ملاحظات (اختياري)",
  submit: "إرسال الطلب",
  cancel: "إلغاء",
  times: ["صباحًا (9 – 12)", "ظهرًا (12 – 4)", "مساءً (4 – 9)", "أي وقت"],
  skipHint: "تقدر تتخطّى الخطوة دي وتربط القنوات بعدين من الإعدادات.",
} as const;

export interface CardLike {
  channel: ChannelKey;
  state: CardState;
  self_service: boolean;
}

export interface CardActions {
  connect: "whatsapp" | "facebook" | "telegram" | "youtube" | null;   // the automatic way, when it is available
  request: "primary" | "link" | null;         // "اطلب الربط"
  cancel: boolean;
  test: boolean;
  disconnect: boolean;
}

/** Which buttons a card shows. Pure so the four states × availability can be tested without a browser. */
export function cardActions(card: CardLike, variant: "onboarding" | "settings" = "settings"): CardActions {
  if (card.channel === "youtube") {            // Google sign-in (no staff request, no test button); it can always be disconnected from settings
    const can = card.self_service && card.state !== "connected";
    return { connect: can ? "youtube" : null, request: null, cancel: false, test: false, disconnect: variant === "settings" && card.state !== "pending" && card.state !== "not_connected" };
  }
  if (card.state === "connected") return { connect: null, request: null, cancel: false, test: true, disconnect: variant === "settings" && card.channel !== "whatsapp" };
  if (card.state === "pending") return { connect: null, request: null, cancel: true, test: false, disconnect: false };
  const automatic = card.channel === "telegram" ? "telegram" : card.self_service ? (card.channel === "whatsapp" ? "whatsapp" : "facebook") : null;
  return { connect: automatic, request: automatic ? "link" : "primary", cancel: false, test: false, disconnect: false };
}

export type FacebookResultLike =
  | { status: "success"; page_name: string; instagram_username: string | null }
  | { status: "needs_selection" }
  | { status: "error"; message: string; reason?: "permissions" | "denied" | "other" }
  | { status: "cancelled" };

export type FacebookOutcome =
  | { kind: "success"; message: string }
  | { kind: "pick" }
  | { kind: "fallback"; message: string }   // Meta refused the permissions → offer "اطلب الربط" instead of a dead end
  | { kind: "error"; message: string }
  | { kind: "none" };

const hasArabic = (s: string) => /[؀-ۿ]/.test(s);

/** What a finished Facebook popup means for the card. */
export function facebookOutcome(r: FacebookResultLike): FacebookOutcome {
  if (r.status === "success") return { kind: "success", message: `اتربطت الصفحة «${r.page_name}»${r.instagram_username ? ` وحساب إنستجرام @${r.instagram_username}` : ""}.` };
  if (r.status === "needs_selection") return { kind: "pick" };
  if (r.status === "cancelled") return { kind: "none" };
  if (r.reason === "permissions") return { kind: "fallback", message: COPY.fallbackSoon };
  if (r.reason === "denied") return { kind: "error", message: COPY.denied };
  return { kind: "error", message: r.message && hasArabic(r.message) ? r.message : COPY.genericFail };
}

// ── /help/connect ────────────────────────────────────────────────────────────

export interface HelpGuide { id: ChannelKey; title: string; steps: string[] }

export const HELP_GUIDES: HelpGuide[] = [
  {
    id: "whatsapp", title: "ربط واتساب",
    steps: [
      "افتح «الإعدادات» ← «القنوات والتكاملات» (أو خطوة «اربط قنواتك» وإنت بتجهّز حسابك).",
      "على كارت واتساب اضغط «ربط واتساب».",
      "هتفتح نافذة من ميتا: سجّل دخولك بحساب فيسبوك بتاعك واختار شركتك.",
      "اكتب رقم الجوال وكود التفعيل اللي هيوصلك برسالة أو مكالمة.",
      "ارجع للصفحة وهتلاقي الكارت اتحول لـ «متصل» ومكتوب عليه رقمك.",
      "اضغط «ابعت رسالة تجربة» واكتب رقم جوالك عشان تتأكد إن كل حاجة شغّالة.",
      "لو زر الربط المباشر مش ظاهر، اضغط «اطلب الربط»، سيب بياناتك وهنربطه لك ونبلغك.",
    ],
  },
  {
    id: "instagram", title: "ربط إنستجرام",
    steps: [
      "اتأكد إن حساب إنستجرام «احترافي» ومربوط بصفحة فيسبوك لشركتك (من إعدادات الحساب في إنستجرام).",
      "افتح «الإعدادات» ← «القنوات والتكاملات» واضغط «ربط بفيسبوك» على كارت إنستجرام.",
      "سجّل دخولك واختار الصفحة المربوطة بحسابك ووافق على الصلاحيات المطلوبة.",
      "ارجع للصفحة وهتلاقي الكارت «متصل» وعليه اسم حسابك.",
      "اضغط «اختبر الربط» للتأكد.",
      "لو ظهرت رسالة «الربط الذاتي هيتاح قريب»، اضغط «اطلب الربط» وهنكمّله معاك.",
    ],
  },
  {
    id: "messenger", title: "ربط ماسنجر",
    steps: [
      "اتأكد إنك مدير صفحة فيسبوك شركتك.",
      "افتح «الإعدادات» ← «القنوات والتكاملات» واضغط «ربط بفيسبوك» على كارت ماسنجر.",
      "اختار الصفحة ووافق على الصلاحيات.",
      "هتلاقي الكارت «متصل» وعليه اسم صفحتك.",
      "اضغط «اختبر الربط» للتأكد.",
    ],
  },
];

export const HELP_FAQ: { q: string; a: string }[] = [
  { q: "الكارت بيقول «الربط محتاج تجديد»، أعمل إيه؟", a: "معناها إن ميتا وقّفت الربط (مثلًا اتغيّرت كلمة سر فيسبوك أو اتشالت الصلاحية). اضغط «جدّد الربط» واتبع نفس الخطوات. الرسائل القديمة ماتضيعش." },
  { q: "رقم واتساب مش بيتقبل في الربط، ليه؟", a: "غالبًا الرقم لسه شغّال على تطبيق واتساب العادي أو واتساب للأعمال. امسح الحساب من التطبيق وجرّب تاني." },
  { q: "مش لاقي حساب إنستجرام بتاعي في القائمة.", a: "لازم يكون حساب احترافي ومربوط بصفحة فيسبوك، وإنت مدير الصفحة دي. بعد ما تظبطهم اضغط «ربط بفيسبوك» تاني." },
  { q: "مين اللي يقدر يربط القنوات؟", a: "مدير الحساب بس. أي حد تاني هيشوف حالة القنوات من غير أزرار الربط." },
  { q: "طلبت الربط، هياخد قد إيه؟", a: "بنتواصل معاك في الوقت اللي اخترته، وغالبًا بيخلص في نفس اليوم. هتوصلك رسالة هنا في الإشعارات أول ما يخلص." },
  { q: "هل ممكن أفصل قناة؟", a: "أيوه، من «الإعدادات» ← «القنوات والتكاملات». لو فصلتها هتتوقف الرسائل منها لحد ما تربطها تاني." },
];
