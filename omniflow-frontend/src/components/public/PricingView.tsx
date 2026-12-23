import Link from "next/link";
import { Check } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Chip } from "@/components/ui/Chip";
import React from "react";
import { copyFor, type Copy } from "@/lib/public/copy";
import { sar, sarWhole, withVat, yearlySaving, type Catalog, type CatalogPlan } from "@/lib/public/catalog";
import type { PublicLocale } from "@/lib/public/site";

export function planLines(p: CatalogPlan, c: Copy["pricing"]): string[] {
  if (p.contact_sales) return c.features.custom;
  const l = p.limits as Record<string, number | boolean | undefined>;
  const n = (v: number) => v.toLocaleString("en-US");
  const out: string[] = [];
  if (typeof l.messages_per_month === "number") out.push(c.features.replies(n(l.messages_per_month)));
  if (typeof l.seats === "number") out.push(c.features.seats(l.seats));
  if (typeof l.whatsapp_numbers === "number") out.push(c.features.numbers(l.whatsapp_numbers));
  if (typeof l.properties === "number") out.push(c.features.properties(n(l.properties)));
  if (typeof l.contacts === "number") out.push(c.features.contacts(n(l.contacts)));
  out.push(l.campaigns === false ? c.features.noCampaigns : c.features.campaigns);
  return out;
}

