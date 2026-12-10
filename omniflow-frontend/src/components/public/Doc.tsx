import React from "react";

export interface DocSection { h: string; p: string[] }

/** A legal / policy document page (Swift Home template): title, contents card (sticky at wide widths), then the sections. The text itself is a placeholder pending lawyer review, so the draft banner stays. */
export function Doc({ title, draft, sections, children, locale = "ar" }: { title: string; draft: string; sections: DocSection[]; children?: React.ReactNode; locale?: string }) {
  const toc = locale === "ar" ? "المحتويات" : "Contents";
  return (
    <div className="bg-cream-100 text-navy-900">
      <header className="px-5 md:px-16 pt-12 md:pt-16 pb-8 text-center">
        <h1 className="text-[34px] leading-[46px] md:text-h1 text-navy-900">{title}</h1>
      </header>
      <div className="max-w-[1200px] mx-auto px-5 md:px-16 xl:px-[120px] pb-20 md:pb-24 grid gap-10 lg:grid-cols-[1fr_300px] lg:gap-12 items-start">
        <p role="note" className="lg:col-span-2 rounded-[20px] border border-gold-500/60 bg-gold-300/20 text-navy-900 p-4 text-small">{draft}</p>
        <article className="flex flex-col gap-7 min-w-0">
          {sections.map((s, i) => (
            <section key={s.h} id={`s${i}`} className="flex flex-col gap-2.5 scroll-mt-24">
              <h2 className="text-h3 text-navy-900">{s.h}</h2>
              {s.p.map((t, j) => <p key={j} className="text-body text-ink-600">{t}</p>)}
            </section>
          ))}
          {children}
        </article>
        <nav aria-label={toc} className="rounded-[20px] border border-cream-300 bg-white p-6 flex flex-col gap-3 lg:sticky lg:top-24">
          <p className="text-h3 text-navy-900">{toc}</p>
          {sections.map((s, i) => (
            <a key={s.h} href={`#s${i}`} className="text-small !text-ink-600 hover:!text-navy-900 rounded focus-visible:outline focus-visible:outline-2 focus-visible:outline-gold-600">{s.h}</a>
          ))}
        </nav>
      </div>
    </div>
  );
}
