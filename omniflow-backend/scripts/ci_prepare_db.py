"""Prepare the PostgreSQL the backend tests need, from a plain server (a CI service container or a local one): create the test database, the NON-superuser application role that RLS is
enforced against, run `alembic upgrade head`, and grant that role its table / sequence privileges. Prints (and optionally appends to $GITHUB_ENV) the two URLs the tests read:

    OMNIFLOW_TEST_DATABASE_URL  the owner (superuser: sets up fixtures, bypasses RLS)
    OMNIFLOW_TEST_RLS_URL       the application role (not superuser, not BYPASSRLS: RLS applies — this is what proves the tenant isolation)

    python scripts/ci_prepare_db.py --host localhost --port 5432 --admin-user postgres --admin-password ... [--db omni_ci] [--recreate] [--github-env "$GITHUB_ENV"]

Idempotent: re-running it on the same server is harmless (`--recreate` drops and rebuilds the database).
"""
from __future__ import annotations

import argparse
import asyncio
import os
import subprocess
import sys
from urllib.parse import quote

import asyncpg

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_ROLE = "omni_app"


def _q(ident: str) -> str:
    return '"' + ident.replace('"', '""') + '"'


async def prepare(args) -> tuple[str, str]:
    admin = await asyncpg.connect(host=args.host, port=args.port, user=args.admin_user, password=args.admin_password, database="postgres")
    try:
        if not await admin.fetchval("SELECT rolsuper FROM pg_roles WHERE rolname = current_user"):
            raise SystemExit(f"the admin role {args.admin_user!r} must be a superuser (it owns the schema and sets up fixtures)")
        exists = await admin.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", APP_ROLE)
        pw = args.app_password.replace("'", "''")
        await admin.execute(f"{'ALTER' if exists else 'CREATE'} ROLE {_q(APP_ROLE)} LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE PASSWORD '{pw}'")
        if args.recreate:
            await admin.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = $1 AND pid <> pg_backend_pid()", args.db)
            await admin.execute(f"DROP DATABASE IF EXISTS {_q(args.db)}")
        if not await admin.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", args.db):
            await admin.execute(f"CREATE DATABASE {_q(args.db)} OWNER {_q(args.admin_user)}")
    finally:
        await admin.close()

    # Settings() refuses to load without these; alembic does not use them, so throw-away values are fine (never real keys).
    dummy = {k: "ci-placeholder" for k in ("SECRET_KEY", "JWT_SECRET_KEY", "META_WEBHOOK_HMAC_SECRET", "FIELD_ENCRYPTION_KEY", "REDIS_PASSWORD", "QDRANT_API_KEY", "CLICKHOUSE_PASSWORD")}
    env = {**dummy, **os.environ, "APP_ENV": "development", "POSTGRES_USER": args.admin_user, "POSTGRES_PASSWORD": args.admin_password, "POSTGRES_DB": args.db, "PGBOUNCER_HOST": args.host, "PGBOUNCER_PORT": str(args.port)}
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND, env=env, check=True)

    conn = await asyncpg.connect(host=args.host, port=args.port, user=args.admin_user, password=args.admin_password, database=args.db)
    try:
        for stmt in (f"GRANT USAGE ON SCHEMA public TO {_q(APP_ROLE)}", f"GRANT ALL ON ALL TABLES IN SCHEMA public TO {_q(APP_ROLE)}", f"GRANT ALL ON ALL SEQUENCES IN SCHEMA public TO {_q(APP_ROLE)}",
                     f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO {_q(APP_ROLE)}", f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON SEQUENCES TO {_q(APP_ROLE)}"):
            await conn.execute(stmt)
        tables = await conn.fetchval("SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'")
        head = await conn.fetchval("SELECT version_num FROM alembic_version")
    finally:
        await conn.close()
    print(f"database {args.db}: {tables} tables, alembic {head}", flush=True)
    base = f"postgresql+asyncpg://{{user}}:{{pw}}@{args.host}:{args.port}/{args.db}"
    return (base.format(user=quote(args.admin_user, safe=""), pw=quote(args.admin_password, safe="")), base.format(user=APP_ROLE, pw=quote(args.app_password, safe="")))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="localhost")
    ap.add_argument("--port", type=int, default=5432)
    ap.add_argument("--admin-user", default="postgres")
    ap.add_argument("--admin-password", default=os.environ.get("PGPASSWORD", ""))
    ap.add_argument("--app-password", default=os.environ.get("OMNI_APP_PASSWORD", ""))
    ap.add_argument("--db", default="omni_ci")
    ap.add_argument("--recreate", action="store_true")
    ap.add_argument("--github-env", default=None, help="append OMNIFLOW_TEST_DATABASE_URL / OMNIFLOW_TEST_RLS_URL to this file ($GITHUB_ENV)")
    args = ap.parse_args(argv)
    if not args.app_password:
        raise SystemExit("--app-password (or OMNI_APP_PASSWORD) is required")
    owner_url, rls_url = asyncio.run(prepare(args))
    if args.github_env:
        with open(args.github_env, "a", encoding="utf-8") as fh:
            fh.write(f"OMNIFLOW_TEST_DATABASE_URL={owner_url}\nOMNIFLOW_TEST_RLS_URL={rls_url}\n")
    else:
        print(f"OMNIFLOW_TEST_DATABASE_URL={owner_url}\nOMNIFLOW_TEST_RLS_URL={rls_url}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
