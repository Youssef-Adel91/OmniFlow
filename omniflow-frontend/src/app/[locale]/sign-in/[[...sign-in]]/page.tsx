import type { Metadata } from "next";
import { SignIn } from "@clerk/nextjs";
import { AuthShell } from "@/components/auth/AuthShell";
import { clerkAppearance } from "@/components/auth/clerkAppearance";
import { asLocale } from "@/lib/public/site";

export async function generateMetadata({ params }: { params: Promise<{ locale: string }> }): Promise<Metadata> {
  return { title: asLocale((await params).locale) === "ar" ? "تسجيل الدخول" : "Sign in" };
}

export default async function SignInPage({ params }: { params: Promise<{ locale: string }> }) {
  const locale = asLocale((await params).locale);
  return (
    <AuthShell locale={locale} mode="signIn">
      <SignIn routing="hash" appearance={clerkAppearance} fallbackRedirectUrl={`/${locale}/dashboard`} signUpFallbackRedirectUrl={`/${locale}/dashboard`} />
    </AuthShell>
  );
}
