"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Clock } from "lucide-react";
import { DEFAULT_PRIVACY, fetchPreferences, savePreferences, settingsErrorMessage, type PrivacyPrefs } from "@/lib/api/settings";
import { Field, SaveBar, Toggle, inputClass } from "./common";
import { useSection } from "./useSection";

/** مدة الاحتفاظ بالمحادثات والوسائط + نص إشعار الموافقة (للمدير). 0 = لا حذف تلقائي. */
export default function RetentionCard({ onDirty = () => undefined }: { onDirty?: (dirty: boolean) => void }) {
  const [saved, setSaved] = useState<PrivacyPrefs | null>(null);
  useEffect(() => {
    let alive = true;
    fetchPreferences().then((p) => { if (alive) setSaved({ ...DEFAULT_PRIVACY, ...(p.preferences.privacy ?? {}) }); }).catch(() => undefined);
    return () => { alive = false; };
  }, []);
  const save = useCallback(async (v: PrivacyPrefs) => { const out = { ...DEFAULT_PRIVACY, ...(await savePreferences("privacy", v)) }; setSaved(out); return out; }, []);
  const errorText = useCallback((e: unknown) => settingsErrorMessage(e, "تعذّر الحفظ (للمدير فقط)"), []);
  const sec = useSection<PrivacyPrefs>(saved, save, onDirty, errorText);
  if (!sec.draft) return null;
  const v = sec.draft;
  const set = (patch: Partial<PrivacyPrefs>) => sec.setDraft({ ...v, ...patch });
  const days = (raw: string) => Math.min(3650, Math.max(0, Math.floor(Number(raw) || 0)));
  return (
    <section aria-label="الاحتفاظ بالبيانات" className="rounded-xl border border-cream-300 p-5 space-y-5" data-testid="retention-card">
      <div>
        <h3 className="font-bold text-navy-900 flex items-center gap-2"><Clock className="w-4 h-4 text-gold-600" aria-hidden />الاحتفاظ بالبيانات وإشعار الموافقة</h3>
        <p className="text-xs text-ink-600 mt-2 leading-relaxed">اختر بعد كم يومًا تُمسح نصوص المحادثات القديمة وروابط الوسائط تلقائيًا. القيمة 0 = لا حذف تلقائي. الحذف التلقائي يعمل فقط عندما يفعّله مزوّد الخدمة على الخادم، وأقل مدة 7 أيام.</p>
      </div>
      <div className="grid sm:grid-cols-2 gap-4">
        <Field label="حذف المحادثات الخاملة بعد (يوم)" htmlFor="ret-conv"><input id="ret-conv" type="number" min={0} max={3650} value={v.conversation_retention_days} onChange={(e) => set({ conversation_retention_days: days(e.target.value) })} className={inputClass} dir="ltr" /></Field>
        <Field label="حذف روابط الوسائط بعد (يوم)" htmlFor="ret-media"><input id="ret-media" type="number" min={0} max={3650} value={v.media_retention_days} onChange={(e) => set({ media_retention_days: days(e.target.value) })} className={inputClass} dir="ltr" /></Field>
      </div>
      <Toggle checked={v.consent_notice_enabled} onChange={(consent_notice_enabled) => set({ consent_notice_enabled })} label="تفعيل إشعار الموافقة للعملاء" hint="النص الافتراضي مؤقت. لا تفعّله قبل اعتماده من مستشارك القانوني." />
      <Field label="نص إشعار الموافقة" htmlFor="ret-consent"><textarea id="ret-consent" rows={3} maxLength={1000} value={v.consent_notice_text} onChange={(e) => set({ consent_notice_text: e.target.value })} className={inputClass} /></Field>
      <SaveBar dirty={sec.dirty} saving={sec.saving} error={sec.error} savedAt={sec.savedAt} onSave={() => void sec.submit()} onReset={sec.reset} />
    </section>
  );
}
