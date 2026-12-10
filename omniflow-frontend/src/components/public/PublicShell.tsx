import Link from "next/link";
import React from "react";
import { copyFor } from "@/lib/public/copy";
import type { PublicLocale } from "@/lib/public/site";
import { Button } from "@/components/ui/Button";
import { LangSwitch } from "./LangSwitch";

/** Header + footer shared by every public (logged-out) page. Server component; keyboard-friendly (skip link, landmarks, focus rings). */
export function PublicShell({ locale, children, tone = "dark" }: { locale: PublicLocale; children: React.ReactNode; tone?: "dark" | "light" }) {
  const c = copyFor(locale);
  const dir = locale === "ar" ? "rtl" : "ltr";
  const link = "text-body text-white/85 hover:text-gold-400 focus-visible:outline focus-visible:outline-2 focus-visible:outline-gold-400 rounded";
  return (
    <div dir={dir} lang={locale} className={`min-h-screen antialiased [&_h1]:text-inherit [&_h2]:text-inherit [&_h3]:text-inherit ${tone === "light" ? "bg-cream-100 text-navy-900" : "bg-navy-900 text-white"}`}>
      <a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:start-2 focus:z-[60] focus:bg-gold-500 focus:text-navy-900 focus:px-4 focus:py-2 focus:rounded-lg">
        {locale === "ar" ? "تخطَّ إلى المحتوى" : "Skip to content"}
      </a>
      <header className="sticky top-0 z-50 bg-navy-950/95 backdrop-blur">
        <div className="max-w-[1440px] mx-auto px-5 md:px-16 h-[76px] flex items-center justify-between gap-3">
          <Link href={`/${locale}`} className="flex items-center gap-3 rounded focus-visible:outline focus-visible:outline-2 focus-visible:outline-gold-400">
            <span aria-hidden className="grid place-items-center size-9 sm:size-11 rounded-[10px] sm:rounded-xl bg-gold-500 text-navy-900 font-bold">{c.brand.split(" ").map((w) => w[0]).join("").toUpperCase()}</span>
            <span className="flex flex-col leading-tight"><span className="text-[20px] leading-8 sm:text-h3 font-bold text-white">{c.brand}</span><span className="hidden sm:block text-small text-gold-400">{c.tagline}</span></span>
          </Link>
          <nav aria-label={c.nav.menuLabel} className="hidden lg:flex items-center gap-9">
            <Link href={`/${locale}`} className={link}>{c.nav.home}</Link>
            <Link href={`/${locale}#features`} className={link}>{c.nav.features}</Link>
            <Link href={`/${locale}#how`} className={link}>{c.nav.how}</Link>
            <Link href={`/${locale}/pricing`} className={link}>{c.nav.pricing}</Link>
            <Link href={`/${locale}#faq`} className={link}>{c.nav.faq}</Link>
          </nav>
          <div className="hidden sm:flex items-center gap-2">
            <LangSwitch locale={locale} label={c.nav.lang} />
            <Button href={`/${locale}/sign-in`} variant="ghost" className="hidden sm:inline-flex !px-5 !py-2.5 !text-[15px]">{c.nav.signIn}</Button>
            <Button href={`/${locale}/sign-up`} className="whitespace-nowrap !px-3.5 sm:!px-5 !py-2.5 !text-[14px] sm:!text-[15px]">{c.nav.start}</Button>
          </div>
          <details className="sm:hidden relative group">
            <summary aria-label={c.nav.menuLabel} className="list-none cursor-pointer flex flex-col gap-[5px] p-2 rounded focus-visible:outline focus-visible:outline-2 focus-visible:outline-gold-400">
              <span className="h-0.5 w-6 bg-white" /><span className="h-0.5 w-6 bg-white" /><span className="h-0.5 w-6 bg-white" />
            </summary>
            <nav aria-label={c.nav.menuLabel} className="absolute end-0 top-full mt-3 w-64 flex flex-col gap-4 rounded-2xl border border-white/15 bg-navy-950 p-5 shadow-xl">
              <Link href={`/${locale}`} className={link}>{c.nav.home}</Link>
              <Link href={`/${locale}#features`} className={link}>{c.nav.features}</Link>
              <Link href={`/${locale}#how`} className={link}>{c.nav.how}</Link>
              <Link href={`/${locale}/pricing`} className={link}>{c.nav.pricing}</Link>
              <Link href={`/${locale}#faq`} className={link}>{c.nav.faq}</Link>
              <Link href={`/${locale}/sign-in`} className={link}>{c.nav.signIn}</Link>
              <Button href={`/${locale}/sign-up`} size="block">{c.nav.start}</Button>
              <LangSwitch locale={locale} label={c.nav.lang} />
            </nav>
          </details>
        </div>
      </header>
      <main id="main" tabIndex={-1}>{children}</main>
      <footer className="bg-navy-950 text-white">
        <div className="max-w-6xl mx-auto px-4 py-10 grid gap-8 sm:grid-cols-3 text-sm text-white/80">
          <div><p className="text-h3 font-bold text-white">{c.brand}</p><p className="mt-2">{c.tagline}</p><p className="mt-2 text-white/60">{c.footer.draftNote}</p></div>
          <nav aria-label={c.footer.product}><p className="font-semibold text-white mb-3">{c.footer.product}</p>
            <ul className="space-y-2"><li><Link className="text-white/80 hover:text-white" href={`/${locale}/pricing`}>{c.footer.pricing}</Link></li>
              <li><Link className="text-white/80 hover:text-white" href={`/${locale}#features`}>{c.nav.features}</Link></li><li><Link className="text-white/80 hover:text-white" href={`/${locale}#faq`}>{c.nav.faq}</Link></li></ul></nav>
          <nav aria-label={c.footer.legal}><p className="font-semibold text-white mb-3">{c.footer.legal}</p>
            <ul className="space-y-2"><li><Link className="text-white/80 hover:text-white" href={`/${locale}/privacy`}>{c.footer.privacy}</Link></li><li><Link className="text-white/80 hover:text-white" href={`/${locale}/terms`}>{c.footer.terms}</Link></li>
              <li><Link className="text-white/80 hover:text-white" href={`/${locale}/refund`}>{c.footer.refund}</Link></li><li><Link className="text-white/80 hover:text-white" href={`/${locale}/data-deletion`}>{c.footer.deletion}</Link></li></ul></nav>
        </div>
        <p className="text-center text-xs text-white/60 pb-8">© {new Date().getFullYear()} {c.brand}. {c.footer.rights}</p>
      </footer>
    </div>
  );
}
