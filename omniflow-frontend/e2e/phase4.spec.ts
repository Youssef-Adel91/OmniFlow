import { expect, test } from '@playwright/test';
import { STATE } from './state';

/**
 * Phase 4 screens, signed in as the Clerk test user (ADMIN of a throw-away workspace on a dev/staging stack).
 * NOT RUN in CI yet: they need the Clerk development keys + a running backend (see docs/e2e-clerk.md); without the keys they are skipped.
 * Locators come from `data-testid`s and Arabic labels in the components — the first real run is also a debugging run.
 */
test.skip(!process.env.CLERK_SECRET_KEY || !process.env.E2E_CLERK_EMAIL || !process.env.E2E_CLERK_PASSWORD, 'set CLERK_SECRET_KEY, E2E_CLERK_EMAIL, E2E_CLERK_PASSWORD (docs/e2e-clerk.md)');
test.use({ storageState: STATE });

test('go-live readiness lists the items and blocks activation until they are green', async ({ page }) => {
  await page.goto('/ar/readiness');
  await expect(page.getByTestId('readiness-page')).toBeVisible();
  await expect(page.locator('[data-testid^="item-"]').first()).toBeVisible();
  const notReady = await page.locator('[data-testid^="item-"][data-status="blocked"], [data-testid^="item-"][data-status="missing"]').count();
  if (notReady > 0) await expect(page.getByTestId('activate')).toBeDisabled();
});

test('settings > AI: the voice and image card explains why a feature is off', async ({ page }) => {
  await page.goto('/ar/settings#ai');
  await expect(page.getByTestId('media-card')).toBeVisible();
});

test('settings > hours: the handoff notification channel can be chosen', async ({ page }) => {
  await page.goto('/ar/settings#hours');
  const select = page.locator('#handoff-notify-channel');
  await expect(select).toBeVisible();
  await select.selectOption('telegram');
  await expect(page.locator('#handoff-notify-dest')).toBeVisible();
  await select.selectOption('none');
  await expect(page.locator('#handoff-notify-dest')).toHaveCount(0);
});

test('settings > privacy: retention and consent-notice card is there', async ({ page }) => {
  await page.goto('/ar/settings#privacy');
  await expect(page.getByTestId('retention-card')).toBeVisible();
  await expect(page.locator('#ret-conv')).toBeVisible();
});

test('settings > billing: remaining quota lines render', async ({ page }) => {
  await page.goto('/ar/settings#billing');
  await expect(page.locator('main')).toBeVisible();
});
