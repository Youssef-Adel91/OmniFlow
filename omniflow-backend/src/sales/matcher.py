"""
Listings that fit what the customer asked for — straight from the tenant's own inventory (SQL, not an LLM), so the assistant can never "recommend" a property that
does not exist or quote a price that is not in the database.

Tiers, strictest first, stopping at the first one that returns anything:
    1. type + district + rooms + price range                         (exact = True)
    2. type + district + price range                                 (rooms dropped)
    3. type + price range                                            (district dropped -> "nearest alternative")
    4. type + price up to budget × 1.10 (OVER_BUDGET_FACTOR)         (only when NOTHING fits the budget; always labelled «فوق ميزانيتك قليلًا»)
Only VERIFIED_ACTIVE listings are ever returned. Results are ordered by closeness to the budget ceiling (best value first), at most `limit`.
"""
from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Sequence

from sqlalchemy import and_, distinct, func, select

from src.shared.core.enums import ListingStatus
from src.shared.db.models import PropertyListing

TYPE_AR = {"apartment": "شقة", "villa": "فيلا", "land": "أرض", "office": "مكتب", "commercial": "تجاري", "warehouse": "مستودع", "daily_rental": "إيجار يومي"}
OVER_BUDGET_FACTOR = 1.10          # the one defined margin above the customer's ceiling; nothing dearer than this is EVER shown
_DISTRICT_CACHE: dict[str, tuple[float, list[str]]] = {}


@dataclass
class MatchResult:
    listings: list[dict[str, Any]] = field(default_factory=list)
    tier: int = 0                      # 0 = nothing found, 1 = exact … 4 = slightly over budget
    note: str = ""
    reason: str = ""                   # "need_info": nothing was searched because the customer gave neither a district nor a budget yet ("" = a search ran)

    @property
    def exact(self) -> bool:
        return self.tier == 1


async def known_districts(session, tenant_id: uuid.UUID, *, ttl: float = 300.0) -> list[str]:
    key = str(tenant_id)
    hit = _DISTRICT_CACHE.get(key)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    rows = (await session.execute(select(distinct(PropertyListing.district)).where(
        PropertyListing.tenant_id == tenant_id, PropertyListing.district.is_not(None), PropertyListing.status == ListingStatus.VERIFIED_ACTIVE.value))).scalars().all()
    out = sorted({r.strip() for r in rows if r and r.strip()})
    _DISTRICT_CACHE[key] = (time.monotonic() + ttl, out)
    return out


def _safe_text(raw: str | None) -> str:
    """Listing descriptions come from imports/uploads: treat them as DATA. Anything that reads like an instruction to the model is dropped, control characters removed."""
    from src.sales import intents

    text = "".join(ch for ch in (raw or "").replace("\n", " ") if ch.isprintable()).strip()
    return "" if intents.is_injection(text) or intents.is_other_customers_data_request(text) else text


def _card(l: PropertyListing) -> dict[str, Any]:
    desc = _safe_text(l.description_ar or l.description_en)
    return {
        "listing_id": str(l.listing_id), "rega_ad_number": l.rega_ad_number, "type": l.property_type, "type_ar": TYPE_AR.get(str(l.property_type), str(l.property_type)),
        "city": l.city, "district": l.district, "price": float(l.price) if l.price is not None else None,
        "area_sqm": float(l.area_sqm) if l.area_sqm is not None else None, "bedrooms": l.bedrooms, "bathrooms": l.bathrooms,
        "map_url": f"https://maps.google.com/?q={l.latitude},{l.longitude}" if l.latitude is not None and l.longitude is not None else None,
        "summary": desc[:160],
    }


def _where(tenant_id, q: dict[str, Any], *, district: bool, rooms: bool, ceiling_factor: float):
    conds = [PropertyListing.tenant_id == tenant_id, PropertyListing.status == ListingStatus.VERIFIED_ACTIVE.value]
    if q.get("property_type"):
        conds.append(PropertyListing.property_type == q["property_type"])
    if district and q.get("district"):
        needle = str(q["district"]).strip().removeprefix("ال").replace("\\", "").replace("%", "").replace("_", "")
        conds.append(PropertyListing.district.ilike(f"%{needle}%"))
    if rooms and q.get("rooms"):
        conds.append(PropertyListing.bedrooms == int(q["rooms"]))
    if q.get("budget_max"):
        conds.append(PropertyListing.price <= float(q["budget_max"]) * ceiling_factor)
    if q.get("budget_min"):
        conds.append(PropertyListing.price >= float(q["budget_min"]))
    return and_(*conds)


