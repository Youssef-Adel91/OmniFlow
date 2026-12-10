"""Plan seed from the single config file: structure, "placeholder until finalized", re-seed safety, and the finalize guard (database part needs OMNIFLOW_TEST_DATABASE_URL)."""
import copy
import os
import unittest
from contextlib import asynccontextmanager
from unittest.mock import patch

from src.shared.services.billing import plan_seed as ps

DB_URL = os.environ.get("OMNIFLOW_TEST_DATABASE_URL")


BASE = ps.load_config()


def cfg(tag="", **over):
    """A copy of the shipped config. With `tag` every plan code gets a unique suffix, so database tests never touch the real catalogue rows."""
    c = copy.deepcopy(BASE)
    for p in c["plans"]:
        p["code"] = f"{p['code']}{tag}"
    c.update(over)
    c["retired_plans"] = []          # tests use tagged codes; they must never retire the real business / enterprise rows
    return c


class ConfigTests(unittest.TestCase):
    def test_the_shipped_config_is_valid_and_not_final(self):
        c = ps.load_config()
        self.assertEqual([p["code"] for p in c["plans"]], ["starter", "pro", "signature_ahmed", "custom_persona"])
        self.assertIs(c["prices_final"], False)                                  # nobody finalizes prices by accident
        self.assertEqual(ps.validate(c), [])

    def test_amounts_are_whole_halalas_and_yearly_is_ten_months(self):
        for p in ps.load_config()["plans"]:
            if not p["contact_sales"]:
                self.assertEqual(p["price_yearly_halalas"], p["price_monthly_halalas"] * 10, p["code"])

    def test_validation_catches_bad_files(self):
        c = cfg()
        c["plans"][0]["price_monthly_halalas"] = 299.5
        c["plans"][1]["limits"]["seatz"] = 3
        c["plans"][3]["price_monthly_halalas"] = 100                              # custom_persona (contact sales) with a price
        c["plans"].append(dict(c["plans"][0]))                                    # duplicate code
        problems = " | ".join(ps.validate(c))
        for needle in ("whole number", "unknown limit keys", "contact-sales plan must not carry a price", "duplicate plan code"):
            self.assertIn(needle, problems)

    def test_finalize_needs_the_flag_and_real_prices(self):
        self.assertTrue(any("prices_final" in p for p in ps.final_problems(cfg())))
        self.assertEqual(ps.final_problems(cfg(prices_final=True)), [])
        zero = cfg(prices_final=True)
        zero["plans"][0]["price_monthly_halalas"] = 0
        self.assertTrue(any("starter" in p for p in ps.final_problems(zero)))

    def test_the_file_ships_inside_the_backend_image(self):
        self.assertEqual(ps.CONFIG_PATH.parent.name, "billing")                    # under src/, which the Dockerfile copies


