"""Reply language. A customer who writes in ENGLISH is answered in English (fixed rule replies, qualification questions, viewing messages, the prompt rule, the deterministic inventory
reply). Every Arabic dialect — Saudi, Gulf, Egyptian, MSA — is left exactly as it was: only a message with NO Arabic letters and a clear majority of Latin letters counts as English.
Pure: no I/O."""
from __future__ import annotations

import re
from typing import Iterable

_ARABIC = re.compile(r"[؀-ۿݐ-ݿࢠ-ࣿ]")
_LATIN = re.compile(r"[A-Za-z]")


def is_english(text: str | None) -> bool:
    """True for «I'm looking for a 3 bedroom apartment under 1.2M» / «how much is the villa»; False for Arabic (any dialect), mixed lines that contain Arabic, digits/emoji only."""
    t = text or ""
    if _ARABIC.search(t):
        return False
    latin = len(_LATIN.findall(t))
    return latin >= 3


REPLIES_EN = {
    "cancel_choice": "Do you want me to cancel the viewing, or stop the messages?",
    "change_or_listing": "Do you mean changing the viewing time, or seeing another property?",
    "opt_out": "Done: automatic messages are stopped and we will not send any follow-up. If you need anything later, just message us any time 🤝",
    "injection": "I can help with property enquiries: searching for a property, the listed prices and booking a viewing. How can I help?",
    "other_customers_data": "Sorry, I can't share any customer's or owner's data. I can help with the available properties and booking a viewing 🤝",
    "complaint": "We're sorry about this experience. I'm handing your conversation to one of our team now so they can follow up with you directly.",
    "advice": "I can't give guarantees on returns, price forecasts or legal/financial advice, as that needs a specialist. I can show you the available properties at their listed prices and arrange a meeting with one of our advisors 🤝",
    "human_request": "Of course, I've passed you to one of our team and they will contact you directly 🤝",
    "competitor": "Understood. What are the details of the offer you got (property type, district and price)? I'd like to see whether we have something close, or connect you with an advisor.",
    "service_question": "Good question, and I don't want to give you unconfirmed information. One of our team will confirm the details and contact you about it, and I've handed you over to them now 🤝",
    "service_question_notify": "Good question, and I don't want to give you unconfirmed information. One of our team will confirm the details with you, and I've let them know. Meanwhile I'm still here to help 🤝",
    "pause": "Take your time, and if you need anything I'm here.",
    "negotiation": "Understood, price and negotiation are handled by one of our advisors. I've noted your request and I'm passing you to them now so they can contact you.",
}
PAUSE_REPLIES_EN = ("Take your time, and if you need anything I'm here.", "No problem, think it over, I'm at your service whenever you like.",
                    "No rush at all, come back to me whenever you're ready.", "Whenever suits you, we're ready when you decide.")
QUESTIONS_EN = {"budget": "What's your approximate budget?", "district": "Which district or area do you prefer?", "property_type": "Are you looking for an apartment, a villa, land, or something else?",
                "purpose": "Is it to live in or to invest?", "financing": "Will you pay cash or use bank financing?", "rooms": "How many bedrooms do you need?"}
SAFE_FALLBACK_EN = "Let me double-check the details with one of our advisors and get back to you with accurate information."
SERVICE_HANDOVER_EN = "One of our team will confirm the details of this service and get in touch with you about it."
TYPE_EN = {"apartment": "apartment", "villa": "villa", "land": "land", "office": "office", "commercial": "commercial unit", "warehouse": "warehouse", "daily_rental": "daily rental"}

PROMPT_RULE_EN = ("- The customer is writing in ENGLISH: answer in English only (short, natural, friendly). Property type and district names from the inventory may stay as written. "
                  "Do not switch to Arabic. Quote prices exactly as listed, in SAR.")


def has_letters(text: str | None) -> bool:
    t = text or ""
    return bool(_ARABIC.search(t) or _LATIN.search(t))


def conversation_is_english(text: str | None, previous: list[str] | tuple[str, ...] = ()) -> bool:
    """The language of THIS turn. A message with no letters at all («1», «👍», «٢») carries no language: it follows the most recent earlier customer message that has letters."""
    if has_letters(text):
        return is_english(text)
    for earlier in reversed(list(previous)):
        if has_letters(earlier):
            return is_english(earlier)
    return False


