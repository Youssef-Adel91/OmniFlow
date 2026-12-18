"use client";

/**
 * ConnectChannels — the ONE "ربط القنوات" component, used by the onboarding step and the settings tab.
 * Three cards (WhatsApp / Instagram / Messenger) in four states (connected / not connected / needs renewal / request pending), plain Arabic only.
 * What each button does lives in lib/channelsCopy.ts (`cardActions`, `facebookOutcome`) so it is testable without a browser.
 */
import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { AlertTriangle, Camera, CheckCircle2, Clock, HelpCircle, Link2, Loader2, MessageCircle, MessageSquare, Play, RefreshCw, Send, Unplug, X } from "lucide-react";
import {
  cancelConnectionRequest, channelErrorMessage, checkTelegram, connectTelegram, createConnectionRequest, disconnectTelegram, disconnectYoutube, fetchChannelsOverview, startYoutubeConnect,
  type ChannelCard, type ChannelKey, type ChannelsOverview,
} from "@/lib/api/channels";
import { startFacebookConnect, selectFacebookPage, type FacebookPageOption } from "@/lib/api/facebookOauth";
import { checkChannel, disconnectFacebook } from "@/lib/api/settings";
import ExtraChannelCards from "@/components/channels/ExtraChannelCards";
import { CHANNEL_INFO, CHANNEL_ORDER, COPY, PREREQS, STATE_COPY, YOUTUBE_COPY, cardActions, facebookOutcome, youtubeOutcome } from "@/lib/channelsCopy";
import { WhatsappEmbeddedSignup } from "@/components/settings/WhatsappEmbeddedSignup";
import WhatsappTestMessage from "@/components/settings/WhatsappTestMessage";

const ICON: Record<ChannelKey, React.ComponentType<{ className?: string; "aria-hidden"?: boolean }>> = { whatsapp: MessageSquare, instagram: Camera, messenger: MessageCircle, telegram: Send, youtube: Play };
const TONE: Record<string, string> = {
  ok: "bg-emerald-500/15 text-success border-emerald-500/40",
  warn: "bg-amber-500/15 text-warning border-amber-500/40",
  wait: "bg-sky-500/15 text-sky-200 border-sky-500/40",
  idle: "bg-cream-100 text-ink-600 border-cream-300",
};
const input = "w-full bg-cream-100 border border-cream-300 rounded-lg py-2.5 px-3 text-sm text-navy-900 placeholder-ink-400 focus:outline-none focus:ring-2 focus:ring-gold-500";
const btnGold = "px-4 py-2 text-sm rounded-lg bg-gold-500 text-navy-900 font-semibold hover:opacity-90 disabled:opacity-50 flex items-center gap-1.5";
const btnLine = "px-4 py-2 text-sm rounded-lg border border-cream-300 text-navy-900 hover:bg-cream-200 disabled:opacity-50 flex items-center gap-1.5";

const dateAr = (iso: string | null) => (iso ? new Intl.DateTimeFormat("ar-SA-u-ca-gregory-nu-latn", { timeZone: "Asia/Riyadh", dateStyle: "medium" }).format(new Date(iso)) : "");

