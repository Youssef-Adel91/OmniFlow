"""The deterministic rules applied to the model's answer BEFORE it is sent (one place, used by the LLM invoker AND by `scripts/eval_bot.py --live`, so the evaluation measures what the
customer actually receives, not the raw model text). Pure: no I/O."""
from __future__ import annotations

from typing import Any, Iterable

from src.sales import lang, matcher, phrasing


def finalize_reply(text: str, *, customer_text: str | None, context: str | None = "", previous: Iterable[str] = (), districts: Iterable[str] = (), first_reply: bool = False,
                   keep_ad_numbers: bool = False, only_one_ok: bool = False, has_appointment: bool = False, match: matcher.MatchResult | None = None,
                   requested: dict[str, Any] | None = None, english: bool = False) -> tuple[str, bool]:
    """(final text, language_mismatch). `language_mismatch` = an English customer got an Arabic answer: the caller must send its own deterministic reply instead."""
    out = phrasing.polish(text, customer_text=customer_text, context=context, previous=previous, districts=districts, first_reply=first_reply, keep_ad_numbers=keep_ad_numbers,
                          has_appointment=has_appointment, only_one_ok=only_one_ok)
    listings = match.listings if match is not None else []
    if english:
        out = lang.tidy_english(out, [c.get("type") for c in listings], [c.get("district") for c in listings if c.get("district")])
        if lang.arabic_dominant(out):
            return out, True
    if match is not None and listings:
        L = "en" if english else "ar"
        missing_place = matcher.place_missing(match, requested)
        out = phrasing.ensure_difference_notice(out, matcher.difference_notice(match, requested, lang=L),
                                                matcher.difference_needles(match, requested) if L == "ar" else ((missing_place.removeprefix("ال"),) if missing_place else ()),
                                                force=bool(missing_place))
        if requested and (requested.get("district") or requested.get("requested_place")):
            out = phrasing.drop_district_question(out)                       # he named the district: never ask him which one
    if not keep_ad_numbers and not has_appointment and not phrasing.asks_for_ad_number(customer_text):
        out = phrasing.strip_ad_numbers(out, [c.get("rega_ad_number") for c in listings])
    return phrasing.strip_trailing_spaces(out), False
