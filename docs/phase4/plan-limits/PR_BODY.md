## Plan limits on every plan (Task 2) — code only, owner decides numbers

- `catalog.REQUIRED_PLAN_LIMIT_KEYS`; `plan_seed.validate` refuses an active plan missing any key or with a bad value; `tests/test_plan_limits.py` fails the same way.
- New limits: `media_seconds_per_month` (office cap can only lower it), `xsms_spend_cap_halalas` (ceiling on the office's X/SMS cap in `cost_cap.reserve`), `channels` now set on every plan. Values PROVISIONAL in `plans_config.json` + `docs/pricing-decisions.md`. Prices untouched.
- `quotas.snapshot` now returns remaining, bilingual labels, metered extras and `blocks` (reason, Arabic + English); 402 detail carries `message_en`. Billing page renders them in the UI language.
- Tests: `tests/test_plan_limits.py` (13), frontend `quota-format.test.cjs`.

NOT verified: no real billing/DB run of the SQL `least()` ceiling (covered by unit-level lookup tests only; the existing X/SMS cap tests still pass in the full run). Existing DB plan rows only get the new keys after `plan_seed seed` runs on the server.