function RequestDialog({ channel, onClose, onSent }: { channel: ChannelKey; onClose: () => void; onSent: () => void }) {
  const [phone, setPhone] = useState("");
  const [name, setName] = useState("");
  const [time, setTime] = useState<string>(COPY.times[0]);
  const [notes, setNotes] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const ready = phone.trim().length >= 5 && name.trim().length >= 2;
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!ready) return;
    setBusy(true); setError(null);
    try {
      await createConnectionRequest({ channel, contact_phone: phone.trim(), display_name: name.trim(), preferred_time: time, notes: notes.trim() || undefined });
      onSent();
    } catch (err) { setError(channelErrorMessage(err)); } finally { setBusy(false); }
  };
  return (
    <div className="fixed inset-0 z-50 bg-navy-950/60 flex items-center justify-center p-4" dir="rtl">
      <form role="dialog" aria-modal="true" aria-label={`${COPY.requestTitle} ${CHANNEL_INFO[channel].label}`} onSubmit={submit} className="w-full max-w-md bg-white border border-cream-300 rounded-2xl p-6 space-y-4">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h3 className="text-lg font-bold text-navy-900">{COPY.requestTitle} — {CHANNEL_INFO[channel].label}</h3>
            <p className="text-sm text-ink-600 mt-1">{COPY.requestIntro}</p>
          </div>
          <button type="button" onClick={onClose} aria-label={COPY.cancel} className="text-ink-600 hover:text-navy-900"><X className="w-5 h-5" aria-hidden /></button>
        </div>
        <div className="space-y-1.5"><label htmlFor="rq-phone" className="text-sm text-ink-600">{COPY.fieldPhone}</label>
          <input id="rq-phone" value={phone} onChange={(e) => setPhone(e.target.value)} dir="ltr" inputMode="tel" placeholder="+9665xxxxxxxx" className={input} /></div>
        <div className="space-y-1.5"><label htmlFor="rq-name" className="text-sm text-ink-600">{COPY.fieldName}</label>
          <input id="rq-name" value={name} onChange={(e) => setName(e.target.value)} maxLength={120} className={input} /></div>
        <div className="space-y-1.5"><label htmlFor="rq-time" className="text-sm text-ink-600">{COPY.fieldTime}</label>
          <select id="rq-time" value={time} onChange={(e) => setTime(e.target.value)} className={input}>{COPY.times.map((t) => <option key={t} value={t}>{t}</option>)}</select></div>
        <div className="space-y-1.5"><label htmlFor="rq-notes" className="text-sm text-ink-600">{COPY.fieldNotes}</label>
          <textarea id="rq-notes" value={notes} onChange={(e) => setNotes(e.target.value)} rows={3} maxLength={500} className={`${input} resize-none`} /></div>
        {error && <p role="alert" className="text-sm text-danger">{error}</p>}
        <div className="flex items-center gap-3 pt-1">
          <button type="submit" disabled={!ready || busy} className={btnGold}>{busy && <Loader2 className="w-4 h-4 animate-spin" aria-hidden />}{COPY.submit}</button>
          <button type="button" onClick={onClose} className={btnLine}>{COPY.cancel}</button>
        </div>
      </form>
    </div>
  );
}

function TelegramForm({ renew, onDone }: { renew: boolean; onDone: (message: string) => void }) {
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true); setError(null);
    try { await connectTelegram(value); setValue(""); onDone(COPY.telegramConnected); } catch (err) { setError(channelErrorMessage(err)); } finally { setBusy(false); }
  };
  return (
    <form onSubmit={submit} className="w-full space-y-2">
      <label htmlFor="tg-bot" className="text-sm text-ink-600">{COPY.telegramField}</label>
      <input id="tg-bot" type="password" autoComplete="off" value={value} onChange={(e) => setValue(e.target.value)} dir="ltr" className={input} />
      {error && <p role="alert" className="text-xs text-danger">{error}</p>}
      <button type="submit" disabled={busy || value.trim().length < 20} className={btnGold}>{busy ? <Loader2 className="w-4 h-4 animate-spin" aria-hidden /> : <Link2 className="w-4 h-4" aria-hidden />}{renew ? COPY.renewTelegram : COPY.connectTelegram}</button>
    </form>
  );
}

function YoutubeConnect({ renew, lang, onError }: { renew: boolean; lang: "ar" | "en"; onError: (m: string) => void }) {
  const [busy, setBusy] = useState(false);
  const t = YOUTUBE_COPY[lang];
  const go = async () => {
    setBusy(true);
    try { const { authorize_url } = await startYoutubeConnect(window.location.pathname); window.location.assign(authorize_url); }   // full-page trip to Google and back to settings?youtube=...
    catch (e) { onError(channelErrorMessage(e, YOUTUBE_COPY[lang].outcomes.other)); setBusy(false); }
  };
  return <button type="button" onClick={() => void go()} disabled={busy} className={btnGold}>{busy ? <Loader2 className="w-4 h-4 animate-spin" aria-hidden /> : <Link2 className="w-4 h-4" aria-hidden />}{renew ? t.renew : t.connect}</button>;
}

