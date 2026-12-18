"use client";

/** Cards for TikTok / X / SMS. They exist in the API answer only when the owner switched the channel on (or the office already has it linked), so this renders nothing otherwise. */
import { Link2, Loader2 } from "lucide-react";
import { useEffect, useState } from "react";
import { channelErrorMessage, disconnectExtra, setCostCap, startExtraConnect, type ChannelCard, type CostCap, type ExtraCard } from "@/lib/api/channels";
import { EXTRA_COPY, EXTRA_KEYS, EXTRA_UI, extraOutcome, isExtra, type ExtraKey } from "@/lib/extraChannelsCopy";

const btnGold = "px-4 py-2 text-sm rounded-lg bg-gold-500 text-navy-900 font-semibold hover:opacity-90 disabled:opacity-50 flex items-center gap-1.5";
const btnLine = "px-4 py-2 text-sm rounded-lg border border-cream-300 text-navy-900 hover:bg-cream-200 disabled:opacity-50 flex items-center gap-1.5";

/** Hard monthly cost cap of a PAID channel (X / SMS): spent so far, and an editable cap in riyals (the API stores halalas). */
function CostCapRow({ kind, cap, lang, onChanged, onNotice }: { kind: "x" | "sms"; cap: CostCap; lang: "ar" | "en"; onChanged: () => void; onNotice: (n: { ok: boolean; text: string }) => void }) {
  const ui = EXTRA_UI[lang];
  const [sar, setSar] = useState(String(cap.cap_halalas / 100));
  const [saving, setSaving] = useState(false);
  const n = Number(sar);
  const valid = sar.trim() !== "" && Number.isFinite(n) && n >= 0 && n <= 50000;
  const save = async () => {
    setSaving(true);
    try { await setCostCap(kind, Math.round(n * 100)); onNotice({ ok: true, text: ui.capSaved }); onChanged(); }
    catch (e) { onNotice({ ok: false, text: channelErrorMessage(e) }); } finally { setSaving(false); }
  };
  return (
    <div className="text-sm space-y-2" data-testid={`cap-${kind}`}>
      <p className={cap.reached ? "text-danger-dark font-semibold" : "text-ink-600"}>{ui.capUsed}: {(cap.spent_halalas / 100).toFixed(2)} / {(cap.cap_halalas / 100).toFixed(2)} {lang === "ar" ? "ريال" : "SAR"}</p>
      <div className="flex flex-wrap items-end gap-2">
        <label className="flex flex-col gap-1 text-xs text-ink-600">{ui.capLabel}
          <input type="number" min={0} max={50000} step="1" inputMode="decimal" value={sar} onChange={(e) => setSar(e.target.value)} className="w-32 rounded-lg border border-cream-300 px-3 py-2 text-sm text-navy-900" />
        </label>
        <button type="button" onClick={() => void save()} disabled={!valid || saving} className={btnLine}>{ui.capSave}</button>
      </div>
    </div>
  );
}

export default function ExtraChannelCards({ cards, locale, canManage, onChanged, onNotice }: {
  cards: (ChannelCard | ExtraCard)[]; locale: string; canManage: boolean; onChanged: () => void; onNotice: (n: { ok: boolean; text: string }) => void;
}) {
  const lang: "ar" | "en" = locale === "en" ? "en" : "ar";
  const [busy, setBusy] = useState<string | null>(null);
  useEffect(() => {                                   // back from the platform: /settings?tiktok=connected|denied|error_...
    const u = new URL(window.location.href);
    for (const k of EXTRA_KEYS) {
      const o = extraOutcome(k, u.searchParams.get(k), lang);
      if (o) { onNotice(o); u.searchParams.delete(k); window.history.replaceState({}, "", u.toString()); }
    }
  }, [lang, onNotice]);
  const extra = cards.filter((c) => isExtra(c.channel));
  if (extra.length === 0) return null;
  const ui = EXTRA_UI[lang];
  return (
    <div className="grid gap-4 lg:grid-cols-2 xl:grid-cols-3" data-testid="extra-channels">
      {extra.map((card) => {
        const kind = card.channel as ExtraKey;
        const t = EXTRA_COPY[kind][lang];
        const renew = card.state === "needs_renewal";
        const go = async () => {
          setBusy(kind);
          try { const { authorize_url } = await startExtraConnect(kind as "tiktok" | "x", window.location.pathname); window.location.assign(authorize_url); }
          catch (e) { onNotice({ ok: false, text: channelErrorMessage(e, t.outcomes.other) }); setBusy(null); }
        };
        const off = async () => {
          if (!window.confirm(t.confirmDisconnect)) return;
          setBusy(kind);
          try { await disconnectExtra(kind); onChanged(); } catch (e) { onNotice({ ok: false, text: channelErrorMessage(e) }); } finally { setBusy(null); }
        };
        return (
          <section key={kind} aria-label={t.label} data-testid={`channel-${kind}`} data-state={card.state} className="rounded-xl border border-cream-300 bg-cream-100/40 p-5 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h3 className="font-bold text-navy-900">{t.label}</h3>
              <span className="text-xs rounded-full border border-cream-300 px-2.5 py-1">{ui[card.state]}</span>
            </div>
            <p className="text-sm text-ink-600">{t.states[card.state]}</p>
            {card.state !== "connected" && (
              <div className="text-sm text-ink-600"><p className="font-semibold text-navy-900">{ui.prereqTitle}</p><ul className="list-disc ps-5">{t.prereqs.map((p) => <li key={p}>{p}</li>)}</ul></div>
            )}
            {canManage && card.state !== "not_connected" && (card as ExtraCard).cost_cap && (kind === "x" || kind === "sms") && <CostCapRow kind={kind} cap={(card as ExtraCard).cost_cap!} lang={lang} onChanged={onChanged} onNotice={onNotice} />}
            {canManage ? (
              <div className="flex flex-wrap gap-2">
                {card.state !== "connected" && kind !== "sms" && <button type="button" onClick={() => void go()} disabled={busy === kind} className={btnGold}>{busy === kind ? <Loader2 className="w-4 h-4 animate-spin" aria-hidden /> : <Link2 className="w-4 h-4" aria-hidden />}{renew ? t.renew : t.connect}</button>}
                {card.state !== "not_connected" && <button type="button" onClick={() => void off()} disabled={busy === kind} className={btnLine}>{t.disconnect}</button>}
              </div>
            ) : <p className="text-xs text-ink-600">{ui.adminOnly}</p>}
          </section>
        );
      })}
    </div>
  );
}
