"use client";

/** استشارات أحمد الصايغ — OmniFlow staff only. Approved replies, what is still waiting for the client, references, lesson candidates, style approval. Every action is audit-logged server-side. */
import React, { useCallback, useEffect, useState } from "react";
import { AlertTriangle, RefreshCw, ShieldCheck } from "lucide-react";
import { fetchIsStaff } from "@/lib/api/support";
import * as api from "@/lib/api/consultation";
import type { ApprovedReply, ConsultationOverview, Lesson, Reference, ReplyDraft } from "@/lib/api/consultation";

const field = "w-full bg-[#0A0F1C] border border-white/15 rounded-lg py-2 px-3 text-sm text-white focus:outline-none focus:ring-2 focus:ring-[#C9A84C]";
const primary = "px-4 py-2 text-sm rounded-lg bg-[#C9A84C] text-[#0A0F1C] font-semibold disabled:opacity-50";
const ghost = "px-3 py-1.5 text-sm rounded-lg border border-white/25 text-gray-100 disabled:opacity-50";
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const STATUS_AR = { draft: "مسودة", approved: "معتمد", retired: "متقاعد" } as const;
const STAGE_AR = { first_contact: "أول تواصل", answer: "إجابة" } as const;
const EMPTY: ReplyDraft = { topic: "", stage: "answer", title: "", text_ar: "" };

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return <section className="rounded-xl border border-white/10 p-4 space-y-3"><h2 className="text-lg font-semibold text-white">{title}</h2>{children}</section>;
}

function ReplyForm({ initial, submitLabel, onSubmit, onCancel }: { initial: ReplyDraft; submitLabel: string; onSubmit: (d: ReplyDraft) => Promise<void>; onCancel?: () => void }) {
  const [d, setD] = useState<ReplyDraft>(initial);
  const [busy, setBusy] = useState(false);
  const valid = d.topic.trim().length >= 2 && d.title.trim().length >= 2 && d.text_ar.trim().length >= 2;
  return (
    <div className="space-y-2">
      <div className="grid sm:grid-cols-3 gap-2">
        <label className="text-xs text-gray-300 block">الموضوع<input value={d.topic} onChange={(e) => setD({ ...d, topic: e.target.value })} maxLength={80} className={field} /></label>
        <label className="text-xs text-gray-300 block">العنوان<input value={d.title} onChange={(e) => setD({ ...d, title: e.target.value })} maxLength={200} className={field} /></label>
        <label className="text-xs text-gray-300 block">المرحلة
          <select value={d.stage} onChange={(e) => setD({ ...d, stage: e.target.value as ReplyDraft["stage"] })} className={field}><option value="answer">{STAGE_AR.answer}</option><option value="first_contact">{STAGE_AR.first_contact}</option></select>
        </label>
      </div>
      <label className="text-xs text-gray-300 block">نص الرد الحرفي كما اعتمده العميل<textarea value={d.text_ar} onChange={(e) => setD({ ...d, text_ar: e.target.value })} rows={4} maxLength={4000} className={field} /></label>
      <label className="text-xs text-gray-300 block">اسم المختص (اختياري)<input value={d.professional_name ?? ""} onChange={(e) => setD({ ...d, professional_name: e.target.value })} maxLength={120} className={field} /></label>
      <div className="flex gap-2">
        <button disabled={busy || !valid} onClick={() => { setBusy(true); void onSubmit(d).then(() => setD(initial)).finally(() => setBusy(false)); }} className={primary}>{submitLabel}</button>
        {onCancel && <button onClick={onCancel} className={ghost}>إلغاء</button>}
      </div>
    </div>
  );
}