def reply(key: str, text: str | None, ar: dict[str, str], *, english: bool | None = None) -> str:
    """The fixed reply for `key` in the customer's language (`ar` = the Arabic table). `english` overrides the detection from `text` (used when the language comes from the conversation)."""
    en = is_english(text) if english is None else english
    return REPLIES_EN[key] if en and key in REPLIES_EN else ar[key]


def arabic_dominant(answer: str | None) -> bool:
    """Is the model's answer mostly Arabic? (used to catch an Arabic answer to an English customer)"""
    a = answer or ""
    ar, la = len(_ARABIC.findall(a)), len(_LATIN.findall(a))
    return ar > la


# ── deterministic tidy-up of an ENGLISH reply ────────────────────────────────────────────────────────────────────
PLURAL_EN = {"apartment": "Apartments", "villa": "Villas", "land": "Land plots", "office": "Offices", "commercial": "Commercial units", "warehouse": "Warehouses", "daily_rental": "Daily rentals"}
_HEADING_EN = re.compile(r"(?im)^[ \t]*(?P<h>[A-Za-z][A-Za-z ]{2,30}?)[ \t]+(?:available|options|listings)[ \t]*:[ \t]*$")
_QUESTION_START = r"(?:Would|Do|Does|Did|Are|Is|Can|Could|Shall|Should|Will|Have|Which|What|When|Where|Who|How|Want|Interested)"
_STUCK_QUESTION = re.compile(rf"(?<=[\w)])[ \t]+(?={_QUESTION_START}\b[^.!?\n]*\?[ \t]*$)")


_ROOMS_AR = re.compile(r"(?<![ء-ي])(\d+)\s*(?:غرف(?:ة|تين)?|غرفتين)(?![ء-ي])")
_DATA_LABELS = {"price", "location", "area", "size", "bedrooms", "bedroom", "bathrooms", "district", "type", "details", "note", "summary", "viewing", "map", "address", "advertisement number",
                "ad number", "rega"}
_LEAD_LABEL = re.compile(r"^(?P<ws>[ \t]*)(?P<w>[A-Za-z][A-Za-z\-' ]{1,28}):[ \t]+(?=\S)")


def strip_stray_label(text: str, listing_types: Iterable[str] = (), districts: Iterable[str] = ()) -> str:
    """An English word + colon at the very start of the reply that is not part of the data («Shuttered: apartment in Narjis…» — the model's slip) is removed. A heading about the listings
    («Apartments available:» ends the line, handled elsewhere), a type word, a district name and the data labels (Price:, Location:…) stay."""
    first, nl, rest = (text or "").partition("\n")
    m = _LEAD_LABEL.match(first)
    if not m:
        return text
    word = m.group("w").strip().lower()
    known = {TYPE_EN.get(t, str(t)).lower() for t in listing_types} | {PLURAL_EN.get(t, "").lower() for t in listing_types} | {str(d).lower() for d in districts}
    if word in _DATA_LABELS or word in known or any(k and k in word for k in known):
        return text
    return first[m.end():] + nl + rest


def tidy_english(text: str, listing_types: Iterable[str] = (), districts: Iterable[str] = ()) -> str:
    """For an English customer, whatever the model wrote: Arabic punctuation (« ، » « ؟ ») becomes ASCII, a heading that names the wrong kind of property («Shops available:» over apartments)
    is corrected (or becomes a neutral one when the listings are of several types), and the closing question goes on a line of its own."""
    out = (text or "").replace("،", ",").replace("؟", "?").replace("؛", ";")
    out = _ROOMS_AR.sub(lambda m: f"{m.group(1)} bedroom" + ("" if m.group(1) == "1" else "s"), out)           # «3 غرف» in an English reply: «3 bedrooms»
    out = strip_stray_label(out, listing_types, districts)
    out = re.sub(r"(?<=[A-Za-z]),(?=[A-Za-z])", ", ", out)
    types = [t for t in dict.fromkeys(listing_types) if t]
    if types:
        correct = PLURAL_EN.get(types[0], "Properties") if len(types) == 1 else "Properties"

        def heading(m: re.Match) -> str:
            h = m.group("h").strip().lower()
            ok = {PLURAL_EN.get(t, "").lower() for t in types} | {"properties", "listings", "options"} | {TYPE_EN.get(t, t).lower() for t in types}
            return m.group(0) if h in ok else f"{correct} available:"

        out = _HEADING_EN.sub(heading, out)
    return _STUCK_QUESTION.sub("\n", out)
