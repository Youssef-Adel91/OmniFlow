## chore/env-and-docs-sync
Base: `chore/full-test-run` (stack; PR #88 not yet in main).

- `scripts/check_env_example.py`: parses `Settings` (ast, no import) + frontend `process.env.*`; fails if a name is missing from `omniflow-backend/.env.example`, `omniflow-deploy/.env.prod.example` or `docs/env-reference.md`. Added to CI (backend job, 2 lines).
- Before: 57 names missing from the backend example, 155 from the prod example, 6 from the docs. After: 0 / 0 / 0 (`python scripts/check_env_example.py` -> OK).
- Added blocks list every remaining variable commented with its code default (secrets always empty); `GOOGLE_OAUTH_CLIENT_ID/SECRET` (YouTube) are visible and EMPTY in the prod example. No `<REQUIRED...>` value was added or removed, so the `deploy.sh` placeholder check behaves as before.
- `docs/user-guide-ar.md`: Telegram, YouTube and how comments are handled, in plain Arabic.
- TikTok / X / SMS variables do not exist yet (tasks 5); the script will force them into the examples when they land.
- Not verified: `omniflow-deploy/tests/validate_deploy_files.sh` fails on this Windows machine at its embedded python (cp1252 decode); to run in Linux container in the hardening task.
