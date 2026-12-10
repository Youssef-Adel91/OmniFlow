/**
 * Public landing page. Server component; copy lives in lib/public/copy.ts (ar/en). It states only what the product does today:
 * no invented statistics, customers, awards or "first in the market" claims.
 */
import type { Metadata } from "next";
import Image from "next/image";
import { BarChart3, Check, ClipboardList, FileSpreadsheet, Inbox, Megaphone, Users, Wallet, type LucideIcon } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { ChatBubble } from "@/components/ui/ChatBubble";
import { Chip } from "@/components/ui/Chip";
import { PublicShell } from "@/components/public/PublicShell";
import { copyFor } from "@/lib/public/copy";
import { landingCopy } from "@/lib/public/landing-copy";
import { pageMetadata } from "@/lib/public/meta";
import { asLocale } from "@/lib/public/site";

export async function generateMetadata({ params }: { params: Promise<{ locale: string }> }): Promise<Metadata> {
  const locale = asLocale((await params).locale);
  const c = copyFor(locale);
  return pageMetadata(locale, "", `${c.brand} — ${c.hero.title}`, c.hero.subtitle);
}

// One icon per feature card, in the same order as copy.features.items.
const FEATURE_ICONS: LucideIcon[] = [Inbox, ClipboardList, FileSpreadsheet, Users, Megaphone, BarChart3, Users, Wallet];

function SectionHeader({ eyebrow, title, desc, dark }: { eyebrow: string; title: string; desc?: string; dark?: boolean }) {
  return (
    <div className="flex flex-col items-start sm:items-center gap-3.5 text-start sm:text-center max-w-[820px] mx-auto w-full">
      <p className={`text-[15px] font-semibold ${dark ? "text-gold-400" : "text-gold-600"}`}>{eyebrow}</p>
      <h2 className={`text-[28px] leading-10 md:text-h2 ${dark ? "text-white" : "text-navy-900"}`}>{title}</h2>
      {desc ? <p className={`text-body md:text-body-l max-w-[700px] ${dark ? "text-white/80" : "text-ink-600"}`}>{desc}</p> : null}
    </div>
  );
}

