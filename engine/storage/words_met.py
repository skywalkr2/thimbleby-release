"""Which learned words came up again in a message after they were learned: one row for each, by the entry's id, written
once as such a message is saved. So whether a word was ever met again is looked up, and no message is read for it. It
holds no word and no text, and stands beside the records and never in the ledger, because a word that came up changes
nothing about the person's work. A readable export leaves it out: a workspace made from one counts from its first day.

Two rows are the app's own, named with a dot so that no entry's id is one: since when words are looked for here, and
when that was last seen to."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any

SINCE = ".since"
LOOKED = ".looked"


def met(view: Any) -> dict[str, datetime]:
    """When each word was first met again, by its entry, and the app's own two rows."""
    rows = view.sql("SELECT entry, met_at FROM words_met").fetchall()
    return {r["entry"]: datetime.fromisoformat(r["met_at"]) for r in rows}


def keep(tx: Any, entries: Iterable[str], at: datetime) -> None:
    """Note that these words came up. One noted before keeps its first time."""
    for entry in entries:
        tx.sql(
            "INSERT INTO words_met(entry, met_at) VALUES(?,?) ON CONFLICT(entry) DO NOTHING", (entry, at.isoformat())
        )


def put(tx: Any, row: str, at: datetime) -> None:
    """Set one of the app's own rows."""
    tx.sql(
        "INSERT INTO words_met(entry, met_at) VALUES(?,?) ON CONFLICT(entry) DO UPDATE SET met_at=excluded.met_at",
        (row, at.isoformat()),
    )
