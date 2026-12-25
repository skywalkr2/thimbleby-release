"""When the carrier's page of each parcel with no day was last looked at, and a mark of the words the assistant last
read there: kept here, beside the records and never in the ledger, because a look that finds nothing changes nothing
about the person's work. A readable export leaves them out: a workspace made from one looks at every such page once
more."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from typing import Any


@dataclass(frozen=True)
class Look:
    at: str
    #: The mark of the words the assistant was last given from the page; None before it was given any.
    words: str | None


def mark(words: str) -> str:
    """What stands for a page's words, so the page itself isn't kept."""
    return sha256(words.encode()).hexdigest()


def kept(view: Any) -> dict[str, Look]:
    """The last look at each parcel's page, by the id of its calendar entry."""
    rows = view.sql("SELECT event, looked_at, words FROM page_looks").fetchall()
    return {r["event"]: Look(r["looked_at"], r["words"]) for r in rows}


def keep(tx: Any, event: str, at: datetime, words: str | None = None) -> None:
    """Note a look at a parcel's page; `words` is the mark of what the assistant was given to read, and left out it
    stays as it was."""
    tx.sql(
        "INSERT INTO page_looks(event, looked_at, words) VALUES(?,?,?) ON CONFLICT(event) DO UPDATE SET "
        "looked_at=excluded.looked_at, words=coalesce(excluded.words, page_looks.words)",
        (event, at.isoformat(), words),
    )


def drop_others(tx: Any, events: set[str]) -> None:
    """Forget the looks at every parcel that isn't among these: one that has a day, arrived or is gone."""
    for event in kept(tx).keys() - events:
        tx.sql("DELETE FROM page_looks WHERE event=?", (event,))