_TIERS = (
    (1, dict(district=True, rooms=True, ceiling_factor=1.0), ""),
    (2, dict(district=True, rooms=False, ceiling_factor=1.0), "لم نجد بنفس عدد الغرف، هذه الأقرب."),
    (3, dict(district=False, rooms=False, ceiling_factor=1.0), "لم نجد في الحي المطلوب، هذه بدائل في مناطق أخرى ضمن ميزانيتك."),
    (4, dict(district=False, rooms=False, ceiling_factor=OVER_BUDGET_FACTOR), "لا يوجد أي خيار ضمن الميزانية، وهذا الخيار فوق ميزانيتك قليلًا (حتى 10%): اذكرها بهذه الصيغة الصريحة «فوق ميزانيتك قليلًا»."),
)


def _gate(q: dict[str, Any], *, require_focus: bool, price_question: bool) -> MatchResult | None:
    """An empty MatchResult(reason="need_info") when nothing may be searched yet, else None. A price question is always answered from the inventory (cheapest first),
    even when the customer has not said the type, district or budget — «كم السعر؟» must get a price, not a counter-question."""
    if price_question:
        return None
    if not (q.get("property_type") or q.get("district") or q.get("budget_max") or q.get("budget_min")):
        return MatchResult(reason="need_info")
    if require_focus and not (q.get("district") or q.get("budget_max") or q.get("budget_min")):
        return MatchResult(reason="need_info")
    return None


async def match(session, tenant_id: uuid.UUID, q: dict[str, Any], *, limit: int = 3, require_focus: bool = False, price_question: bool = False) -> MatchResult:
    """Nothing to match on (no type, district or budget known) -> empty result: we do not dump the whole inventory on a customer who has said nothing.
    `require_focus` (the assistant's first reply in a conversation): a property type alone is not enough either — without a district or a budget no specific listing is
    shown, the assistant asks one question first (reason="need_info"). `price_question`: the customer asked «كم السعر؟» — both gates are lifted and, with no budget given,
    the cheapest listings of the asked type (any type when none was named) come first."""
    gate = _gate(q, require_focus=require_focus, price_question=price_question)
    if gate is not None:
        return gate
    ceiling = float(q["budget_max"]) if q.get("budget_max") else None
    tiers = _TIERS
    for tier, kw, note in tiers:
        if tier == 4 and ceiling is None:
            break
        if (tier == 2 and not q.get("rooms")) or (tier == 3 and not q.get("district")):
            continue                      # nothing was dropped -> identical to the previous tier
        stmt = select(PropertyListing).where(_where(tenant_id, q, **kw))
        if ceiling:
            stmt = stmt.order_by(PropertyListing.price.desc().nulls_last())
        elif price_question:
            stmt = stmt.order_by(PropertyListing.price.asc().nulls_last())          # no budget: the cheapest (best entry point) first
        else:
            stmt = stmt.order_by(PropertyListing.updated_at.desc())
        rows = (await session.execute(stmt.limit(limit))).scalars().all()
        if rows:
            return MatchResult([_card(r) for r in rows], tier, note)
    if price_question and ceiling and q.get("property_type"):
        # «how much is the villa?» after a budget that no villa fits: answer with the CHEAPEST villa and say it is above the budget (never «no villa matching your criteria»)
        q5 = {k: v for k, v in q.items() if k not in ("budget_max", "budget_min", "district", "rooms")}
        row = (await session.execute(select(PropertyListing).where(_where(tenant_id, q5, district=False, rooms=False, ceiling_factor=1.0))
                                     .order_by(PropertyListing.price.asc().nulls_last()).limit(1))).scalars().first()
        if row is not None and row.price is not None and float(row.price) > ceiling:
            return MatchResult([_card(row)], 5, PRICE_ASK_OVER_NOTE)
    return MatchResult()


