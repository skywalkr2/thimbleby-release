"""The times to offer when the person proposes another time for an invitation: the free gaps in their working week.

What takes the person's time is `engine.day_calendar.busy`, the same reading the day's capacity uses, with all-day
entries taking their days: every date of what is on their calendars, the routines they keep, holidays and days away. A
tentative entry blocks too. The gaps are found by `engine.free_slots` inside the working hours and days of
`steward.reminders`, in the person's time zone. Each gap offers one slot: its start, as long as the invitation itself.
Nothing here writes."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from engine import meeting_dates
from engine.day_calendar import busy
from engine.free_slots import free_slots
from engine.reminder_lines import rules
from engine.reminders import crosses_midnight
from engine.today import zone

#: How long to offer when the invitation names no end or is a day, in minutes.
_DEFAULT_MINUTES = 30


@dataclass(frozen=True)
class Slot:
    start: datetime
    end: datetime


def _moment(text: str, tz: Any) -> datetime | None:
    """A date-time as an aware datetime (no offset means the person's own zone); None for a day or unreadable text."""
    if len(text) <= 10:
        return None
    try:
        value = datetime.fromisoformat(text)
    except ValueError:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=tz)


def length_of(entry: Any, tz: Any) -> timedelta:
    """How long the invitation lasts; half an hour when it names no end or is a day."""
    start = _moment(str(entry.data["start"]), tz)
    end = _moment(str(entry.data.get("end") or ""), tz)
    if start is None or end is None or end <= start:
        return timedelta(minutes=_DEFAULT_MINUTES)
    return end - start


def _the_invitation(view: Any, entry: Any, tz: ZoneInfo) -> frozenset[str]:
    """The entry being answered and its copies on the person's other calendars: none of them blocks its own time."""
    mine = meeting_dates.identity(view, entry)
    if mine is None:
        return frozenset({entry.id})
    at = meeting_dates.window(entry.data, tz)
    return frozenset(
        e.id
        for e in view.list("event")
        if meeting_dates.identity(view, e) == mine and meeting_dates.window(e.data, tz) == at
    )


def slots(store: Any, cfg: Any, now: datetime, about: str) -> list[Slot]:
    """Up to `watch.propose_slots` free slots in the next `watch.propose_days` days, earliest first, each as long as the
    entry `about`. Empty when the entry doesn't exist or nothing is free."""
    view = store.read()
    entry = view.get("event", about)
    if entry is None:
        return []
    tz = zone(cfg)
    working = rules(cfg).working
    if crosses_midnight(working):
        # Free time is found within one day's hours; a night shift has none to offer.
        return []
    length = length_of(entry, tz)
    minutes = max(1, int(length.total_seconds() // 60))
    until = now.astimezone(UTC) + timedelta(days=cfg.watch.propose_days)
    # A slot never starts at an odd moment: the window opens at the next round time after now.
    step = timedelta(minutes=cfg.watch.propose_round_minutes)
    opens = datetime.fromtimestamp(math.ceil(now.timestamp() / step.total_seconds()) * step.total_seconds(), UTC)
    first, last = opens.astimezone(tz).date(), until.astimezone(tz).date()
    found = free_slots(
        busy(store, cfg, now, first, last, all_day=True, skip=_the_invitation(view, entry, tz)),
        working.start,
        working.end,
        working.days,
        tz,
        min_minutes=minutes,
        window_start=opens,
        window_end=until,
    )
    return [Slot(gap.start, gap.start + length) for gap in found.intervals[: cfg.watch.propose_slots]]
