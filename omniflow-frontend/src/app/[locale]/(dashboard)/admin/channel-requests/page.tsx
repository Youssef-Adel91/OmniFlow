"use client";

/** لوحة طلبات الربط — OmniFlow staff only (emails in SUPPORT_STAFF_EMAILS). Here, and only here, the technical identifiers are typed in. */
import React, { useCallback, useEffect, useState } from "react";
import { CheckCircle2, Loader2, PlugZap, RefreshCw } from "lucide-react";
import { fetchIsStaff } from "@/lib/api/support";
import {
  channelErrorMessage, fetchStaffChannelRequests, staffCloseRequest, staffConnectWhatsapp,
  type StaffChannelRequest, type StaffFilter, type StaffRequestList,
} from "@/lib/api/channels";
import { CHANNEL_INFO } from "@/lib/channelsCopy";

const FILTERS: { id: StaffFilter; label: string }[] = [
  { id: "pending", label: "قيد التنفيذ" }, { id: "completed", label: "تم" }, { id: "rejected", label: "مرفوض" }, { id: "cancelled", label: "ملغي" }, { id: "all", label: "الكل" },
];
const field = "w-full bg-[#0A0F1C] border border-white/15 rounded-lg py-2 px-3 text-sm text-white focus:outline-none focus:ring-2 focus:ring-[#C9A84C]";

function RequestRow({ r, ourWaba, systemTokenSet, onDone }: { r: StaffChannelRequest; ourWaba: string | null; systemTokenSet: boolean; onDone: (m: string) => void }) {
  const [phoneId, setPhoneId] = useState(r.current.whatsapp_phone_number_id ?? "");
  const [waba, setWaba] = useState(r.current.whatsapp_waba_id ?? (systemTokenSet ? ourWaba ?? "" : ""));
  const [token, setToken] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = async (fn: () => Promise<string>) => {
    setBusy(true); setError(null);
    try { onDone(await fn()); } catch (e) { setError(channelErrorMessage(e)); } finally { setBusy(false); }
  };
  const open = r.status === "pending";
  return (
    <li data-testid="staff-request" className="rounded-xl border border-white/10 p-4 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="font-semibold text-white">{r.business_name ?? "—"} · {CHANNEL_INFO[r.channel].label}</p>
        <span className="text-xs text-gray-300">{r.status === "pending" ? "قيد التنفيذ" : r.status === "completed" ? "تم" : r.status === "rejected" ? "مرفوض" : "ملغي"}</span>
      </div>
      <dl className="grid grid-cols-[8rem_1fr] gap-x-3 gap-y-1 text-sm text-gray-200">
        <dt className="text-gray-400">الاسم للعملاء</dt><dd>{r.display_name}</dd>
        <dt className="text-gray-400">رقم التواصل</dt><dd dir="ltr" className="text-start">{r.contact_phone}</dd>
        <dt className="text-gray-400">أنسب وقت</dt><dd>{r.preferred_time}</dd>
        {r.notes && <><dt className="text-gray-400">ملاحظات</dt><dd>{r.notes}</dd></>}
        {r.admin_note && <><dt className="text-gray-400">ملاحظة الفريق</dt><dd>{r.admin_note}</dd></>}
      </dl>
      {open && r.channel === "whatsapp" && (
        <div className="grid gap-3 md:grid-cols-2">
          <label className="text-xs text-gray-300 space-y-1 block">Phone Number ID<input value={phoneId} onChange={(e) => setPhoneId(e.target.value)} dir="ltr" inputMode="numeric" className={field} /></label>
          <label className="text-xs text-gray-300 space-y-1 block">WABA ID<input value={waba} onChange={(e) => setWaba(e.target.value)} dir="ltr" inputMode="numeric" className={field} /></label>
          <label className="text-xs text-gray-300 space-y-1 block md:col-span-2">Access token الخاص بالمكتب (اتركه فارغًا لأرقام حسابنا{systemTokenSet ? "" : " — غير مفعّل حاليًا"})
            <input value={token} onChange={(e) => setToken(e.target.value)} dir="ltr" type="password" autoComplete="off" className={field} /></label>
        </div>
      )}
      {open && <label className="text-xs text-gray-300 space-y-1 block">ملاحظة للمكتب (اختياري)<input value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} className={field} /></label>}
      {error && <p role="alert" className="text-sm text-red-300">{error}</p>}
      {open && (
        <div className="flex flex-wrap gap-2">
          {r.channel === "whatsapp"
            ? <button disabled={busy || !/^\d{5,30}$/.test(phoneId) || !/^\d{5,30}$/.test(waba)} onClick={() => void run(async () => { const x = await staffConnectWhatsapp(r.request_id, { phone_number_id: phoneId, waba_id: waba, access_token: token, note }); return `تم الربط${x.display_phone_number ? ` (${x.display_phone_number})` : ""}.`; })} className="px-4 py-2 text-sm rounded-lg bg-[#C9A84C] text-[#0A0F1C] font-semibold disabled:opacity-50 flex items-center gap-1.5">{busy ? <Loader2 className="w-4 h-4 animate-spin" aria-hidden /> : <CheckCircle2 className="w-4 h-4" aria-hidden />}اختبار وربط</button>
            : <button disabled={busy} onClick={() => void run(async () => { await staffCloseRequest(r.request_id, { status: "completed", note }); return "اتقفل الطلب."; })} className="px-4 py-2 text-sm rounded-lg bg-[#C9A84C] text-[#0A0F1C] font-semibold disabled:opacity-50">تم الربط، أغلق الطلب</button>}
          <button disabled={busy} onClick={() => void run(async () => { await staffCloseRequest(r.request_id, { status: "rejected", note }); return "اتقفل الطلب كمرفوض."; })} className="px-4 py-2 text-sm rounded-lg border border-white/25 text-gray-100 hover:bg-white/10 disabled:opacity-50">رفض الطلب</button>
        </div>
      )}
    </li>
  );
}

