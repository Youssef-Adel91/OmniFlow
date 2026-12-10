/** Extra copy for the redesigned landing page. The chat and property card are labelled illustrations, not real customers or listings. */
import type { PublicLocale } from "@/lib/public/site";

export interface LandingCopy {
  chat: { name: string; online: string; example: string; msgs: { from: "customer" | "bot"; text: string }[] };
  channels: { label: string; items: string[] };
  showcase: { eyebrow: string; title: string; desc: string; bullets: string[]; cardLabel: string; cardTitle: string; cardMeta: string };
  featuresEyebrow: string; howEyebrow: string; faqEyebrow: string;
}

const ar: LandingCopy = {
  chat: {
    name: "المساعد الذكي", online: "متصل الآن", example: "مثال توضيحي للمحادثة",
    msgs: [
      { from: "customer", text: "السلام عليكم، عندكم شقق للإيجار في الرياض؟ وكيف أحجز معاينة؟" },
      { from: "bot", text: "وعليكم السلام ورحمة الله. نعم، أخبرني بالحي وميزانيتك التقريبية وأقترح لك الأنسب من عقاراتنا." },
      { from: "customer", text: "حي الملقا، وميزانيتي متوسطة." },
      { from: "bot", text: "تمام، سجّلت طلبك وسيتواصل معك أحد مستشارينا لتأكيد موعد المعاينة." },
    ],
  },
  channels: { label: "يعمل مع القنوات التي يستخدمها عملاؤك كل يوم", items: ["واتساب للأعمال", "إنستجرام", "ماسنجر", "تعليقات الصفحات"] },
  showcase: {
    eyebrow: "عقاراتك داخل المحادثة", title: "يعرض عقاراتك للعميل كما يعرضها مستشارك",
    desc: "أضف عقاراتك مرة واحدة بصورها ومواصفاتها، وسيقترح المساعد الأنسب منها لكل عميل بحسب سؤاله وميزانيته.",
    bullets: ["عرض الصور والمواصفات داخل المحادثة", "اقتراح العقار المناسب حسب طلب العميل", "تسليم المحادثة لفريقك عند الحاجة"],
    cardLabel: "مثال على عقار", cardTitle: "عقار من قائمتك", cardMeta: "الصور والمواصفات من بياناتك",
  },
  featuresEyebrow: "المزايا", howEyebrow: "كيف يعمل", faqEyebrow: "الأسئلة الشائعة",
};

const en: LandingCopy = {
  chat: {
    name: "AI assistant", online: "Online now", example: "Illustrative conversation",
    msgs: [
      { from: "customer", text: "Hi, do you have apartments for rent in Riyadh? How do I book a viewing?" },
      { from: "bot", text: "Hello! Yes — tell me the district and your rough budget and I'll suggest the best match from our listings." },
      { from: "customer", text: "Al Malqa, mid-range budget." },
      { from: "bot", text: "Done, I've noted your request and one of our advisors will contact you to confirm the viewing." },
    ],
  },
  channels: { label: "Works with the channels your customers use every day", items: ["WhatsApp Business", "Instagram", "Messenger", "Page comments"] },
  showcase: {
    eyebrow: "Your listings in the chat", title: "Shows your properties the way your advisor would",
    desc: "Add your listings once with photos and specs, and the assistant suggests the best fit for each customer based on their question and budget.",
    bullets: ["Photos and specs inside the conversation", "Suggests the right property for each request", "Hands the chat to your team when needed"],
    cardLabel: "Property example", cardTitle: "A listing from your catalogue", cardMeta: "Photos and specs come from your data",
  },
  featuresEyebrow: "Features", howEyebrow: "How it works", faqEyebrow: "FAQ",
};

export const landingCopy = (l: PublicLocale): LandingCopy => (l === "ar" ? ar : en);
