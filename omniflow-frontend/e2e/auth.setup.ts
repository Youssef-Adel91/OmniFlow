import { clerk, setupClerkTestingToken } from '@clerk/testing/playwright';
import { test as setup } from '@playwright/test';
import { STATE } from './state';

/** Signs the Clerk test user in ONCE and stores the browser state for the signed-in specs (e2e/.auth/ is git-ignored). */
const EMAIL = process.env.E2E_CLERK_EMAIL;
const PASSWORD = process.env.E2E_CLERK_PASSWORD;
setup.skip(!process.env.CLERK_SECRET_KEY || !EMAIL || !PASSWORD, 'set CLERK_SECRET_KEY, E2E_CLERK_EMAIL and E2E_CLERK_PASSWORD (test user of the Clerk development instance)');

setup('sign in with the Clerk test user', async ({ page }) => {
  await setupClerkTestingToken({ page });
  await page.goto('/ar/sign-in');                       // any page that loads Clerk
  await clerk.signIn({ page, signInParams: { strategy: 'password', identifier: EMAIL!, password: PASSWORD! } });
  await page.goto('/ar/dashboard');
  await page.waitForURL(/\/ar\/(dashboard|inbox|onboarding)/, { timeout: 30_000 });
  await page.context().storageState({ path: STATE });
});
