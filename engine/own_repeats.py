"""The dates of the person's own repeating calendar entry (design 5.1, 7.7).

An entry with a `repeat` stands for many dates. They are worked out when they are shown, by the same expansion a
connected calendar's repeating events get (`engine/recurrence.py`), from the entry's start, how often it repeats, the
day it stops and the dates that are moved or called off (`exceptions`). Nothing is stored for each date, so the entry
is one record: moving or cancelling one date adds an exception, and moving or cancelling the entry moves or removes
them all. A rule has at most one date a day, so an exception belongs to the day its rule had the date on, and the rule
keeps the person's own clock time all year, however the entry's start is written.
"""

from __future__ import annotations

from calendar import monthrange
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from engine import recurrence
from engine.local_day import maybe_day
from engine.records import entry_time

#: The repeat rule of each way of repeating.
RULES = {
    "day": "FREQ=DAILY",
    "week": "FREQ=WEEKLY",
    "two_weeks": "FREQ=WEEKLY;INTERVAL=2",
    "month": "FREQ=MONTHLY",
}


#: Fewer days than this between the next date of a monthly entry and its new start, and it is that date that moved.
_HALF_MONTH = 15

#: The fewest days between two dates of each way of repeating.
BETWEEN = {"day": 1, "week": 7, "two_weeks": 14, "month": 28}


def rule_of(repeat: dict[str, Any], all_day: bool) -> str:
    """The repeat rule text: how often, and the day it stops (that whole day included) when it has one."""
    text = RULES[repeat["every"]]
    if repeat.get("until"):
        stop = date.fromisoformat(repeat["until"])
        text += f";UNTIL={stop:%Y%m%d}" + ("" if all_day else "T235959")
    return text


def _here(value: date | datetime, here: ZoneInfo) -> date | datetime:
    """A moment on the person's own clock; a day stays the day it is."""
    if not isinstance(value, datetime):
        return value
    return value.replace(tzinfo=here) if value.tzinfo is None else value.astimezone(here)


def week_starts(cfg: Any) -> int:
    """The first day of a week, Monday as 0 (`ui.schedule.week_starts_on`)."""
    from engine.config.schema import WEEKDAYS

    return WEEKDAYS.index(cfg.ui.schedule.week_starts_on)


def date_now(
    day: date, every: str, anchor: date, to: date, week_starts: int = 0, half_month: int = _HALF_MONTH
) -> date | None:
    """The date in the new pattern of a repeating entry that stands for `day` of the old one, when the date it had on
    `anchor` moves to `to`, its new start. When that is less than the time between two dates, every other date moves as
    far, over the end of a week or a month too. Otherwise the entry starts again on some later date, and how far that is
    says nothing about the others: the same day of a daily one, the date in the same week of a weekly one
    (`week_starts`, Monday as 0) and in the same month of a monthly one. An entry every two weeks that moved to the
    weeks between then has its date in the week after (the week before when it moved to an earlier day). It can be
    before `to`, where the entry has no dates any more. None for a month without that day."""
    if every == "month":
        months = (to.year - anchor.year) * 12 + to.month - anchor.month if abs((to - anchor).days) < half_month else 0
        year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
        return date(year, month + 1, to.day) if to.day <= monthrange(year, month + 1)[1] else None
    if every == "day":
        return day
    if abs((to - anchor).days) < BETWEEN[every]:
        return day + (to - anchor)
    on = day + timedelta(days=(to.weekday() - week_starts) % 7 - (day.weekday() - week_starts) % 7)
    if every == "two_weeks" and (on - to).days % 14:
        on += timedelta(days=7 if to > anchor else -7)
    return on


def coming(data: dict[str, Any], here: ZoneInfo, now: datetime) -> date:
    """The day of the first date of a repeating entry that is not over at `now`, whether or not it was called off or
    moved; its first date when it has none left."""
    first = _day(_here(entry_time(data["start"]), here))
    today = now.astimezone(here).date()
    if first > today:
        return first
    plain = {**data, "exceptions": []}
    for start, end, _ in dates(plain, here, today - timedelta(days=1), today + timedelta(days=62)):
        over = end if end is not None else start
        if (over > now) if isinstance(over, datetime) else (over >= today):
            return _day(_here(start, here))
    return first


