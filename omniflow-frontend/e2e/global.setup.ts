import { clerkSetup } from '@clerk/testing/playwright';
import { test as setup } from '@playwright/test';

/**
 * Clerk testing-token setup. Needs a Clerk DEVELOPMENT instance (testing tokens do not exist for production instances):
 *   CLERK_SECRET_KEY (sk_test_…)  and  NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY (pk_test_…)  of that instance, in the environment that runs `npx playwright test`.
 * Without them this step is skipped and every signed-in test is skipped with a clear reason (see docs/e2e-clerk.md).
 */
setup.skip(!process.env.CLERK_SECRET_KEY || !(process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY || process.env.CLERK_PUBLISHABLE_KEY), 'set CLERK_SECRET_KEY + NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY (Clerk development instance)');
setup('clerk testing token', async () => { await clerkSetup(); });
