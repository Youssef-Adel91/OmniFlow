"""Plan limit vocabulary and the free-trial caps (single place; the plan rows themselves live in the `plans` table).

Limit keys inside `plans.limits` (a missing key = unlimited):
    messages_per_month   AI replies per month (the hard cap lives in the LLM invoker, see credits.py)
    seats                team members (active users + pending invitations)
    whatsapp_numbers     connected WhatsApp numbers (the data model holds ONE per tenant today, so this can never be exceeded)
    properties           property listings
    contacts             customer records
    campaigns            False = broadcast campaigns not available on the plan
    channels             number of connected channel groups (WhatsApp / Meta page)
    media_seconds_per_month   voice-note seconds the assistant may transcribe per month (phase 4; the office's own cap can only LOWER it)
    xsms_spend_cap_halalas    ceiling for the monthly spend cap of the paid X / SMS channels, in halalas (the office's own cap can only lower it; 0 = those channels may not send)

EVERY non-retired plan must define EVERY key in REQUIRED_PLAN_LIMIT_KEYS (plan_seed.validate refuses the config otherwise; a test guards it). The numbers are PROVISIONAL:
the owner decides the real ones (docs/pricing-decisions.md). A missing key still means "unlimited" at runtime, which is exactly why the plans may no longer omit one.
"""
from __future__ import annotations

LABELS_AR = {
    "properties": "العقارات",
    "contacts": "جهات الاتصال",
    "seats": "المقاعد",
    "channels": "القنوات",
    "whatsapp_numbers": "أرقام الواتساب",
    "campaigns": "الحملات التسويقية",
    "messages_per_month": "ردود الذكاء الاصطناعي",
    "media_seconds_per_month": "دقائق الرسائل الصوتية",
    "xsms_spend_cap_halalas": "سقف إنفاق X والرسائل النصية",
}
LABELS_EN = {
    "properties": "Properties", "contacts": "Contacts", "seats": "Team seats", "channels": "Channels", "whatsapp_numbers": "WhatsApp numbers",
    "campaigns": "Marketing campaigns", "messages_per_month": "AI replies", "media_seconds_per_month": "Voice-note minutes", "xsms_spend_cap_halalas": "X / SMS spend cap",
}

# Every non-retired plan in plans_config.json must set all of these (explicit, even when large): see the module docstring.
REQUIRED_PLAN_LIMIT_KEYS = ("messages_per_month", "seats", "whatsapp_numbers", "properties", "contacts", "campaigns", "channels", "media_seconds_per_month", "xsms_spend_cap_halalas")

# Free trial (no card): 14 days (billing_trial_days), see PRICING_STUDY. `contacts` is deliberately unset (not specified by the owner).
TRIAL_LIMITS: dict = {
    "messages_per_month": 300,
    "channels": 1,
    "seats": 2,
    "properties": 50,
    "campaigns": False,
    "media_seconds_per_month": 300,           # PROVISIONAL: 5 minutes of voice notes during the trial
    "xsms_spend_cap_halalas": 0,              # the paid X / SMS channels cannot send during the trial
}

ADDON_LIMIT_KEYS = {"seats": "addon_seats", "whatsapp_numbers": "addon_whatsapp_numbers"}


def effective_limits(sub, plan) -> dict | None:
    """What this subscription may use right now. None = unlimited (exempt / internal tenants, or no subscription)."""
    if sub is None or getattr(sub, "is_exempt", False):
        return None
    if sub.status == "trial":
        return dict(TRIAL_LIMITS)
    limits = dict((plan.limits if plan is not None else None) or {})
    for key, column in ADDON_LIMIT_KEYS.items():
        extra = int(getattr(sub, column, 0) or 0)
        if extra and limits.get(key):
            limits[key] = int(limits[key]) + extra
    return limits
