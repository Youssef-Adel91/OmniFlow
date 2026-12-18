## Full test run (chore/full-test-run)

Base: `origin/feat/youtube-comments` (PR #88 was not yet merged into main).

### Before (previous reports)
- Backend: 1313 run, 412 skipped (no PostgreSQL / Redis). `next build` and Playwright never run.

### After (throwaway containers `duet-p3-pg` postgres:16 + `duet-p3-redis` redis:7, migrations to 0043 via `scripts/ci_prepare_db.py`, non-superuser RLS role)
- Backend `unittest discover`: **1313 run, OK, 5 skipped** (3 need `pg_dump`/`pg_restore` on the host PATH - Windows; 1 is "docs mounted in development"; 1 other env-conditional). 0 failures.
- Frontend: `type-check` clean, `eslint` 0 errors (139 warnings, pre-existing), `node --test` 113/113, `next build` OK.
- Playwright `e2e/public.spec.ts` against `next start`: first run 14 failed / 24 passed, now **38/38**. The other specs (`flows`, `user_flow`, `human_simulation`) need Clerk login + a running backend: NOT run.

### Real bugs fixed
- `gold-600` (#a8873f) had 2.9:1 contrast on the cream background (WCAG AA needs 4.5): now #85662a (4.6:1).
- Pricing "save %" text used `text-success` (3.3:1 on white): now `text-success-dark`.
- `e2e/public.spec.ts` was stale: expected plan codes `business`/`enterprise` (catalogue is now starter/pro/signature_ahmed/custom_persona) and its FAQ locator hit the mobile nav `<details>` instead of `#faq`.

### Housekeeping
- `omniflow-frontend/tsconfig.tsbuildinfo` removed from git tracking, `*.tsbuildinfo` added to the frontend `.gitignore`.

### Environment notes (not repo bugs)
- Chromium for Playwright was not installed on this Windows machine: used system Chrome through `PW_CHROMIUM_PATH`.
- `tests/__init__.py` forces the test Redis password (see its value there); the throwaway Redis must use it.
- The 3 pg_dump tests would run on Linux CI (the CI job installs postgresql-client).
