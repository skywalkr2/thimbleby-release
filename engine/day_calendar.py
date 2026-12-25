"""What takes the person's time on the coming days, read one way for everything that needs to know when they are busy.

The capacity check (`engine/day_capacity.py`), the clash finder's callers (`engine/day_clashes.py`) and the times
offered for an invitation (`engine/propose_times.py`) read the same agenda: every connected calendar's events and the
app's own entries, each date of a repeating one among them. `takes_time` says which of the timed entries take the
person's time: not one called off or declined, a stretch of time they don't attend (a stay, a delivery window), or an
event their calendar shows as free. `busy` adds the routines they keep and the days they don't work. Reads only."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from engine import days_off, routines
from engine.connectors import moment
from engine.free_slots import Busy
from engine.today import AgendaItem, agenda, zone

#: The length given to an entry that names no end, in minutes.
OPEN_ENDED_MINUTES = 30


@dataclass(frozen=True)
class Timed:
    """One timed entry: the agenda item, when it starts and ends, and whether the person is only tentatively going."""

    item: AgendaItem
    start: datetime
    end: datetime
    tentative: bool = False
    #: The person declined it; only `timed(..., everything=True)` gives such an entry.
    declined: bool = False


def _record(view: Any, item: AgendaItem) -> Any | None:
    """The calendar entry record kept for an agenda item: the entry itself for the app's own, the one kept for a date of
    a connected event, or none when nothing was kept."""
    found = item.snapshot if item.own else item.entry
    return view.get("event", found) if found else None


def _timed(item: AgendaItem, record: Any | None) -> Timed | None:
    """An agenda item as an interval; none when its times can't be read. An all-day item starts at the
    start of its first day."""
    try:
        start = moment(item.start, all_day=item.all_day)
        end = moment(item.end, all_day=item.all_day) if item.end else None
    except ValueError:
        return None
    if not isinstance(start, datetime):
        if not item.all_day:
            return None
        start = datetime.combine(start, time(), UTC)
    if not isinstance(end, datetime) or end <= start:
        end = start + timedelta(minutes=OPEN_ENDED_MINUTES)
    response = str((record.data.get("response") if record is not None else None) or "").strip().casefold()
    return Timed(item, start, end, response == "tentative", response == "declined")


def takes_time(entry: Timed) -> bool:
    """Whether the person is taken up by this entry while it is on (`engine.entry_state.takes_time`, for one date)."""
    item = entry.item
    return not (item.cancelled or entry.declined or item.window or item.free)


def timed(
    store: Any, cfg: Any, now: datetime, through: date, start: date | None = None, everything: bool = False
) -> list[Timed]:
    """The timed entries on every day from `start` (today when none) through `through`, earliest first. With
    `everything`, the entries called off (`item.cancelled`) and declined (`declined`) are kept too, marked, for a caller
    that says why they make no clash."""
    view = store.read()
    found = []
    for item in agenda(store, cfg, now, through=through, start=start):
        if item.all_day or (item.cancelled and not everything):
            continue
        entry = _timed(item, _record(view, item))
        if entry is not None and (everything or not entry.declined):
            found.append(entry)
    return sorted(found, key=lambda t: (t.start, t.item.title))


def busy(
    store: Any,
    cfg: Any,
    now: datetime,
    first: date,
    last: date,
    *,
    all_day: bool,
    skip: frozenset[str] = frozenset(),
) -> list[Busy]:
    """What takes the person's time from the day `first` through the day `last`: the entries of every calendar that
    `takes_time` keeps (one not accepted yet as tentative), the routines they keep, and the whole of each day they
    don't work, a holiday or a day away. `all_day`: whether an all-day entry takes its days as well. `skip`: the
    calendar entries to leave out, by id (the invitation the person is answering)."""
    here = zone(cfg)
    view = store.read()
    found: list[Busy] = []
    for item in agenda(store, cfg, now, through=last, start=first, every_date=True):
        record = _record(view, item)
        if record is not None and record.id in skip:
            continue
        entry = _timed(item, record)
        if entry is None or not takes_time(entry):
            continue
        show_as = "tentative" if entry.tentative else "busy"
        if not item.all_day:
            found.append(Busy(entry.start, entry.end, show_as))
        elif all_day:
            found += [Busy(day, day + timedelta(days=1), show_as, all_day=True) for day in item.days]
    begins = datetime.combine(first, time(), here)
    ends = datetime.combine(last + timedelta(days=1), time(), here)
    found += routines.busy(routines.kept(view), here, begins, ends)
    off = days_off.not_worked(view, cfg, cfg.workspace.user.person, first, last)
    return [*found, *(Busy(day, day + timedelta(days=1), all_day=True) for day in sorted(off))]