def stands_for(
    data: dict[str, Any],
    start: str,
    here: ZoneInfo,
    now: datetime,
    week_starts: int = 0,
    *,
    moves: str | None = None,
    onto_start: bool = False,
) -> Callable[[date], date | None]:
    """For a repeating entry that moves as a whole to `start`: the date that stands for one of its dates in the new
    pattern (`date_now`), or None when there is none. `moves` is the date the person moved there; without it, it is the
    first one that isn't over (`coming`): a meeting that was held is not the one that moves to a day still ahead. The
    day the person starts it on is theirs, so a change to a date goes there only from the first date itself;
    `onto_start` is for what belongs to the meeting whatever its day, its prep note, and for a start nobody picked."""
    first, to = (_day(_here(entry_time(at), here)) for at in (data["start"], start))
    named = maybe_day(moves, here) if moves else None
    # A new start that is itself over corrects the first date.
    meant = first if to < now.astimezone(here).date() else coming(data, here, now)
    # Between a date and the one a month on there can be 31 days, and one the person named is known to be the one.
    anchor, half = named or meant, 32 if named else _HALF_MONTH

    def on_now(day: date) -> date | None:
        on = date_now(day, data["repeat"]["every"], anchor, to, week_starts, half)
        if on is None or on < to or (on == to and (day < anchor or not (onto_start or day == first))):
            return None
        return on

    return on_now


def moved_start(
    data: dict[str, Any], moves: str, to: datetime, here: ZoneInfo, now: datetime
) -> tuple[datetime, str | None]:
    """Where a repeating entry starts when the person moves its date `moves` to `to` and every other with it, and the
    date that start stands for. The dates still to come before that one move as far, so none of them is lost. The same
    day at another time keeps its first date; a move by the time between two dates or more starts it again at `to`,
    which stands for no date in particular."""
    opened, wall = maybe_day(moves, here), to.astimezone(here)
    if opened is None:
        return to, None
    far = (wall.date() - opened).days
    if far and (data["repeat"]["every"] == "day" or abs(far) >= BETWEEN[data["repeat"]["every"]]):
        return to, None
    begins = _day(_here(entry_time(data["start"]), here)) if far == 0 else coming(data, here, now)
    if begins >= opened:
        return to, moves
    on = date_now(begins, data["repeat"]["every"], opened, wall.date(), half_month=BETWEEN["month"])
    if on is None:
        return to, moves
    return datetime.combine(on, wall.time(), here), begins.isoformat()


def moved_in_details(
    data: dict[str, Any], opened: str, fields: dict[str, Any], here: ZoneInfo, now: datetime
) -> tuple[dict[str, Any], str | None, bool]:
    """What an entry's details save when the form showed its date `opened`: the start and the end the whole entry gets
    (`moved_start`), which of its dates that start stands for, and whether that is an earlier one than the form showed.
    The form writes days and times of the person's own clock, and so does what comes back."""
    typed = entry_time(fields["start"])
    to = typed if isinstance(typed, datetime) else datetime.combine(typed, time())
    to = to.replace(tzinfo=here) if to.tzinfo is None else to.astimezone(here)
    begins, moves = moved_start(data, opened, to, here, now)
    days = begins.astimezone(here).date() - to.date()

    def on_day(text: str) -> str:
        return (entry_time(text) + days).isoformat()

    shifted = {name: on_day(fields[name]) for name in ("start", "end") if fields.get(name)}
    return ({**fields, **shifted} if days else fields), moves, bool(days)


