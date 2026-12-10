import type { Metadata } from "next";
import { SignUp } from "@clerk/nextjs";
import { AuthShell } from "@/components/auth/AuthShell";
import { clerkAppearance } from "@/components/auth/clerkAppearance";
import { asLocale } from "@/lib/public/site";

export async function generateMetadata({ params }: { params: Promise<{ locale: string }> }): Promise<Metadata> {
  return { title: asLocale((await params).locale) === "ar" ? "إنشاء حساب" : "Sign up" };
}

export default async function SignUpPage({ params }: { params: Promise<{ locale: string }> }) {
  const locale = asLocale((await params).locale);
  return (
    <AuthShell locale={locale} mode="signUp">
      <SignUp routing="hash" appearance={clerkAppearance} fallbackRedirectUrl={`/${locale}/dashboard`} signInFallbackRedirectUrl={`/${locale}/dashboard`} />
    </AuthShell>
  );
}