export default async function LandingPage({ params }: { params: Promise<{ locale: string }> }) {
  const locale = asLocale((await params).locale);
  const c = copyFor(locale);
  const l = landingCopy(locale);
  const pad = "px-5 md:px-16 xl:px-[120px]";
  return (
    <PublicShell locale={locale} tone="light">
      {/* Hero */}
      <section className="relative isolate overflow-hidden bg-navy-900 text-white">
        <Image src="/images/skyline.webp" alt="" fill priority sizes="100vw" className="object-cover -z-20" />
        <div aria-hidden className="absolute inset-0 -z-10 ltr:bg-gradient-to-r rtl:bg-gradient-to-l from-navy-950/70 to-navy-950/90 md:from-navy-900/90 md:via-navy-900/60 md:to-navy-900/20" />
        <div aria-hidden className="absolute inset-x-0 bottom-0 h-56 -z-10 bg-gradient-to-t from-navy-900 to-transparent" />
        <div className={`max-w-[1440px] mx-auto ${pad} pt-8 pb-12 md:pt-14 md:pb-20 lg:pt-20 lg:pb-[110px] grid gap-12 lg:grid-cols-[620px_1fr] lg:gap-16 items-center`}>
          <div className="flex flex-col items-start gap-7">
            <Chip tone="gold" dot="#E2C97E" className="hidden md:inline-flex">{c.hero.badge}</Chip>
            <p className="md:hidden text-small text-gold-400">{c.hero.badge}</p>
            <h1 className="text-[34px] leading-[50px] sm:text-[44px] sm:leading-[60px] lg:text-display font-extrabold">{c.hero.title}</h1>
            <p className="text-body md:text-body-l text-white/90">{c.hero.subtitle}</p>
            <div className="flex flex-col sm:flex-row gap-3.5 w-full sm:w-auto">
              <Button href={`/${locale}/sign-up`} size="lg" className="w-full sm:w-auto">{c.hero.ctaPrimary}</Button>
              <Button href={`/${locale}/pricing`} variant="ghost" size="lg" className="w-full sm:w-auto">{c.hero.ctaSecondary}</Button>
            </div>
            <p className="text-small text-white/80">{c.hero.note}</p>
          </div>
          <Card tone="dark" radius="lg" className="hidden md:flex w-full max-w-[440px] justify-self-center lg:justify-self-end p-6 flex-col gap-3.5 shadow-[0_30px_60px_-10px_rgba(0,0,0,0.45)]" aria-label={l.chat.example}>
            <div className="flex items-center gap-3 pb-3.5 border-b border-white/15">
              <span aria-hidden className="grid place-items-center size-11 rounded-full bg-gold-500 text-navy-900 text-small">AI</span>
              <div><p className="text-body leading-6">{l.chat.name}</p><p className="text-small text-whatsapp flex items-center gap-1.5"><span aria-hidden className="size-2 rounded-full bg-whatsapp" />{l.chat.online}</p></div>
            </div>
            {l.chat.msgs.map((m, i) => <ChatBubble key={i} from={m.from}>{m.text}</ChatBubble>)}
            <p className="text-small text-white/60 text-center">{l.chat.example}</p>
          </Card>
        </div>
      </section>

      {/* Channels strip */}
      <section className={`hidden md:block bg-cream-200 ${pad} py-10`} aria-label={l.channels.label}>
        <div className="max-w-[1200px] mx-auto flex flex-col items-center gap-5">
          <p className="text-small text-ink-600 text-center">{l.channels.label}</p>
          <ul className="flex flex-wrap justify-center gap-3.5">
            {l.channels.items.map((n) => <li key={n}><Chip tone="light" className="!text-body !font-normal !py-[11px] !px-[22px]">{n}</Chip></li>)}
          </ul>
        </div>
      </section>

      {/* Features */}
      <section id="features" className={`${pad} py-10 md:py-[110px] scroll-mt-24`}>
        <div className="max-w-[1200px] mx-auto flex flex-col gap-8 md:gap-14">
          <SectionHeader eyebrow={l.featuresEyebrow} title={c.features.title} desc={c.features.intro} />
          <ul className="grid gap-6 sm:grid-cols-2 lg:grid-cols-4">
            {c.features.items.map((f, i) => {
              const Icon = FEATURE_ICONS[i % FEATURE_ICONS.length];
              return (
                <li key={f.title}>
                  <Card radius="lg" className="h-full p-5 sm:p-8 flex flex-col gap-1.5 sm:gap-4 !rounded-[20px] sm:!rounded-3xl">
                    <span aria-hidden className="hidden sm:grid place-items-center size-[60px] rounded-2xl bg-navy-900 text-gold-400"><Icon size={28} /></span>
                    <h3 className="text-[20px] leading-[30px] md:text-h3">{f.title}</h3>
                    <p className="text-body text-ink-600">{f.desc}</p>
                  </Card>
                </li>
              );
            })}
          </ul>
        </div>
      </section>

      {/* Property showcase */}
      <section className={`bg-cream-200 ${pad} py-10 md:py-[110px]`}>
        <div className="max-w-[1200px] mx-auto grid gap-8 md:gap-12 lg:grid-cols-2 items-center">
          <div className="flex flex-col gap-5">
            <p className="text-[15px] font-semibold text-gold-600">{l.showcase.eyebrow}</p>
            <h2 className="text-[28px] leading-10 md:text-h2 text-navy-900">{l.showcase.title}</h2>
            <p className="text-body md:text-body-l text-ink-600">{l.showcase.desc}</p>
            <ul className="flex flex-col gap-3">
              {l.showcase.bullets.map((b) => (
                <li key={b} className="flex items-center gap-3 text-body"><span aria-hidden className="grid place-items-center size-[22px] rounded-full bg-gold-500 text-navy-900"><Check size={12} strokeWidth={3} /></span>{b}</li>
              ))}
            </ul>
          </div>
          <div className="sm:hidden relative h-[230px] w-full overflow-hidden rounded-3xl" aria-hidden><Image src="/images/villa.webp" alt="" fill sizes="100vw" className="object-cover" /></div>
          <div className="hidden sm:block relative mx-auto w-full max-w-[560px] h-[540px]" aria-hidden>
            <div className="absolute end-0 top-0 h-[61%] w-[71%] overflow-hidden rounded-[28px]"><Image src="/images/villa.webp" alt="" fill sizes="(min-width:1024px) 400px, 70vw" className="object-cover" /></div>
            <div className="absolute start-0 top-[46%] h-[43%] w-[48%] overflow-hidden rounded-[28px] border-[6px] border-cream-200"><Image src="/images/interior.webp" alt="" fill sizes="270px" className="object-cover" /></div>
            <div className="absolute end-0 bottom-0 h-[35%] w-[45%] overflow-hidden rounded-[28px] border-[6px] border-cream-200"><Image src="/images/tower.webp" alt="" fill sizes="250px" className="object-cover" /></div>
            <Card radius="md" className="absolute start-5 top-[13%] p-[18px] flex flex-col gap-1.5 shadow-[0_18px_36px_-6px_rgba(15,23,41,0.18)]">
              <span className="text-small text-gold-600">{l.showcase.cardLabel}</span>
              <span className="text-body text-navy-900">{l.showcase.cardTitle}</span>
              <span className="text-small text-ink-600">{l.showcase.cardMeta}</span>
            </Card>
          </div>
        </div>
      </section>

      {/* How it works */}
      <section id="how" className={`bg-navy-900 text-white ${pad} py-16 md:py-[110px] scroll-mt-24`}>
        <div className="max-w-[1200px] mx-auto flex flex-col gap-14">
          <SectionHeader dark eyebrow={l.howEyebrow} title={c.how.title} />
          <ol className="grid gap-6 sm:grid-cols-2 lg:grid-cols-4">
            {c.how.steps.map((st, i) => (
              <li key={st.title}>
                <Card tone="dark" radius="lg" className="h-full p-8 flex flex-col gap-3.5 !rounded-3xl">
                  <span aria-hidden className="text-[48px] leading-[60px] font-extrabold text-gold-500">{(i + 1).toLocaleString(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US")}</span>
                  <h3 className="text-[20px] leading-8 md:text-h3 text-white">{st.title}</h3>
                  <p className="text-body text-white/80">{st.desc}</p>
                </Card>
              </li>
            ))}
          </ol>
        </div>
      </section>

      {/* FAQ */}
      <section id="faq" className={`${pad} py-16 md:py-[110px] scroll-mt-24`}>
        <div className="max-w-[880px] mx-auto flex flex-col gap-12">
          <SectionHeader eyebrow={l.faqEyebrow} title={c.faq.title} />
          <div className="flex flex-col gap-3.5">
            {c.faq.items.map((f) => (
              <details key={f.q} className="group rounded-[20px] border border-cream-300 bg-white px-7 py-5">
                <summary className="cursor-pointer list-none text-[18px] leading-8 md:text-h3 font-bold text-navy-900 rounded focus-visible:outline focus-visible:outline-2 focus-visible:outline-gold-600 flex justify-between gap-4">
                  {f.q}<span aria-hidden className="text-gold-600 transition group-open:rotate-45">+</span>
                </summary>
                <p className="mt-2.5 text-body text-ink-600">{f.a}</p>
              </details>
            ))}
          </div>
        </div>
      </section>

      {/* Final CTA */}
      <section className={`bg-gold-500 text-navy-900 ${pad} py-12 md:py-20`}>
        <div className="max-w-[900px] mx-auto flex flex-col items-center gap-7 text-center">
          <h2 className="text-[30px] leading-10 md:text-h1 text-navy-900">{c.cta.title}</h2>
          <p className="text-body md:text-body-l">{c.cta.desc}</p>
          <Button href={`/${locale}/sign-up`} variant="navy" size="lg">{c.cta.button}</Button>
        </div>
      </section>
    </PublicShell>
  );
}
