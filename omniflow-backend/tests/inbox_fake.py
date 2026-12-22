"""In-memory replacement for the four database statements of services/inbox.py, for adapter tests that run without PostgreSQL.
The real statements (unique key, claim, RLS) are covered by tests/test_inbox_db.py."""
from __future__ import annotations

from unittest.mock import patch

from src.shared.services import inbox


def fake_inbox(testcase) -> dict:
    """Patch the store for one test; returns {id: row}."""
    rows: dict = {}

    async def insert(new):
        keys = {(r["channel"], r["connection_key"], r["provider_message_id"]) for r in rows.values()}
        added = []
        for r in new:
            key = (r["channel"], r["connection_key"], r["provider_message_id"])
            if key not in keys:
                keys.add(key)
                rows[r["id"]] = {**r, "status": "received", "attempts": 0, "state": None, "last_error": None}
                added.append(r["id"])
        return added

    async def claim(inbox_id, recovering):
        row = rows.get(inbox_id)
        if not row or row["status"] != "received" and not recovering:
            return None
        row.update(status="processing", attempts=row["attempts"] + 1)
        return dict(row)

    async def finish(inbox_id):
        rows[inbox_id].update(status="done", payload=None, state=None)

    async def fail(inbox_id, error, dead):
        rows[inbox_id].update(status="dead" if dead else "received", last_error=error)

    async def save_state(inbox_id, state):
        rows[inbox_id]["state"] = state

    for name, fn in (("_insert", insert), ("_claim", claim), ("_finish", finish), ("_fail", fail), ("_save_state", save_state)):
        p = patch.object(inbox, name, fn)
        p.start()
        testcase.addCleanup(p.stop)
    return rows
