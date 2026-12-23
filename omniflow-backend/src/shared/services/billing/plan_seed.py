"""
Plan catalogue from ONE config file (`plans_config.json`, next to this module so it ships inside the backend image).

    python -m src.shared.services.billing.plan_seed seed              # insert / refresh plans + add-ons; everything priced stays is_placeholder=true
    python -m src.shared.services.billing.plan_seed finalize --yes    # after the real prices are in the file AND "prices_final" is true: apply them and make the plans sellable
    python -m src.shared.services.billing.plan_seed finalize --dry-run

Rules (they protect production, where billing refuses to take payment on a placeholder plan):
  * `seed` never makes a plan sellable and never touches a plan that was already finalized (`--force` overrides that).
  * `finalize` refuses unless the file says `"prices_final": true` and every priced plan has positive monthly/yearly prices. Enterprise (contact_sales) is never priced.
  * nothing is deleted; subscriptions are not touched; the legacy plans (economic / professional) are ignored.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from sqlalchemy import select

from src.shared.db.models import Plan, PlanAddon
from src.shared.services.billing import catalog

CONFIG_PATH = Path(__file__).with_name("plans_config.json")
PERSONA_TIERS = frozenset({"standard", "signature", "custom"})
_LIMIT_KEYS = set(catalog.REQUIRED_PLAN_LIMIT_KEYS)


class PlanConfigError(ValueError):
    pass


def load_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    problems = validate(cfg)
    if problems:
        raise PlanConfigError("plans_config.json is invalid: " + "; ".join(problems))
    return cfg


def validate(cfg: dict[str, Any]) -> list[str]:
    """Structural problems (empty list = fine). Price *finality* is checked separately by `finalize`."""
    out: list[str] = []
    plans = cfg.get("plans")
    if not isinstance(plans, list) or not plans:
        return ["'plans' must be a non-empty list"]
    codes = [p.get("code") for p in plans]
    if len(set(codes)) != len(codes):
        out.append("duplicate plan code")
    for p in plans:
        code = p.get("code") or "?"
        for key in ("code", "name_ar", "price_monthly_halalas", "price_yearly_halalas", "sort_order", "limits", "persona_tier", "max_personas"):
            if key not in p:
                out.append(f"{code}: missing {key}")
        for key in ("price_monthly_halalas", "price_yearly_halalas"):
            if not isinstance(p.get(key), int) or isinstance(p.get(key), bool) or p.get(key, 0) < 0:
                out.append(f"{code}: {key} must be a whole number of halalas >= 0")
        if p.get("contact_sales") and (p.get("price_monthly_halalas") or p.get("price_yearly_halalas")):
            out.append(f"{code}: a contact-sales plan must not carry a price")
        if p.get("persona_tier") not in PERSONA_TIERS:
            out.append(f"{code}: persona_tier must be one of {sorted(PERSONA_TIERS)}")
        if not isinstance(p.get("max_personas"), int) or isinstance(p.get("max_personas"), bool) or p.get("max_personas", 0) < 1:
            out.append(f"{code}: max_personas must be a whole number >= 1")
        unknown = set(p.get("limits") or {}) - _LIMIT_KEYS
        if unknown:
            out.append(f"{code}: unknown limit keys {sorted(unknown)}")
        if code not in (cfg.get("retired_plans") or []):
            missing = [k for k in catalog.REQUIRED_PLAN_LIMIT_KEYS if k not in (p.get("limits") or {})]
            if missing:
                out.append(f"{code}: missing limit keys {missing} (every active plan must set every limit explicitly)")
            for k in catalog.REQUIRED_PLAN_LIMIT_KEYS:
                v = (p.get("limits") or {}).get(k)
                if k == "campaigns":
                    if k in (p.get("limits") or {}) and not isinstance(v, bool):
                        out.append(f"{code}: limit campaigns must be true/false")
                elif k in (p.get("limits") or {}) and (not isinstance(v, int) or isinstance(v, bool) or v < 0):
                    out.append(f"{code}: limit {k} must be a whole number >= 0")
    for a in cfg.get("addons", []):
        if not isinstance(a.get("price_monthly_halalas"), int) or a["price_monthly_halalas"] < 0:
            out.append(f"add-on {a.get('code')}: price_monthly_halalas must be a whole number >= 0")
    return out


def final_problems(cfg: dict[str, Any]) -> list[str]:
    """Why these prices cannot be made sellable yet (empty = they can)."""
    out = []
    if cfg.get("prices_final") is not True:
        out.append('"prices_final" is not true: put the real prices in the file, review them, then set it to true')
    for p in cfg["plans"]:
        if not p.get("contact_sales") and (p["price_monthly_halalas"] <= 0 or p["price_yearly_halalas"] <= 0):
            out.append(f"{p['code']}: a sellable plan needs positive monthly and yearly prices")
    return out


def _apply_fields(row: Plan, p: dict[str, Any]) -> None:
    row.name_ar, row.description_ar = p["name_ar"], p.get("description_ar")
    row.price_monthly_halalas, row.price_yearly_halalas = p["price_monthly_halalas"], p["price_yearly_halalas"]
    row.limits, row.sort_order = dict(p["limits"]), p["sort_order"]
    row.contact_sales, row.is_active = bool(p.get("contact_sales")), True
    row.persona_tier, row.max_personas = p["persona_tier"], p["max_personas"]


async def seed(session, cfg: dict[str, Any], *, force: bool = False) -> dict[str, list[str]]:
    """Insert or refresh plans/add-ons. Returns {"created": [...], "updated": [...], "kept": [...]} (plan codes)."""
    report: dict[str, list[str]] = {"created": [], "updated": [], "kept": []}
    existing = {r.code: r for r in (await session.execute(select(Plan))).scalars()}
    for p in cfg["plans"]:
        row = existing.get(p["code"])
        placeholder = not p.get("contact_sales")                       # enterprise has no price, so nothing to be a placeholder about
        if row is None:
            row = Plan(code=p["code"])
            _apply_fields(row, p)
            row.is_placeholder = placeholder
            session.add(row)
            report["created"].append(p["code"])
        elif row.is_placeholder or row.contact_sales or force:
            _apply_fields(row, p)
            row.is_placeholder = placeholder
            report["updated"].append(p["code"])
        else:
            report["kept"].append(p["code"])                              # already finalized: real prices are not overwritten by a re-seed
    for code in cfg.get("retired_plans", []):                  # no longer offered: closed to new purchases, existing subscriptions keep working (their persona stays the standard style)
        old = existing.get(code)
        if old is not None and old.is_active:
            old.is_active = False
            report.setdefault("retired", []).append(code)
    addons = {r.code: r for r in (await session.execute(select(PlanAddon))).scalars()}
    for a in cfg.get("addons", []):
        row = addons.get(a["code"]) or PlanAddon(code=a["code"])
        row.name_ar, row.price_monthly_halalas, row.limit_key = a["name_ar"], a["price_monthly_halalas"], a["limit_key"]
        row.is_available, row.unavailable_reason, row.is_active = bool(a.get("is_available", True)), a.get("unavailable_reason"), True
        session.add(row)
    await session.flush()
    return report


async def finalize(session, cfg: dict[str, Any]) -> list[str]:
    """Apply the file's prices and flip is_placeholder to false for every priced plan. Raises PlanConfigError when the prices are not marked final."""
    problems = final_problems(cfg)
    if problems:
        raise PlanConfigError("; ".join(problems))
    existing = {r.code: r for r in (await session.execute(select(Plan))).scalars()}
    missing = [p["code"] for p in cfg["plans"] if p["code"] not in existing]
    if missing:
        raise PlanConfigError(f"plans not in the database yet (run `seed` first): {missing}")
    done = []
    for p in cfg["plans"]:
        if p.get("contact_sales"):
            continue
        row = existing[p["code"]]
        _apply_fields(row, p)
        row.is_placeholder = False
        done.append(p["code"])
    await session.flush()
    return done


async def _main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=("seed", "finalize"))
    ap.add_argument("--force", action="store_true", help="seed: also overwrite plans that were already finalized")
    ap.add_argument("--dry-run", action="store_true", help="finalize: show what would change, change nothing")
    ap.add_argument("--yes", action="store_true", help="finalize: required to actually make the plans sellable")
    args = ap.parse_args(argv)
    from src.shared.db.session import get_system_session

    cfg = load_config()
    if args.command == "finalize":
        problems = final_problems(cfg)
        if problems:
            print("REFUSED:", "; ".join(problems))
            return 2
        if args.dry_run or not args.yes:
            print("Would make sellable:", ", ".join(p["code"] for p in cfg["plans"] if not p.get("contact_sales")), "(add --yes to apply)")
            return 0
    async with get_system_session() as session:
        if args.command == "seed":
            report = await seed(session, cfg, force=args.force)
            print("seed:", json.dumps(report, ensure_ascii=False))
        else:
            print("finalized (is_placeholder=false):", ", ".join(await finalize(session, cfg)))
        await session.commit()
    print("DONE")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_main(sys.argv[1:])))
