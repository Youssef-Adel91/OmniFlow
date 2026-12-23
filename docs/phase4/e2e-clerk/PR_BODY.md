## Task 9 — Playwright with Clerk login

**Changed:** `@clerk/testing` added (devDependency); `omniflow-frontend/playwright.config.ts` now has `clerk-global` and `clerk-auth` setup projects (skipped without keys) that `chromium` depends on; new `e2e/global.setup.ts`, `e2e/auth.setup.ts`, `e2e/state.ts`, `e2e/phase4.spec.ts` (5 tests: readiness, voice/image card, handoff notify fields, retention card, billing); `docs/e2e-clerk.md` setup guide; `e2e/.auth/` git-ignored.

**Result here:** `npx playwright test phase4.spec.ts flows.spec.ts` → 14 tests listed, **14 skipped** (no Clerk keys), 0 passed, 0 failed; `tsc` clean; `playwright test --list` shows 54 tests in 7 files (the public specs are unchanged).

**NOT verified:** nothing signed-in has actually run (no Clerk development instance/keys, no staging stack). Locators come from the components and may need adjusting on the first real run. Existing `public.spec.ts` was not run in this task (needs a dev server).