export default function StaffConsultationPage() {
  const [staff, setStaff] = useState<boolean | null>(null);
  const [tenantInput, setTenantInput] = useState("");
  const [tenant, setTenant] = useState<string | null>(null);
  const [overview, setOverview] = useState<ConsultationOverview | null>(null);
  const [settings, setSettings] = useState<ConsultationOverview["settings"] | null>(null);
  const [replies, setReplies] = useState<ApprovedReply[]>([]);
  const [refs, setRefs] = useState<Reference[]>([]);
  const [lessons, setLessons] = useState<Lesson[]>([]);
  const [msg, setMsg] = useState<{ text: string; error: boolean } | null>(null);
  const [loading, setLoading] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [reviewing, setReviewing] = useState<string | null>(null);
  const [styleNote, setStyleNote] = useState("");
  const [search, setSearch] = useState("");
  const [ref, setRef] = useState({ bank_name: "", insurer_name: "", document_type: "", information_source: "", verified_at: "" });

  const load = useCallback(async (t: string) => {
    setLoading(true);
    try {
      const [o, r, f, l] = await Promise.all([api.fetchOverview(t), api.fetchReplies(t), api.fetchReferences(t), api.fetchLessons(t)]);
      setOverview(o); setSettings(o.settings); setReplies(r); setRefs(f); setLessons(l);
    } catch (e) { setMsg({ text: api.consultationErrorMessage(e), error: true }); setOverview(null); } finally { setLoading(false); }
  }, []);
  useEffect(() => { void fetchIsStaff().then(setStaff); }, []);

  const act = async (fn: () => Promise<unknown>, done: string) => {
    if (!tenant) return;
    try { await fn(); setMsg({ text: done, error: false }); await load(tenant); } catch (e) { setMsg({ text: api.consultationErrorMessage(e), error: true }); }
  };

  if (staff === null) return <div className="card h-32 animate-pulse" role="status" aria-busy="true" aria-label="جارٍ التحميل" />;
  if (!staff) return <p className="text-gray-300">هذه الصفحة لفريق OmniFlow فقط.</p>;
  const t = tenant as string;
  const waiting = overview ? (Object.keys(overview.waiting_for_client) as (keyof ConsultationOverview["waiting_for_client"])[]) : [];
  const setField = (k: keyof ConsultationOverview["settings"], v: string) => setSettings((s) => (s ? { ...s, [k]: v } : s));

  return (
    <div className="space-y-5 max-w-4xl">
      <h1 className="text-2xl font-bold text-white flex items-center gap-2"><ShieldCheck className="w-6 h-6 text-[#C9A84C]" aria-hidden />استشارات أحمد الصايغ</h1>
      <div className="flex flex-wrap items-end gap-2">
        <label className="text-xs text-gray-300 flex-1 min-w-64 block">معرّف المنشأة (tenant id)<input dir="ltr" value={tenantInput} onChange={(e) => setTenantInput(e.target.value.trim())} className={field} /></label>
        <button disabled={!UUID.test(tenantInput)} onClick={() => { setMsg(null); setTenant(tenantInput); void load(tenantInput); }} className={primary}>عرض</button>
        {tenant && <button onClick={() => void load(t)} className="text-sm text-gray-200 flex items-center gap-1.5 underline py-2"><RefreshCw className={`w-4 h-4 ${loading ? "animate-spin" : ""}`} aria-hidden />تحديث</button>}
      </div>
      {msg && <p role={msg.error ? "alert" : "status"} className={`text-sm ${msg.error ? "text-red-300" : "text-emerald-300"}`}>{msg.text}</p>}

      {tenant && overview && settings && (
        <>
          <Section title="بانتظار العميل">
            <ul className="space-y-1" data-testid="waiting-list">
              {waiting.map((k) => (
                <li key={k} className="text-sm flex items-center gap-2"><AlertTriangle className={`w-4 h-4 ${overview.waiting_for_client[k] ? "text-amber-300" : "text-emerald-300"}`} aria-hidden />
                  <span className="text-gray-100">{api.WAITING_LABEL[k]}</span><span className="text-xs text-gray-400">{overview.waiting_for_client[k] ? "— بانتظار العميل" : "— مُدخَل"}</span></li>
              ))}
            </ul>
            {!overview.handoff_destination_confirmed && <p className="text-sm text-amber-200" data-testid="handoff-note">وجهة التحويل غير مؤكدة مع العميل: الحالات المحوّلة تذهب الآن إلى طابور «بحاجة إلى موظف» في صندوق الوارد فقط.</p>}
            <div className="grid sm:grid-cols-2 gap-2">
              <label className="text-xs text-gray-300 block">من يستقبل الملخص (يُذكر للعميل)<input value={settings.handoff_destination} onChange={(e) => setField("handoff_destination", e.target.value)} maxLength={500} className={field} /></label>
              <label className="text-xs text-gray-300 block">قناة التسليم
                <select value={settings.handoff_channel} onChange={(e) => setField("handoff_channel", e.target.value)} className={field}><option value="">صندوق الوارد فقط</option><option value="email">بريد إلكتروني (رابط فقط)</option></select></label>
              <label className="text-xs text-gray-300 block">بريد الجهة المستقبلة<input dir="ltr" value={settings.handoff_email} onChange={(e) => setField("handoff_email", e.target.value)} maxLength={255} className={field} /></label>
              <label className="text-xs text-gray-300 block">القناة التي يكتب عليها العملاء (للتسجيل فقط)<input value={settings.client_channel} onChange={(e) => setField("client_channel", e.target.value)} maxLength={500} className={field} /></label>
              <label className="text-xs text-gray-300 block">رابط عينة الصوت (للتسجيل فقط)<input dir="ltr" value={settings.voice_sample_url} onChange={(e) => setField("voice_sample_url", e.target.value)} maxLength={500} className={field} /></label>
              <label className="text-xs text-gray-300 block">ملاحظة الموافقة على التسجيل<input value={settings.voice_consent_note} onChange={(e) => setField("voice_consent_note", e.target.value)} maxLength={500} className={field} /></label>
            </div>
            <button onClick={() => void act(() => api.saveSettings(t, { handoff_destination: settings.handoff_destination, handoff_channel: settings.handoff_channel, handoff_email: settings.handoff_email, client_channel: settings.client_channel, voice_sample_url: settings.voice_sample_url, voice_consent_note: settings.voice_consent_note }), "حُفظت الإعدادات.")} className={primary}>حفظ الإعدادات</button>
            <p className="text-xs text-gray-400">الصوت وشكل الردود حسب القناة يُسجَّلان فقط ولا يغيّران السلوك بعد.</p>
          </Section>

          <Section title="اعتماد الأسلوب قبل التشغيل">
            <p className="text-sm text-gray-200" data-testid="style-status">{overview.style_approved ? `معتمد — ${settings.style_approved_by ?? ""}: ${settings.style_source_note}` : "غير معتمد: لا يمكن للمكتب تفعيل شخصية أحمد بعد."}</p>
            <label className="text-xs text-gray-300 block">ما مادة العميل التي يستند إليها الأسلوب؟ (الردود المعتمدة وحدها تُعدّ دليلًا الآن)<input value={styleNote} onChange={(e) => setStyleNote(e.target.value)} maxLength={500} className={field} /></label>
            <button disabled={styleNote.trim().length < 5} onClick={() => void act(() => api.approveStyle(t, styleNote.trim()), "اعتُمد الأسلوب لهذا المكتب.")} className={primary}>اعتماد الأسلوب</button>
          </Section>

          <Section title="الردود المعتمدة">
            {replies.length === 0 && <button onClick={() => void act(() => api.seedExample(t), "أُضيف الرد المعتمد الوحيد من وثيقة العميل.")} className={primary}>إضافة الرد المعتمد من وثيقة العميل</button>}
            <ul className="space-y-3">
              {replies.map((r) => (
                <li key={r.reply_id} className="rounded-lg border border-white/10 p-3 space-y-2" data-testid="reply">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
                    <span className="font-semibold text-white">{r.title} <span className="text-xs text-gray-400">· {r.topic} · {STAGE_AR[r.stage]} · نسخة {r.version}</span></span>
                    <span className="text-xs text-gray-300">{STATUS_AR[r.status]}{r.approved_by ? ` — ${r.approved_by}` : ""}</span>
                  </div>
                  <p className="text-sm text-gray-100 whitespace-pre-wrap">{r.text_ar}</p>
                  {editing === r.reply_id ? (
                    <ReplyForm initial={{ topic: r.topic, stage: r.stage, title: r.title, text_ar: r.text_ar, professional_name: r.professional_name }} submitLabel="حفظ كنسخة مسودة"
                      onCancel={() => setEditing(null)} onSubmit={async (d) => { setEditing(null); await act(() => api.editReply(t, r.reply_id, d), "أُنشئت نسخة مسودة؛ لا يتغيّر ما يصل العملاء حتى اعتمادها."); }} />
                  ) : (
                    <div className="flex flex-wrap gap-2">
                      {r.status === "draft" && <button onClick={() => void act(() => api.approveReply(t, r.reply_id), "اعتُمد الرد.")} className={primary}>اعتماد</button>}
                      {r.status === "approved" && <button onClick={() => void act(() => api.retireReply(t, r.reply_id), "أُوقف الرد.")} className={ghost}>إيقاف</button>}
                      {r.status !== "retired" && <button onClick={() => setEditing(r.reply_id)} className={ghost}>تعديل</button>}
                    </div>
                  )}
                </li>
              ))}
            </ul>
            <h3 className="text-sm font-semibold text-white pt-2">إضافة مسودة جديدة</h3>
            <ReplyForm initial={EMPTY} submitLabel="إضافة مسودة" onSubmit={(d) => act(() => api.addReply(t, d), "أُضيفت المسودة وتنتظر الاعتماد.")} />
          </Section>

          <Section title="المرجع (للبحث فقط؛ المساعد لا يقرأه)">
            <div className="flex gap-2"><input aria-label="بحث" value={search} onChange={(e) => setSearch(e.target.value)} className={field} /><button onClick={() => void api.fetchReferences(t, search).then(setRefs)} className={ghost}>بحث</button></div>
            {refs.length === 0 ? <p className="text-sm text-gray-300">لا توجد صفوف.</p> : (
              <ul className="space-y-1">{refs.map((x) => (
                <li key={x.reference_id} className="text-sm text-gray-100 flex flex-wrap items-center justify-between gap-2" data-testid="reference">
                  <span>{x.bank_name} · {x.insurer_name} · {x.document_type} · المصدر: {x.information_source} · تاريخ التحقق: <span dir="ltr">{x.verified_at}</span></span>
                  <button onClick={() => void act(() => api.removeReference(t, x.reference_id), "حُذف الصف.")} className={ghost}>حذف</button></li>))}</ul>)}
            <div className="grid sm:grid-cols-5 gap-2">
              {([["bank_name", "اسم البنك"], ["insurer_name", "شركة التأمين"], ["document_type", "نوع الوثيقة"], ["information_source", "مصدر المعلومة"]] as const).map(([k, label]) => (
                <label key={k} className="text-xs text-gray-300 block">{label}<input value={ref[k]} onChange={(e) => setRef({ ...ref, [k]: e.target.value })} maxLength={500} className={field} /></label>))}
              <label className="text-xs text-gray-300 block">تاريخ التحقق<input type="date" dir="ltr" value={ref.verified_at} onChange={(e) => setRef({ ...ref, verified_at: e.target.value })} className={field} /></label>
            </div>
            <button disabled={!Object.values(ref).every((v) => v.trim())} onClick={() => void act(async () => { await api.addReference(t, ref); setRef({ bank_name: "", insurer_name: "", document_type: "", information_source: "", verified_at: "" }); }, "أُضيف الصف.")} className={primary}>إضافة صف (كل الخانات مطلوبة)</button>
          </Section>

          <Section title="دروس مرشّحة">
            <p className="text-xs text-gray-400">لا يُنسخ شيء من المحادثة تلقائيًا. اكتب الرد بنفسك بعد حذف كل ما يعرّف بالعميل؛ يُنشأ مسودة تحتاج اعتمادًا.</p>
            {lessons.length === 0 && <p className="text-sm text-gray-300">لا توجد حالات محوّلة بعد.</p>}
            <ul className="space-y-3">
              {lessons.map((l) => (
                <li key={l.lesson_id} className="rounded-lg border border-white/10 p-3 space-y-2" data-testid="lesson">
                  <p className="text-xs text-gray-300">{api.REASON_LABEL[l.package.reason]} · {l.status === "pending" ? "بانتظار المراجعة" : l.status === "approved" ? "اعتُمد كمسودة" : "مرفوض"}</p>
                  <p className="text-sm text-gray-100">{l.package.summary}</p>
                  {l.package.questions.map((q, i) => <p key={i} className="text-xs text-gray-300">س: {q.q} — ج: {q.a}</p>)}
                  {l.human_reply && <p className="text-sm text-emerald-200">رد الموظف: {l.human_reply}</p>}
                  {l.status === "pending" && (reviewing === l.lesson_id
                    ? <ReplyForm initial={EMPTY} submitLabel="إنشاء مسودة" onCancel={() => setReviewing(null)} onSubmit={async (d) => { setReviewing(null); await act(() => api.approveLesson(t, l.lesson_id, d), "أُنشئت مسودة من الدرس."); }} />
                    : <div className="flex gap-2"><button onClick={() => setReviewing(l.lesson_id)} className={primary}>اعتماد كدرس</button><button onClick={() => void act(() => api.rejectLesson(t, l.lesson_id), "رُفض الدرس.")} className={ghost}>رفض</button></div>)}
                </li>
              ))}
            </ul>
          </Section>
        </>
      )}
    </div>
  );
}