function Card({ card, locale, variant, canManage, busy, onFacebook, onRequest, onCancel, onDisconnect, onWhatsappDone, onYoutubeError }: {
  card: ChannelCard; locale: string; variant: "onboarding" | "settings"; canManage: boolean; busy: boolean;
  onFacebook: () => void; onRequest: () => void; onCancel: () => void; onDisconnect: () => void; onWhatsappDone: (m: string) => void; onYoutubeError: (m: string) => void;
}) {
  const Icon = ICON[card.channel];
  const lang: "ar" | "en" = locale === "en" ? "en" : "ar";
  const yt = card.channel === "youtube" ? YOUTUBE_COPY[lang] : null;
  const copy = yt ? { ...STATE_COPY[card.state], line: yt.states[card.state], label: lang === "en" ? ({ connected: "Connected", not_connected: "Not connected", needs_renewal: "Needs renewal", pending: "Connecting" } as const)[card.state] : STATE_COPY[card.state].label } : STATE_COPY[card.state];
  const act = cardActions(card, variant);
  const [check, setCheck] = useState<{ ok: boolean; text: string } | "loading" | null>(null);
  const runCheck = async () => {
    setCheck("loading");
    try { const r = card.channel === "telegram" ? await checkTelegram() : await checkChannel("facebook"); setCheck({ ok: r.ok, text: r.ok ? "الربط شغّال." : "الربط فيه مشكلة. جدّد الربط أو اطلب مساعدتنا." }); }
    catch (e) { setCheck({ ok: false, text: channelErrorMessage(e) }); }
  };
  const renew = card.state === "needs_renewal";
  const showPrereq = card.state === "not_connected" || card.state === "needs_renewal";
  return (
    <section aria-label={card.label} data-testid={`channel-${card.channel}`} data-state={card.state} className="rounded-xl border border-cream-300 bg-cream-100/40 p-5 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h3 className="font-bold text-navy-900 flex items-center gap-2"><Icon className="w-5 h-5 text-gold-600" aria-hidden />{card.label}</h3>
        <span className={`inline-flex items-center gap-1.5 text-xs rounded-full border px-2.5 py-1 ${TONE[copy.tone]}`}>
          {copy.tone === "ok" ? <CheckCircle2 className="w-3.5 h-3.5" aria-hidden /> : copy.tone === "wait" ? <Clock className="w-3.5 h-3.5" aria-hidden /> : copy.tone === "warn" ? <AlertTriangle className="w-3.5 h-3.5" aria-hidden /> : null}
          {copy.label}
        </span>
      </div>
      <p className="text-sm text-ink-600">{card.state === "connected" || renew ? (card.name ? <><span className="font-semibold text-navy-900" dir="auto">{card.name}</span> — </> : null) : null}{card.state === "not_connected" && !yt ? CHANNEL_INFO[card.channel].blurb : copy.line}</p>
      {yt && !card.self_service && card.state !== "connected" ? <p className="text-xs text-warning">{yt.unavailable}</p> : card.hint && card.state !== "connected" && <p className="text-xs text-warning">{card.hint}</p>}
      {card.state === "connected" && card.hint && <p className="text-xs text-warning">{card.hint}</p>}
      {card.state === "pending" && card.request && <p className="text-xs text-ink-600">اتبعت الطلب {dateAr(card.request.created_at)} · هنكلمك على {card.request.contact_phone}</p>}

      {showPrereq && (
        <div className="rounded-lg bg-cream-100 border border-cream-300 p-3">
          <p className="text-sm font-semibold text-navy-900 mb-1.5">{lang === "en" && yt ? "Before you start" : COPY.prereqTitle}</p>
          <ul className="list-disc ps-5 space-y-1 text-xs text-ink-600">{(yt ? yt.prereqs : PREREQS[card.channel]).map((t) => <li key={t}>{t}</li>)}</ul>
        </div>
      )}

      {canManage ? (
        <div className="flex flex-wrap items-center gap-3 pt-1">
          {act.connect === "whatsapp" && <WhatsappEmbeddedSignup label={renew ? COPY.renewWhatsapp : COPY.connectWhatsapp} onConnected={onWhatsappDone} />}
          {act.connect === "telegram" && <TelegramForm renew={renew} onDone={onWhatsappDone} />}
          {act.connect === "facebook" && <button type="button" onClick={onFacebook} disabled={busy} className={btnGold}>{busy ? <Loader2 className="w-4 h-4 animate-spin" aria-hidden /> : <Link2 className="w-4 h-4" aria-hidden />}{renew ? COPY.renewFacebook : COPY.connectFacebook}</button>}
          {act.connect === "youtube" && <YoutubeConnect renew={renew} lang={lang} onError={onYoutubeError} />}
          {act.request === "primary" && <button type="button" onClick={onRequest} className={btnGold}>{COPY.request}</button>}
          {act.request === "link" && <button type="button" onClick={onRequest} className="text-sm text-gold-600 underline underline-offset-4 hover:text-navy-900">{COPY.requestHelp}</button>}
          {act.cancel && <button type="button" onClick={onCancel} className={btnLine}>{COPY.cancelRequest}</button>}
          {act.test && card.channel !== "whatsapp" && <button type="button" onClick={() => void runCheck()} disabled={check === "loading"} className={btnLine}><RefreshCw className="w-4 h-4" aria-hidden />{COPY.testConnection}</button>}
          {act.disconnect && <button type="button" onClick={onDisconnect} disabled={busy} className="px-4 py-2 text-sm rounded-lg border border-red-500/40 text-danger hover:bg-red-500/10 disabled:opacity-50 flex items-center gap-1.5"><Unplug className="w-4 h-4" aria-hidden />{yt ? yt.disconnect : COPY.disconnect}</button>}
        </div>
      ) : (card.state !== "connected" && <p className="text-xs text-ink-600">{COPY.adminOnly}</p>)}

      {check && <p role="status" className={`text-xs flex items-center gap-1.5 ${check === "loading" || check.ok ? "text-success" : "text-danger"}`}>{check === "loading" ? <><Loader2 className="w-3.5 h-3.5 animate-spin" aria-hidden />جارٍ الفحص…</> : check.text}</p>}
      {act.test && card.channel === "whatsapp" && canManage && <WhatsappTestMessage />}
      {card.channel !== "telegram" && card.channel !== "youtube" && <Link href={`/${locale}/help/connect#${card.channel}`} className="inline-flex items-center gap-1.5 text-xs text-gold-600 hover:text-navy-900"><HelpCircle className="w-3.5 h-3.5" aria-hidden />{COPY.help}</Link>}
    </section>
  );
}

