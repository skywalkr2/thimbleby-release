"""The dates of the meetings on the calendar, each once (design 6.32): the one reader the brief, the lines before and
after a meeting and the packets of both share.

Three things stand for the dates of a meeting, and this module gives them one shape:

- a **connected calendar** keeps an entry for each date, with the series they are dates of;
- the **person's own** meeting that repeats is one entry with a rule, whose dates are worked out when they are read;
- **one invitation can sit on two calendars** (two accounts that were both invited), as an entry on each. They are one
  date when they carry the same invitation identity (`EventDetails.uid`, kept with what was read) and start at the same
  moment, the rule the Schedule joins them by (`engine/today.py`, `_one_invitation_each`). Two entries of one calendar
  are never joined, and neither is an entry with no identity.

A span of time is asked for, and nothing is worked out for a date outside it: the rule of a repeating meeting is
expanded over those days only, and who is on a meeting or what is open with them is the caller's to read for the dates
it is given. Reads only."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from engine import own_repeats
from engine.entry_state import on_connected_calendar, stands
from engine.local_day import maybe_day
from engine.meeting_guests import window


@dataclass(frozen=True)
class MeetingDate:
    """One date of a meeting. `entry` is the calendar entry it is read from and `copies` every entry that stands for
    the same date (`entry` first, then the ones on other calendars). `was` is when the rule of the person's own
    repeating entry had it, none for any other. `family` names the meeting it is a date of: the same for every date of
    a series and for every calendar it sits on."""

    entry: Any
    start: datetime
    end: datetime
    was: str | None
    family: str
    copies: tuple[Any, ...]


def hand_made(data: dict[str, Any]) -> bool:
    """Whether the entry is one the person added themselves (not read from a calendar, not an invitation)."""
    return not data.get("key") and not data.get("source") and not data.get("invitation") and not data.get("reminder")


def repeats(data: dict[str, Any]) -> bool:
    """Whether the entry is one the app keeps itself and stands for many dates."""
    return bool(data.get("repeat")) and not on_connected_calendar(data)


def occurrences(
    data: dict[str, Any], here: ZoneInfo, first: date, last: date
) -> list[tuple[datetime, datetime, str | None]]:
    """The dates of an entry that overlap the days `first` through `last`, each as when it starts, when it ends and,
    for a date of a repeating entry, when its rule had it. An entry that doesn't repeat is its own one date, whatever
    days are asked for."""
    if repeats(data):
        try:
            found = own_repeats.dates(data, here, first, last)
        except (TypeError, ValueError):
            return []
        out = []
        for begins, ends, was in found:
            spans = window({"start": begins.isoformat(), "end": ends.isoformat() if ends is not None else None}, here)
            if spans is not None:
                out.append((spans[0], spans[1], was.isoformat()))
        return out
    spans = window(data, here)
    return [(spans[0], spans[1], None)] if spans is not None else []


def identities(view: Any) -> dict[tuple[str, str], str]:
    """The invitation identity of each watched calendar item that has one, by its source and its key."""
    return view.derived(
        "invitation identities",
        lambda: {
            (s.data["source"], s.data["key"]): str(uid)
            for s in view.marked("snapshot", "event")
            if (uid := (s.data.get("event") or {}).get("uid"))
        },
    )


def identity(view: Any, entry: Any, known: dict[tuple[str, str], str] | None = None) -> str | None:
    """The identity of the invitation an entry was kept from, the same on every calendar that holds it; none for an
    entry the person added or one whose calendar gives none. `known`: the `identities`, when they were read already."""
    source, key = entry.data.get("source"), entry.data.get("key")
    if not source or not key:
        return None
    known = identities(view) if known is None else known
    # A date of a series is kept under its event's key and the date's own original start.
    return known.get((source, key)) or known.get((source, key.rpartition("#")[0]))


def families(view: Any, entries: Iterable[Any]) -> dict[str, str]:
    """The meeting each of these entries is a date of, by the entry's id: entries of one series, and entries that carry
    one invitation identity on any calendar, are dates of one meeting. An entry with neither is a meeting of its own."""
    parent: dict[str, str] = {}

    def root(name: str) -> str:
        parent.setdefault(name, name)
        while parent[name] != name:
            parent[name] = parent[parent[name]]
            name = parent[name]
        return name

    named: dict[str, str] = {}
    for entry in entries:
        series, uid = entry.data.get("series"), identity(view, entry)
        names = [*([f"series:{series}"] if series else []), *([f"invitation:{uid}"] if uid else [])]
        names = names or [f"entry:{entry.id}"]
        for other in names[1:]:
            first, second = sorted((root(names[0]), root(other)))
            parent[second] = first
        named[entry.id] = names[0]
    return {entry_id: root(name) for entry_id, name in named.items()}


def family_of_all(view: Any) -> dict[str, str]:
    """`families` of every calendar entry, worked out once for a read."""
    return view.derived("meeting families", lambda: families(view, view.shared_list("event")))


def _windows(view: Any, here: ZoneInfo) -> list[tuple[Any, datetime, datetime]]:
    """Every entry that is one date, with when it starts and ends, read once for a read."""

    def read() -> list[tuple[Any, datetime, datetime]]:
        found = []
        for entry in view.shared_list("event"):
            if not repeats(entry.data) and (spans := window(entry.data, here)) is not None:
                found.append((entry, *spans))
        return found

    return view.derived(("meeting windows", str(here)), read)


def between(
    view: Any,
    here: ZoneInfo,
    first: datetime,
    last: datetime,
    *,
    ours: Callable[[Any], bool] | None = None,
) -> list[MeetingDate]:
    """Every date of a meeting that ends after `first` and starts by `last`, each once, soonest first. Entries that were
    called off, declined or dropped are given too, for the caller to judge, but never stand for a date that another
    calendar still has on. `ours`: a test for the entries a reader may name (one side's): those it says no to never
    stand for a date another copy can."""
    found: list[tuple[Any, datetime, datetime, str | None]] = [
        (entry, start, end, None)
        for entry, start, end in _windows(view, here)
        if start <= last and (end > first or end == start == first)
    ]
    days = (first.astimezone(here).date() - timedelta(days=1), last.astimezone(here).date() + timedelta(days=1))
    for entry in view.shared_having("event", ("repeat",)):
        if repeats(entry.data):
            found += [
                (entry, start, end, was)
                for start, end, was in occurrences(entry.data, here, *days)
                if start <= last and end > first
            ]
    if not found:
        return []
    joined: dict[tuple[Any, ...], list[tuple[Any, datetime, datetime, str | None]]] = {}
    for one in found:
        entry, start, _, was = one
        uid = identity(view, entry)
        if uid is None:
            joined[("own", entry.id, was)] = [one]
            continue
        held = joined.setdefault((uid, start.astimezone(UTC), len(str(entry.data["start"])) == 10), [])
        if any(other[0].data.get("source") == entry.data.get("source") for other in held):
            joined[("own", entry.id, was)] = [one]  # two entries of one calendar are two
        else:
            held.append(one)
    known = family_of_all(view)
    out = []
    for copies in joined.values():
        if len(copies) > 1:
            copies.sort(key=lambda c: (ours is not None and not ours(c[0]), not stands(c[0].data), _order(c[0].id)))
        entry, start, end, was = copies[0]
        out.append(MeetingDate(entry, start, end, was, known[entry.id], tuple(c[0] for c in copies)))
    return sorted(out, key=lambda d: (d.start, _order(d.entry.id)))


def by_end(view: Any, here: ZoneInfo) -> list[tuple[Any, datetime, datetime]]:
    """Every entry that is one date, with when it starts and ends, the earliest ended first."""
    return view.derived(
        ("meetings by end", str(here)), lambda: sorted(_windows(view, here), key=lambda w: (w[2], w[0].id))
    )


def _order(record_id: str) -> tuple[int, str]:
    number = record_id.rpartition("-")[2]
    return (int(number) if number.isdigit() else 0, record_id)


def same_date(one: str | None, other: str | None, here: ZoneInfo) -> bool:
    """Whether two marks of a repeating entry's date name the same one: its rule has at most one date a day, so the day
    it had it where the person is decides, however the time is written."""
    day = maybe_day(one, here)
    return day is not None and day == maybe_day(other, here)


def coming_at(data: dict[str, Any], here: ZoneInfo, moment: datetime) -> str | None:
    """The date of the person's own repeating entry that was the next one, or on, at a moment: what the entry's page
    showed then. None when no date was still to come."""
    day = moment.astimezone(here).date()
    ahead = occurrences(data, here, day - timedelta(days=1), day + timedelta(days=62))
    return next((was for _, end, was in ahead if end > moment), None)


def ended_at(data: dict[str, Any], here: ZoneInfo, moment: datetime) -> str | None:
    """The date of the person's own repeating entry that had last ended at a moment, or none."""
    day = moment.astimezone(here).date()
    past = [was for _, end, was in occurrences(data, here, day - timedelta(days=62), day) if end <= moment]
    return past[-1] if past else None


__all__ = [
    "MeetingDate",
    "between",
    "by_end",
    "coming_at",
    "ended_at",
    "families",
    "family_of_all",
    "hand_made",
    "identity",
    "occurrences",
    "repeats",
    "same_date",
]
