/**
 * lib/extraChannelsCopy.ts — the cards for the channels that stay hidden until the owner switches them on (TikTok, X, SMS), in plain Arabic and English.
 * No imports on purpose (unit-tested alone; a test scans it for words an office must never see).
 */

export type ExtraKey = "tiktok" | "x" | "sms";
export const EXTRA_KEYS: ExtraKey[] = ["tiktok", "x", "sms"];
export const isExtra = (k: string): k is ExtraKey => (EXTRA_KEYS as string[]).includes(k);

type Lang = "ar" | "en";
interface Copy {
  label: string; blurb: string; prereqs: string[]; connect: string; renew: string; disconnect: string; confirmDisconnect: string;
  states: { connected: string; not_connected: string; needs_renewal: string; pending: string };
  outcomes: Record<string, string>;
}
const outcomes = (what: Record<Lang, string>): Record<Lang, Record<string, string>> => ({
  ar: { connected: `تم ربط ${what.ar}.`, denied: "لم تكتمل الموافقة. يمكنك المحاولة مرة أخرى.", error_state: "انتهت صلاحية رابط الربط. ابدأ من جديد.", error_account_taken: "هذا الحساب مربوط بمكتب آخر.", other: "تعذّر إكمال الربط. حاول مرة أخرى." },
  en: { connected: `${what.en} connected.`, denied: "Approval was not completed. You can try again.", error_state: "The connection link expired. Please start again.", error_account_taken: "This account is connected to another office.", other: "We could not finish connecting. Please try again." },
});
const oc = {
  tiktok: outcomes({ ar: "حساب تيك توك", en: "TikTok account" }),
  x: outcomes({ ar: "حساب X", en: "X account" }),
  sms: outcomes({ ar: "الرسائل القصيرة", en: "SMS" }),
};

export const EXTRA_COPY: Record<ExtraKey, Record<Lang, Copy>> = {
  tiktok: {
    ar: {
      label: "تيك توك", blurb: "العملاء يراسلونك على حساب شركتك في تيك توك والمساعد يردّ عليهم.",
      prereqs: ["حساب تيك توك للأعمال خاص بشركتك.", "الحساب يسمح باستقبال الرسائل من الجميع.", "تيك توك يسمح بالرد فقط بعد أن يراسلك العميل أولًا."],
      connect: "ربط حساب تيك توك", renew: "جدّد ربط تيك توك", disconnect: "فصل الحساب", confirmDisconnect: "فصل حساب تيك توك؟ سيتوقف الرد على الرسائل وسنحذف إذن الوصول المحفوظ.",
      states: { connected: "شغّال: المساعد يردّ على رسائل حسابك.", not_connected: "غير مربوط بعد. اضغط الزر وسجّل الدخول بحساب الشركة.", needs_renewal: "انتهت صلاحية الربط أو أُلغي. جدّده ليعود الرد.", pending: "جارٍ الربط…" },
      outcomes: oc.tiktok.ar,
    },
    en: {
      label: "TikTok", blurb: "Customers message your company's TikTok account and the assistant replies.",
      prereqs: ["A TikTok business account for your company.", "The account allows messages from everyone.", "TikTok only lets you reply after the customer has written first."],
      connect: "Connect TikTok account", renew: "Renew TikTok connection", disconnect: "Disconnect account", confirmDisconnect: "Disconnect TikTok? Replies will stop and the saved access will be deleted.",
      states: { connected: "Active: the assistant replies to your account's messages.", not_connected: "Not connected yet. Press the button and sign in with the company account.", needs_renewal: "The connection expired or was removed. Renew it so replies resume.", pending: "Connecting…" },
      outcomes: oc.tiktok.en,
    },
  },
  x: {
    ar: {
      label: "منصة X", blurb: "المساعد يردّ على الرسائل الخاصة لحساب شركتك في منصة X ضمن سقف تكلفة شهري تحدده أنت.",
      prereqs: ["حساب X خاص بشركتك.", "الرسائل الخاصة مفتوحة لحسابك.", "كل رسالة تُقرأ أو تُرسل لها تكلفة عند X؛ حدّد سقفًا شهريًا ولن يتجاوزه النظام."],
      connect: "ربط حساب X", renew: "جدّد ربط X", disconnect: "فصل الحساب", confirmDisconnect: "فصل حساب X؟ سيتوقف الرد وسنحذف إذن الوصول المحفوظ.",
      states: { connected: "شغّال: المساعد يردّ ضمن السقف الشهري.", not_connected: "غير مربوط بعد. اضغط الزر وسجّل الدخول بحساب الشركة.", needs_renewal: "انتهت صلاحية الربط أو أُلغي. جدّده ليعود الرد.", pending: "جارٍ الربط…" },
      outcomes: oc.x.ar,
    },
    en: {
      label: "X", blurb: "The assistant replies to your company account's direct messages on X, within a monthly cost cap you set.",
      prereqs: ["An X account for your company.", "Direct messages are open on your account.", "X charges for every message read or sent; set a monthly cap and the system will never go over it."],
      connect: "Connect X account", renew: "Renew X connection", disconnect: "Disconnect account", confirmDisconnect: "Disconnect X? Replies will stop and the saved access will be deleted.",
      states: { connected: "Active: the assistant replies within the monthly cap.", not_connected: "Not connected yet. Press the button and sign in with the company account.", needs_renewal: "The connection expired or was removed. Renew it so replies resume.", pending: "Connecting…" },
      outcomes: oc.x.en,
    },
  },
  sms: {
    ar: {
      label: "الرسائل القصيرة", blurb: "المساعد يرسل ويستقبل رسائل نصية قصيرة على رقم شركتك ضمن سقف تكلفة شهري تحدده أنت.",
      prereqs: ["حساب لدى مزوّد الرسائل القصيرة (رقم الحساب والرمز السري من لوحته).", "اسم المرسل (اختياري) يحتاج تسجيلًا مسبقًا في السعودية ويستغرق نحو أسبوعين.", "كل رسالة لها تكلفة؛ حدّد سقفًا شهريًا ولن يتجاوزه النظام."],
      connect: "ربط الرسائل القصيرة", renew: "جدّد الربط", disconnect: "فصل الخدمة", confirmDisconnect: "فصل الرسائل القصيرة؟ سيتوقف الإرسال وسنحذف البيانات المحفوظة.",
      states: { connected: "شغّال: المساعد يرسل ويستقبل ضمن السقف الشهري.", not_connected: "غير مربوط بعد. أدخل بيانات حسابك لدى المزوّد.", needs_renewal: "المزوّد رفض البيانات المحفوظة. أدخلها من جديد.", pending: "جارٍ الربط…" },
      outcomes: oc.sms.ar,
    },
    en: {
      label: "SMS", blurb: "The assistant sends and receives text messages on your company number, within a monthly cost cap you set.",
      prereqs: ["An account with the SMS provider (account number and secret code from its dashboard).", "A sender name (optional) must be registered in advance in Saudi Arabia and takes about two weeks.", "Every message costs money; set a monthly cap and the system will never go over it."],
      connect: "Connect SMS", renew: "Renew connection", disconnect: "Disconnect service", confirmDisconnect: "Disconnect SMS? Sending will stop and the saved details will be deleted.",
      states: { connected: "Active: the assistant sends and receives within the monthly cap.", not_connected: "Not connected yet. Enter your provider account details.", needs_renewal: "The provider refused the saved details. Enter them again.", pending: "Connecting…" },
      outcomes: oc.sms.en,
    },
  },
};

