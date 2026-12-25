"""What became of the person's to-dos in a stretch of time (design 6.32): the ones finished in it, and the ones whose
day moved. The brief and the Monday message both say it from here, so neither can tell somebody a thing that is not so.

A to-do counts as it stands now, never only as the ledger once had it:

- **finished** is done in the time asked about and done still: one opened again since is not finished;
- **moved** is one whose deadline differs from the one it had when the time began. The day a to-do was made with is not
  a move, nor is a day moved and put back, a day still to be checked (`firm_due`), or a first day given to one that had
  none.

Reads only."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from engine import closes
from engine.firm_due import firm_due


@dataclass(frozen=True)
class Finished:
    """A to-do finished in the time asked about, and when (the last time, when it was more than once)."""

    action: Any
    when: datetime


@dataclass(frozen=True)
class Moved:
    """An open to-do whose day moved: the deadline it had when the time began and the one it has now (none when its day
    was taken off)."""

    action: Any
    before: date
    day: date | None


def _moment(value: Any) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def finished(view: Any, during: Callable[[datetime], bool]) -> list[Finished]:
    """The to-dos done now that were marked done in the time `during` accepts, the first finished first."""
    found: dict[str, datetime] = {}
    for row in view.ledger(kind="action", fields=("status",)):
        if closes.closing(row) and row["version"] != 1 and (when := _moment(row["at"])) and during(when):
            found[row["record_id"]] = when
    held = [(view.get("action", i), when) for i, when in found.items()]
    done = [Finished(a, when) for a, when in held if a is not None and a.data.get("status") == "done"]
    return sorted(done, key=lambda f: (f.when, f.action.id))


def moved(view: Any, during: Callable[[datetime], bool]) -> list[Moved]:
    """The open to-dos whose deadline is another day than it was when the time `during` accepts began, in the order
    their days were first changed in it."""
    before: dict[str, dict[str, Any]] = {}
    for row in view.ledger(kind="action", fields=("due", "due_check")):
        if row["version"] != 1 and (when := _moment(row["at"])) and during(when):
            before.setdefault(row["record_id"], {}).setdefault(row["field"], row["before"])
    found = []
    for action_id, was in before.items():
        action = view.get("action", action_id)
        if action is None or action.data.get("status") != "open":
            continue
        data = action.data
        try:
            earlier, day = firm_due({**data, **was}), firm_due(data)
        except ValueError:
            continue
        if earlier is None or earlier == day or (day is None and data.get("due")):
            continue
        found.append(Moved(action, earlier, day))
    return found


__all__ = ["Finished", "Moved", "finished", "moved"]
