/**
 * app/[locale]/(dashboard)/inbox/layout.tsx
 *
 * Provides the <title> and <meta name="description"> for the Smart Inbox route.
 *
 * WHY THIS FILE EXISTS:
 *   Next.js 13+ does not allow `export const metadata` inside a file marked
 *   `"use client"`. Since inbox/page.tsx must be a client component (it runs
 *   hooks — useEffect, useInboxStream), the metadata object lives here in a
 *   server-side layout instead.
 *
 *   This layout is a thin pass-through — it renders `{children}` with no
 *   extra DOM wrapper so the parent (dashboard) layout's padding / grid is
 *   completely unaffected.
 */
import type { Metadata } from "next";
import type { ReactNode } from "react";

export async function generateMetadata({ params }: { params: Promise<{ locale: string }> }): Promise<Metadata> {
  const ar = (await params).locale === "ar";
  return {
    title: ar ? "صندوق الرسائل الذكي" : "Smart Inbox",
    description: ar
      ? "تابع محادثات عملائك على واتساب وبقية القنوات لحظة بلحظة، مع مساعد ذكي."
      : "Manage and respond to real-time customer conversations across WhatsApp and all channels.",
    robots: { index: false, follow: false }, // dashboard pages are private
  };
}

export default function InboxLayout({ children }: { children: ReactNode }) {
  // Thin pass-through — no wrapper element to avoid layout shift.
  return <>{children}</>;
}
