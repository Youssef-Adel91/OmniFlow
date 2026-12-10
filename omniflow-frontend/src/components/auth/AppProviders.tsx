import { ClerkProvider } from "@clerk/nextjs";
import { arSA } from "@clerk/localizations";
import { getLocale } from "next-intl/server";
import React from "react";
import { AuthHydrator } from "@/components/auth/AuthHydrator";

const AR = {
  ...arSA,
  formFieldInputPlaceholder__emailAddress: "أدخل بريدك الإلكتروني",
  formFieldInputPlaceholder__emailAddress_username: "أدخل بريدك الإلكتروني أو اسم المستخدم",
  formFieldInputPlaceholder__username: "أدخل اسم المستخدم",
  formFieldInputPlaceholder__password: "أدخل كلمة المرور",
  formFieldInputPlaceholder__firstName: "الاسم الأول",
  formFieldInputPlaceholder__lastName: "اسم العائلة",
  formFieldInputPlaceholder__phoneNumber: "أدخل رقم الجوال",
};

/**
 * Clerk + the deferred store hydration, mounted ONLY around the signed-in / auth areas (dashboard, onboarding, sign-in, sign-up, legacy login).
 * The public marketing and legal pages deliberately do not load it: Clerk's client bundle is a large part of first-load JS and those pages
 * never read the session (route protection happens in the middleware, on the server).
 * Clerk's own UI (sign-in/up, user menu) is Arabic on the Arabic site and stays Clerk's default (English) on /en.
 */
export async function AppProviders({ children }: { children: React.ReactNode }) {
  const locale = await getLocale();
  return (
    <ClerkProvider localization={locale === "ar" ? AR : undefined}>
      <AuthHydrator />
      {children}
    </ClerkProvider>
  );
}
