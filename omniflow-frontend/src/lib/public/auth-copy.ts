import type { PublicLocale } from "@/lib/public/site";

/** Copy around the Clerk forms (the form fields and their labels come from Clerk itself). */
export interface AuthCopy { panelTitle: string; panelDesc: string; signIn: { title: string; sub: string }; signUp: { title: string; sub: string }; back: string }

const ar: AuthCopy = {
  panelTitle: "عقارك يبدأ بمحادثة",
  panelDesc: "Swift Home يرد على عملائك في واتساب وإنستغرام وماسنجر، ويجمع بياناتهم، ويسلّمهم لفريقك جاهزين للإغلاق.",
  signIn: { title: "أهلاً بعودتك", sub: "سجّل دخولك لمتابعة محادثات عملائك." },
  signUp: { title: "ابدأ مع Swift Home", sub: "أنشئ حساب مكتبك العقاري في أقل من دقيقتين." },
  back: "العودة للرئيسية",
};
const en: AuthCopy = {
  panelTitle: "Your property starts with a conversation",
  panelDesc: "Swift Home answers your customers on WhatsApp, Instagram and Messenger, collects their details and hands them to your team ready to close.",
  signIn: { title: "Welcome back", sub: "Sign in to follow your customers' conversations." },
  signUp: { title: "Get started with Swift Home", sub: "Create your real-estate office account in under two minutes." },
  back: "Back to home",
};
export const authCopy = (l: PublicLocale): AuthCopy => (l === "ar" ? ar : en);
