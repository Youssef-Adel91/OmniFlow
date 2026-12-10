"use client";

import React, { useState, useEffect } from "react";
import { useRouter, useParams } from "next/navigation";
import {
  ShieldCheck,
  Calendar,
  ArrowLeft,
  Loader2,
  CheckCircle2,
  X,
  Zap,
  Building2,
  PlugZap,
} from "lucide-react";
// Auth is fully handled by Clerk: `apiClient` attaches the Clerk bearer token
// automatically, and `clerkMiddleware` protects this route. There is no local
// token/cookie to write here anymore (the old `_writeAuthCookie` helper and the
// legacy tenantStore auth thunks were removed in the Sprint 14 unification).
import { apiClient } from "@/lib/api/client";
import ConnectChannels from "@/components/channels/ConnectChannels";
import { COPY } from "@/lib/channelsCopy";

// ── Simple in-page Toast ─────────────────────────────────────────────────────
type ToastType = "success" | "error";

interface Toast {
  id: number;
  type: ToastType;
  message: string;
}

let _toastId = 0;

function ToastContainer({
  toasts,
  onRemove,
}: {
  toasts: Toast[];
  onRemove: (id: number) => void;
}) {
  return (
    <div className="fixed top-6 left-1/2 -translate-x-1/2 z-[9999] flex flex-col gap-3 items-center w-full max-w-md px-4">
      {toasts.map((t) => (
        <div
          key={t.id}
          className={`w-full flex items-start gap-3 px-5 py-4 rounded-xl shadow-2xl border text-sm font-medium animate-in fade-in slide-in-from-top-4 duration-300 ${
            t.type === "success"
              ? "bg-green-900/90 border-green-500/40 text-green-100"
              : "bg-red-900/90 border-red-500/40 text-red-100"
          }`}
          dir="rtl"
        >
          {t.type === "success" ? (
            <CheckCircle2 className="w-5 h-5 text-success shrink-0 mt-0.5" />
          ) : (
            <X className="w-5 h-5 text-danger shrink-0 mt-0.5" />
          )}
          <span className="flex-1">{t.message}</span>
          <button
            onClick={() => onRemove(t.id)}
            className="opacity-60 hover:opacity-100 transition-opacity"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      ))}
    </div>
  );
}

// Real-time "N / limit" counter so a business owner sees they're near the
// backend's max length before submitting, instead of a bare 422 after
// writing a full answer. Turns red past the limit rather than blocking
// typing outright (paste/IME input shouldn't get silently truncated).
function CharCounter({ value, limit }: { value: string; limit: number }) {
  const over = value.length > limit;
  return (
    <span className={`text-xs ${over ? "text-danger" : "text-ink-600"}`}>
      {value.length.toLocaleString("ar")} / {limit.toLocaleString("ar")}
    </span>
  );
}

// ── Main Page ────────────────────────────────────────────────────────────────

