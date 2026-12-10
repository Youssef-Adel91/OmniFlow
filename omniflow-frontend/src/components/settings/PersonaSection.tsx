"use client";

/** Settings → شخصية البوت: pick the speaking style the plan includes, try it on a sample message, and see which personas need an upgrade. Facts never change with the persona. */
import React, { useCallback, useEffect, useState } from "react";
import { Loader2, Lock, Send, Sparkles } from "lucide-react";
import Link from "next/link";
import { fetchPersonas, personaErrorMessage, previewPersona, setCurrentPersona, TIER_LABEL, type PersonaOverview } from "@/lib/api/personas";
import { LoadError, SectionHeader, cardClass, inputClass } from "./common";

export default function PersonaSection({ locale }: { locale: string }) {
  const [data, setData] = useState<PersonaOverview | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [choice, setChoice] = useState<string | null>(null);        // persona_id, null = standard style
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState("");
  const [reply, setReply] = useState<string | null>(null);
  const [trying, setTrying] = useState(false);

  const load = useCallback(async () => {
    setLoadError(null);
    try { const d = await fetchPersonas(); setData(d); setChoice(d.current_persona_id); } catch (e) { setLoadError(personaErrorMessage(e, "تعذّر تحميل الشخصيات")); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  if (loadError) return <LoadError message={loadError} onRetry={() => void load()} />;
  if (!data) return <div className="card h-48 animate-pulse" role="status" aria-busy="true" aria-label="جارٍ التحميل" />;

  const dirty = choice !== data.current_persona_id;
  const save = async () => {
    setSaving(true); setError(null);
    try { const d = await setCurrentPersona(choice); setData(d); setChoice(d.current_persona_id); } catch (e) { setError(personaErrorMessage(e, "تعذّر حفظ الشخصية")); } finally { setSaving(false); }
  };
  const tryIt = async () => {
    if (!message.trim() || trying) return;
    setTrying(true); setError(null); setReply(null);
    try { setReply((await previewPersona(choice, message.trim())).reply); } catch (e) { setError(personaErrorMessage(e, "تعذّرت المعاينة")); } finally { setTrying(false); }
  };

  return (
    <div className="space-y-6">
      <section className={cardClass} aria-labelledby="persona-title">
        <SectionHeader icon={Sparkles} title="شخصية البوت" description="تغيّر الشخصية طريقة كلام المساعد فقط. الأسعار والعقارات والمعلومات تأتي دائمًا من بيانات مكتبك." />
        <p className="text-sm text-gray-300">باقتك الحالية تتيح: <strong className="text-white">{TIER_LABEL[data.plan_persona_tier]}</strong></p>
        <div role="radiogroup" aria-label="اختيار الشخصية" className="grid gap-3 md:grid-cols-2">
          <label className={`rounded-xl border p-4 cursor-pointer ${choice === null ? "border-[#C9A84C] bg-white/5" : "border-white/10"}`}>
            <input type="radio" name="persona" className="me-2" checked={choice === null} onChange={() => setChoice(null)} />
            <span className="font-semibold text-white">الأسلوب القياسي</span>
            <span className="block text-xs text-gray-300 mt-1">نبرة مهنية دافئة مناسبة لأي مكتب.</span>
          </label>
          {data.personas.map((p) => (
            <label key={p.persona_id} className={`rounded-xl border p-4 ${p.locked ? "border-white/10 opacity-80" : "cursor-pointer"} ${choice === p.persona_id ? "border-[#C9A84C] bg-white/5" : "border-white/10"}`}>
              <input type="radio" name="persona" className="me-2" disabled={p.locked} checked={choice === p.persona_id} onChange={() => setChoice(p.persona_id)} />
              <span className="font-semibold text-white">{p.display_name}</span>
              {p.locked && <span className="ms-2 inline-flex items-center gap-1 text-xs text-[#E6C766]"><Lock className="w-3 h-3" aria-hidden />ترقية — {TIER_LABEL[p.required_plan_tier]}</span>}
              {!p.locked && p.needs_consent && <span className="block text-xs text-amber-300 mt-1">بانتظار تأكيد الموافقة من فريق OmniFlow.</span>}
            </label>
          ))}
        </div>
        {data.personas.some((p) => p.locked) && <p className="text-sm text-gray-300"><Link href={`/${locale}/settings?section=billing`} className="text-[#E6C766] underline">ترقية الباقة</Link> لفتح الشخصيات المقفلة.</p>}
        {data.plan_persona_tier === "custom" && <p className="text-sm text-gray-300">الشخصيات المخصصة ({data.owned_personas}/{data.max_personas}): تواصل مع فريق OmniFlow لإضافة شخصية جديدة وتأكيد موافقة صاحبها قبل التفعيل.</p>}
        {error && <p role="alert" className="text-sm text-red-300">{error}</p>}
        <button type="button" onClick={() => void save()} disabled={!dirty || saving} className="bg-[#C9A84C] text-[#0A0F1C] px-6 py-2.5 rounded-lg font-bold disabled:opacity-50 flex items-center gap-2">
          {saving && <Loader2 className="w-4 h-4 animate-spin" aria-hidden />}حفظ الشخصية
        </button>
      </section>

      <section className={cardClass} aria-label="معاينة الشخصية">
        <h3 className="text-lg font-bold text-white">جرّب الشخصية المختارة</h3>
        <p className="text-sm text-gray-300">اكتب رسالة كأنك عميل وشاهد كيف يرد المساعد. لا يصل شيء لأي عميل ولا يُحفظ شيء.</p>
        <div className="flex gap-2">
          <input value={message} onChange={(e) => setMessage(e.target.value)} maxLength={300} placeholder="مثال: ابغى شقة في الرياض" aria-label="رسالة تجريبية" className={inputClass} />
          <button type="button" onClick={() => void tryIt()} disabled={!message.trim() || trying} aria-label="إرسال المعاينة" className="px-4 rounded-lg border border-white/20 text-white disabled:opacity-50">
            {trying ? <Loader2 className="w-4 h-4 animate-spin" aria-hidden /> : <Send className="w-4 h-4" aria-hidden />}
          </button>
        </div>
        {reply && <p className="rounded-xl bg-[#0A0F1C] border border-white/10 p-4 text-sm text-gray-100 whitespace-pre-wrap">{reply}</p>}
      </section>
    </div>
  );
}