def match_cards(cards: Sequence[dict[str, Any]], q: dict[str, Any], *, limit: int = 3, require_focus: bool = False, price_question: bool = False) -> MatchResult:
    """The same tiers as `match`, over listing cards held in memory (used by `scripts/eval_bot.py` so the live evaluation sees what the database would return)."""
    gate = _gate(q, require_focus=require_focus, price_question=price_question)
    if gate is not None:
        return gate
    ceiling = float(q["budget_max"]) if q.get("budget_max") else None

    def fits(c: dict[str, Any], *, district: bool, rooms: bool, ceiling_factor: float) -> bool:
        price = c.get("price")
        if q.get("property_type") and c.get("type") != q["property_type"]:
            return False
        if district and q.get("district"):
            needle = str(q["district"]).strip().removeprefix("ال").lower()
            if needle not in str(c.get("district") or "").lower():
                return False
        if rooms and q.get("rooms") and c.get("bedrooms") != int(q["rooms"]):
            return False
        if q.get("budget_max") and (price is None or price > float(q["budget_max"]) * ceiling_factor):
            return False
        if q.get("budget_min") and (price is None or price < float(q["budget_min"])):
            return False
        return True

    for tier, kw, note in _TIERS:
        if tier == 4 and ceiling is None:
            break
        if (tier == 2 and not q.get("rooms")) or (tier == 3 and not q.get("district")):
            continue
        rows = [c for c in cards if fits(c, **kw)]
        if rows:
            rows.sort(key=lambda c: (c.get("price") is None, -(c.get("price") or 0) if ceiling else (c.get("price") or 0)))
            return MatchResult(list(rows[:limit]), tier, note)
    if price_question and ceiling and q.get("property_type"):
        dearer = sorted((c for c in cards if c.get("type") == q["property_type"] and c.get("price") is not None and c["price"] > ceiling), key=lambda c: c["price"])
        if dearer:
            return MatchResult([dearer[0]], 5, PRICE_ASK_OVER_NOTE)
    return MatchResult()


def _where_phrase(card: dict[str, Any]) -> str:
    """«شقة في حي النرجس» — a ready phrase, so the model does not glue the type and the district together («الشقة النرجس»)."""
    if card.get("district"):
        return f"{card['type_ar']} في حي {card['district']}"
    return f"{card['type_ar']} في {card['city']}" if card.get("city") else card["type_ar"]


def format_block(result: MatchResult, *, show_ad_number: bool = False) -> str:
    """The inventory block injected into the model's prompt. The prompt tells the model to use ONLY these facts.
    `show_ad_number=False` (the first reply, when the customer did not ask for it) leaves the Hai'a advertisement number out of the block."""
    if not result.listings and result.reason == "need_info":
        return ("العميل لم يحدد الحي ولا الميزانية بعد، فلا تعرض أي عقار محدد الآن ولا تذكر أي سعر أو رقم إعلان. "
                "اسأل سؤالًا واحدًا فقط عن أهم معلومة ناقصة ثم انتظر ردّه.")
    if not result.listings:
        return ("لا يوجد حاليًا في مخزون الشركة عقار مطابق لما ذكره العميل. لا تذكر ولا تخترع أي عقار أو سعر. "
                "قل بصدق إنه لا يوجد مطابق الآن، واعرض تسجيل طلبه ليتواصل معه مستشار عند توفر ما يناسبه.")
    lines = ["عقارات من مخزون الشركة (استخدم هذه الحقائق فقط، ولا تضف أي معلومة غير مذكورة؛ اكتب نوع العقار والحي كما هو هنا، مثل «شقة في حي النرجس»):"]
    if result.note:
        lines.append(f"ملاحظة للمساعد: {result.note} هذا أقرب بديل موجود وليس مطابقًا تمامًا: اعرضه بوضوح ووضّح الفرق، ولا تقل «ما عندنا» أو «لا يوجد» لأن عندنا بديلًا.")
    for i, c in enumerate(result.listings, 1):
        price = f"{int(c['price']):,} ريال" if c["price"] is not None else "السعر عند التواصل"
        bits = [_where_phrase(c), price,
                f"{int(c['area_sqm'])} م²" if c["area_sqm"] else "", f"{c['bedrooms']} غرف" if c["bedrooms"] else "",
                f"رقم إعلان الهيئة {c['rega_ad_number']}" if show_ad_number and c["rega_ad_number"] else ""]
        line = f"{i}) " + "، ".join(b for b in bits if b)
        if c["map_url"]:
            line += f" — الموقع: {c['map_url']}"
        if c["summary"]:
            line += f" — {c['summary']}"
        lines.append(line)
    if not show_ad_number:
        lines.append("لا تذكر رقم إعلان الهيئة في هذا الرد؛ يُذكر فقط إذا طلبه العميل أو عند ترتيب المعاينة.")
    return "\n".join(lines)


def districts_in_block(text: str | None) -> set[str]:
    """District names appearing as «في حي X» in an inventory block (used to tidy «الشقة X» in the model's answer)."""
    return {m.group(1).strip() for m in re.finditer(r"في حي ([^،\n—»«)(:.]+)", text or "") if m.group(1).strip()}