export default function OnboardingPage() {
  const params = useParams<{ locale: string }>();
  const router = useRouter();

  const [isLoadingSelfService, setIsLoadingSelfService] = useState(false);
  const [isLoadingWhiteGlove, setIsLoadingWhiteGlove] = useState(false);
  const [showWhiteGloveSuccess, setShowWhiteGloveSuccess] = useState(false);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [anyChannelConnected, setAnyChannelConnected] = useState(false);
  // "Tell us about your business" — previously missing from onboarding
  // entirely; this is what actually feeds the AI's company-knowledge block
  // (see IMPLEMENTATION_STATUS.md). Shared by both onboarding paths below.
  const [businessProfile, setBusinessProfile] = useState({
    businessName: "",
    businessCategory: "",
    aboutText: "",
    productsText: "", // comma-separated, split into a list on submit
    detailedInstructions: "",
    // Distinct from detailedInstructions: that field feeds the AI's
    // company-FACTS block (policies/FAQs, capped inside a shared 2500-char
    // knowledge block). This feeds Tenant.custom_ai_instructions — a
    // separate, uncapped column composed together with the base persona
    // (ai_system_prompt) in company_context.get_tenant_persona() — see
    // tenants.py's update_tenant_onboarding.
    aiInstructions: "",
  });
  // Backend hard limits (schemas.py TenantOnboardingUpdate) — mirrored here
  // so a business owner sees they're near/over a limit before submitting,
  // instead of typing a full answer and getting an opaque 422 on save.
  const FIELD_LIMITS = {
    aboutText: 2000,
    detailedInstructions: 4000,
    aiInstructions: 4000,
  } as const;
  const [knowledgeFiles, setKnowledgeFiles] = useState<File[]>([]);
  const [isUploadingFiles, setIsUploadingFiles] = useState(false);
  const businessNameValid = businessProfile.businessName.trim().length >= 2;

  // Returns an Arabic label naming the first field over its backend limit,
  // or null if everything fits — used to block submission with one clear
  // toast instead of the raw Pydantic 422 the API would otherwise return.
  const FIELD_LABELS: Record<keyof typeof FIELD_LIMITS, string> = {
    aboutText: "نبذة عن الشركة",
    detailedInstructions: "سياسات الشركة والأسئلة الشائعة",
    aiInstructions: "تعليمات سلوك المساعد الذكي",
  };
  const overLimitFieldLabel = (): string | null => {
    for (const key of Object.keys(FIELD_LIMITS) as (keyof typeof FIELD_LIMITS)[]) {
      if (businessProfile[key].length > FIELD_LIMITS[key]) {
        return FIELD_LABELS[key];
      }
    }
    return null;
  };

  const businessProfilePayload = () => {
    const products = businessProfile.productsText
      .split(",")
      .map((p) => p.trim())
      .filter(Boolean);
    return {
      business_name: businessProfile.businessName.trim(),
      business_category: businessProfile.businessCategory.trim() || undefined,
      about_text: businessProfile.aboutText.trim() || undefined,
      products: products.length ? products : undefined,
      detailed_instructions: businessProfile.detailedInstructions.trim() || undefined,
      ai_instructions: businessProfile.aiInstructions.trim() || undefined,
    };
  };

  // Uploads whatever files were attached in the business-profile section to
  // the real Knowledge Base pipeline (S3 -> Celery -> chunk/embed -> Qdrant)
  // — the same one the dashboard's separate Knowledge screen uses. Best
  // effort: a failed file doesn't block finishing onboarding, since the
  // WhatsApp link (the other half of this form) already succeeded by the
  // time this runs.
  const uploadKnowledgeFiles = async () => {
    if (knowledgeFiles.length === 0) return;
    setIsUploadingFiles(true);
    const { uploadKnowledgeDocument } = await import("@/lib/api/knowledge");
    let failed = 0;
    for (const file of knowledgeFiles) {
      try {
        await uploadKnowledgeDocument(file);
      } catch {
        failed += 1;
      }
    }
    setIsUploadingFiles(false);
    if (failed > 0) {
      addToast("error", `فشل رفع ${failed} من ${knowledgeFiles.length} ملف. يمكنك إعادة المحاولة من صفحة قاعدة المعرفة.`);
    } else {
      addToast("success", `تم رفع ${knowledgeFiles.length} ملف بنجاح إلى قاعدة المعرفة.`);
    }
  };
  // Auto-dismiss toasts after 5 s
  useEffect(() => {
    if (toasts.length === 0) return;
    const timer = setTimeout(() => {
      setToasts((prev) => prev.slice(1));
    }, 5000);
    return () => clearTimeout(timer);
  }, [toasts]);

  const addToast = (type: ToastType, message: string) => {
    const id = ++_toastId;
    setToasts((prev) => [...prev, { id, type, message }]);
  };

  const removeToast = (id: number) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  };

  // ── Finish (channels are optional: connected above, or skipped and done later from Settings) ──
  const handleSelfServiceSubmit = async () => {
    if (!businessNameValid) {
      addToast("error", "من فضلك أدخل اسم الشركة أولاً (في القسم أعلاه).");
      return;
    }
    const overLimit = overLimitFieldLabel();
    if (overLimit) {
      addToast("error", `حقل "${overLimit}" يتجاوز الحد الأقصى المسموح — يرجى تقليل النص.`);
      return;
    }
    setIsLoadingSelfService(true);

    try {
      await apiClient.patch("/tenants/onboarding", {
        option: "self_service",
        ...businessProfilePayload(),
      });
      await uploadKnowledgeFiles();

      addToast("success", "تمام، حسابك جاهز. هننقلك للوحة التحكم...");

      // Bulletproof redirect: try Next.js router first, then hard-navigate as fallback
      setTimeout(() => {
        router.push(`/${params.locale}/inbox`);
        // Fallback in case Next.js routing is cached/stuck during the demo
        if (typeof window !== "undefined") {
          window.location.href = `/${params.locale}/inbox`;
        }
      }, 1500);
    } catch (err: any) {
      const detail =
        err.response?.data?.detail || "ماقدرناش نكمل. حاول تاني.";
      addToast("error", typeof detail === "string" ? detail : JSON.stringify(detail));
    } finally {
      setIsLoadingSelfService(false);
    }
  };

  // ── White-Glove Submit ─────────────────────────────────────────────────────
  const handleWhiteGloveSubmit = async () => {
    if (!businessNameValid) {
      addToast("error", "من فضلك أدخل اسم الشركة أولاً (في القسم أعلاه).");
      return;
    }
    const overLimit = overLimitFieldLabel();
    if (overLimit) {
      addToast("error", `حقل "${overLimit}" يتجاوز الحد الأقصى المسموح — يرجى تقليل النص.`);
      return;
    }
    setIsLoadingWhiteGlove(true);

    try {
      await apiClient.patch("/tenants/onboarding", {
        option: "white_glove",
        ...businessProfilePayload(),
      });
      await uploadKnowledgeFiles();

      // Show full-screen success state instead of navigating immediately
      setShowWhiteGloveSuccess(true);
    } catch (err: any) {
      const detail =
        err.response?.data?.detail ||
        "فشل تسجيل الطلب. يرجى المحاولة مجدداً.";
      addToast("error", typeof detail === "string" ? detail : JSON.stringify(detail));
    } finally {
      setIsLoadingWhiteGlove(false);
    }
  };

  // ── White-Glove Success Screen ─────────────────────────────────────────────
  if (showWhiteGloveSuccess) {
    return (
      <>
        <ToastContainer toasts={toasts} onRemove={removeToast} />
        <div
          className="min-h-screen bg-cream-100 flex flex-col items-center justify-center p-6 text-center"
          dir="rtl"
        >
          <div className="bg-white border border-cream-300 p-12 rounded-[28px] max-w-lg shadow-card-lg relative overflow-hidden">
            {/* Glow */}
            <div className="absolute inset-0 bg-gradient-to-br from-gold-300/20 via-transparent to-transparent pointer-events-none" />

            <div className="relative z-10">
              <div className="w-20 h-20 rounded-full bg-gold-500/10 border border-gold-500/30 flex items-center justify-center mx-auto mb-6">
                <CheckCircle2 className="w-10 h-10 text-gold-600" />
              </div>

              <h2 className="text-3xl font-bold text-navy-900 mb-3">
                تم تسجيل طلبك بنجاح!
              </h2>
              <p className="text-ink-600 text-base leading-relaxed mb-2">
                سيتواصل معك أحد خبرائنا قريباً لإتمام عملية الربط الشامل.
              </p>
              <p className="text-gold-600/80 text-sm mb-8">
                تم إضافتك إلى قائمة الأولويات VIP — متوسط وقت الاستجابة أقل من 24 ساعة.
              </p>

              <button
                onClick={() => router.push(`/${params.locale}/inbox`)}
                className="w-full bg-gold-500 text-navy-900 py-4 rounded-xl font-bold text-lg hover:bg-gold-400 transition-all hover:shadow-lg hover:shadow-gold-500/20 flex items-center justify-center gap-2"
              >
                <Zap className="w-5 h-5" />
                الذهاب إلى لوحة التحكم
              </button>
            </div>
          </div>
        </div>
      </>
    );
  }

  // ── Main Onboarding Screen ─────────────────────────────────────────────────
  return (
    <>
      <ToastContainer toasts={toasts} onRemove={removeToast} />

      <div className="min-h-screen bg-cream-100 text-navy-900" dir="rtl">
        {/* ── Business Profile (shared by both paths below) ────────────────── */}
        <div className="max-w-3xl mx-auto px-6 pt-10 pb-2 md:pt-14">
          <div className="bg-white border border-cream-300 rounded-[28px] p-6 md:p-8">
            <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-gold-500/10 border border-gold-500/20 text-gold-600 text-sm mb-4">
              <Building2 className="w-4 h-4" />
              <span>عن شركتك</span>
            </div>
            <p className="text-ink-600 text-sm mb-5">
              هذه المعلومات هي ما يعتمد عليه المساعد الذكي في الرد على عملائك — عبّئها هنا قبل ربط واتساب.
            </p>
            <div className="grid md:grid-cols-2 gap-4">
              <div>
                <label className="block text-sm font-medium text-ink-600 mb-2">
                  اسم الشركة <span className="text-gold-600">*</span>
                </label>
                <input
                  type="text"
                  required
                  value={businessProfile.businessName}
                  onChange={(e) =>
                    setBusinessProfile({ ...businessProfile, businessName: e.target.value })
                  }
                  placeholder="مثال: نعيم"
                  className="w-full bg-white border border-cream-300 rounded-xl py-3.5 px-4 text-navy-900 placeholder-ink-400 focus:outline-none focus:ring-2 focus:ring-gold-500 focus:border-transparent transition-all"
                />
              </div>
              <div>
                <label className="block text-sm font-medium text-ink-600 mb-2">
                  التصنيف / المجال
                </label>
                <input
                  type="text"
                  value={businessProfile.businessCategory}
                  onChange={(e) =>
                    setBusinessProfile({ ...businessProfile, businessCategory: e.target.value })
                  }
                  placeholder="مثال: أجهزة مساج احترافية"
                  className="w-full bg-white border border-cream-300 rounded-xl py-3.5 px-4 text-navy-900 placeholder-ink-400 focus:outline-none focus:ring-2 focus:ring-gold-500 focus:border-transparent transition-all"
                />
              </div>
            </div>
            <div className="mt-4">
              <div className="flex items-center justify-between mb-2">
                <label className="block text-sm font-medium text-ink-600">
                  نبذة عن الشركة
                </label>
                <CharCounter value={businessProfile.aboutText} limit={FIELD_LIMITS.aboutText} />
              </div>
              <textarea
                value={businessProfile.aboutText}
                onChange={(e) =>
                  setBusinessProfile({ ...businessProfile, aboutText: e.target.value })
                }
                rows={4}
                placeholder="اكتب قصة علامتك التجارية بإيجاز... مثال: متجر متخصص في أجهزة المساج المنزلي منذ 2019، نستهدف العملاء الباحثين عن حلول علاج طبيعي بالمنزل."
                className="w-full bg-white border border-cream-300 rounded-xl py-3.5 px-4 text-navy-900 placeholder-ink-400 focus:outline-none focus:ring-2 focus:ring-gold-500 focus:border-transparent transition-all resize-none"
              />
            </div>
            <div className="mt-4">
              <label className="block text-sm font-medium text-ink-600 mb-2">
                المنتجات (افصل بينها بفاصلة)
              </label>
              <input
                type="text"
                value={businessProfile.productsText}
                onChange={(e) =>
                  setBusinessProfile({ ...businessProfile, productsText: e.target.value })
                }
                placeholder="مثال: أجهزة مساج القدم، أجهزة مساج الركبة"
                className="w-full bg-white border border-cream-300 rounded-xl py-3.5 px-4 text-navy-900 placeholder-ink-400 focus:outline-none focus:ring-2 focus:ring-gold-500 focus:border-transparent transition-all"
              />
            </div>
            <div className="mt-4">
              <div className="flex items-center justify-between mb-2">
                <label className="block text-sm font-medium text-ink-600">
                  سياسات الشركة والأسئلة الشائعة{" "}
                  <span className="text-ink-600 font-normal">(معلومات حقيقية عن عملك)</span>
                </label>
                <CharCounter
                  value={businessProfile.detailedInstructions}
                  limit={FIELD_LIMITS.detailedInstructions}
                />
              </div>
              <textarea
                value={businessProfile.detailedInstructions}
                onChange={(e) =>
                  setBusinessProfile({ ...businessProfile, detailedInstructions: e.target.value })
                }
                rows={4}
                placeholder="مثال: سياسة الاستبدال والاسترجاع خلال 14 يوم، مواعيد الشحن (2-5 أيام عمل)، أسعار المنتجات، كيفية الرد على استفسارات الضمان..."
                className="w-full bg-white border border-cream-300 rounded-xl py-3.5 px-4 text-navy-900 placeholder-ink-400 focus:outline-none focus:ring-2 focus:ring-gold-500 focus:border-transparent transition-all resize-none"
              />
              <p className="text-xs text-ink-600 mt-1.5">
                هذه المعلومات "الحقائق" — ما هو صحيح عن شركتك. لتحديد كيف يتحدث المساعد ويتعامل مع العملاء، استخدم الحقل التالي.
              </p>
            </div>
            <div className="mt-4">
              <div className="flex items-center justify-between mb-2">
                <label className="block text-sm font-medium text-ink-600">
                  تعليمات خاصة لسلوك المساعد الذكي مع العملاء{" "}
                  <span className="text-ink-600 font-normal">(اختياري)</span>
                </label>
                <CharCounter
                  value={businessProfile.aiInstructions}
                  limit={FIELD_LIMITS.aiInstructions}
                />
              </div>
              <textarea
                value={businessProfile.aiInstructions}
                onChange={(e) =>
                  setBusinessProfile({ ...businessProfile, aiInstructions: e.target.value })
                }
                rows={4}
                placeholder={
                  "مثال: تحدث بأسلوب ودود وغير رسمي مع لهجة سعودية خفيفة. إذا اعترض العميل على السعر، اذكر أن هناك خصم 10% عند الشراء من موقعنا وضمان استرجاع 30 يوم. اسأل دائماً إذا كان العميل يريد إتمام الطلب الآن قبل إنهاء المحادثة. لا تناقش أسعار المنافسين."
                }
                className="w-full bg-white border border-cream-300 rounded-xl py-3.5 px-4 text-navy-900 placeholder-ink-400 focus:outline-none focus:ring-2 focus:ring-gold-500 focus:border-transparent transition-all resize-none"
              />
              <p className="text-xs text-ink-600 mt-1.5">
                نغمة الحديث، كيفية التعامل مع تردد العميل أو اعتراضه على السعر، وكيفية توجيه المحادثة لإتمام عملية الشراء. هذا يغيّر فعلياً طريقة رد المساعد الذكي على عملائك — يمكنك تعديله في أي وقت من الإعدادات لاحقاً.
              </p>
            </div>
            <div className="mt-4">
              <label className="block text-sm font-medium text-ink-600 mb-2">
                ملفات إضافية (كتالوج، قائمة أسعار، أسئلة شائعة — PDF/DOCX/TXT/CSV، حتى 20 ميجا لكل ملف)
              </label>
              <input
                type="file"
                multiple
                accept=".pdf,.docx,.txt,.csv"
                onChange={(e) => setKnowledgeFiles(Array.from(e.target.files || []))}
                className="w-full bg-white border border-cream-300 rounded-xl py-3.5 px-4 text-ink-600 file:mr-4 file:py-2 file:px-4 file:rounded-lg file:border-0 file:bg-gold-300/30 file:text-gold-600 file:cursor-pointer hover:file:bg-gold-500/20"
              />
              {knowledgeFiles.length > 0 && (
                <p className="text-xs text-ink-600 mt-2">
                  {knowledgeFiles.length} ملف جاهز للرفع — سيُرفع تلقائيًا بعد إتمام الربط، ويُعالج من قاعدة المعرفة (استخراج → تقسيم → فهرسة).
                </p>
              )}
              {isUploadingFiles && (
                <p className="text-xs text-gold-600 mt-2 flex items-center gap-2">
                  <Loader2 className="w-3 h-3 animate-spin" /> جاري رفع الملفات...
                </p>
              )}
            </div>
          </div>
        </div>

        {/* ── اربط قنواتك (skippable) ───────────────────────────────────────── */}
        <div className="max-w-5xl mx-auto px-6 py-8 space-y-6">
          {/* dark card: <ConnectChannels> is still the dark-theme component (restyled with the dashboard in PR 3/4) */}
          <div className="bg-navy-800 border border-navy-700 text-white rounded-[28px] p-6 md:p-8 space-y-5" data-testid="onboarding-channels">
            <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-gold-500/10 border border-gold-500/30 text-gold-400 text-sm">
              <PlugZap className="w-4 h-4" aria-hidden />
              <span>اربط قنواتك</span>
            </div>
            <p className="text-white/80 text-sm">{COPY.sectionHint} {COPY.skipHint}</p>
            <ConnectChannels locale={params.locale} variant="onboarding" onChange={(o) => setAnyChannelConnected(o.any_connected)} />
          </div>

          <div className="flex flex-col sm:flex-row gap-3">
            <button
              type="button"
              onClick={handleSelfServiceSubmit}
              disabled={isLoadingSelfService}
              className="flex-1 bg-gold-500 text-navy-900 py-4 rounded-xl font-bold text-lg hover:bg-gold-400 transition-all flex items-center justify-center gap-2 disabled:opacity-60 disabled:cursor-not-allowed"
            >
              {isLoadingSelfService ? <Loader2 className="w-5 h-5 animate-spin" aria-hidden /> : <Zap className="w-5 h-5" aria-hidden />}
              <span>{anyChannelConnected ? "كمّل للوحة التحكم" : "تخطّي دلوقتي وكمّل"}</span>
            </button>
            <button
              type="button"
              onClick={handleWhiteGloveSubmit}
              disabled={isLoadingWhiteGlove}
              className="flex-1 group bg-cream-100 hover:bg-gold-300/20 border border-cream-300 hover:border-gold-500 py-4 px-5 rounded-xl flex items-center justify-between transition-all disabled:opacity-60 disabled:cursor-not-allowed"
            >
              <span className="flex items-center gap-3">
                <Calendar className="w-6 h-6 text-gold-600" aria-hidden />
                <span className="font-semibold text-lg">احجز موعد مع خبير</span>
              </span>
              {isLoadingWhiteGlove ? <Loader2 className="w-5 h-5 animate-spin text-ink-600" /> : <ArrowLeft className="w-5 h-5 text-ink-600 group-hover:-translate-x-1 transition-transform" aria-hidden />}
            </button>
          </div>
          <p className="text-center text-xs text-ink-600">لو حجزت موعد مع خبير هيتواصل معاك خلال 24 ساعة عمل ويربط القنوات معاك.</p>
        </div>
      </div>
    </>
  );
}
