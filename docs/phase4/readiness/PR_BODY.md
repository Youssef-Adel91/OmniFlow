## Go-live readiness page (Task 3)
- `services/readiness.py` (pure `evaluate` + `gather`), router `/api/v1/readiness` (GET, POST activate / deactivate / accept-legal), migration `0048_go_live_readiness` (`tenants.bot_activated_at`, legal acceptance columns; existing offices backfilled as already live).
- Hard items: persona style gate (`unapproved_style`), approved replies (consultation offices), handoff recipient + channel, a connected AND healthy channel, active plan, business hours, legal accepted (current version), media settings reviewed. Soft: bot tried. Each item links to the fixing settings page; Arabic + English. `activate` returns 409 + the missing items.
- The invoker only honours activation when `GO_LIVE_GATE_ENABLED=true` (default OFF so nobody running today is silenced).
- Frontend: `/[locale]/readiness` page + sidebar link; helpers unit-tested (`tests/readiness.test.cjs`). Backend: `tests/test_readiness.py` (15, incl. real-DB gather).
NOT verified: the page was not opened in a browser (no Clerk session here); only type-check, lint and the pure-helper tests. Legal text is a placeholder version label; the lawyer owns the wording.
