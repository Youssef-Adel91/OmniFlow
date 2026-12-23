"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { CheckCircle2, CircleAlert, Loader2, Rocket } from "lucide-react";
import { useAuthReady } from "@/hooks/useAuthReady";
import {
  acceptLegal, activateBot, activateState, deactivateBot, fetchReadiness, fixHref, hardMissing, itemDetail, itemTitle, progressPercent, type Lang, type ReadinessReport,
} from "@/lib/api/readiness";

const T = {
  ar: { title: "جاهزية التشغيل", intro: "قائمة بما يلزم قبل أن يبدأ المساعد بالرد على عملائك. لا يمكن تفعيل البوت حتى تكتمل كل البنود المطلوبة.", fix: "إصلاح", required: "مطلوب", recommended: "موصى به",
    activate: "تفعيل البوت", deactivate: "إيقاف البوت", live: "البوت مفعّل", blocked: "أكمل البنود المطلوبة لتفعيل البوت", accept: "أوافق على الشروط وسياسة الخصوصية", gate: "ملاحظة: التفعيل لا يوقف البوت حاليًا إن لم يكن مفعّلًا (قفل التشغيل مُطفأ على الخادم).", err: "تعذّر تنفيذ الطلب" },
  en: { title: "Go-live readiness", intro: "Everything needed before the assistant starts answering your customers. The bot cannot be activated until every required item is done.", fix: "Fix", required: "Required", recommended: "Recommended",
    activate: "Activate bot", deactivate: "Deactivate bot", live: "The bot is live", blocked: "Finish the required items to activate the bot", accept: "I accept the terms and privacy policy", gate: "Note: the activation lock is OFF on the server, so an inactive bot still answers.", err: "The request failed" },
} as const;

export default function ReadinessPage() {
  const params = useParams();
  const locale = (Array.isArray(params?.locale) ? params.locale[0] : params?.locale) ?? "ar";
  const lang: Lang = locale === "en" ? "en" : "ar";
  const t = T[lang];
  const [rep, setRep] = useState<ReadinessReport | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const authReady = useAuthReady();

  const load = useCallback(async () => { try { setRep(await fetchReadiness()); setError(null); } catch { setError(T[lang].err); } }, [lang]);
  useEffect(() => { if (authReady) void load(); }, [authReady, load]);

  const run = async (fn: () => Promise<unknown>) => { setBusy(true); setError(null); try { await fn(); await load(); } catch { setError(t.err); } finally { setBusy(false); } };

  if (!rep) return <div className="p-8 text-ink-600" dir={lang === "ar" ? "rtl" : "ltr"}>{error ?? <Loader2 className="w-5 h-5 animate-spin" aria-label="loading" />}</div>;
  const state = activateState(rep);
  const legalMissing = hardMissing(rep).some((i) => i.key === "legal");

  return (
    <div className="space-y-6" dir={lang === "ar" ? "rtl" : "ltr"} data-testid="readiness-page">
      <div>
        <h1 className="text-3xl font-bold text-navy-900 flex items-center gap-3"><Rocket className="w-8 h-8 text-gold-600" aria-hidden />{t.title}</h1>
        <p className="text-ink-600 mt-2 text-sm">{t.intro}</p>
        <div className="h-2 rounded-full bg-cream-200 overflow-hidden mt-3" role="progressbar" aria-valuenow={progressPercent(rep)} aria-valuemin={0} aria-valuemax={100}>
          <div className="h-full bg-gold-500" style={{ width: `${progressPercent(rep)}%` }} />
        </div>
      </div>
      <ul className="space-y-3">
        {rep.items.map((i) => (
          <li key={i.key} data-testid={`item-${i.key}`} data-status={i.status} className="rounded-xl border border-cream-300 p-4 flex flex-wrap items-center gap-3">
            {i.status === "ok" ? <CheckCircle2 className="w-5 h-5 text-emerald-600 shrink-0" aria-hidden /> : <CircleAlert className="w-5 h-5 text-amber-500 shrink-0" aria-hidden />}
            <div className="flex-1 min-w-[12rem]">
              <p className="font-semibold text-navy-900">{itemTitle(i, lang)} <span className="text-[10px] rounded-full border border-cream-300 px-2 py-0.5 text-ink-600">{i.hard ? t.required : t.recommended}</span></p>
              <p className="text-sm text-ink-600">{itemDetail(i, lang)}</p>
            </div>
            {i.status !== "ok" && (i.key === "legal"
              ? <button disabled={busy} onClick={() => void run(acceptLegal)} className="text-sm px-3 py-1.5 rounded-lg bg-gold-500 text-navy-900 font-semibold disabled:opacity-50">{t.accept}</button>
              : <Link href={fixHref(i.fix_url, locale)} className="text-sm font-bold underline underline-offset-4">{t.fix}</Link>)}
          </li>
        ))}
      </ul>
      {legalMissing && <p className="text-xs text-ink-600">{lang === "ar" ? "نص الشروط والخصوصية النهائي يعتمده المحامي." : "The final terms and privacy text is approved by the lawyer."}</p>}
      <div className="flex flex-wrap items-center gap-3">
        {state === "live"
          ? <><span className="text-emerald-700 font-semibold" data-testid="live-label">{t.live}</span><button disabled={busy} onClick={() => void run(deactivateBot)} className="px-4 py-2 rounded-lg border border-cream-300">{t.deactivate}</button></>
          : <button data-testid="activate" disabled={busy || state === "blocked"} onClick={() => void run(activateBot)} className="px-4 py-2 rounded-lg bg-gold-500 text-navy-900 font-bold disabled:opacity-50">{t.activate}</button>}
        {state === "blocked" && <span className="text-sm text-warning">{t.blocked}</span>}
      </div>
      {!rep.gate_enforced && <p className="text-xs text-ink-600">{t.gate}</p>}
      {error && <p role="alert" className="text-sm text-danger">{error}</p>}
    </div>
  );
}
