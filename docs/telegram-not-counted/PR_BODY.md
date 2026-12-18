## ما تغيّر
- `UNCOUNTED_CHANNELS = {"telegram"}` في `quotas.py`؛ `ensure_channel_slot` يتجاوز هذه القنوات. واتساب/ماسنجر كما هي.
- اختبارات: `tests/test_uncounted_channels.py` (3، تمرّ)، و`test_quotas.py` الموجود (7 تمرّ إجمالًا و10 تُتخطّى لأنها تحتاج PostgreSQL).
- `docs/channels.md` محدَّث.

مبني فوق `feat/telegram-channel` لأن PR تيليجرام لم يُدمج بعد.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
