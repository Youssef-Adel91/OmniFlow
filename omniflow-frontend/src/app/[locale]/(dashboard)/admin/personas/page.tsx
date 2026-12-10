"use client";

/** شخصيات البوت — OmniFlow staff only. Edit the shared Ahmed style guide and record the real person's consent for custom personas (audit-logged server-side). */
import React, { useCallback, useEffect, useState } from "react";
import { CheckCircle2, Loader2, RefreshCw, Sparkles } from "lucide-react";
import { fetchIsStaff } from "@/lib/api/support";
import { fetchStaffPersonas, personaErrorMessage, staffConfirmConsent, staffEditPersona, staffRevokeConsent, type StaffPersona } from "@/lib/api/personas";

const field = "w-full bg-[#0A0F1C] border border-white/15 rounded-lg py-2 px-3 text-sm text-white focus:outline-none focus:ring-2 focus:ring-[#C9A84C]";

function Row({ p, onChanged }: { p: StaffPersona; onChanged: (m: string) => void }) {
  const [style, setStyle] = useState(p.style_guide);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = async (fn: () => Promise<string>) => { setBusy(true); setError(null); try { onChanged(await fn()); } catch (e) { setError(personaErrorMessage(e)); } finally { setBusy(false); } };
  return (
    <li className="rounded-xl border border-white/10 p-4 space-y-3" data-testid="staff-persona">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="font-semibold text-white">{p.display_name} <span className="text-xs text-gray-400">({p.kind === "signature" ? "مشتركة" : p.owner_name ?? "مكتب"})</span></p>
        <span className="text-xs text-gray-300">{p.kind === "custom" ? (p.consent_confirmed_at ? `الموافقة مؤكدة — ${p.consent_confirmed_by ?? ""}` : "بانتظار تأكيد الموافقة") : "لا تحتاج موافقة"}{p.is_active ? "" : " · غير مفعّلة"}</span>
      </div>
      <label className="text-xs text-gray-300 space-y-1 block">دليل الأسلوب<textarea value={style} onChange={(e) => setStyle(e.target.value)} rows={6} className={field} /></label>
      {p.kind === "custom" && <label className="text-xs text-gray-300 space-y-1 block">ملاحظة الموافقة (كيف ومتى وافق صاحب الشخصية)<input value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} className={field} /></label>}
      {error && <p role="alert" className="text-sm text-red-300">{error}</p>}
      <div className="flex flex-wrap gap-2">
        <button disabled={busy || style === p.style_guide} onClick={() => void run(async () => { await staffEditPersona(p.persona_id, { style_guide: style }); return "تم حفظ الأسلوب" + (p.kind === "custom" ? " (وسُحبت الموافقة السابقة)." : "."); })} className="px-4 py-2 text-sm rounded-lg bg-[#C9A84C] text-[#0A0F1C] font-semibold disabled:opacity-50">حفظ الأسلوب</button>
        {p.kind === "custom" && !p.consent_confirmed_at && <button disabled={busy || note.trim().length < 5} onClick={() => void run(async () => { await staffConfirmConsent(p.persona_id, note.trim()); return "سُجّلت الموافقة."; })} className="px-4 py-2 text-sm rounded-lg border border-white/25 text-gray-100 disabled:opacity-50 flex items-center gap-1.5"><CheckCircle2 className="w-4 h-4" aria-hidden />تأكيد الموافقة</button>}
        {p.kind === "custom" && p.consent_confirmed_at && <button disabled={busy || note.trim().length < 5} onClick={() => void run(async () => { await staffRevokeConsent(p.persona_id, note.trim()); return "سُحبت الموافقة."; })} className="px-4 py-2 text-sm rounded-lg border border-red-400/40 text-red-200 disabled:opacity-50">سحب الموافقة</button>}
      </div>
    </li>
  );
}

export default function StaffPersonasPage() {
  const [staff, setStaff] = useState<boolean | null>(null);
  const [rows, setRows] = useState<StaffPersona[]>([]);
  const [msg, setMsg] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const load = useCallback(async () => { setLoading(true); try { setRows(await fetchStaffPersonas()); } catch (e) { setMsg(personaErrorMessage(e)); } finally { setLoading(false); } }, []);
  useEffect(() => { void fetchIsStaff().then((s) => { setStaff(s); if (s) void load(); }); }, [load]);
  if (staff === null) return <div className="card h-32 animate-pulse" role="status" aria-busy="true" aria-label="جارٍ التحميل" />;
  if (!staff) return <p className="text-gray-300">هذه الصفحة لفريق OmniFlow فقط.</p>;
  return (
    <div className="space-y-5 max-w-4xl">
      <h1 className="text-2xl font-bold text-white flex items-center gap-2"><Sparkles className="w-6 h-6 text-[#C9A84C]" aria-hidden />شخصيات البوت</h1>
      <button onClick={() => void load()} className="text-sm text-gray-200 flex items-center gap-1.5 underline"><RefreshCw className={`w-4 h-4 ${loading ? "animate-spin" : ""}`} aria-hidden />تحديث</button>
      {msg && <p role="status" className="text-sm text-emerald-300">{msg}</p>}
      {loading && rows.length === 0 && <Loader2 className="w-5 h-5 animate-spin text-gray-300" aria-label="جارٍ التحميل" />}
      {!loading && rows.length === 0 && <p className="text-gray-300">لا توجد شخصيات بعد. شغّل <code dir="ltr">python -m src.shared.services.personas seed</code> لإضافة شخصية أحمد.</p>}
      <ul className="space-y-4">{rows.map((p) => <Row key={`${p.persona_id}-${p.style_guide.length}-${p.consent_confirmed_at}`} p={p} onChanged={(m) => { setMsg(m); void load(); }} />)}</ul>
    </div>
  );
}
