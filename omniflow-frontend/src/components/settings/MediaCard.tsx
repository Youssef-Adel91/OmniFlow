"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Mic } from "lucide-react";
import { useLocale } from "next-intl";
import { DEFAULT_MEDIA, fetchPreferences, savePreferences, settingsErrorMessage, type MediaPrefs, type MediaStatus } from "@/lib/api/settings";
import { mediaReasonText, usagePercent, type Lang } from "@/lib/mediaStatus";
import { Field, SaveBar, Toggle, inputClass } from "./common";
import { useSection } from "./useSection";

const T = {
  ar: {
    title: "الرسائل الصوتية والصور", intro: "كيف يتعامل المساعد مع الرسائل الصوتية والصور التي يرسلها العملاء. الملف نفسه يُحذف بعد المعالجة ويبقى النص فقط (إلا إذا اخترت غير ذلك).",
    voice: "تحويل الرسائل الصوتية إلى نص", image: "قراءة الصور (وصف قصير)", retention: "الاحتفاظ بالملف", del: "حذف الملف بعد المعالجة (الأنسب للخصوصية)", keep: "إبقاء مرجع الملف 7 أيام",
    secCap: "حد الصوت الشهري (ثوانٍ)", imgCap: "حد الصور الشهري (عدد)", used: "المستهلك هذا الشهر", reviewed: "راجعتُ هذه الإعدادات", err: "تعذّر الحفظ (للمدير فقط)",
    capHint: "عند بلوغ الحد يطلب المساعد من العميل كتابة طلبه ويصلك تنبيه مرة واحدة.", sec: "ثانية", imgs: "صورة",
  },
  en: {
    title: "Voice notes & images", intro: "How the assistant handles voice notes and pictures customers send. The file itself is deleted after processing and only the text is kept (unless you choose otherwise).",
    voice: "Turn voice notes into text", image: "Read images (short description)", retention: "File retention", del: "Delete the file after processing (best for privacy)", keep: "Keep the file reference for 7 days",
    secCap: "Monthly audio limit (seconds)", imgCap: "Monthly image limit (count)", used: "Used this month", reviewed: "I have reviewed these settings", err: "Could not save (admins only)",
    capHint: "When the limit is reached the assistant asks the customer to type, and you get one notification.", sec: "s", imgs: "images",
  },
} as const;

function Bar({ used, cap, unit }: { used: number; cap: number; unit: string }) {
  const pct = usagePercent(used, cap);
  return (
    <div className="space-y-1">
      <div className="h-2 rounded-full bg-cream-200 overflow-hidden" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}>
        <div className={`h-full ${pct >= 100 ? "bg-danger" : pct >= 80 ? "bg-amber-400" : "bg-gold-500"}`} style={{ width: `${pct}%` }} />
      </div>
      <p className="text-xs text-ink-600">{used.toLocaleString("en-US")} / {cap.toLocaleString("en-US")} {unit}</p>
    </div>
  );
}

/** Voice / image settings of one office (admin). Always visible: when the feature is off on the server, the reason is shown here in plain words. */
export default function MediaCard({ onDirty = () => undefined }: { onDirty?: (dirty: boolean) => void }) {
  const lang: Lang = useLocale() === "en" ? "en" : "ar";
  const t = T[lang];
  const [saved, setSaved] = useState<MediaPrefs | null>(null);
  const [status, setStatus] = useState<MediaStatus | null>(null);

  useEffect(() => {
    let alive = true;
    fetchPreferences().then((p) => { if (!alive) return; setSaved({ ...DEFAULT_MEDIA, ...(p.preferences.media ?? {}) }); setStatus(p.media_status ?? null); }).catch(() => undefined);
    return () => { alive = false; };
  }, []);

  const save = useCallback(async (v: MediaPrefs) => {
    const out = { ...DEFAULT_MEDIA, ...(await savePreferences("media", { ...v, reviewed: true })) };
    setSaved(out);
    return out;
  }, []);
  const errorText = useCallback((e: unknown) => settingsErrorMessage(e, T[lang].err), [lang]);
  const sec = useSection<MediaPrefs>(saved, save, onDirty, errorText);
  if (!sec.draft) return null;
  const v = sec.draft;
  const set = (patch: Partial<MediaPrefs>) => sec.setDraft({ ...v, ...patch });
  const num = (raw: string, max: number) => Math.min(max, Math.max(0, Math.floor(Number(raw) || 0)));

  return (
    <section aria-label={t.title} className="rounded-xl border border-cream-300 p-5 space-y-5" data-testid="media-card" dir={lang === "ar" ? "rtl" : "ltr"}>
      <div>
        <h3 className="font-bold text-navy-900 flex items-center gap-2"><Mic className="w-4 h-4 text-gold-600" aria-hidden />{t.title}</h3>
        <p className="text-xs text-ink-600 mt-2 leading-relaxed">{t.intro}</p>
      </div>

      {status && (["voice", "image"] as const).map((k) => (
        <p key={k} data-testid={`media-status-${k}`} className={`text-xs rounded-lg px-3 py-2 ${status[k].active ? "bg-emerald-50 text-emerald-800" : "bg-amber-50 text-amber-800"}`}>
          <strong>{k === "voice" ? t.voice : t.image}: </strong>{mediaReasonText(status[k].reason, k, lang)}
        </p>
      ))}

      <Toggle checked={v.voice_enabled} onChange={(voice_enabled) => set({ voice_enabled })} label={t.voice} />
      <Toggle checked={v.image_enabled} onChange={(image_enabled) => set({ image_enabled })} label={t.image} />

      <fieldset className="space-y-2">
        <legend className="text-sm text-ink-600 mb-1">{t.retention}</legend>
        {([["delete_after_processing", t.del], ["keep_7_days", t.keep]] as const).map(([val, label]) => (
          <label key={val} className="flex items-start gap-2 text-sm text-navy-900">
            <input type="radio" name="media-retention" className="mt-1" checked={v.retention === val} onChange={() => set({ retention: val })} />{label}
          </label>
        ))}
      </fieldset>

      <div className="grid sm:grid-cols-2 gap-4">
        <Field label={t.secCap} htmlFor="media-sec-cap" hint={t.capHint}>
          <input id="media-sec-cap" type="number" min={0} max={360000} value={v.monthly_seconds_cap} onChange={(e) => set({ monthly_seconds_cap: num(e.target.value, 360000) })} className={inputClass} />
          {status && <Bar used={status.usage.seconds} cap={v.monthly_seconds_cap} unit={t.sec} />}
        </Field>
        <Field label={t.imgCap} htmlFor="media-img-cap">
          <input id="media-img-cap" type="number" min={0} max={10000} value={v.monthly_image_cap} onChange={(e) => set({ monthly_image_cap: num(e.target.value, 10000) })} className={inputClass} />
          {status && <Bar used={status.usage.images} cap={v.monthly_image_cap} unit={t.imgs} />}
        </Field>
      </div>
      <p className="text-xs text-ink-600">{v.reviewed ? "✓ " : ""}{t.reviewed}</p>

      <SaveBar dirty={sec.dirty} saving={sec.saving} error={sec.error} savedAt={sec.savedAt} onSave={() => void sec.submit()} onReset={sec.reset} />
    </section>
  );
}