def carried(
    data: dict[str, Any],
    start: str,
    here: ZoneInfo,
    now: datetime,
    week_starts: int = 0,
    moves: str | None = None,
    *,
    worked_out: bool = False,
) -> dict[str, Any]:
    """The fields that keep the changed dates of a repeating entry with it when the whole entry moves to `start`: each
    called-off or moved date, and each date marked as written up, goes to the date that stands for it in the new
    pattern (`stands_for`), and a moved date keeps its distance from the date it was moved from. One with no date in
    the new pattern stays as it is when it is called off or written up, which shows nothing; a moved one keeps its place
    while that is not before the new start, and goes otherwise. `worked_out`: the new start is not the day the person
    picked but that of an earlier date still to come (`moved_start`), which stays called off or moved as it was. Empty
    when there is nothing to carry."""
    kept, marks = data.get("exceptions") or [], data.get("captured_dates") or []
    if not data.get("repeat") or not (kept or marks):
        return {}
    old, new = _here(entry_time(data["start"]), here), _here(entry_time(start), here)
    if old == new and isinstance(old, datetime) == isinstance(new, datetime):
        return {}
    to = _day(new)
    clock = new.timetz().replace(tzinfo=None) if isinstance(new, datetime) else None
    on_now = stands_for(data, start, here, now, week_starts, moves=moves, onto_start=worked_out)
    there = stands_for(data, start, here, now, week_starts, moves=moves, onto_start=True)

    def stays(e: dict[str, Any], day: date) -> bool:
        """Whether a change with no date in the new pattern is kept as it is."""
        if e.get("cancelled"):
            return day != to
        put = maybe_day(e.get("start"), here)
        return put is not None and put >= to and there(day) != to

    def written(day: date, at: time | None) -> str:
        return day.isoformat() if at is None else datetime.combine(day, at, here).isoformat()

    def along(text: str | None, days: timedelta) -> str | None:
        """Where a moved date's start or end goes: the same number of days on and, between two times, the same
        change of clock time."""
        if not text:
            return None
        value = _here(entry_time(text), here)
        if clock is None or not isinstance(value, datetime) or not isinstance(old, datetime):
            return written(_day(value) + days, clock)
        wall = value.replace(tzinfo=None) + days
        wall += datetime.combine(date.min, clock) - datetime.combine(date.min, old.time())
        return wall.replace(tzinfo=here).isoformat()

    exceptions = []
    for e in kept:
        day = maybe_day(e.get("was"), here)
        if day is None:
            continue
        on = on_now(day)
        if on is None:
            if not stays(e, day):
                continue
            on = day
        same_kind = isinstance(old, datetime) == (clock is not None)
        exceptions.append(
            {
                **e,
                "was": written(on, clock),
                "start": along(e.get("start"), on - day),
                "end": along(e.get("end"), on - day) if same_kind else None,
            }
        )
    out: dict[str, Any] = {"exceptions": exceptions} if kept else {}
    if marks:
        read = [(m, maybe_day(m["was"], here)) for m in marks]
        out["captured_dates"] = [
            {**m, "was": written(on, clock)} if (on := on_now(day)) is not None else m
            for m, day in read
            if day is not None
        ]
    return out


def _day(value: date | datetime) -> date:
    return value.date() if isinstance(value, datetime) else value


def dates(
    data: dict[str, Any], here: ZoneInfo, first: date, last: date
) -> list[tuple[date | datetime, date | datetime | None, date | datetime]]:
    """The dates of a repeating entry that overlap the days from `first` through `last`, called off ones left out, each
    as (start, end, was): when it starts, when it ends (the last day or moment, none when the entry has no end) and when
    the rule had it. Raises ValueError for an entry whose times can't be read."""
    start = _here(entry_time(data["start"]), here)
    all_day = not isinstance(start, datetime)
    end = _here(entry_time(data["end"]), here) if data.get("end") else None
    if end is not None and isinstance(end, datetime) == all_day:
        raise ValueError("the start and the end are not the same kind of time")
    # A day's end is its last day, included; the expansion counts a day's end as the first day after it.
    stop = end + timedelta(days=1) if all_day and end is not None else end

    def read(text: str | None) -> date | datetime | None:
        found = entry_time(text) if text else None
        return found if found is None or isinstance(found, datetime) != all_day else None

    changes = {}
    for e in data.get("exceptions") or []:
        day = maybe_day(e.get("was"), here)
        if day is None:
            continue
        was = datetime.combine(day, start.time(), here) if isinstance(start, datetime) else day
        moved_end = read(e.get("end"))
        changes[was] = recurrence.Override(
            start=read(e.get("start")),
            end=(moved_end + timedelta(days=1) if all_day and moved_end is not None else moved_end),
            cancelled=bool(e.get("cancelled")),
        )
    found = recurrence.occurrences(
        start,
        stop,
        rule_of(data["repeat"], all_day),
        [],
        [],
        changes,
        datetime.combine(first, time.min, here),
        datetime.combine(last + timedelta(days=1), time.min, here),
        here,
    )
    out = []
    for item in found:
        if item.cancelled:
            continue
        ends: date | datetime | None = item.end
        if all_day and isinstance(ends, date):
            ends = ends - timedelta(days=1)
        out.append((item.start, ends if end is not None else None, item.override_id or item.start))
    return out