export default function ConnectChannels({ locale, variant = "settings", onChange }: { locale: string; variant?: "onboarding" | "settings"; onChange?: (o: ChannelsOverview) => void }) {
  const [data, setData] = useState<ChannelsOverview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);
  const [requestFor, setRequestFor] = useState<ChannelKey | null>(null);
  const [pages, setPages] = useState<{ connectionId: string; options: FacebookPageOption[] } | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setError(null);
    try { const o = await fetchChannelsOverview(); setData(o); onChange?.(o); } catch (e) { setError(channelErrorMessage(e, "ماقدرناش نحمّل حالة القنوات.")); }
  }, [onChange]);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => {                       // back from Google: /settings?youtube=connected|denied|error_...
    const code = new URLSearchParams(window.location.search).get("youtube");
    const o = youtubeOutcome(code, locale === "en" ? "en" : "ar");
    if (o) { setNotice(o); const u = new URL(window.location.href); u.searchParams.delete("youtube"); window.history.replaceState({}, "", u.toString()); }
  }, [locale]);

  const startConnect = async (channel: ChannelKey) => {
    setBusy(true); setNotice(null);
    try {
      const raw = await startFacebookConnect();
      const out = facebookOutcome(raw);
      if (out.kind === "success") { setNotice({ ok: true, text: out.message }); await load(); }
      else if (out.kind === "pick" && raw.status === "needs_selection") setPages({ connectionId: raw.connection_id, options: raw.pages });
      else if (out.kind === "fallback") { setNotice({ ok: false, text: out.message }); setRequestFor(channel); }
      else if (out.kind === "error") setNotice({ ok: false, text: out.message });
    } catch (e) { setNotice({ ok: false, text: channelErrorMessage(e) }); } finally { setBusy(false); }
  };

  const pick = async (pageId: string) => {
    if (!pages) return;
    setBusy(true);
    try { const r = await selectFacebookPage(pages.connectionId, pageId); setPages(null); setNotice({ ok: true, text: `اتربطت الصفحة «${r.page_name}».` }); await load(); }
    catch (e) { setNotice({ ok: false, text: channelErrorMessage(e) }); } finally { setBusy(false); }
  };

  const cancel = async (id: string) => {
    try { await cancelConnectionRequest(id); await load(); } catch (e) { setNotice({ ok: false, text: channelErrorMessage(e) }); }
  };
  const disconnect = async (channel: ChannelKey) => {
    if (channel === "youtube") {
      if (!window.confirm(YOUTUBE_COPY[locale === "en" ? "en" : "ar"].confirmDisconnect)) return;
      setBusy(true);
      try { await disconnectYoutube(); setNotice({ ok: true, text: locale === "en" ? "YouTube disconnected." : "تم فصل قناة يوتيوب." }); await load(); } catch (e) { setNotice({ ok: false, text: channelErrorMessage(e) }); } finally { setBusy(false); }
      return;
    }
    if (channel === "telegram") {
      if (!window.confirm("تفصل بوت تيليجرام؟ الرسائل منه هتتوقف لحد ما تربطه تاني.")) return;
      setBusy(true);
      try { await disconnectTelegram(); setNotice({ ok: true, text: "اتفصل البوت." }); await load(); } catch (e) { setNotice({ ok: false, text: channelErrorMessage(e) }); } finally { setBusy(false); }
      return;
    }
    if (!window.confirm("تفصل صفحة فيسبوك (ماسنجر وإنستجرام)؟ الرسائل منها هتتوقف لحد ما تربطها تاني.")) return;
    setBusy(true);
    try { await disconnectFacebook(); setNotice({ ok: true, text: "اتفصلت الصفحة." }); await load(); } catch (e) { setNotice({ ok: false, text: channelErrorMessage(e) }); } finally { setBusy(false); }
  };

  if (error) return <div role="alert" className="text-sm text-danger flex items-center gap-3">{error}<button onClick={() => void load()} className={btnLine}>حاول تاني</button></div>;
  if (!data) return <p role="status" className="text-sm text-ink-600 flex items-center gap-2"><Loader2 className="w-4 h-4 animate-spin" aria-hidden />جارٍ التحميل…</p>;
  const cards = CHANNEL_ORDER.map((k) => data.channels.find((c) => c.channel === k)).filter((c): c is ChannelCard => Boolean(c));
  return (
    <div className="space-y-4" data-testid="connect-channels">
      {notice && <p role="status" className={`text-sm rounded-lg px-3 py-2 border ${notice.ok ? "text-success bg-emerald-500/10 border-emerald-500/30" : "text-warning bg-amber-500/10 border-amber-500/30"}`}>{notice.text}</p>}
      <div className="grid gap-4 lg:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-5">
        {cards.map((card) => (
          <Card key={card.channel} card={card} locale={locale} variant={variant} canManage={data.can_manage} busy={busy}
            onFacebook={() => void startConnect(card.channel)} onRequest={() => setRequestFor(card.channel)}
            onCancel={() => card.request && void cancel(card.request.request_id)} onDisconnect={() => void disconnect(card.channel)}
            onWhatsappDone={(m) => { setNotice({ ok: true, text: m }); void load(); }} onYoutubeError={(m) => setNotice({ ok: false, text: m })} />
        ))}
      </div>
      <ExtraChannelCards cards={data.channels} locale={locale} canManage={data.can_manage} onChanged={() => void load()} onNotice={setNotice} />
      {pages && (
        <div role="dialog" aria-label="اختيار الصفحة" className="rounded-lg border border-cream-300 p-4 space-y-2">
          <p className="text-sm text-navy-900">عندك أكتر من صفحة. اختار الصفحة اللي عايز تربطها:</p>
          {pages.options.map((p) => (
            <button key={p.page_id} onClick={() => void pick(p.page_id)} disabled={busy} className="block w-full text-start rounded-lg border border-cream-300 px-3 py-2 text-sm hover:bg-cream-200 disabled:opacity-50">
              {p.page_name}{p.instagram_username ? ` · @${p.instagram_username}` : " · من غير حساب إنستجرام"}
            </button>
          ))}
        </div>
      )}
      {requestFor && <RequestDialog channel={requestFor} onClose={() => setRequestFor(null)} onSent={() => { setRequestFor(null); setNotice({ ok: true, text: COPY.requestSent }); void load(); }} />}
    </div>
  );
}
