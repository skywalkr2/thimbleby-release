"""How much each piece of knowledge was used (design 6.22): from the runs' knowledge logs, how many runs were given it
and in how many it was applied.

An entry is **given** to a run when the run's knowledge log lists it. It is **used** by a run when the log shows it
applied: a rule the log counts as applied, or an entry the run's changeset cites among the ones it was given. All of
this is decided from records, never from a model's own claim. Plain functions over a read of the records.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any


@dataclass(frozen=True)
class Use:
    """What the runs show about one entry: `given` runs listed it, `used` runs applied it, and `last_used` is when the
    latest of those began."""

    used: int = 0
    given: int = 0
    last_used: datetime | None = None


def _at(stamp: Any) -> datetime | None:
    if not stamp:
        return None
    moment = stamp if isinstance(stamp, datetime) else datetime.fromisoformat(str(stamp))
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def use_of(view: Any) -> dict[str, Use]:
    """The use of every entry and rule the runs mention, by id. An id no run mentions is not in the result, and means
    it was never given."""
    # Counted in the database: a run's whole record, and a change's every op, are never read.
    given, pairs = view.knowledge_uses()
    used: dict[str, int] = {}
    last: dict[str, datetime] = {}
    for entry_id, started in pairs:
        began = _at(started)
        used[entry_id] = used.get(entry_id, 0) + 1
        if began is not None and (entry_id not in last or began > last[entry_id]):
            last[entry_id] = began
    return {
        entry_id: Use(used.get(entry_id, 0), given.get(entry_id, 0), last.get(entry_id)) for entry_id in {*given, *used}
    }