OVER_BUDGET_PHRASE = "فوق ميزانيتك قليلًا"
PRICE_ASK_OVER_NOTE = "العميل سأل عن سعر هذا النوع وكل ما عندنا منه فوق ميزانيته المعلنة: اذكر سعر أرخص واحد كما هو، وقل صراحة إنه فوق ميزانيتك (ليس «قليلًا»)، ولا تقل إنه غير متوفر."
_UNAVAILABLE = ("غير متوفر", "غير متاح", "غير موجود", "ما عندنا", "ما عندي", "لا يوجد", "لا توجد", "مو متوفر", "مب متوفر", "not available", "unavailable", "don't have", "do not have")


def allowed_prices(result: MatchResult) -> set[int]:
    return {int(c["price"]) for c in result.listings if c.get("price") is not None}


_NO_MATCH_EN = re.compile(r"\bno\s+(?:\w+\s+){0,2}(?:matching|match)\b|\b(?:couldn't|could not|can't|cannot)\s+find\s+(?:any|a|an)\b[^.?!\n]{0,40}\b(?:matching|criteria)\b|\bnothing\s+matching\b", re.I)


def says_unavailable(text: str | None) -> bool:
    t = text or ""
    return any(p in t for p in _UNAVAILABLE) or bool(_NO_MATCH_EN.search(t))


def render_reply(result: MatchResult, *, show_ad_number: bool = False, lang: str = "ar") -> str:
    """The reply built from the deterministic database match alone — used when the model's answer contradicts it (says «غير متوفرة» although the match found the property,
    or quotes a price/listing that is not in the match). No model, no semantic retrieval: the same match always gives the same words."""
    if not result.listings:
        return ""
    if lang == "en":
        return _render_reply_en(result, show_ad_number)
    lines = []
    for c in result.listings:
        price = f"{int(c['price']):,} ريال" if c["price"] is not None else "السعر عند التواصل"
        bits = [_where_phrase(c), price, f"{int(c['area_sqm'])} م²" if c["area_sqm"] else "", f"{c['bedrooms']} غرف" if c["bedrooms"] else "",
                f"رقم إعلان الهيئة {c['rega_ad_number']}" if show_ad_number and c["rega_ad_number"] else ""]
        lines.append("• " + "، ".join(b for b in bits if b))
    if result.tier == 5:
        intro = "أرخص خيار عندنا من هذا النوع فوق ميزانيتك:"
    elif result.tier == 4:
        intro = f"ما لقيت أي خيار ضمن ميزانيتك، وهذا الخيار {OVER_BUDGET_PHRASE}:"
    elif result.tier in (2, 3):
        intro = {2: "ما لقيت بنفس عدد الغرف بالضبط، هذا الأقرب:", 3: "ما لقيت في الحي المطلوب، هذا بديل ضمن ميزانيتك:"}[result.tier]
    else:
        intro = "عندنا خيار مناسب لك:" if len(lines) == 1 else "عندنا خيارات مناسبة لك:"
    return "\n".join([intro, *lines, "تحب أرتب لك معاينة؟"])


def _render_reply_en(result: MatchResult, show_ad_number: bool) -> str:
    from src.sales.lang import TYPE_EN

    lines = []
    for c in result.listings:
        where = f"{TYPE_EN.get(c['type'], c['type'])} in {c['district']}" if c.get("district") else TYPE_EN.get(c["type"], str(c["type"]))
        price = f"{int(c['price']):,} SAR" if c["price"] is not None else "price on request"
        bits = [where, price, f"{int(c['area_sqm'])} sqm" if c["area_sqm"] else "", f"{c['bedrooms']} bedrooms" if c["bedrooms"] else "",
                f"advertisement number {c['rega_ad_number']}" if show_ad_number and c["rega_ad_number"] else ""]
        lines.append("• " + ", ".join(b for b in bits if b))
    if result.tier == 5:
        intro = "The cheapest one we have of that type is above your budget:"
    elif result.tier == 4:
        intro = "I couldn't find anything within your budget; this one is slightly above your budget:"
    elif result.tier == 2:
        intro = "I couldn't find the exact number of bedrooms; this is the closest:"
    elif result.tier == 3:
        intro = "I couldn't find one in the district you asked for; this is an alternative within your budget:"
    else:
        intro = "We have a suitable option for you:" if len(lines) == 1 else "We have suitable options for you:"
    return "\n".join([intro, *lines, "Would you like me to arrange a viewing?"])


