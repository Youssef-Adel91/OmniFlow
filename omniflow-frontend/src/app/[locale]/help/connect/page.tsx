import type { Metadata } from "next";
import Link from "next/link";
import { PublicShell } from "@/components/public/PublicShell";
import { HELP_FAQ, HELP_GUIDES, PREREQS } from "@/lib/channelsCopy";
import { pageMetadata } from "@/lib/public/meta";

export async function generateMetadata({ params }: { params: Promise<{ locale: string }> }): Promise<Metadata> {
  const { locale } = await params;
  return pageMetadata(locale === "en" ? "en" : "ar", "/help/connect", "إزاي تربط واتساب وإنستجرام وماسنجر", "شرح بسيط خطوة بخطوة لربط قنوات شركتك.");
}

/** Public, Arabic-only guide: opened from the "شرح الربط خطوة بخطوة" link on every channel card. */
export default async function Page({ params }: { params: Promise<{ locale: string }> }) {
  const { locale } = await params;
  const here = locale === "en" ? "en" : "ar";
  return (
    <PublicShell locale="ar">
      <article dir="rtl" lang="ar" className="max-w-3xl mx-auto px-4 py-12 space-y-10 leading-8 text-gray-100">
        <header className="space-y-3">
          <h1 className="text-3xl font-bold text-white">إزاي تربط واتساب وإنستجرام وماسنجر</h1>
          <p>الربط بياخد دقايق ومش محتاج أي معلومات تقنية. اتبع الخطوات، ولو علقت اضغط «اطلب الربط» وفريقنا يعمله لك.</p>
          <nav aria-label="الأقسام" className="flex flex-wrap gap-3 text-sm">
            {HELP_GUIDES.map((g) => <a key={g.id} href={`#${g.id}`} className="rounded-full border border-[#C9A84C]/40 px-3 py-1 text-[#E4D5A5] hover:bg-[#C9A84C]/10">{g.title}</a>)}
            <a href="#faq" className="rounded-full border border-white/25 px-3 py-1 hover:bg-white/10">أسئلة شائعة</a>
          </nav>
        </header>

        {HELP_GUIDES.map((g) => (
          <section key={g.id} id={g.id} className="space-y-3 scroll-mt-24">
            <h2 className="text-2xl font-bold text-white">{g.title}</h2>
            <h3 className="font-semibold text-[#E4D5A5]">قبل ما تبدأ جهّز</h3>
            <ul className="list-disc ps-6 space-y-1">{PREREQS[g.id].map((t) => <li key={t}>{t}</li>)}</ul>
            <h3 className="font-semibold text-[#E4D5A5] pt-2">الخطوات</h3>
            <ol className="list-decimal ps-6 space-y-2">{g.steps.map((t) => <li key={t}>{t}</li>)}</ol>
          </section>
        ))}

        <section id="faq" className="space-y-4 scroll-mt-24">
          <h2 className="text-2xl font-bold text-white">أسئلة شائعة</h2>
          {HELP_FAQ.map((f) => (
            <div key={f.q} className="space-y-1">
              <h3 className="font-semibold text-white">{f.q}</h3>
              <p>{f.a}</p>
            </div>
          ))}
        </section>

        <p className="pt-4"><Link href={`/${here}/settings`} className="inline-block rounded-lg bg-[#C9A84C] text-[#0a1128] font-semibold px-5 py-3 hover:brightness-110">افتح صفحة ربط القنوات</Link></p>
      </article>
    </PublicShell>
  );
}
