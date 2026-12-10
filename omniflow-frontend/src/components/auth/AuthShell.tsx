import Image from "next/image";
import Link from "next/link";
import React from "react";
import { authCopy } from "@/lib/public/auth-copy";
import { copyFor } from "@/lib/public/copy";
import type { PublicLocale } from "@/lib/public/site";

/** Split layout for sign-in / sign-up: the Clerk form on cream, a photo panel at the inline-end (hidden below lg). Direction follows the locale. */
export function AuthShell({ locale, mode, children }: { locale: PublicLocale; mode: "signIn" | "signUp"; children: React.ReactNode }) {
  const a = authCopy(locale);
  const brand = copyFor(locale).brand;
  const t = a[mode];
  return (
    <div dir={locale === "ar" ? "rtl" : "ltr"} lang={locale} className="min-h-screen flex bg-cream-100 text-navy-900">
      <main className="flex-1 flex items-center justify-center px-5 py-12">
        <div className="w-full max-w-[440px] flex flex-col gap-[22px]">
          <Link href={`/${locale}`} aria-label={a.back} className="flex items-center gap-3 self-start rounded focus-visible:outline focus-visible:outline-2 focus-visible:outline-gold-600">
            <span aria-hidden className="grid place-items-center size-10 rounded-xl bg-navy-900 text-gold-400 font-bold">{brand.split(" ").map((w) => w[0]).join("").toUpperCase()}</span>
            <span className="text-h3 font-bold text-navy-900">{brand}</span>
          </Link>
          <div className="flex flex-col gap-2">
            <h1 className="text-[30px] leading-[44px] md:text-h2 text-navy-900">{t.title}</h1>
            <p className="text-body text-ink-600">{t.sub}</p>
          </div>
          {children}
        </div>
      </main>
      <aside className="relative hidden lg:flex w-[600px] shrink-0 flex-col justify-end gap-4 p-14 text-white overflow-hidden" aria-hidden>
        <Image src="/images/aerial.webp" alt="" fill priority sizes="600px" className="object-cover" />
        <div className="absolute inset-0 bg-gradient-to-b from-navy-950/35 to-navy-950/90" />
        <p className="relative text-h2 text-white">{a.panelTitle}</p>
        <p className="relative text-body text-white/90">{a.panelDesc}</p>
      </aside>
    </div>
  );
}
