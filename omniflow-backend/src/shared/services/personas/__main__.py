"""python -m src.shared.services.personas seed [--update]   — insert the shared Ahmed persona (idempotent; --update also refreshes its text from seed_data.py)."""
from __future__ import annotations

import argparse
import asyncio
import sys

from sqlalchemy import select

from src.shared.db.models import Persona
from src.shared.services.personas import seed_data


async def seed(session, *, update: bool = False) -> str:
    row = await session.scalar(select(Persona).where(Persona.owner_tenant_id.is_(None), Persona.key == seed_data.KEY))
    if row is None:
        session.add(Persona(key=seed_data.KEY, kind="signature", display_name=seed_data.DISPLAY_NAME, style_guide=seed_data.STYLE_GUIDE,
                            few_shot_examples=seed_data.FEW_SHOT_EXAMPLES, owner_tenant_id=None, is_active=True, unapproved_style=seed_data.UNAPPROVED_STYLE))
        await session.flush()
        return "created"
    if update:
        row.display_name, row.style_guide, row.few_shot_examples = seed_data.DISPLAY_NAME, seed_data.STYLE_GUIDE, seed_data.FEW_SHOT_EXAMPLES
        row.unapproved_style = seed_data.UNAPPROVED_STYLE
        await session.flush()
        return "updated"
    return "kept"


async def _main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=("seed",))
    ap.add_argument("--update", action="store_true")
    args = ap.parse_args(argv)
    from src.shared.db.session import get_system_session

    async with get_system_session() as session:
        print("persona:", await seed(session, update=args.update))
        await session.commit()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_main(sys.argv[1:])))
