"use client";

/**
 * Settings → القنوات والتكاملات. The three channel cards are the shared <ConnectChannels> (same component as the onboarding step); below it
 * only what an office actually needs day to day: when the last message arrived, comment replies, and the number shown on the contact card.
 * Nothing technical is asked for here: no IDs, no tokens. Those exist only in the staff panel.
 */

import React, { useEffect, useState } from "react";
import { MessageSquare, PlugZap } from "lucide-react";
import { fetchChannels, settingsErrorMessage, updateSettings, type ChannelsStatus, type TenantSettings } from "@/lib/api/settings";
import ConnectChannels from "@/components/channels/ConnectChannels";
import ChannelDiagnostics from "./ChannelDiagnostics";
import CommentRepliesCard from "./CommentRepliesCard";
import { Field, SaveBar, SectionHeader, SectionSkeleton, cardClass, inputClass } from "./common";
import { useSection } from "./useSection";

const fmt = (iso: string | null) => (iso ? new Intl.DateTimeFormat("ar-SA-u-ca-gregory", { timeZone: "Asia/Riyadh", dateStyle: "medium", timeStyle: "short" }).format(new Date(iso)) : "لسه ما وصلتش رسالة");

export default function ChannelsSection({ locale, settings, onSettings, onDirty }: {
  locale: string; settings: TenantSettings | null; onSettings: (s: TenantSettings) => void; onDirty: (d: boolean) => void;
}) {
  const [status, setStatus] = useState<ChannelsStatus | null>(null);
  const [version, setVersion] = useState(0);
  useEffect(() => { void fetchChannels().then(setStatus).catch(() => setStatus(null)); }, [version]);

  const display = useSection<string>(
    settings ? settings.whatsapp_display_phone_number ?? "" : null,
    async (v) => { const s = await updateSettings({ whatsapp_display_phone_number: v.trim() }); onSettings(s); return s.whatsapp_display_phone_number ?? ""; },
    onDirty, (e) => settingsErrorMessage(e, "ماقدرناش نحفظ الرقم"),
  );

  return (
    <div className="space-y-6">
      <div className={cardClass}>
        <SectionHeader icon={PlugZap} title="ربط القنوات" description="اربط واتساب وإنستجرام وماسنجر عشان رسائل عملائك توصل هنا ويرد عليها المساعد." />
        <ConnectChannels locale={locale} variant="settings" onChange={() => setVersion((v) => v + 1)} />
        {status && (status.whatsapp.connected || status.facebook.connected) && (
          <dl className="grid grid-cols-[10rem_1fr] gap-x-3 gap-y-1.5 text-sm pt-2 border-t border-white/10" data-testid="last-inbound">
            {status.whatsapp.connected && <><dt className="text-gray-300">آخر رسالة وصلت من واتساب</dt><dd>{fmt(status.whatsapp.last_inbound_at)}</dd></>}
            {status.facebook.connected && <><dt className="text-gray-300">آخر رسالة وصلت من الصفحة</dt><dd>{fmt(status.facebook.last_inbound_at)}</dd></>}
          </dl>
        )}
        {status?.facebook.connected && <ChannelDiagnostics />}
        <CommentRepliesCard onDirty={onDirty} />
      </div>

      {/* Contact-card number */}
      <div className={cardClass}>
        <SectionHeader icon={MessageSquare} title="رقم التواصل اللي يظهر للعملاء" description="الرقم اللي بيظهر في بطاقة التعارف اللي بتتبعت تلقائيًا لكل عميل جديد على واتساب." />
        {!settings ? <SectionSkeleton /> : (
          <>
            <Field label="الرقم" htmlFor="display-phone" hint="مثال: 0501234567 أو +966501234567. لو سبته فاضي هتتبعت البطاقة من غير رقم.">
              <input id="display-phone" value={display.draft ?? ""} onChange={(e) => display.setDraft(e.target.value)} dir="ltr" className={inputClass} />
            </Field>
            <SaveBar dirty={display.dirty} saving={display.saving} error={display.error} savedAt={display.savedAt} onSave={() => void display.submit()} onReset={display.reset} />
          </>
        )}
      </div>
    </div>
  );
}