/** The public pricing grid: monthly + yearly net prices, "+ VAT", the VAT-inclusive total, limits, top-up packs and add-ons. All figures come from the catalog (API, static fallback). */
export function PricingView({ catalog, locale }: { catalog: Catalog; locale: PublicLocale }) {
  const c = copyFor(locale).pricing;
  const cur = locale === "ar" ? "ر.س" : "SAR";
  const vat = catalog.vat_rate_bp;
  return (
    <>
      <div className="max-w-[1440px] mx-auto px-5 md:px-12 pt-16 md:pt-[88px] pb-24 space-y-14 text-navy-900">
        <header className="text-center space-y-4 max-w-3xl mx-auto">
          <p className="text-[15px] font-semibold text-gold-600">{c.eyebrow}</p>
          <h1 className="text-[32px] leading-[44px] md:text-h1 text-navy-900">{c.title}</h1>
          <p className="text-body md:text-body-l text-ink-600">{c.subtitle}</p>
          <p className="text-small text-gold-600">{c.trialNote}</p>
        </header>

        <section aria-label={c.limitsTitle} className="grid gap-5 sm:grid-cols-2 xl:grid-cols-4 items-start">
          {catalog.plans.map((p) => {
            const hi = p.code === "pro";
            const name = c.names[p.code] ?? p.name_ar;
            const save = yearlySaving(p.monthly_halalas, p.yearly_halalas);
            const sub = hi ? "text-white/80" : "text-ink-600";
            return (
              <Card key={p.code} data-testid={`plan-${p.code}`} tone={hi ? "featured" : "light"} radius="lg" className="p-7 flex flex-col gap-[18px]">
                {hi ? <Chip tone="goldSolid" className="self-start !py-1.5 !px-3.5 !text-small !font-medium">{c.popular}</Chip> : null}
                <div><h2 className={`text-h3 ${hi ? "text-white" : "text-navy-900"}`}>{name}</h2><p className={`text-small ${sub}`}>{c.blurbs[p.code] ?? ""}</p></div>
                {p.contact_sales ? <p className="text-[32px] leading-[44px] font-bold">{c.contact}</p> : (
                  <div className="space-y-1">
                    <p className={`text-[44px] leading-[56px] font-extrabold ${hi ? "text-gold-400" : "text-navy-900"}`} dir="ltr"><span data-testid={`monthly-${p.code}`}>{sarWhole(p.monthly_halalas)}</span> <span className={`text-small font-medium ${sub}`}>{cur} {c.perMonth}</span></p>
                    <p className={`text-small ${sub}`}>{c.plusVat} · {c.totalWithVat}: <span dir="ltr">{sar(withVat(p.monthly_halalas, vat))} {cur}</span></p>
                    <p className={`text-small ${hi ? "text-white" : "text-navy-900"}`}><bdi dir="ltr">{sarWhole(p.yearly_halalas)}</bdi> {cur} {c.perYear} <span className={sub}>{c.plusVat}</span>{save > 0 ? <bdi className={`ms-2 ${hi ? "text-gold-400" : "text-success-dark"}`}>{c.save} <bdi dir="ltr">{save}%</bdi></bdi> : null}</p>
                  </div>
                )}
                <hr className={hi ? "border-white/20" : "border-cream-300"} />
                <ul className="space-y-3 flex-1">{planLines(p, c).map((l) => (
                  <li key={l} className={`flex gap-2.5 text-small ${hi ? "text-white" : "text-navy-900"}`}>
                    <span aria-hidden className={`grid place-items-center shrink-0 size-5 rounded-full ${hi ? "bg-white/15 text-gold-400" : "bg-cream-200 text-gold-600"}`}><Check size={12} strokeWidth={3} /></span><span>{l}</span>
                  </li>))}
                </ul>
                {p.contact_sales
                  ? <Button href={`/${locale}/sign-in`} variant="outline" size="block">{c.contactCta}</Button>
                  : <Button href={`/${locale}/sign-up`} variant={hi ? "primary" : "outline"} size="block">{c.startTrial}</Button>}
              </Card>
            );
          })}
        </section>

        <section className="grid gap-6 md:grid-cols-2 max-w-[1200px] mx-auto" aria-label={c.topupsTitle}>
          <Card radius="lg" className="p-7 space-y-4">
            <h2 className="text-h3">{c.topupsTitle}</h2><p className="text-small text-ink-600">{c.topupsDesc}</p>
            <ul className="space-y-2">{catalog.topup_packs.map((k) => (
              <li key={k.code} data-testid={`pack-${k.code}`} className="flex justify-between gap-3 border-b border-cream-300 pb-2">
                <span>{k.replies.toLocaleString("en-US")} {c.replies}<span className="block text-small text-ink-600">{c.validity}</span></span>
                <span dir="ltr" className="font-bold">{sarWhole(k.price_halalas)} {cur} <span className="text-small text-ink-600 font-normal">{c.plusVat}</span></span>
              </li>))}</ul>
          </Card>
          <Card radius="lg" className="p-7 space-y-4">
            <h2 className="text-h3">{c.addonsTitle}</h2><p className="text-small text-ink-600">{c.addonsDesc}</p>
            <ul className="space-y-2">{catalog.addons.map((a) => (
              <li key={a.code} className="flex justify-between gap-3 border-b border-cream-300 pb-2">
                <span>{a.code === "seat" ? c.seatAddon : c.numberAddon}{!a.available && <Chip tone="muted" className="ms-2 !py-0.5 !px-2 !text-xs">{c.unavailable}</Chip>}</span>
                <span dir="ltr" className="font-bold">{sarWhole(a.monthly_halalas)} {cur} <span className="text-small text-ink-600 font-normal">{c.perMonth} {c.plusVat}</span></span>
              </li>))}</ul>
          </Card>
        </section>

        <Card radius="lg" tone="cream" className="max-w-3xl mx-auto p-7 space-y-3">
          <h2 className="text-h3">{c.notesTitle}</h2>
          <ul className="list-disc ps-5 space-y-2 text-ink-600 text-body">{c.notes.map((n) => <li key={n}>{n}</li>)}</ul>
          <p><Link className="text-gold-600 font-semibold underline underline-offset-4 focus-visible:outline focus-visible:outline-2 focus-visible:outline-gold-600" href={`/${locale}/refund`}>{c.refundLink}</Link></p>
        </Card>
      </div>

      <section className="bg-navy-900 text-white px-5 md:px-16 py-[72px]">
        <div className="max-w-3xl mx-auto flex flex-col items-center gap-5 text-center">
          <h2 className="text-[28px] leading-10 md:text-h2 text-white">{c.questionsTitle}</h2>
          <p className="text-body md:text-body-l text-white/80">{c.questionsDesc}</p>
          <Button href={`/${locale}/sign-in`}>{c.contactCta}</Button>
        </div>
      </section>
    </>
  );
}
