"""
Pure text rules for Facebook/Instagram comments (no I/O, no Redis, no Graph calls):

  * classify_text      -> should this comment be ignored / hidden / answered?   (before any reply is queued)
  * violates_public_policy -> may this AI answer be posted PUBLICLY?             (prices and promises stay out of public view)
  * render_public_template -> the fixed public reply used in "public_and_private" mode and as the safe replacement.

Everything is conservative: when in doubt a comment is answered the normal way, EXCEPT public answers that quote a price or
promise a return, which are never posted publicly. The word lists are deliberately short and obvious; tenants add their own
(`ignore_keywords`, `hide_keywords`) in Settings.
"""
from __future__ import annotations

import random
import re
import unicodedata
from dataclasses import dataclass

from src.shared.services.bulk_import.text import norm_text

# Built-in insults / scam accusations. Matched on the normalised text (no diacritics, unified letters) as whole words.
_ABUSIVE_WORDS = {
    "حقير", "حقيره", "زباله", "غبي", "غبيه", "حمار", "كلب", "كلاب", "وسخ", "قذر", "تافه", "ملعون",
    "نصاب", "نصابين", "نصابه", "حرامي", "حراميه", "احتيال", "محتال", "محتالين", "سرقه",
    "idiot", "stupid", "scam", "scammer", "scammers", "fraud", "thief", "trash", "garbage", "fuck", "shit", "bitch",
}
_URL = re.compile(r"(https?://|www\.|\b\w+\.(?:com|net|org|ly|me|io|xyz|ru|cn)\b)", re.I)
_LONG_REPEAT = re.compile(r"(.)\1{9,}")

# Prices / money amounts -- anything that looks like a quote. Checked on the raw text so "850,000" and "٨٥٠٫٠٠٠" are both caught.
_CURRENCY = r"(?:ريال|ر\.?\s?س|sar|sr|ر\.?\s?ق|درهم|aed|دينار|kwd|جنيه|egp|دولار|usd|\$|€|ألف|الف|مليون|مليار|k|m)"
_PRICE_AFTER = re.compile(rf"[\d٠-٩][\d٠-٩,.٬٫]*\s*{_CURRENCY}\b", re.I)
_PRICE_BEFORE = re.compile(rf"(?<!\w){_CURRENCY}\s*[\d٠-٩][\d٠-٩,.٬٫]*", re.I)
_BIG_NUMBER = re.compile(r"(?<![\d٠-٩])[\d٠-٩]{1,3}(?:[,٬][\d٠-٩]{3})+(?![\d٠-٩])|(?<![\d٠-٩])[\d٠-٩]{5,}(?![\d٠-٩])")
_PRICE_WORD_WITH_NUMBER = re.compile(r"(?:سعر|السعر|بسعر|يبدأ من|تبدأ من|price|starting from)[^.!؟?\n]{0,25}[\d٠-٩]", re.I)
_PROMISE = re.compile(r"(نضمن|نضمن لك|مضمون|ضمان\s*(?:عائد|ربح|استثمار)|عائد\s*(?:مضمون|سنوي)|ربح\s*(?:مضمون|اكيد)|بدون\s*مخاطر|guarantee[ds]?|risk[- ]free|"
                      r"عقد\s*ملزم|نتعهد|نلتزم\s*لك|خصم|تخفيض|تنزيل|discount|price\s*cut)", re.I)


# Posted publicly when the assistant's answer had to be withheld (price / promise) and NO private follow-up is sent: it invites the customer
# to message the page instead of claiming "we sent you the details".
PUBLIC_FALLBACK_NO_DM = "شكراً لتعليقك 🌟 راسلنا على الخاص وسنسعد بخدمتك بالتفاصيل."

# Sent privately (first reply to a comment) instead of an answer that quotes a price while the office has NOT allowed prices to leave a comment.
PRIVATE_FALLBACK_NO_PRICE = "أهلاً بك 🌟 شكراً لتواصلك. نقدّم لك عرض سعر مناسب بعد أن نفهم طلبك، فأخبرنا بالخدمة التي تحتاجها وسنكمل معك هنا."


