"""A meeting added in one line (design 6.7, 7.7): what and when, from the agenda.

It is the person's own calendar entry, made with `event.add` as their own change (with Undo). A meeting that is already
there is merged into, never added twice: one with the same words (alike by `checks.tuning.near_duplicate_meeting`) at
the same time, within the configured minutes, in the person's own entries or in a connected calendar's events. Rules
decide this; no AI run is made. A meeting with no time is an all-day entry, and only another all-day one on the same
day is the same.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from engine.entry_state import on_connected_calendar
from engine.local_day import day_of
from engine.records import entry_time
from engine.storage import StoreError
from engine.today import _dates, zone

_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


@dataclass(frozen=True)
class Added:
    """What adding a meeting did. `merged`: it was already there. `where` says where: `own` (an entry of the person's,
    which is `entry`) or `calendar` (a connected calendar's event, which has no entry here); `merged_with` is its
    title."""

    entry: str | None
    changeset: str | None
    merged: bool
    merged_with: str | None = None
    where: str | None = None


def _words(text: str) -> str:
    from engine.cleaning import normalize

    return " ".join(re.findall(r"\w+", normalize(text)))


def _as_moment(value: str, here: Any) -> date | datetime | None:
    try:
        found = entry_time(value)
    except (TypeError, ValueError):
        return None
    if isinstance(found, datetime) and found.tzinfo is None:
        return found.replace(tzinfo=here)
    return found


def _same_time(a: date | datetime | None, b: date | datetime | None, minutes: int) -> bool:
    if a is None or b is None:
        return False
    if isinstance(a, datetime) and isinstance(b, datetime):
        return abs(a - b) <= timedelta(minutes=minutes)
    return not isinstance(a, datetime) and not isinstance(b, datetime) and a == b


def _duplicate(
    store: Any, cfg: Any, what: str, start: date | datetime, here: Any
) -> tuple[str, str, str | None] | None:
    """The meeting already there that this one repeats: where it is (`own` or `calendar`), its title and entry id."""
    from engine.sent_version import alike

    tuning = cfg.checks.tuning.near_duplicate_meeting
    view = store.read()

    def repeats(title: str, begins: str) -> bool:
        return alike(_words(what), _words(title)) >= tuning.similarity and _same_time(
            start, _as_moment(begins, here), tuning.minutes
        )

    for entry in view.list("event"):
        data = entry.data
        if not on_connected_calendar(data) and not data.get("cancelled") and repeats(data["title"], data["start"]):
            return "own", data["title"], entry.id
    for snap in view.list("snapshot"):
        event = snap.data.get("event")
        if snap.data.get("gone") or not event:
            continue
        for found in _dates(event, snap.data["title"], snap.data["key"]):
            if not found["cancelled"] and repeats(found["title"], found["start"]):
                return "calendar", found["title"], None
    return None


ROLES = ("run", "attend", "brief_only")


def _role(value: str | None) -> str | None:
    """The role the person chose, or None for none (read as attend). Raises StoreError for anything else."""
    chosen = (value or "").strip() or None
    if chosen is not None and chosen not in ROLES:
        raise StoreError("Choose what you do at it from the list.")
    return chosen


def _repeat_rule(on: date, again: str | None, stops: str | None) -> dict[str, Any] | None:
    """The repeat of an entry that starts on `on`, from how often and the last day (none for no end), or None for
    once. Raises StoreError, in plain words, for what can't be read."""
    if again is not None and again not in ("day", "week", "two_weeks", "month"):
        raise StoreError("Choose how often it repeats from the list.")
    if stops is not None:
        if again is None:
            raise StoreError("Say how often it repeats, or leave the last day out.")
        try:
            last = date.fromisoformat(stops)
        except ValueError:
            raise StoreError("The last day isn't one I can read; choose it from the calendar.") from None
        if last < on:
            raise StoreError("It can't stop repeating before it starts.")
    return {"every": again, "until": stops} if again else None


def edit_entry(
    store: Any,
    cfg: Any,
    entry_id: str,
    read_version: int,
    where: str | None,
    repeat: str | None,
    repeat_until: str | None,
    role: str | None,
) -> str | None:
    """Change the place, the repeat or the role of an entry the app keeps itself, as the person's own change with Undo
    (design 5.1, 7.7): what is the same as it was is left alone, an empty place or repeat clears it, and another
    rhythm starts with no moved or called-off dates, since those were dates of the old one (a new last day alone keeps
    them). Returns the changeset's id, or None
    when nothing differs. Raises StoreError, in plain words, for what can't be read, and when the entry changed since
    it was read."""
    from engine.applier import apply_as_person

    found = store.read().get("event", entry_id)
    if found is None:
        raise StoreError("There is no such calendar entry.")
    if on_connected_calendar(found.data):
        raise StoreError("That entry is on a connected calendar.")
    if found.version != read_version:
        raise StoreError("That entry changed while you were looking at it. Open it again and try again.")
    place = " ".join((where or "").split())[:200] or None
    rule = _repeat_rule(
        day_of(found.data["start"], zone(cfg)),
        (repeat or "").strip() or None,
        (repeat_until or "").strip() or None,
    )
    fields: dict[str, Any] = {}
    if place != found.data.get("where"):
        fields["where"] = place
    if rule != found.data.get("repeat"):
        fields["repeat"] = rule
        if (rule or {}).get("every") != (found.data.get("repeat") or {}).get("every"):
            fields["exceptions"] = []
    chosen = _role(role)
    if chosen != found.data.get("role"):
        fields["role"] = chosen
    if not fields:
        return None
    op = {
        "op": "record.edit",
        "record": {"kind": "event", "id": entry_id},
        "fields": fields,
        "read_version": read_version,
    }
    return apply_as_person(store, cfg, [op], f"Changed {found.data['title']}", note=place or "")


def add_meeting(
    store: Any,
    cfg: Any,
    what: str,
    day: str,
    time: str | None = None,
    until: str | None = None,
    side: str | None = None,
    where: str | None = None,
    repeat: str | None = None,
    repeat_until: str | None = None,
    role: str | None = None,
) -> Added:
    """Add a meeting on a day, at a time of day in the person's time zone or with none (all day), unless it is already
    there. `until` is the time of day it ends, on the same day; it needs a start time and comes after it. `side` is the
    id of a side (its top project), which the entry then belongs to. `where` is a place in the person's words. `repeat`
    is how often it happens again (day, week, two_weeks or month), until the day `repeat_until` (that day included) or
    with no end. Raises StoreError, in plain words, for what can't be read."""
    from engine.applier import apply_as_person

    title = " ".join((what or "").split())
    if not title:
        raise StoreError("Say what the meeting is.")
    try:
        on = date.fromisoformat((day or "").strip())
    except ValueError:
        raise StoreError("The day isn't one I can read; choose it from the calendar.") from None
    at = (time or "").strip() or None
    if at is not None and not _TIME.match(at):
        raise StoreError("The time isn't one I can read; give it as hours and minutes, such as 15:00.")
    stop = (until or "").strip() or None
    if stop is not None:
        if not _TIME.match(stop):
            raise StoreError("The end time isn't one I can read; give it as hours and minutes, such as 16:00.")
        if at is None:
            raise StoreError("Give a start time as well as an end time, or leave both out for an all-day entry.")
        if stop <= at:
            raise StoreError("It has to end after it starts.")
    project = (side or "").strip() or None
    if project is not None:
        from engine.sides import side_ids

        if project not in side_ids(store.read(), cfg):
            raise StoreError("That isn't one of your sides.")
    place = " ".join((where or "").split())[:200] or None
    again = (repeat or "").strip() or None
    stops = (repeat_until or "").strip() or None
    rule = _repeat_rule(on, again, stops)
    chosen = _role(role)
    here = zone(cfg)
    start = f"{on.isoformat()}T{at}:00" if at else on.isoformat()
    end = f"{on.isoformat()}T{stop}:00" if stop else None
    found = _duplicate(store, cfg, title, _as_moment(start, here) or on, here)
    if found is not None and again is None:
        where, was, entry = found
        return Added(entry=entry, changeset=None, merged=True, merged_with=was, where=where)
    line = f"{title}, {on.isoformat()}" + (f" {at}" if at else "") + (f" to {stop}" if stop else "")
    op: dict[str, Any] = {"op": "event.add", "title": title, "start": start, "evidence": {"quote": line}}
    if end:
        op["end"] = end
    if project:
        op["project"] = project
    if place:
        op["where"] = place
        line += f", at {place}"
    if again:
        op["repeat"] = rule
        line += f", repeating every {again.replace('_', ' ')}" + (f" until {stops}" if stops else "")
    if chosen:
        op["role"] = chosen
    op["evidence"] = {"quote": line}
    changeset = apply_as_person(store, cfg, [op], "Added a meeting", note=line)
    made = next(
        (
            r["id"]
            for o in store.read().get("changeset", changeset).data["ops"]
            for r in o.get("records", [])
            if r["kind"] == "event"
        ),
        None,
    )
    return Added(entry=made, changeset=changeset, merged=False)
