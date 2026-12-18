## docs/pricing-decisions
Base: `chore/hardening` (stack). Docs only, no code change.

`docs/pricing-decisions/README.md` lists every placeholder plan value (prices, limits, add-ons, top-up packs, trial, billing env vars, channel counting, X/SMS cost caps), where each lives, and the exact finalisation steps (`plan_seed seed` -> `finalize --dry-run` -> `finalize --yes`, gated by `prices_final`).

**Finding worth the owner's attention:** `limits.channels` exists only for the trial (1); none of the three paid plans defines it, so the plan channel limit is not enforced on paid plans today (the YouTube-counts / Telegram-free decisions only bite during the trial until the owner writes `channels` into each plan).
Nothing was run against a real database; descriptions come from reading the code.
