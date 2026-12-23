"""Fail if the code reads an environment variable that the examples/docs do not list.

Reads: every field of `Settings` (src/shared/core/config.py, parsed with ast: no import, no secrets needed) and every `process.env.X` in the frontend source.
Checks that each name appears (as `NAME=` or `# NAME=`) in omniflow-backend/.env.example and omniflow-deploy/.env.prod.example, and (as text) in docs/env-reference.md.

    python scripts/check_env_example.py
"""
import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Names that are not configuration of this app (set by the platform / test runner / Node).
IGNORE = {"CI", "NODE_ENV", "HEADED", "PW_CHROMIUM_PATH", "PW_NO_PROXY", "E2E_BASE_URL", "E2E_EMAIL", "E2E_PASSWORD"}


def backend_names() -> set[str]:
    tree = ast.parse((ROOT / "omniflow-backend/src/shared/core/config.py").read_text(encoding="utf-8"))
    for n in ast.walk(tree):
        if isinstance(n, ast.ClassDef) and n.name == "Settings":
            return {b.target.id.upper() for b in n.body if isinstance(b, ast.AnnAssign) and isinstance(b.target, ast.Name)}
    raise SystemExit("class Settings not found")


def frontend_names() -> set[str]:
    out: set[str] = set()
    for p in (ROOT / "omniflow-frontend/src").rglob("*"):
        if p.suffix in {".ts", ".tsx", ".mjs"}:
            out |= set(re.findall(r"process\.env\.([A-Z][A-Z0-9_]+)", p.read_text(encoding="utf-8", errors="ignore")))
    return out - IGNORE


def listed(path: str) -> set[str]:
    return set(re.findall(r"^\s*#?\s*([A-Z][A-Z0-9_]+)\s*=", (ROOT / path).read_text(encoding="utf-8"), re.M))


def main() -> int:
    names = backend_names() | frontend_names()
    docs = (ROOT / "docs/env-reference.md").read_text(encoding="utf-8")
    bad = 0
    for label, have in (("omniflow-backend/.env.example", listed("omniflow-backend/.env.example")), ("omniflow-deploy/.env.prod.example", listed("omniflow-deploy/.env.prod.example"))):
        missing = sorted(names - have)
        if missing:
            bad += 1
            print(f"MISSING in {label} ({len(missing)}): {', '.join(missing)}")
    missing_docs = sorted(n for n in names if not re.search(rf"\b{n}\b", docs))
    if missing_docs:
        bad += 1
        print(f"MISSING in docs/env-reference.md ({len(missing_docs)}): {', '.join(missing_docs)}")
    print("OK: every variable the code reads is listed" if not bad else f"FAILED: {bad} file(s) incomplete")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