@unittest.skipUnless(DB_URL, "needs OMNIFLOW_TEST_DATABASE_URL")
class SeedDbTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import uuid

        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        self.tag = "_t" + uuid.uuid4().hex[:6]                                   # plans seeded here are named e.g. starter_t1a2b3c and removed afterwards
        self.engine = create_async_engine(DB_URL)
        self.Session = async_sessionmaker(self.engine, expire_on_commit=False)

    async def asyncTearDown(self):
        from sqlalchemy import text

        async with self.Session() as s:
            await s.execute(text("DELETE FROM plans WHERE code LIKE :p"), {"p": f"%{self.tag}"})
            await s.commit()
        await self.engine.dispose()

    def c(self, **over):
        return cfg(self.tag, **over)

    def code(self, base):
        return base + self.tag

    async def plans(self):
        from sqlalchemy import text

        async with self.Session() as s:
            rows = (await s.execute(text("SELECT code, is_placeholder, price_monthly_halalas, contact_sales FROM plans WHERE code LIKE :p"), {"p": f"%{self.tag}"})).all()
        return {r[0].removesuffix(self.tag): r for r in rows}

    async def test_seed_creates_everything_as_placeholder_and_is_idempotent(self):
        async with self.Session() as s:
            first = await ps.seed(s, self.c())
            await s.commit()
        self.assertEqual(sorted(first["created"]), sorted(self.code(x) for x in ("starter", "pro", "signature_ahmed", "custom_persona")))
        rows = await self.plans()
        self.assertTrue(all(rows[c][1] for c in ("starter", "pro", "signature_ahmed")))                 # placeholder
        self.assertFalse(rows["custom_persona"][1])
        self.assertTrue(rows["custom_persona"][3])
        async with self.Session() as s:
            second = await ps.seed(s, self.c())
            await s.commit()
        self.assertEqual((second["created"], len(second["updated"])), ([], 4))
        self.assertEqual(len(await self.plans()), 4)                                              # no duplicates

    async def test_a_changed_price_in_the_file_reaches_a_placeholder_plan_but_it_stays_a_placeholder(self):
        async with self.Session() as s:
            await ps.seed(s, self.c())
            await s.commit()
        changed = self.c()
        changed["plans"][0]["price_monthly_halalas"] = 35000
        changed["plans"][0]["price_yearly_halalas"] = 350000
        async with self.Session() as s:
            await ps.seed(s, changed)
            await s.commit()
        row = (await self.plans())["starter"]
        self.assertEqual((row[2], row[1]), (35000, True))

    async def test_finalize_refuses_until_the_file_says_final(self):
        async with self.Session() as s:
            await ps.seed(s, self.c())
            with self.assertRaises(ps.PlanConfigError):
                await ps.finalize(s, self.c())
            await s.commit()
        rows = await self.plans()
        self.assertTrue(all(rows[c][1] for c in ("starter", "pro", "signature_ahmed")))

    async def test_finalize_applies_prices_and_makes_priced_plans_sellable_then_reseed_keeps_them(self):
        final = self.c(prices_final=True)
        final["plans"][0]["price_monthly_halalas"] = 31900
        final["plans"][0]["price_yearly_halalas"] = 319000
        async with self.Session() as s:
            await ps.seed(s, self.c())
            done = await ps.finalize(s, final)
            await s.commit()
        self.assertEqual(done, [self.code(x) for x in ("starter", "pro", "signature_ahmed")])
        rows = await self.plans()
        self.assertEqual((rows["starter"][1], rows["starter"][2]), (False, 31900))
        self.assertTrue(rows["custom_persona"][3])
        async with self.Session() as s:                                                           # a later seed must NOT turn paid plans back into placeholders or revert prices
            report = await ps.seed(s, self.c())
            await s.commit()
        self.assertEqual(sorted(report["kept"]), sorted(self.code(x) for x in ("starter", "pro", "signature_ahmed")))
        self.assertEqual((await self.plans())["starter"][2], 31900)

    async def test_finalize_needs_the_plans_seeded_first(self):
        async with self.Session() as s:
            with self.assertRaises(ps.PlanConfigError):
                await ps.finalize(s, self.c(prices_final=True))

    async def test_the_command_line_refuses_without_the_flag_and_without_yes(self):
        @asynccontextmanager
        async def session():
            async with self.Session() as s:
                yield s

        with patch("src.shared.db.session.get_system_session", session):
            with patch.object(ps, "load_config", lambda: self.c()):
                self.assertEqual(await ps._main(["finalize", "--yes"]), 2)                       # the file is not final: refused, nothing changes
                self.assertEqual(await ps._main(["seed"]), 0)
            with patch.object(ps, "load_config", lambda: self.c(prices_final=True)):
                self.assertEqual(await ps._main(["finalize"]), 0)                                 # no --yes: only reports
                self.assertEqual(await ps._main(["finalize", "--dry-run", "--yes"]), 0)
                self.assertTrue((await self.plans())["pro"][1])                                   # still a placeholder after both
                self.assertEqual(await ps._main(["finalize", "--yes"]), 0)
        self.assertFalse((await self.plans())["pro"][1])


class MigrationFlagTests(unittest.TestCase):
    def test_migration_0039_flags_only_the_three_priced_plans(self):
        text = open(os.path.join(os.path.dirname(__file__), "..", "alembic", "versions", "0039_plans_placeholder.py"), encoding="utf-8").read()
        self.assertIn("is_placeholder = true WHERE code IN ('starter', 'pro', 'business')", text)
        self.assertNotIn("enterprise", text.split("def upgrade")[1].split("def downgrade")[0])


if __name__ == "__main__":
    unittest.main()
