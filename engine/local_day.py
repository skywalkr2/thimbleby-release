"""The person's own day for a stored or written time.

A time is written with an offset (often UTC), so its first ten characters are the day where the writer was, never
necessarily where the person is. A date-only value is never derived from a time by cutting its text: the time is turned
into the person's zone first, then its date is taken. This is the one place that does it.

Plain functions: they take a text or a time and a zone, and read no records or clock.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, tzinfo
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def zone_of(cfg: Any) -> tzinfo:
    """The person's time zone from the settings; UTC when none is set or the settings are not at hand."""
    try:
        return ZoneInfo(cfg.workspace.user.timezone)
    except (AttributeError, ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def day_of(stamp: Any, here: tzinfo) -> date:
    """The day a stored date or time falls on where the person is. A date, or text that is only a date, is that day. A
    time with an offset is turned into `here` first; one with none was written where the person is and keeps its day.
    Raises ValueError for text that is neither."""
    if isinstance(stamp, datetime):
        moment = stamp
    elif isinstance(stamp, date):
        return stamp
    else:
        text = str(stamp).strip()
        if len(text) == 10:
            return date.fromisoformat(text)
        moment = datetime.fromisoformat(text.replace("Z", "+00:00") if text.endswith("Z") else text)
    return (moment.astimezone(here) if moment.tzinfo is not None else moment).date()


def day_text(stamp: Any, here: tzinfo) -> str:
    """`day_of` as an ISO date text."""
    return day_of(stamp, here).isoformat()


def days_covered(start: Any, end: Any, here: tzinfo) -> tuple[date, date]:
    """The first and the last day an entry covers where the person is. An end that is a day counts whole; an end at
    midnight, later than the start, belongs to the day before it. With no end it is the day it starts. Raises
    ValueError for text that is neither a date nor a time."""
    first = day_of(start, here)
    if end is None or end == "":
        return first, first
    last = day_of(end, here)
    if last > first and _at_midnight(end, here):
        last -= timedelta(days=1)
    return first, last


def _at_midnight(stamp: Any, here: tzinfo) -> bool:
    """Whether a stored time is midnight where the person is; a value that is only a day is not a time."""
    if not isinstance(stamp, datetime):
        text = str(stamp).strip()
        if isinstance(stamp, date) or len(text) == 10:
            return False
        stamp = datetime.fromisoformat(text)
    return (stamp.astimezone(here) if stamp.tzinfo is not None else stamp).time() == time.min


def maybe_day(stamp: Any, here: tzinfo) -> date | None:
    """`day_of`, or none when the value names no day."""
    try:
        return day_of(stamp, here)
    except (TypeError, ValueError):
        return None


def asked_at(created: Any, today: date, here: tzinfo) -> datetime:
    """When a request was made, from its stored time (one with no offset was written where the person is). Noon of
    `today` when it holds none that can be read."""
    try:
        moment = datetime.fromisoformat(str(created))
    except ValueError:
        return datetime.combine(today, time(12), here)
    return moment if moment.tzinfo else moment.replace(tzinfo=here)