def difference_needles(result: MatchResult, requested: dict[str, Any] | None) -> list[str]:
    """Words the model's OWN statement of a difference must contain to count as one: the district / the type the customer asked for and we did not find («التجمع», «فيلا»).
    «بديل» alone, without saying what is different, does not count."""
    r = requested or {}
    out: list[str] = []
    if not result.listings:
        return out
    shown = [str(c.get("district") or "") for c in result.listings if c.get("district")]
    want_d = str(r.get("district") or r.get("requested_place") or "").strip()
    if want_d and shown and not any(want_d.removeprefix("ال").lower() in d.lower() for d in shown):
        out.append(want_d.removeprefix("ال"))
    want_t = r.get("property_type")
    if want_t and any(c.get("type") != want_t for c in result.listings):
        out.append(TYPE_AR.get(want_t, str(want_t)).removeprefix("ال"))
    return out


NO_DISTRICT_AR = "حاليًا ما عندنا شي في {place} بنفس المواصفات، هذي أقرب الخيارات:"
NO_DISTRICT_EN = "We don't currently have anything in {place} with the same specs; these are the closest options:"


def place_missing(result: MatchResult, requested: dict[str, Any] | None) -> str | None:
    """The district / place the customer asked for when NONE of the offered listings is in it, else None."""
    r = requested or {}
    shown = [str(c.get("district") or "") for c in result.listings if c.get("district")]
    want = str(r.get("district") or r.get("requested_place") or "").strip()
    if result.listings and want and shown and not any(want.removeprefix("ال").lower() in d.lower() for d in shown):
        return want
    return None


def difference_notice(result: MatchResult, requested: dict[str, Any] | None, *, lang: str = "ar") -> str:
    """ONE short sentence saying HOW the offered property differs from what the customer asked for (other district, other number of bedrooms, other type, above the budget).
    Empty when the first listing is exactly what he asked for. Deterministic: built from the match and the recorded request, never from the model."""
    r = requested or {}
    if not result.listings:
        return ""
    place = place_missing(result, r)
    if place:                                   # the customer named a district and there is nothing in it: ONE fixed sentence, written here, never by the model
        return (NO_DISTRICT_EN if lang == "en" else NO_DISTRICT_AR).format(place=place)
    ar_parts: list[str] = []
    en_parts: list[str] = []
    shown_districts = [str(c.get("district") or "") for c in result.listings if c.get("district")]
    want_d = str(r.get("district") or r.get("requested_place") or "").strip()      # «في التجمع» is not one of our districts, but it IS what he asked for
    if want_d and shown_districts and not any(want_d.removeprefix("ال").lower() in d.lower() for d in shown_districts):
        found = shown_districts[0]
        ar_parts.append(f"ما لقيت في {want_d}، هذا بديل في حي {found}")
        en_parts.append(f"I couldn't find one in {want_d}; this is an alternative in {found}")
    want_t = r.get("property_type")
    if want_t and any(c.get("type") != want_t for c in result.listings):
        found_t = next(c for c in result.listings if c.get("type") != want_t)
        from src.sales.lang import TYPE_EN

        ar_parts.append(f"ما لقيت {TYPE_AR.get(want_t, want_t)}، هذا {found_t.get('type_ar') or TYPE_AR.get(found_t.get('type'), '')}")
        en_parts.append(f"I couldn't find a {TYPE_EN.get(want_t, want_t)}; this is a {TYPE_EN.get(found_t.get('type'), found_t.get('type'))}")
    want_r = r.get("rooms")
    if want_r and any(c.get("bedrooms") is not None and int(c["bedrooms"]) != int(want_r) for c in result.listings):
        ar_parts.append(f"ما لقيت بـ {int(want_r)} غرف بالضبط، هذا الأقرب")
        en_parts.append(f"I couldn't find exactly {int(want_r)} bedrooms; this is the closest")
    ceiling = r.get("budget_max")
    if ceiling and any(c.get("price") is not None and float(c["price"]) > float(ceiling) for c in result.listings):
        far = any(c.get("price") is not None and float(c["price"]) > float(ceiling) * OVER_BUDGET_FACTOR for c in result.listings)      # clearly above, not «a little»
        ar_parts.append("ما لقيت ضمن ميزانيتك، وهذا فوق ميزانيتك" if far else f"ما لقيت ضمن ميزانيتك، وهذا {OVER_BUDGET_PHRASE}")
        en_parts.append("I couldn't find anything within your budget; this is above your budget" if far else "I couldn't find anything within your budget; this is slightly above your budget")
    if not ar_parts:
        return ""
    return ("; ".join(en_parts) + ".") if lang == "en" else ("، و".join(ar_parts) + ".")