@dataclass(frozen=True)
class TextVerdict:
    action: str              # "ignore" | "hide"
    reason: str


def _letters_only(text: str) -> str:
    """Drops emoji, symbols, punctuation and whitespace; what remains is real text (letters/digits)."""
    return "".join(ch for ch in unicodedata.normalize("NFKC", text or "") if unicodedata.category(ch)[0] in ("L", "N"))


def _words(norm: str) -> set[str]:
    return set(norm.split())


def _contains_keyword(norm_text_value: str, keywords: list[str]) -> bool:
    """Substring match on the normalised text (multi-word keywords and Arabic prefixes like "ال" work this way)."""
    for k in keywords:
        nk = norm_text(k)
        if nk and nk in norm_text_value:
            return True
    return False


def classify_text(text: str, *, ignore_keywords: list[str], hide_keywords: list[str], auto_hide_abusive: bool) -> TextVerdict | None:
    """None -> answer the comment normally. Otherwise the verdict and a short machine reason (logged, never shown to the commenter)."""
    raw = text or ""
    if len(_letters_only(raw)) < 2:
        return TextVerdict("ignore", "no_text")                         # emoji / punctuation only, or a single character
    norm = norm_text(raw)
    if auto_hide_abusive:
        if _words(norm) & _ABUSIVE_WORDS:
            return TextVerdict("hide", "abusive")
        if _URL.search(raw) or _LONG_REPEAT.search(raw):          # a phone number is NOT spam: it is a customer asking to be called
            return TextVerdict("hide", "spam")
        if _contains_keyword(norm, hide_keywords):
            return TextVerdict("hide", "hide_keyword")
    if _contains_keyword(norm, ignore_keywords):
        return TextVerdict("ignore", "ignore_keyword")
    return None


def violates_public_policy(text: str) -> str | None:
    """"price" / "promise" when an answer must NOT be posted publicly under a post; None when it is fine."""
    t = text or ""
    if _PRICE_AFTER.search(t) or _PRICE_BEFORE.search(t) or _PRICE_WORD_WITH_NUMBER.search(t) or _BIG_NUMBER.search(t):
        return "price"
    if _PROMISE.search(t):
        return "promise"
    return None


def render_public_template(template: str, *, name: str | None) -> str:
    """Fills {name}; a missing name drops the greeting's name cleanly (no "أهلاً  ")."""
    first = (name or "").strip().split(" ")[0][:30]
    out = template.replace("{name}", first)
    out = re.sub(r"\s{2,}", " ", out)
    return out.replace(" ،", "،").replace(" ,", ",").strip()


# ── Public reply wording: several short variants (each greets by first name), rotated so the same wording is never posted twice in a row under the same post ──
PUBLIC_VARIANTS = (
    "أهلاً {name} 🌟 شكراً لتعليقك! أرسلنا لك التفاصيل على الخاص.",
    "حيّاك الله {name} 🌷 يسعدنا تواصلك، راسلنا على الخاص ونكمل معك.",
    "شكراً لك {name} 🙏 أبشر، تواصل معنا على الخاص وسنوضح لك كل شيء.",
    "مرحباً {name} 👋 نقدّر اهتمامك، تفضّل برسالة على الخاص وسنخدمك بالتفاصيل.",
    "أهلاً وسهلاً {name} ✨ كلنا سمع، راسلنا على الخاص وسنردّ عليك بكل سرور.",
    "نشكرك {name} على تعليقك 🌟 فريقنا بانتظار رسالتك على الخاص.",
)
_DEFAULT_TEMPLATE_MARKERS = frozenset({"أهلاً {name} 🌟 شكراً لتعليقك! أرسلنا لك التفاصيل على الخاص."})


def is_default_public_template(template: str) -> bool:
    """True when the tenant never customised the public reply: only then do we rotate the built-in variants (a custom text is always posted as written)."""
    t = (template or "").strip()
    return t in _DEFAULT_TEMPLATE_MARKERS or t in PUBLIC_VARIANTS


def pick_public_variant(name: str | None, last_index: int | None, rng: random.Random | None = None) -> tuple[str, int]:
    """(text, index): a variant different from `last_index`, chosen at random among the others."""
    choices = [i for i in range(len(PUBLIC_VARIANTS)) if i != last_index]
    idx = (rng or random).choice(choices)
    return render_public_template(PUBLIC_VARIANTS[idx], name=name), idx


