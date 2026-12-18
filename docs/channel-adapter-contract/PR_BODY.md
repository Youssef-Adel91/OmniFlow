## Channel adapter contract and registry

**What changes for a customer:** nothing. No runtime path uses the registry; no behaviour changed.

### Changes
- `channel_adapters/base.py`: documented optional capability Protocols (`SupportsMedia`, `SupportsButtons`, `SupportsComments`) next to the existing `ChannelAdapter`. The existing Protocol is untouched.
- `channel_adapters/registry.py` (new): one `ChannelSpec` per platform (label, webhook prefix, connect flow, health key, capabilities, adapter class), with `problems(spec)` validation. WhatsApp/Instagram/Messenger registered as legacy (`adapter=None`), Telegram with its adapter.
- `tests/test_channel_registry.py` (new): fails if an adapter lacks `verify/parse/send_text`, declares a capability without the method (or the reverse), uses an unknown health key, or a live channel is unregistered; also proves the check fails on deliberately broken adapters.
- `docs/channels-adding-a-platform.md`: step-by-step recipe with a worked example.

### Decision: thin interface, not a rewrite
The three Meta channels run in production paths and cannot be tried against real Meta here, so they were **not** moved behind the Protocol. Documented in the recipe ("What was not refactored").

### Not done / dependencies
- The Telegram registry entry has `webhook_prefix=None` because the Telegram route lives in the `feat/telegram-channel` PR; set it to `/webhooks/telegram/{connection_id}` after that merges. The recipe also refers to migration 0042 and the Telegram router from that PR.
- `docs/channel-feasibility.md` (referenced by the recipe) comes from the `docs/channel-feasibility` PR.

### Tests run
- `pytest tests/test_channel_registry.py test_telegram_adapter.py test_channel_connect.py test_channel_health_selfheal.py`: 52 passed, existing tests unchanged. `ruff --select E9,F` clean on the new files. Full suite not run locally (CI).

Generated with Claude Code