export default function ChannelRequestsPage() {
  const [allowed, setAllowed] = useState<boolean | null>(null);
  const [filter, setFilter] = useState<StaffFilter>("pending");
  const [data, setData] = useState<StaffRequestList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => { fetchIsStaff().then(setAllowed); }, []);
  const load = useCallback(async () => {
    setLoading(true); setError(null);
    try { setData(await fetchStaffChannelRequests(filter)); } catch (e) { setError(channelErrorMessage(e)); } finally { setLoading(false); }
  }, [filter]);
  useEffect(() => { if (allowed) void load(); }, [allowed, load]);

  if (allowed === null) return <p className="text-gray-100" role="status">جارٍ التحقق…</p>;
  if (!allowed) return <div className="max-w-md mx-auto text-center py-20 text-gray-100" dir="rtl"><h1 className="text-2xl font-bold mb-2">الصفحة غير موجودة</h1><p className="text-gray-300">هذه اللوحة لفريق OmniFlow فقط.</p></div>;

  return (
    <div className="space-y-6" dir="rtl">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-bold text-white flex items-center gap-3"><PlugZap className="w-7 h-7 text-[#C9A84C]" aria-hidden />طلبات ربط القنوات</h1>
        <div className="flex items-center gap-2">
          <div role="group" aria-label="تصفية الحالة" className="flex gap-1">{FILTERS.map((f) => (
            <button key={f.id} aria-pressed={filter === f.id} onClick={() => setFilter(f.id)} className={`px-3 py-1.5 rounded-lg text-xs border ${filter === f.id ? "bg-[#C9A84C] text-[#0A0F1C] border-[#C9A84C] font-bold" : "text-gray-100 border-white/20 hover:bg-white/10"}`}>{f.label}</button>))}</div>
          <button onClick={() => void load()} aria-label="تحديث" className="p-2 text-gray-200"><RefreshCw className={`w-4 h-4 ${loading ? "animate-spin" : ""}`} /></button>
        </div>
      </div>
      {data && !data.platform.system_token_set && <p className="text-xs text-amber-200">رمز حسابنا (META_SYSTEM_USER_TOKEN) غير مضبوط: الربط يحتاج رمز المكتب الخاص في كل مرة.</p>}
      {notice && <p role="status" className="text-sm text-emerald-200 bg-emerald-500/10 border border-emerald-500/30 rounded-lg px-3 py-2">{notice}</p>}
      {error && <p role="alert" className="text-sm text-red-300">{error}</p>}
      {data && data.items.length === 0 && !loading && <p className="text-gray-300">مفيش طلبات هنا.</p>}
      <ul className="space-y-4">
        {data?.items.map((r) => <RequestRow key={r.request_id} r={r} ourWaba={data.platform.our_waba_id} systemTokenSet={data.platform.system_token_set} onDone={(m) => { setNotice(m); void load(); }} />)}
      </ul>
    </div>
  );
}