# ── Pure praise: a compliment with no question and no request needs only a short public thank-you (no private message) ──
_PRAISE = ("ممتاز", "رائع", "روعه", "ما شاء الله", "ماشاء الله", "جميل", "مبدع", "احسنتم", "أحسنتم", "تسلم", "تسلمو", "يعطيكم العافيه", "الله يعطيكم", "بارك الله",
           "الله يوفقكم", "موفقين", "شكرا", "شكراً", "راقي", "محترم", "احترافي", "great", "excellent", "amazing", "awesome", "thank", "good job", "well done", "love it", "perfect",
           "👏", "👍", "❤", "💯", "🔥", "🙏", "😍", "🌟")
_NOT_PURE = re.compile(r"[?؟]|[\d٠-٩۰-۹]|\b(?:هل|كم|كيف|وين|اين|أين|متى|ليش|لماذا|ابغى|ابي|ابى|أبغى|أريد|اريد|ودي|ممكن|سعر|اسعار|أسعار|تكلفه|تكلفة|معلومات|تواصل|كلمني|كلموني|رقم|رقمكم|الخاص|مين|ايش|وش|how|price|cost|want|need|where|when|can|contact|dm|call)\b|(?:تواصل|كلم|اتصل|راسل|ارسل|أرسل|عطون|احتاج|أحتاج|ادور|أدور)|لكن|بس\s|للاسف|للأسف|سيئ|سيء|سيئه|مو\s*حلو", re.I)


def is_pure_praise(text: str) -> bool:
    """A compliment and nothing else: no question mark or question word, no request, no number, no "but…". Conservative: anything doubtful is answered normally."""
    raw = text or ""
    if _NOT_PURE.search(raw) or _NOT_PURE.search(norm_text(raw)):
        return False
    low = raw.lower()
    nrm = norm_text(raw)
    return any(w in low or (norm_text(w) and norm_text(w) in nrm) for w in _PRAISE)


# ── Private-reply price filter: runs on the assistant's text AFTER it is generated ──
PRICE_NOTICE = "السعر يحدده الفريق بعد معرفة التفاصيل"
_DIGIT = r"[0-9٠-٩۰-۹]"
_CURRENCY_TOKEN = re.compile(r"(?<!\w)(?:ريال(?:ات|ا)?|ر\.?\s?س|sar|sr|riyals?|rials?|ر\.?\s?ق|درهم|دراهم|aed|دينار|دنانير|kwd|جنيه|egp|دولار|دولارات|usd|dollars?|euros?|eur|\$|€|﷼)(?!\w)", re.I)
_SENTENCE_SPLIT = re.compile(r"([.!؟?]+(?=\s|$)|\n+)")


def _has_price_signal(sentence: str) -> bool:
    return bool(re.search(_DIGIT, sentence) or _CURRENCY_TOKEN.search(sentence))


def strip_prices(text: str) -> tuple[str, bool]:
    """(clean text, changed). Every sentence holding a number (Latin / Arabic-Indic / Persian digits) or a currency (ريال, SAR, ر.س, $ ...) is dropped and ONE
    sentence "السعر يحدده الفريق بعد معرفة التفاصيل" takes the place of the first one. Sentences without figures are kept as written."""
    parts = _SENTENCE_SPLIT.split(text or "")
    out: list[str] = []
    noticed = changed = False
    i = 0
    while i < len(parts):
        sentence = parts[i]
        delim = parts[i + 1] if i + 1 < len(parts) else ""
        i += 2
        if sentence.strip() and _has_price_signal(sentence):
            changed = True
            if not noticed:
                noticed = True
                out.append(sentence[: len(sentence) - len(sentence.lstrip())] + PRICE_NOTICE + ("." if not delim.strip() or "?" in delim or "؟" in delim else delim))
            continue
        out.append(sentence + delim)
    cleaned = re.sub(r"[ \t]{2,}", " ", "".join(out)).strip()
    return (cleaned, changed) if changed else (text, False)
