"""A week of mail as an earlier version left it: what it could not place it filed on a guess, under Personal with no
reason kept, or beside a side with a reason marked unsure. Nothing is filed on a guess any more, and what was stays
where it is, marked and still offered, so the tests of that question build it here."""

from __future__ import annotations

from engine.storage import WriteContext
from tests.test_sides import PERSONAL_ID, run_week

_EARLIER = WriteContext(actor="assistant", trust="untrusted", op="test.earlier")


def guessed_week(env, cfg=None):
    """`run_week`, with each item no answer placed filed the way the earlier version did. Returns each message's
    project, as `run_week` does."""
    projects, _, _ = run_week(env, cfg)
    store = env[2]
    with store.transaction() as tx:
        for item in tx.list("action"):
            reason = item.data.get("filed_by")
            if item.data.get("project") is None:
                fields = {"project": PERSONAL_ID}
            elif reason and reason["by"] != "given":
                fields = {"filed_by": {**reason, "person": None, "unsure": True}}
            else:
                continue
            tx.update("action", item.id, fields, _EARLIER, read_version=item.version)
    return {m: p or PERSONAL_ID for m, p in projects.items()}


def as_guessed(store, kind: str, item: str) -> None:
    """One item under Personal, with no reason kept."""
    with store.transaction() as tx:
        found = tx.get(kind, item)
        tx.update(kind, item, {"filed_by": None}, _EARLIER, read_version=found.version)
