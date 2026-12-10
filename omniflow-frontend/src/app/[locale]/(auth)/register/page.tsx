import { SignUp } from "@clerk/nextjs";
import { AuthShell } from "@/components/auth/AuthShell";
import { clerkAppearance } from "@/components/auth/clerkAppearance";
import { asLocale } from "@/lib/public/site";

export default async function RegisterPage({ params }: { params: Promise<{ locale: string }> }) {
  const locale = asLocale((await params).locale);
  return (
    <AuthShell locale={locale} mode="signUp">
      <SignUp routing="hash" appearance={clerkAppearance} />
    </AuthShell>
  );
}
