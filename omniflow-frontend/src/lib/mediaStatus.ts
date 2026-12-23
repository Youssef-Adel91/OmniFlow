/** Pure helpers behind the "Voice notes & images" settings card: why a feature is off (Arabic + English), and the usage bar. */
import type { MediaReason } from "@/lib/api/settings";

export type Lang = "ar" | "en";
export type MediaKind = "voice" | "image";

const TEXT: Record<MediaReason, Record<MediaKind, Record<Lang, string>>> = {
  ok: {
    voice: { ar: "يعمل: تُحوَّل الرسائل الصوتية إلى نص ويردّ المساعد عليها كأنها مكتوبة.", en: "On: voice notes are turned into text and answered like typed messages." },
    image: { ar: "يعمل: يكتب المساعد وصفًا قصيرًا للصورة ويستخدمه كسياق (لا يتعرّف على الأشخاص).", en: "On: the assistant writes a short description of the image as context (it never identifies people)." },
  },
  flag_off: {
    voice: { ar: "غير مفعّل من إدارة المنصة. يردّ المساعد حاليًا بطلب كتابة الطلب نصًا.", en: "Not switched on by the platform owner. The assistant currently asks the customer to type." },
    image: { ar: "غير مفعّل من إدارة المنصة. يشكر المساعد العميل على الصورة ويسأله عمّا يحتاج.", en: "Not switched on by the platform owner. The assistant thanks the customer for the picture and asks what they need." },
  },
  no_key: {
    voice: { ar: "لا يوجد مفتاح خدمة تحويل الصوت إلى نص على الخادم. يردّ المساعد بطلب الكتابة.", en: "No speech-to-text key is configured on the server. The assistant asks the customer to type." },
    image: { ar: "لا يوجد مفتاح خدمة فهم الصور على الخادم. يشكر المساعد العميل ويسأله عمّا يحتاج.", en: "No image-understanding key is configured on the server. The assistant asks what the customer needs." },
  },
  no_model: {
    voice: { ar: "نموذج الصوت غير مضبوط على الخادم.", en: "No speech model is configured on the server." },
    image: { ar: "نموذج فهم الصور غير مضبوط على الخادم، فتُستقبل الصور دون قراءتها.", en: "No vision model is configured on the server, so images are received but not read." },
  },
  office_off: {
    voice: { ar: "أوقفتَه من إعدادات شركتك.", en: "You turned it off in your office settings." },
    image: { ar: "أوقفتَه من إعدادات شركتك.", en: "You turned it off in your office settings." },
  },
};

export function mediaReasonText(reason: MediaReason, kind: MediaKind, lang: Lang): string {
  return (TEXT[reason] ?? TEXT.no_key)[kind][lang];
}

/** 0..100 for the progress bar; a cap of 0 means "switched off" (shown full). */
export function usagePercent(used: number, cap: number): number {
  if (cap <= 0) return 100;
  return Math.max(0, Math.min(100, Math.round((used / cap) * 100)));
}
