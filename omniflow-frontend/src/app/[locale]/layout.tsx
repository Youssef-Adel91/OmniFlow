/**
 * app/[locale]/layout.tsx — Root Locale Layout
 *
 * Provides the shared <html> and <body> tags for ALL routes under [locale]
 * (both the (auth) and (dashboard) route groups).
 *
 * Route params are asynchronous in Next.js 16.
 */
import type { Metadata } from "next";
import { getMessages } from "next-intl/server";
import { NextIntlClientProvider } from "next-intl";
import { routing, type Locale } from "@/i18n/routing";
import { Cairo, Inter } from "next/font/google";
import "../globals.css";

const cairo = Cairo({ subsets: ["arabic", "latin"], weight: ["400", "500", "600", "700", "800"], variable: "--font-cairo", display: "swap" });
const inter = Inter({ subsets: ["latin"], weight: ["400", "500", "600", "700"], variable: "--font-inter", display: "swap" });

// ── Metadata ──────────────────────────────────────────────────────────────────

export const metadata: Metadata = {
  title: {
    template: "%s | OmniFlow AI",
    default: "OmniFlow AI — منصة إدارة العقارات",
  },
  description: "منصة إدارة العقارات والمحادثات بالذكاء الاصطناعي",
};

// ── Helpers ───────────────────────────────────────────────────────────────────

function localeDir(locale: Locale): "rtl" | "ltr" {
  return locale === "ar" ? "rtl" : "ltr";
}

// ── Layout ────────────────────────────────────────────────────────────────────

interface RootLocaleLayoutProps {
  children: React.ReactNode;
  params: Promise<{ locale: string }>;
}

export default async function RootLocaleLayout({
  children,
  params,
}: RootLocaleLayoutProps) {
  const locale = (await params).locale as Locale;

  // Validate — fall back to default if somehow invalid
  const safeLocale = (routing.locales as readonly string[]).includes(locale)
    ? locale
    : routing.defaultLocale;

  const dir = localeDir(safeLocale);
  const messages = await getMessages();

  return (
    <html
      lang={safeLocale}
      dir={dir}
      className={`h-full ${cairo.variable} ${inter.variable}`}
      suppressHydrationWarning
    >
      <head>
        <meta name="viewport" content="width=device-width, initial-scale=1" />
        <link rel="icon" href="/favicon.ico" />
      </head>

      <body
        className={
          safeLocale === "ar"
            ? "h-full antialiased font-arabic"
            : "h-full antialiased font-sans"
        }
      >
        <NextIntlClientProvider locale={safeLocale} messages={messages}>
          {children}
        </NextIntlClientProvider>
      </body>
    </html>
  );
}