export const EXTRA_UI = {
  ar: { connected: "متصل", not_connected: "غير متصل", needs_renewal: "يحتاج تجديد", pending: "جارٍ الربط", prereqTitle: "قبل ما تبدأ جهّز", adminOnly: "الربط لمدير الحساب فقط.", capLabel: "سقف التكلفة الشهري (ريال)", capSave: "حفظ السقف", capSaved: "تم حفظ السقف.", capUsed: "المستهلك هذا الشهر", sid: "رقم الحساب لدى المزوّد", secret: "الرمز السري", sender: "اسم المرسل (اختياري)", save: "حفظ وربط", webhook: "الصق هذا الرابط في إعدادات مزوّدك كعنوان الرسائل الواردة (Webhook):", senderEmpty: "اسم المرسل فارغ: لن يُرسل المساعد أي رسالة حتى تضيفه.", senderSave: "حفظ الاسم" },
  en: { connected: "Connected", not_connected: "Not connected", needs_renewal: "Needs renewal", pending: "Connecting", prereqTitle: "Before you start", adminOnly: "Only the account admin can connect.", capLabel: "Monthly cost cap (SAR)", capSave: "Save cap", capSaved: "Cap saved.", capUsed: "Used this month", sid: "Account number at the provider", secret: "Secret code", sender: "Sender name (optional)", save: "Save and connect", webhook: "Paste this link in your provider settings as the incoming-message address (webhook):", senderEmpty: "The sender name is empty: the assistant will not send anything until you add it.", senderSave: "Save name" },  // pragma: allowlist secret (UI label, not a secret)
} as const;

export function extraOutcome(kind: ExtraKey, code: string | null, lang: Lang): { ok: boolean; text: string } | null {
  if (!code) return null;
  const o = EXTRA_COPY[kind][lang].outcomes;
  return { ok: code === "connected", text: o[code] ?? o.other };
}
