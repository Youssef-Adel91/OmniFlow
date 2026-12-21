# Signed-in end-to-end tests (Playwright + Clerk)

Status: **written, never run against a real Clerk instance** (no keys were available). Without the keys every signed-in test is reported as *skipped* (14 skipped locally), never as passed.

## How it works
`omniflow-frontend/playwright.config.ts` has three projects: `clerk-global` (gets a Clerk **testing token** with `clerkSetup()`, from `@clerk/testing`), `clerk-auth` (signs the test user in once with `clerk.signIn` and stores `e2e/.auth/user.json`, git-ignored) and `chromium` (all specs; signed-in ones reuse the stored state). Testing tokens let the tests skip Clerk's bot protection; they exist **only for Clerk development instances**, so point the tests at a dev/staging stack, never at production.

Specs: `e2e/phase4.spec.ts` (readiness page, voice/image card, handoff notification fields, retention card, billing), `e2e/flows.spec.ts` (older flows, UI sign-in with the same user), `e2e/public.spec.ts` (public pages, no Clerk).

## One-time setup (owner)
1. In the Clerk dashboard create or open a **Development** instance used by your staging stack (not the production one).
2. Create a test user there (email + password, no MFA). In the app (staging) make that user the **ADMIN** of a throw-away office.
3. Export these where you run the tests (never commit them):
   - `CLERK_SECRET_KEY` = the instance's secret key (`sk_test_…`)
   - `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY` = its publishable key (`pk_test_…`)
   - `E2E_CLERK_EMAIL`, `E2E_CLERK_PASSWORD` = the test user
   - `E2E_BASE_URL` = the staging frontend URL (default `http://localhost:3000`)
4. The backend of that stack must be running and use the same Clerk instance (`CLERK_ISSUER_URL`).
5. `cd omniflow-frontend && npx playwright test --trace off` (add `--project=chromium e2e/phase4.spec.ts` for just the phase 4 screens). On the first run expect to fix a few locators: they were written from reading the components, not from watching them.

## What the tests do not cover
Real payments, real WhatsApp/Telegram, email, and anything needing MFA or a social login. They check that the screens render and the key controls react.
