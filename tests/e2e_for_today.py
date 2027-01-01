"""The person's own to-dos for today, put there by the browser test (`tests/e2e_server.py --for-today`), so one server
shows Today with none, one, three and five of them. Nothing here is read from a real service."""

from __future__ import annotations

from datetime import UTC, datetime

from engine.storage import WriteContext
from engine.today import local_day, zone

_PM = WriteContext(actor="pm", trust="trusted", op="e2e.for-today")


def set_for_today(store, cfg, wanted: list[dict], made: list[str]) -> list[str]:
    """Drop the to-dos this made before and make these: each its `text`, due today, or, with `says`, a name whose words
    say it can't wait, and no day. Returns their ids."""
    today = local_day(datetime.now(UTC), zone(cfg)).isoformat()
    mine = [{"person": cfg.workspace.user.person}]
    with store.transaction() as tx:
        for action in made:
            found = tx.get("action", action)
            tx.update("action", action, {"status": "dropped"}, _PM, read_version=found.version)
        ids = []
        for item in wanted:
            data = {"text": item["text"], "owners": mine}
            if item.get("says"):
                data["cant_wait"] = {"source": "note", "quote": "as soon as you can", "sender": item["says"]}
            else:
                data["due"] = today
            ids.append(tx.create("action", data, _PM).id)
    return ids
