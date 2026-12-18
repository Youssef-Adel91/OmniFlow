## Meta app readiness pack (docs only)

**What changes for a customer:** nothing; it shortens the path to Live mode and App Review.

- `docs/meta-app-review-pack.md` rewritten: permissions the code really uses (read from `config.py`, `facebook_oauth.py`, `meta_diagnostics.py`, the WhatsApp client and signup code), English "how we use this permission" texts, what each screencast must show, exact URLs with `https://DOMAIN/...` placeholders, and the list of what only the owner can click.
- `docs/go-live-checklist.md` section D replaced with the accurate list (owner-only vs server side).
- Confirmed by reading code: data-deletion callback `/api/v1/meta/data-deletion` (and `/api/v1/webhooks/meta/data-deletion`) verifies `signed_request` and deletes/anonymises; privacy, terms, refund and data-deletion (+status) pages exist and are public.

### Not done
- Nothing clicked or checked in Meta. Current Meta permission names and Advanced Access rules were **not** re-verified online; the pack says to confirm in the dashboard. Whether Embedded Signup needs `business_management`: unverified.
- Pages not opened in a browser on a live domain.

### Tests run
`pytest tests/test_meta_data_deletion.py tests/test_meta_data_deletion_customers.py`: 4 passed, 10 skipped (need PostgreSQL, not run here).

### Open questions
- Production domain? The legal pages still carry a "draft awaiting lawyer" banner: reviewers may object.

Generated with Claude Code
