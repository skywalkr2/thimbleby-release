"""The calendar connector: the events of a calendar published as a calendar file (iCalendar), which most calendar
services offer as a private address, or of a calendar file on this computer. A single event in the window is an item
keyed by its UID. A repeating event is one item for its series, with every date in the window listed on it (the
repeat rules are expanded by `engine.recurrence`); a changed or called-off date, or one the series skips, touches only
that date. An event sent as an invitation carries who invited and who is asked. The listing is not complete: an event
that falls out of the window isn't gone, and some calendars list only what is ahead, or only their next few events. One
that an earlier read listed and this one doesn't is named as removed (deleted at the service, or moved past the window)
only when it hasn't started and lies before the latest start the calendar still lists. An event whose id changes from
one read to the next, with the same title and start, is the same event and keeps the key it had first.

An event or a series that can't be worked out in a read keeps what an earlier read found, and is named as unreadable:
nothing about it is taken as gone (`_kept_back`). A series first read that way is listed by its first date.

A calendar is read in its own terms: a time zone it defines itself is taken from that file only, never from another
calendar that used the same name. A link is asked for again with its last ETag and Last-Modified, so an unchanged
calendar answers "not modified" and isn't downloaded; a calendar whose text is the same as before isn't parsed again
the same day; single events long past are left out before the text is parsed; and a link and a file are refused above
the same size, `max_kb`.

An event the calendar says is cancelled comes off whatever else about it can't be read (`_Cancelled`). A new series with
the title and starts of dates an earlier read listed under a series that no longer has them goes on with those dates
(`_goes_on_with`): the calendar cut one series in two."""

from __future__ import annotations

import hashlib
import re
import threading
from collections import OrderedDict
from collections.abc import Collection
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, model_validator

from engine import ical
from engine.connectors import (
    ConnectorContext,
    ConnectorError,
    EventDetails,
    EventOccurrence,
    EventPerson,
    Poll,
    SourceItem,
    Unreadable,
    ids_of_date,
    moment,
)
from engine.recurrence import Override, occurrences
from engine.secrets import SecretHint
from engine.windows_zones import iana_zone

#: How much of the start of a file is looked at to tell whether it is a calendar.
_HEAD = 2000


class CalendarSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    address: str = Field(
        "",
        description=SecretHint(
            "The calendar's private link (some call it the secret address or the iCal link), found in your calendar's "
            "own sharing settings. It ends in .ics and is long and hard to guess. Anyone with the "
            "link can read the calendar, so it is kept on this computer. Give this or a file, not both."
        ),
    )
    file: str = Field(
        "",
        description="A calendar file on this computer, read again each time it changes. Only an app on your own "
        "computer can read one. Give this or a link, not both.",
        json_schema_extra={"picker": "file", "file_types": [".ics"]},
    )
    days_ahead: int = Field(
        30, ge=1, le=366, description="How far ahead single events are read.", json_schema_extra={"advanced": True}
    )
    days_back: int = Field(
        1, ge=0, le=31, description="How far back events are read.", json_schema_extra={"advanced": True}
    )
    expand_days: int = Field(
        60,
        ge=1,
        le=366,
        description="How far ahead the dates of a repeating event are listed. Each date in that window shows on its "
        "own day.",
        json_schema_extra={"advanced": True},
    )
    max_kb: int = Field(
        20480,
        ge=1,
        description="A calendar larger than this, in kilobytes, from its link or a file, is refused. Events long past "
        "are left out before the calendar is read, so a large one costs mostly its download.",
        json_schema_extra={"advanced": True},
    )

    @model_validator(mode="after")
    def _one_place(self) -> CalendarSettings:
        if bool(self.address.strip()) == bool(self.file.strip()):
            raise ValueError("give the calendar's link or a file on this computer, one of the two")
        return self


# ---- reading values -------------------------------------------------------------------------------------------------


def _first(value: Any) -> Any:
    """A property that appears more than once is read from its first line."""
    return value[0] if isinstance(value, list) and value else value


def _all(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [] if value is None else [value]


def _text(event: Any, name: str) -> str:
    value = _first(event.get(name))
    return str(value).strip() if value is not None else ""


def _zone(name: str | None) -> ZoneInfo | None:
    key = iana_zone(name) if name else None
    try:
        return ZoneInfo(key) if key else None
    except (ZoneInfoNotFoundError, ValueError):
        return None


class _Unreadable(ValueError):
    """One event's date or time that can't be worked out, by the name of the property that holds it (`DTSTART`), so
    the event is left out and named with that part."""

    def __init__(self, part: str):
        super().__init__(part)
        self.part = part


#: The first and last years a date can have here: programs write them for "no date" (the smallest and largest date
#: they can hold), never for a real event, so a start in either is a start that can't be read.
_PLACEHOLDER_YEARS = (date.min.year, date.max.year)


class _Reading:
    """How one event's times are read: the calendar's default zone, for a time with no zone, and the notes about
    what had to be guessed, each once."""

    def __init__(self, default: tzinfo, name: str):
        self.default, self.name = default, name
        self.notes: list[str] = []
        self.first_only = False  # the series' dates couldn't be worked out, so only its first date is listed

    def note(self, text: str) -> None:
        if text not in self.notes:
            self.notes.append(text)

    def moment(self, prop: Any) -> date | datetime | None:
        """A date, or a time with its offset: a UTC time as it is, a zoned one in its zone (a Windows zone name through
        the shipped list, or a zone the calendar defines itself), a time with no zone or an unknown one in the default
        zone."""
        prop = _first(prop)
        value = getattr(prop, "dt", prop)
        if isinstance(value, datetime):
            tzid = str(getattr(prop, "params", {}).get("TZID") or "").strip()
            if tzid:
                zone = _zone(tzid)
                if zone is not None:
                    return value.replace(tzinfo=zone)
                if value.tzinfo is not None:
                    return value
                self.note(f"Its time zone ({tzid}) isn't known here, so its times are read in {self.name}.")
                return value.replace(tzinfo=self.default)
            return value.replace(tzinfo=self.default) if value.tzinfo is None else value
        return value if isinstance(value, date) else None

    def moments(self, prop: Any) -> list[date | datetime]:
        """Every date or time an EXDATE or RDATE property lists, on one line or several; a period counts by its
        start."""
        found: list[date | datetime] = []
        for line in _all(prop):
            for each in getattr(line, "dts", [line]):
                dt = getattr(each, "dt", each)
                value = self.moment(dt[0] if isinstance(dt, tuple) else each)
                if value is not None:
                    found.append(value)
        return found


def _person(prop: Any) -> EventPerson | None:
    if prop is None:
        return None
    address = re.sub(r"^mailto:", "", str(prop).strip(), flags=re.I).strip() or None
    params = getattr(prop, "params", {})
    name = str(params.get("CN") or "").strip() or None
    response = str(params.get("PARTSTAT") or "").strip().lower() or None
    return EventPerson(address, name, response) if address or name else None


def _label(person: EventPerson) -> str:
    if person.name and person.address:
        return f"{person.name} <{person.address}>"
    return person.name or person.address or ""


def _iso(value: date | datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _instant(value: date | datetime, zone: tzinfo) -> datetime:
    """A date or time as a moment; a date is the start of its day in the zone."""
    return value if isinstance(value, datetime) else datetime.combine(value, time(), zone)


def _same(value: date | datetime) -> date | datetime:
    """A date or time in the one form two spellings of the same moment share."""
    return value.astimezone(UTC) if isinstance(value, datetime) else value


def _shown(when: date | datetime | None) -> str:
    if when is None:
        return "unknown"
    if isinstance(when, datetime):
        return when.strftime("%Y-%m-%d %H:%M %Z").strip()
    return when.isoformat() + " (all day)"


# ---- one event ------------------------------------------------------------------------------------------------------


def _ends(event: Any, begins: date | datetime, reading: _Reading) -> date | datetime | None:
    """An event's end, from its end or its duration; None when it has neither, or the end can't follow the start."""
    ends = reading.moment(event.get("DTEND")) if event.get("DTEND") is not None else None
    if ends is None and event.get("DURATION") is not None:
        length = getattr(_first(event.get("DURATION")), "dt", None)
        if isinstance(length, timedelta):
            try:
                ends = begins + length
            except OverflowError:
                raise _Unreadable("DURATION") from None
    if ends is None or isinstance(ends, datetime) != isinstance(begins, datetime) or ends < begins:
        return None
    return ends


def _expand(
    master: Any,
    begins: date | datetime,
    ends: date | datetime | None,
    changes: list[Any],
    reading: _Reading,
    window: tuple[datetime, datetime],
    cancelled: bool,
) -> list[EventOccurrence]:
    """The dates of a repeating event inside the window. A rule the engine doesn't support gives the first date with a
    note, never nothing."""
    rule = _first(master.get("RRULE"))
    text = rule.to_ical().decode() if rule is not None else None
    timed = isinstance(begins, datetime)
    overrides: dict[date | datetime, Override] = {}
    changed: dict[date | datetime, Any] = {}
    for change in changes:
        off = _says_cancelled(change)
        try:
            original = reading.moment(change.get("RECURRENCE-ID"))
        except _EVENT_FAULTS:
            original = _date_by_its_start(change, master, begins, text, reading, window[1]) if off else None
            if original is None:
                raise _Unreadable("RECURRENCE-ID") from None
        if original is None or isinstance(original, datetime) != timed:
            continue
        try:
            moved = reading.moment(change.get("DTSTART")) if change.get("DTSTART") is not None else None
            if moved is not None and isinstance(moved, datetime) != timed:
                moved = None
            finish = _ends(change, moved, reading) if moved is not None else None
        except _EVENT_FAULTS:
            if not off:
                raise
            moved = finish = None  # it is cancelled: when it would have been doesn't matter
        overrides[original] = Override(moved, finish, off)
        changed[_same(original)] = change
        if getattr(_first(change.get("RECURRENCE-ID")), "params", {}).get("RANGE"):
            reading.note("A change to this and later dates is shown for that date only.")
    try:
        if rule is not None and not text:
            raise ValueError("the repeat rule says nothing that can be read")
        found = occurrences(
            begins,
            ends,
            text,
            reading.moments(master.get("EXDATE")),
            reading.moments(master.get("RDATE")),
            overrides,
            window[0],
            window[1],
            reading.default,
        )
    except (ValueError, TypeError, IndexError, OverflowError):
        broken = [_BROKEN_PART[b] for b in _broken_parts(master, *changes) if b in _SERIES_PARTS]
        reading.note(
            f"Its {' and '.join(dict.fromkeys(broken))} can't be read, so only its first date is shown."
            if broken
            else "Its repeat rule isn't one this app can follow, so only its first date is shown."
            if rule is not None
            else "Its dates couldn't be worked out, so only its first date is shown."
        )
        reading.first_only = True
        found = occurrences(begins, ends, None, [], [], {}, window[0], window[1], reading.default)
        changed = {}
    dates = []
    for occurrence in found:
        original = occurrence.override_id
        change = changed.get(_same(original)) if original is not None else None
        title = _text(change, "SUMMARY") if change is not None else ""
        where = _text(change, "LOCATION") if change is not None else ""
        was = original if original is not None and _same(original) != _same(occurrence.start) else None
        dates.append(
            EventOccurrence(
                start=occurrence.start.isoformat(),
                end=_iso(occurrence.end) if occurrence.end != occurrence.start else None,
                was=_iso(was),
                cancelled=occurrence.cancelled or cancelled,
                title=title or None,
                where=where or None,
                sequence=_sequence(change) if change is not None else None,
                free=_free(change) if change is not None else None,
            )
        )
    dates += _moved_out(overrides, found, begins, reading, window)
    return dates


def _says_cancelled(event: Any, method: str | None = None) -> bool:
    return _text(event, "STATUS").upper() == "CANCELLED" or method == "CANCEL"


def _date_by_its_start(
    change: Any, master: Any, begins: date | datetime, rule: str | None, reading: _Reading, until: datetime
) -> date | datetime | None:
    """Which date of its series a cancelled date is, when the date it was for can't be read: the one it starts at, if
    the series has one there before `until`. None when it can't be told."""
    start = _begins(change, reading)
    if start is None or isinstance(start, datetime) != isinstance(begins, datetime):
        return None
    at = _instant(start, reading.default)
    if at >= until:  # past the dates a read lists, and as far as a rule is followed
        return None
    try:
        added = reading.moments(master.get("RDATE"))
        near = occurrences(begins, begins, rule, [], added, {}, at, at + timedelta(days=1), reading.default)
    except (*_EVENT_FAULTS, TypeError):
        return None
    return start if any(_same(o.start) == _same(start) for o in near) else None


def _moved_out(
    overrides: dict[date | datetime, Override],
    found: list[Any],
    begins: date | datetime,
    reading: _Reading,
    window: tuple[datetime, datetime],
) -> list[EventOccurrence]:
    """Dates of the window that were moved to a time beyond it: still the same date of the series, listed where they
    now are, so the date they left isn't taken for one that was skipped."""
    listed = {_same(o.override_id) for o in found if o.override_id is not None}
    moved = []
    for original, change in overrides.items():
        if change.start is None or _same(original) in listed:
            continue
        if window[0] <= _instant(original, reading.default) < window[1]:
            if isinstance(original, datetime) and isinstance(begins, datetime) and begins.tzinfo is not None:
                original = original.astimezone(begins.tzinfo)  # as the dates the window lists give it
            moved.append(
                EventOccurrence(
                    start=change.start.isoformat(),
                    end=_iso(change.end),
                    was=original.isoformat(),
                    cancelled=change.cancelled,
                )
            )
    return moved


def _sequence(event: Any) -> int | None:
    """The revision number the organizer gave an event, or None when it gives none that can be read."""
    raw = _first(event.get("SEQUENCE"))
    if raw is None or isinstance(raw, bool):
        return None
    try:
        number = int(raw)
    except (TypeError, ValueError):
        return None
    return number if 0 <= number <= 2147483647 else None


def _free(event: Any) -> bool | None:
    """Whether the calendar shows the person as free during an event, or None when it doesn't say. The busy status some
    calendars write beside the standard property is the more exact of the two, so it decides when both are there."""
    status = _text(event, "X-MICROSOFT-CDO-BUSYSTATUS").upper()
    if status in ("FREE", "TENTATIVE", "BUSY", "OOF"):
        return status == "FREE"
    return {"TRANSPARENT": True, "OPAQUE": False}.get(_text(event, "TRANSP").upper())


def _item(
    event: Any,
    key: str,
    uid: str,
    changes: list[Any],
    reading: _Reading,
    window: tuple[datetime, datetime],
    singles: tuple[datetime, datetime],
    method: str | None,
) -> SourceItem | None:
    begins = reading.moment(event.get("DTSTART"))
    if begins is None or begins.year in _PLACEHOLDER_YEARS:
        raise _Unreadable("DTSTART")  # an event with no start, or a "no date" mark, is named, never dropped unsaid
    ends = _ends(event, begins, reading)
    all_day = not isinstance(begins, datetime)
    rule = _first(event.get("RRULE"))
    repeating = rule is not None or event.get("RDATE") is not None
    cancelled = _says_cancelled(event, method)
    dates: list[EventOccurrence] = []
    if repeating:
        dates = _expand(event, begins, ends, changes, reading, window, cancelled)
        if not dates and reading.first_only and _could_reach(event, begins, ends, rule, reading, window):
            # Its dates couldn't be worked out and its first one is outside the window: the series may well have
            # dates in it, so it is named as left out rather than dropped unsaid.
            raise _Unreadable(next(iter(_broken_parts(event, *changes)), "RRULE"))
        if not dates:
            return None  # a series with no date left in the window (one that ended years ago) is not read
    else:
        left = _instant(begins, reading.default)
        right = _instant(ends if ends is not None else begins, reading.default)
        if right < singles[0] or left > singles[1] or (right == left and left < singles[0]):
            return None
    first = dates[0] if dates else None
    start = first.start if first else begins.isoformat()
    end = (first.end if first else _iso(ends)) if first or ends is not None else None
    title = _text(event, "SUMMARY") or "(no title)"
    organizer = _person(_first(event.get("ORGANIZER")))
    people = tuple(p for p in map(_person, _all(event.get("ATTENDEE"))) if p is not None)
    who = (organizer.name or organizer.address) if organizer is not None else None
    where = _text(event, "LOCATION") or None
    lines = [f"Event: {title}", f"Starts: {_shown(begins)}"]
    if ends is not None:
        lines.append(f"Ends: {_shown(ends)}")
    if rule is not None:
        lines.append(f"Repeats: {rule.to_ical().decode()}")
    for name, label in (("LOCATION", "Where"), ("STATUS", "Status")):
        if _text(event, name):
            lines.append(f"{label}: {_text(event, name)}")
    if who:
        lines.append(f"Organizer: {who}")
    if people:
        lines.append("Attendees: " + ", ".join(_label(p) for p in people))
    lines += [f"Note: {n}" for n in reading.notes]
    description = _text(event, "DESCRIPTION")
    if description:
        lines += ["", description]
    stamp = _first(event.get("LAST-MODIFIED") or event.get("DTSTAMP"))
    changed = stamp.to_ical().decode() if hasattr(stamp, "to_ical") else None
    details = EventDetails(
        start=start,
        end=end,
        all_day=all_day,
        where=where,
        cancelled=cancelled,
        repeats=rule.to_ical().decode() if rule is not None else None,
        occurrences=tuple(dates),
        organizer=organizer,
        attendees=people,
        method=method,
        notes=tuple(reading.notes),
        entries=True,
        described=bool(description),
        uid=uid,
        sequence=_sequence(event),
        free=_free(event),
    )
    return SourceItem(key, title[:200], "\n".join(lines), who, changed, None, event=details)


#: The plain words for a date or time property an event holds broken (a mistyped end time), for the read's notes.
_BROKEN_PART = {
    "DTSTART": "start time",
    "DTEND": "end time",
    "DURATION": "length",
    "RECURRENCE-ID": "changed date",
    "RRULE": "repeat rule",
    "RDATE": "extra dates",
    "EXDATE": "dates left out",
}


#: The properties that make the dates of a series.
_SERIES_PARTS = ("RRULE", "RDATE", "EXDATE", "RECURRENCE-ID")


def _could_reach(
    event: Any,
    begins: date | datetime,
    ends: date | datetime | None,
    rule: Any,
    reading: _Reading,
    window: tuple[datetime, datetime],
) -> bool:
    """Whether a series whose dates couldn't be worked out may have dates in the window: its repeat rule and the dates
    it adds give one there, or can't be followed at all. A series whose rule ended before the window and that adds none
    has none, whatever the dates it leaves out say."""
    text = rule.to_ical().decode() if rule is not None and hasattr(rule, "to_ical") else None
    if not text:
        return True
    try:
        added = reading.moments(event.get("RDATE"))
        return bool(occurrences(begins, ends, text, [], added, {}, window[0], window[1], reading.default))
    except (ValueError, TypeError, IndexError, OverflowError):
        return True


def _broken_parts(event: Any, *more: Any) -> list[str]:
    """The names of the properties of an event (and of the changes to its dates) the parser kept as broken values."""
    found: list[str] = []
    for component in (event, *more):
        for name, value in component.items():
            if any(type(v).__name__ == "vBroken" for v in _all(value)) and name.upper() not in found:
                found.append(name.upper())
    return found


def _fault(event: Any, changes: list[Any], reading: _Reading, part: str | None = None) -> tuple[str, date | None]:
    """The part of an event that can't be read, in plain words, and its day where its start can still be read. The parts
    the parser kept broken name it, else `part` (the one the reading couldn't work out), else its dates or times in
    general."""
    broken = _broken_parts(event, *changes) or ([part] if part else [])
    what = " and ".join(dict.fromkeys(_BROKEN_PART.get(b, "dates or times") for b in broken)) or "dates or times"
    begins = _begins(event, reading) if "DTSTART" not in broken else None
    return what, begins.date() if isinstance(begins, datetime) else begins


def _begins(event: Any, reading: _Reading) -> date | datetime | None:
    """An event's start, or None when it can't be read or says "no date"."""
    try:
        begins = reading.moment(event.get("DTSTART"))
    except ValueError:
        return None
    return begins if begins is not None and begins.year not in _PLACEHOLDER_YEARS else None


def _skipped(event: Any, key: str, changes: list[Any], reading: _Reading, part: str | None = None) -> Unreadable:
    """An event left out because one of its dates or times can't be read, named by its key and, where its start can
    still be read, its day, never by its own text."""
    what, day = _fault(event, changes, reading, part)
    on = f"the event on {day.isoformat()}" if day is not None else "an event"
    return Unreadable(key, f"{on} was left out because its {what} can't be read")


@dataclass(frozen=True)
class _InPart:
    """A series listed by its first date only, because its dates couldn't be worked out: why, for a series an earlier
    read worked out (it keeps the dates it had) and for one no read has."""

    kept: str
    first: str

    @classmethod
    def of(cls, event: Any, changes: list[Any], reading: _Reading, part: str = "RRULE") -> _InPart:
        what, day = _fault(event, changes, reading, part)
        on = f" on {day.isoformat()}" if day is not None else ""
        return cls(
            f"the series that began{on} keeps the dates it had because its {what} can't be read, and later changes to "
            "it aren't followed until it can be read",
            f"only the first date of the series that begins{on} is shown because its {what} can't be read",
        )


@dataclass(frozen=True)
class _Unplaced:
    """An event that was left out and whose id doesn't say which one it is: it has none, or (`key`) one no earlier read
    knew. What it still says of itself tells which earlier event it may be."""

    mark: str  # of its title and start as written, the same at each read
    title: str | None  # as `_Saved` marks it; None when it has none
    starts: frozenset[str]  # in UTC; empty when they can't be read
    key: str | None = None

    @classmethod
    def of(cls, event: Any, key: str | None, reading: _Reading, item: SourceItem | None) -> _Unplaced:
        title = _text(event, "SUMMARY")
        raw = _first(event.get("DTSTART"))
        written = raw.to_ical().decode(errors="replace") if hasattr(raw, "to_ical") else str(raw or "")
        begins = _begins(event, reading)
        starts = _starts(item, reading.default) if item is not None else []
        if begins is not None:
            starts.append(_instant(begins, reading.default))
        return cls(
            _digest(f"{title}|{written}"),
            _digest(title[:200]) if title else None,
            frozenset(s.astimezone(UTC).isoformat() for s in starts),
            key,
        )

    def may_be(self, lost: dict[str, _Saved]) -> list[str]:
        """Which of the events nowhere in this read it may be: the one with its title and a start of its own, else
        those with either; when it says neither, any of them."""
        if self.title is None and not self.starts:
            return sorted(lost)
        titled = {k for k, saved in lost.items() if self.title is not None and saved.title == self.title}
        timed = {k for k, saved in lost.items() if self.starts & set(saved.starts)}
        return sorted((titled & timed) or (titled | timed))


@dataclass(frozen=True)
class _Cancelled:
    """An event the calendar says is cancelled and that can't be read otherwise: what earlier reads kept under its id
    comes off (`_kept_back`). `one`: it is one date of a series whose date can't be read, so it takes at most one."""

    named: Unreadable  # what is said of it when nothing can be taken off for it
    event: _Unplaced
    one: bool = False

    def takes(self, before: dict[str, _Saved], given: Collection[str], alone: bool) -> list[str]:
        """The keys it takes off, of those this read lists nowhere (`given`). A date that can't be told takes the one
        kept date it starts at, or, when it says no start either, the only thing kept under its id, if nothing else
        with that id is unread (`alone`); it never takes a whole series."""
        mine = [k for k in before if k not in given and _under(k, {self.named.key})]
        if not self.one:
            return mine
        if any(before[k].series for k in mine):
            return []
        if self.event.starts:
            mine = [k for k in mine if self.event.starts & set(before[k].starts)]
        elif not alone:
            return []
        return mine if len(mine) == 1 else []


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:12]


def _calendar(text: str) -> Any:
    try:
        return ical.parse(text)  # with only the zones this file defines (`engine/ical.py`)
    except Exception:
        raise ConnectorError("outage", "that calendar can't be read") from None


#: What makes an event more than one date, a change to one, or one whose end isn't written: always parsed.
_MORE = re.compile(r"^(?:RRULE|RDATE|EXDATE|RECURRENCE-ID|DURATION)[;:]", re.I | re.M)
_WHEN = re.compile(r"^(DTSTART|DTEND)(?:;[^:\r\n]*)?:(\d{8})", re.I | re.M)


def _ended_before(block: list[str], before: date) -> bool:
    """Whether one event's lines say it is a single date that ended before `before`."""
    text = re.sub(r"\r?\n[ \t]", "", "".join(block))  # long lines are folded; read them whole
    if _MORE.search(text):
        return False
    when = {name.upper(): day for name, day in _WHEN.findall(text)}
    last = when.get("DTEND") or when.get("DTSTART")
    try:
        ended = bool(last) and date(int(last[:4]), int(last[4:6]), int(last[6:8])) < before
    except ValueError:
        return False
    # A start in the first year a date can have is a "no date" mark, not a date long past: it is parsed, and named.
    first = when.get("DTSTART")
    return ended and not (first is not None and int(first[:4]) in _PLACEHOLDER_YEARS)


def _without_past(text: str, before: date) -> tuple[str, bool]:
    """The calendar's text without the single events that ended before `before`, the parser's main cost in a calendar
    that keeps years of history, and without its alarms; and whether it held such an event. Only an event whose own
    lines say it is one date that ended then is left out; a series, a change to one of its dates, and anything unclear
    (an event never closed) stay. An alarm is never read, and the parser refuses a whole calendar for one alarm it
    can't read, so every alarm is left out (one never closed ends where the event or calendar holding it does). One
    pass over the lines."""
    kept: list[str] = []
    block: list[str] | None = None
    alarm = past = False
    for line in text.splitlines(keepends=True):
        name = line.rstrip().upper()  # a folded line starts with a space, so it is never taken for one of these
        if alarm:
            if name == "END:VALARM":
                alarm = False
                continue
            if not name.startswith("END:"):
                continue
            alarm = False  # an alarm never closed: the event or calendar that holds it ends here
        if name == "BEGIN:VALARM":
            alarm = True
            continue
        if name == "BEGIN:VEVENT":
            if block is not None:
                kept += block  # an event never closed is kept as it was
            block = [line]
        elif block is not None:
            block.append(line)
            if name == "END:VEVENT":
                if _ended_before(block, before):
                    past = True
                else:
                    kept += block
                block = None
        else:
            kept.append(line)
    if block is not None:
        kept += block
    return "".join(kept), past


#: What reading one odd event can raise: it leaves out that event, named, and never stops the rest of the calendar.
_EVENT_FAULTS = (ValueError, OverflowError, IndexError)


@dataclass(frozen=True)
class _Answer:
    """What one calendar's text says, read at one moment."""

    items: list[SourceItem]
    unreadable: list[Unreadable]
    at: datetime  # the moment its windows were counted from
    zone: tzinfo  # the calendar's own zone, in which a day starts here
    elsewhere: frozenset[str]  # the keys of the events it holds outside the windows
    reach: datetime | None  # the latest start it is sure to list everything before; None when it lists nothing
    keeps_past: bool = False  # it still holds events long over, so it isn't a list of only the next few
    in_part: dict[str, _InPart] = field(default_factory=dict)  # the items listed by their first date only, by key
    unplaced: tuple[_Unplaced, ...] = ()  # the events left out whose id doesn't say which they are
    cancelled: tuple[_Cancelled, ...] = ()  # the events left out that the calendar says are cancelled
    left_whole: dict[str, _InPart] = field(default_factory=dict)  # the series left out because of a date, by key


def items(
    text: str,
    now: datetime,
    days_back: int,
    days_ahead: int,
    expand_days: int = 60,
    zone: str | None = None,
    skipped: list[Unreadable] | None = None,
) -> list[SourceItem]:
    """The items of a calendar file: single events within `days_back` before and `days_ahead` after `now`, and each
    repeating event once, with its dates within `days_back` and `expand_days`. `zone`: the person's time zone, for
    times the calendar gives no zone. An event with a date or time that can't be read or worked out (a mistyped end
    time, a length past the last date, a start with no date) is left out and added to `skipped`, with why, and the rest
    is read; so is a series whose dates can't be worked out when that leaves it no date in the window. One with its
    first date there is listed by that date, and named in `skipped` too."""
    answer = _answer(text, now, days_back, days_ahead, expand_days, zone)
    if skipped is not None:
        skipped.extend([*answer.unreadable, *(c.named for c in answer.cancelled)])
        skipped.extend(Unreadable(key, why.first) for key, why in answer.in_part.items())
    return answer.items


def _answer(text: str, now: datetime, days_back: int, days_ahead: int, expand_days: int, zone: str | None) -> _Answer:
    """A calendar's text read whole: its items (`items`), and how far what it lists reaches."""
    back = now - timedelta(days=days_back)
    # Two days' margin: a date as written is in the event's own zone, at most a day from any other.
    recent, keeps_past = _without_past(text, (back - timedelta(days=2)).date())
    calendar = _calendar(recent)
    named = _zone(str(calendar.get("X-WR-TIMEZONE") or "").strip())
    person = _zone(zone) if zone else None
    chosen = named or person or ZoneInfo("UTC")
    name = (str(calendar.get("X-WR-TIMEZONE")).strip() if named else zone if person else "UTC") or "UTC"
    method = str(calendar.get("METHOD") or "").strip().upper() or None
    window = (back, now + timedelta(days=expand_days))
    singles = (back, now + timedelta(days=days_ahead))
    masters: dict[str, Any] = {}
    changes: dict[str, list[Any]] = {}
    order: list[tuple[str, str, Any, bool]] = []  # key, the event's own id, the event, whether it heads its series
    unplaced: list[_Unplaced] = []
    for event in calendar.walk("VEVENT"):
        uid = _text(event, "UID")
        if not uid:
            own_reading = _Reading(chosen, name)
            try:
                item = _item(event, "none", "", [], own_reading, window, singles, method)
            except _EVENT_FAULTS:
                item = None
            unplaced.append(_Unplaced.of(event, None, own_reading, item))
            continue
        if event.get("RECURRENCE-ID") is not None:
            changes.setdefault(uid, []).append(event)
        elif uid not in masters:
            masters[uid] = event
            order.append((uid, uid, event, True))
    reading = _Reading(chosen, name)
    skipped: list[Unreadable] = []
    cancelled: list[_Cancelled] = []
    left_whole: dict[str, _InPart] = {}

    def leave_out(event: Any, key: str, own: list[Any], part: str | None, one: bool = False) -> None:
        named, unplaced_one = _skipped(event, key, own, reading, part), _Unplaced.of(event, key, reading, None)
        if _says_cancelled(event, method):
            cancelled.append(_Cancelled(named, unplaced_one, one))
            return
        skipped.append(named)
        unplaced.append(unplaced_one)

    for uid, group in changes.items():
        if uid in masters:
            continue
        for event in group:  # a change to one date of a series the calendar doesn't hold: an event of its own
            try:
                original = reading.moment(event.get("RECURRENCE-ID"))
            except _EVENT_FAULTS:
                leave_out(event, uid, [], "RECURRENCE-ID", one=True)
                continue
            order.append((f"{uid}#{_iso(original)}", uid, event, False))
    found = []
    taken: set[str] = set()
    elsewhere: set[str] = set()
    starts: list[datetime] = []
    in_part: dict[str, _InPart] = {}
    for key, uid, event, heads in order:
        own = changes.get(uid, []) if heads else []
        own_reading = _Reading(chosen, name)
        try:
            item = _item(event, key, uid, own, own_reading, window, singles, method)
        except _EVENT_FAULTS as err:  # a property the parser kept broken, or a date past what can be worked out
            part = getattr(err, "part", None)
            leave_out(event, key, own, part)
            if event.get("RRULE") is not None or event.get("RDATE") is not None:
                left_whole[key] = _InPart.of(event, own, reading, part or "RRULE")
            continue
        begins = reading.moment(event.get("DTSTART"))
        if begins is not None:
            starts.append(_instant(begins, chosen))
        if item is None:
            elsewhere.add(key)
            continue
        if item.event is not None and item.event.occurrences:
            # A repeating event is listed once, whatever its later dates. In a list of only what comes next it says no
            # more than that its next date is in the list; in a calendar that keeps its past, each date counts.
            dates = _starts(item, chosen)
            starts += dates if keeps_past else [d for d in dates if d > now][:1]
        unique = _unique(key, taken)
        found.append(item if unique == key else replace(item, key=unique))
        if own_reading.first_only:
            in_part[unique] = _InPart.of(event, own, reading)
    reach = max(starts, default=None)
    return _Answer(
        found,
        skipped,
        now,
        chosen,
        frozenset(elsewhere),
        reach,
        keeps_past,
        in_part,
        tuple(unplaced),
        tuple(cancelled),
        left_whole,
    )


def _unique(key: str, taken: set[str]) -> str:
    """A key no earlier item of this read has: one a calendar gives twice (the same date of a series changed twice)
    gets `#2`, `#3` and so on, in the calendar's order, so a read lists each key once."""
    number, chosen = 1, key
    while chosen in taken:
        number += 1
        chosen = f"{key}#{number}"
    taken.add(chosen)
    return chosen


# ---- reading the calendar ---------------------------------------------------------------------------------------


def _too_large(settings: CalendarSettings) -> ConnectorError:
    """One size rule for a link and a file, said the same way."""
    return ConnectorError(
        "no_access",
        f"the calendar is larger than {settings.max_kb} KB, the most this connection reads",
        advice_key="sources.advice.raise_calendar_size",
    )


def _read_file(settings: CalendarSettings, context: ConnectorContext) -> str:
    if context.hosted:
        raise ConnectorError(
            "no_access", "A hosted app can't read a file on a computer. Use the calendar's link instead."
        )
    path = Path(settings.file.strip()).expanduser()
    if not path.is_absolute():
        path = context.workspace_root / path
    try:
        stat = path.stat()
        if stat.st_size > settings.max_kb * 1024:
            raise _too_large(settings)
        return path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        raise ConnectorError("not_found", f"the calendar file {path} isn't there") from None
    except OSError as err:
        raise ConnectorError("no_access", f"the calendar file can't be opened: {err.strerror or err}") from None


def _header(headers: dict[str, str], name: str) -> str | None:
    return next((v for k, v in headers.items() if k.lower() == name), None) or None


def _read_link(
    settings: CalendarSettings, context: ConnectorContext, copy: dict[str, Any] | None
) -> tuple[str | None, dict[str, Any]]:
    """The calendar's text and what identifies this copy of it (its ETag and Last-Modified). With `copy`, the request
    names the copy already read, and the text is None when the service answers that it is unchanged."""
    from engine.net import AnswerTooLarge, WebClient
    from engine.secrets import SecretError, resolve_secret

    try:
        address = resolve_secret(settings.address)
    except SecretError as err:
        raise ConnectorError("auth", f"the calendar's address isn't set: {err}") from None
    if not address:
        raise ConnectorError("auth", "the calendar's address is empty")
    address = re.sub(r"^webcal://", "https://", address.strip(), flags=re.I)
    host = urlsplit(address).hostname or ""
    limit = settings.max_kb * 1024
    headers = {"Accept": "text/calendar, */*"}
    if copy and copy.get("etag"):
        headers["If-None-Match"] = str(copy["etag"])
    if copy and copy.get("modified"):
        headers["If-Modified-Since"] = str(copy["modified"])
    client = context.web or WebClient([host], max_bytes=limit, same_site=True)
    try:
        response = client.get(address, headers=headers)
    except AnswerTooLarge:
        raise _too_large(settings) from None
    finally:
        if context.web is None:
            client.close()
    if response.status == 304:
        if not copy:
            raise ConnectorError("outage", "the calendar's service answered 'not modified' to a request for all of it")
        etag = _header(response.headers, "etag") or copy.get("etag")
        return None, {**copy, **({"etag": etag} if etag else {})}
    if len(response.content) > limit:
        raise _too_large(settings)
    found = {"etag": _header(response.headers, "etag"), "modified": _header(response.headers, "last-modified")}
    return response.text, {k: v for k, v in found.items() if v}


#: What the calendars parsed lately say, by their text, the day and the settings that read them, so a calendar whose
#: text hasn't changed isn't parsed again that day. A new day parses it again, as its window has moved.
_PARSED: OrderedDict[str, _Answer] = OrderedDict()
_PARSED_MAX = 32
_PARSED_LOCK = threading.Lock()


def _mark(digest: str, now: datetime, settings: CalendarSettings, zone: str | None) -> str:
    day = now.astimezone(UTC).date().isoformat()
    return f"{digest}|{day}|{settings.days_back}|{settings.days_ahead}|{settings.expand_days}|{zone or ''}"


def _parsed(mark: str) -> _Answer | None:
    with _PARSED_LOCK:
        found = _PARSED.get(mark)
        if found is not None:
            _PARSED.move_to_end(mark)
        return found


def _keep_parsed(mark: str, answer: _Answer) -> None:
    with _PARSED_LOCK:
        _PARSED[mark] = answer
        _PARSED.move_to_end(mark)
        while len(_PARSED) > _PARSED_MAX:
            _PARSED.popitem(last=False)


def forget_parsed() -> None:
    """Forget the calendars parsed lately (for tests, which each start with none)."""
    with _PARSED_LOCK:
        _PARSED.clear()


def read_calendar(settings: CalendarSettings, state: dict[str, Any], context: ConnectorContext) -> Poll:
    now = context.now or datetime.now(UTC)
    kept = state.get("copy") if isinstance(state.get("copy"), dict) else {}
    answer: _Answer | None = None
    copy: dict[str, Any] | None = None
    if settings.file.strip():
        text: str | None = _read_file(settings, context)
        problem = ("no_access", "that file doesn't hold a calendar")
    else:
        # The copy read last is named only while its parse is still kept, so "not modified" always has items behind it.
        answer = _parsed(_mark(kept["hash"], now, settings, context.timezone)) if kept.get("hash") else None
        text, copy = _read_link(settings, context, kept if answer is not None else None)
        if text is None:
            copy = {**copy, "hash": kept["hash"]}
        problem = ("outage", "that address doesn't hold a calendar file")
    if text is not None:
        if "BEGIN:VCALENDAR" not in text[:_HEAD].upper():
            raise ConnectorError(*problem)
        digest = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()
        mark = _mark(digest, now, settings, context.timezone)
        answer = _parsed(mark)
        if answer is None:
            answer = _answer(text, now, settings.days_back, settings.days_ahead, settings.expand_days, context.timezone)
            _keep_parsed(mark, answer)
        if copy is not None:
            copy["hash"] = digest
    assert answer is not None  # a text was read, or an unchanged copy's answer is still kept
    before = {k: v for k, saved in _dict(state.get("listed")).items() if (v := _Saved.read(saved)) is not None}
    answer, names = _same_events(answer, before, _dict(state.get("names")))
    goes_on = _goes_on_with(answer, before)
    answer, back = _kept_back(answer, before, now, state)
    listed, missing, removed = _listing(answer, before, now, settings, set(missing_of(state)), back.keys)
    # A series that ended and whose later dates went to a new one is done with: this read is the last to name it.
    over = {old for olds in goes_on.values() for old in olds} & answer.elsewhere
    listed = {key: saved for key, saved in listed.items() if key not in over}
    after = {
        **state,
        "listed": {key: saved.written() for key, saved in listed.items()},
        "names": names,
        "missing": missing,
        "removed": sorted({*removed, *(k for k in _keys_in(state.get("removed")) if k in missing)}),
        "kept_back": sorted(back.keys),
        "in_part": sorted(back.in_part),
        "unplaced": back.unplaced,
        "called_off": sorted(back.cancelled),
        "goes_on": goes_on,
        "dates_to": (answer.at + timedelta(days=settings.expand_days)).isoformat(),
    }
    if copy is not None:
        after["copy"] = copy
    return Poll(list(answer.items), after, complete=False, removed=removed, unreadable=list(answer.unreadable))


def kept_back_of(state: dict[str, Any]) -> list[str]:
    """The keys an earlier read listed that this one couldn't work out: still there, whatever it doesn't list."""
    found = state.get("kept_back")
    return [str(k) for k in found] if isinstance(found, list) else []


def missing_of(state: dict[str, Any]) -> list[str]:
    """The keys a read's state says an earlier read listed and this one doesn't, though they are still ahead and inside
    the window: those named as removed, and those past the end of what the calendar lists, which may only be off the end
    of a short list."""
    found = state.get("missing")
    return [str(k) for k in found] if isinstance(found, list) else []


def called_off_of(state: dict[str, Any]) -> list[str]:
    """The keys a read's state says the calendar itself called cancelled, though it doesn't list them: they are gone for
    certain, however little else the calendar lists."""
    return _keys_in(state.get("called_off"))


def goes_on_with(state: dict[str, Any]) -> dict[str, list[str]]:
    """For each series a read found new that goes on with dates of earlier ones, by its key, the keys of those."""
    return {str(new): _keys_in(olds) for new, olds in _dict(state.get("goes_on")).items()}


def dates_to(state: dict[str, Any]) -> datetime | None:
    """How far ahead a read listed the dates of repeating events, from its state."""
    try:
        return datetime.fromisoformat(str(state["dates_to"]))
    except (KeyError, ValueError):
        return None


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _starts(item: SourceItem, zone: tzinfo) -> list[datetime]:
    """When what an item lists starts, soonest first: its own start, or each of its dates in the window. A day starts
    in the calendar's own zone, as it does where the window decides which events are listed."""
    event = item.event
    if event is None:
        return []
    dates = [d.start for d in event.occurrences] or [event.start]
    try:
        return sorted(_instant(moment(d, all_day=event.all_day), zone) for d in dates)
    except (TypeError, ValueError):
        return []


@dataclass(frozen=True)
class _Saved:
    """What a read's state keeps of one event it listed: when it starts (each date in the window for a series), whether
    it repeats, and a mark of its title, by which the same event is known when its id changes."""

    starts: tuple[str, ...]  # in UTC, so one moment is written one way
    series: bool
    title: str | None

    @classmethod
    def of(cls, item: SourceItem, zone: tzinfo) -> _Saved | None:
        starts = _starts(item, zone)
        if not starts:
            return None
        return cls(
            tuple(s.astimezone(UTC).isoformat() for s in starts),
            bool(item.event and item.event.occurrences),
            _digest(item.title),
        )

    @classmethod
    def read(cls, saved: Any) -> _Saved | None:
        """From the state; an earlier version kept the first start, the last end and whether it repeats."""
        try:
            first, second, third = saved
            if isinstance(first, list):
                found = cls(tuple(first), bool(second), str(third))
            else:
                times = (first, second) if third else (first,)
                found = cls(
                    tuple(datetime.fromisoformat(t).astimezone(UTC).isoformat() for t in times), bool(third), None
                )
            found.after(datetime.now(UTC))  # its times can be read
            return found
        except (TypeError, ValueError):
            return None

    def written(self) -> list[Any]:
        return [list(self.starts), self.series, self.title or ""]

    def after(self, now: datetime) -> list[datetime]:
        """Its starts that are still ahead."""
        return [s for s in map(datetime.fromisoformat, self.starts) if s > now]


def _same_events(answer: _Answer, before: dict[str, _Saved], names: dict[str, Any]) -> tuple[_Answer, dict[str, str]]:
    """The answer with each event under the key it had first. Some services give an event a new id at every read: an
    event whose key is new, with the title and a start of one that is nowhere in this answer, is that one. Returns the
    answer and the keys it gave that stand for another, which hold for as long as the event is there, so one whose id
    changed once is still known after it moves."""
    given = {i.key for i in answer.items} | answer.elsewhere | {u.key for u in answer.unreadable}
    given |= {c.named.key for c in answer.cancelled}
    kept = {k: str(v) for k, v in names.items() if k in given and v in before and v not in given}
    stood_for = set(kept.values())
    lost: dict[tuple[str | None, bool, str], list[str]] = {}
    for key, saved in before.items():
        if key not in given and key not in stood_for:
            for start in saved.starts:
                lost.setdefault((saved.title, saved.series, start), []).append(key)
    if lost:
        fresh = [(i, _Saved.of(i, answer.zone)) for i in answer.items if i.key not in before and i.key not in kept]
        # The one that starts first takes the key: of a series cut in two, that is the one that began it.
        for item, now in sorted(((i, s) for i, s in fresh if s is not None), key=lambda each: each[1].starts[0]):
            for start in now.starts:
                same = next((k for k in lost.get((now.title, now.series, start), ()) if k not in stood_for), None)
                if same is not None:
                    kept[item.key] = same
                    stood_for.add(same)
                    break
    if not kept:
        return answer, kept
    return replace(
        answer,
        items=[replace(i, key=kept[i.key]) if i.key in kept else i for i in answer.items],
        unreadable=[replace(u, key=kept[u.key]) if u.key in kept else u for u in answer.unreadable],
        elsewhere=frozenset(kept.get(k, k) for k in answer.elsewhere),
        in_part={kept.get(k, k): why for k, why in answer.in_part.items()},
        unplaced=tuple(replace(e, key=kept.get(e.key, e.key)) if e.key else e for e in answer.unplaced),
        cancelled=tuple(
            replace(c, named=replace(c.named, key=kept[c.named.key]), event=replace(c.event, key=kept[c.named.key]))
            if c.named.key in kept
            else c
            for c in answer.cancelled
        ),
        left_whole={kept.get(k, k): why for k, why in answer.left_whole.items()},
    ), kept


def _goes_on_with(answer: _Answer, before: dict[str, _Saved]) -> dict[str, list[str]]:
    """The series this read finds new that go on with dates of series earlier reads knew, by key, each with the keys of
    those: the calendar changes "this and following" dates by ending one series and adding another. The new one has
    the title and a start of a date the old one had and, read whole, no longer has. An event an earlier read knew is
    never taken for the rest of another, and which date goes on as which is settled one by one
    (`source_entries.carry`)."""
    now = {i.key: saved for i in answer.items if (saved := _Saved.of(i, answer.zone)) is not None}
    fresh = [k for k, saved in now.items() if saved.series and k not in before]
    if not fresh:
        return {}
    lost: dict[tuple[str | None, str], list[str]] = {}
    for key, saved in before.items():
        if saved.series and key not in answer.in_part and (key in now or key in answer.elsewhere):
            for start in set(saved.starts) - set(now[key].starts if key in now else ()):
                lost.setdefault((saved.title, start), []).append(key)
    found = {k: dict.fromkeys(old for s in now[k].starts for old in lost.get((now[k].title, s), ())) for k in fresh}
    return {k: list(olds) for k, olds in found.items() if olds}


@dataclass(frozen=True)
class _Back:
    """What a read couldn't work out of what earlier reads listed. `keys`: the events that keep what they had.
    `in_part`: the series known only by their first date. `unplaced`: each event left out whose id doesn't say which it
    is, by its mark, and the keys it may stand for. `cancelled`: what the calendar says is cancelled and this read
    doesn't list."""

    keys: frozenset[str]
    in_part: frozenset[str]
    unplaced: dict[str, list[str]]
    cancelled: frozenset[str]


def _kept_back(
    answer: _Answer, before: dict[str, _Saved], now: datetime, state: dict[str, Any]
) -> tuple[_Answer, _Back]:
    """The answer with each event that couldn't be worked out left as an earlier read found it, and what that was.

    A series cut to its first date that an earlier read worked out isn't listed: it is named as unreadable, so every
    date it had stays. One the calendar says is cancelled is gone, whatever its dates. One no read has worked out, or
    knew more of than its first date, is listed by that date and named. An event left out holds back everything kept
    under its id, the changed dates of a series the calendar doesn't hold among them (their key is the id, `#` and the
    date). One the calendar says is cancelled takes what it had off instead (`_Cancelled`), and is named only when it
    holds something back.

    An event with no id holds back only an earlier event it may be (`_Unplaced.may_be`), and only one that went missing
    in the read it first appeared in: an event that has always been there without an id stands for none, so a meeting
    cancelled beside it is still told. An id no earlier read knew says no more than none, since some services give an
    event a new one at every read."""
    known_in_part, removed = set(_keys_in(state.get("in_part"))), set(_keys_in(state.get("removed")))
    items, unreadable, elsewhere = [], list(answer.unreadable), set(answer.elsewhere)
    in_part: set[str] = {u.key for u in unreadable if u.key in known_in_part}
    cancelled: set[str] = set()
    for item in answer.items:
        why = answer.in_part.get(item.key)
        if why is None:
            items.append(item)
        elif item.key in before and item.event is not None and item.event.cancelled:
            cancelled.add(item.key)
        elif item.key not in known_in_part | removed and _had_more(before.get(item.key), item, answer.zone):
            unreadable.append(Unreadable(item.key, why.kept))
        else:
            items.append(item)
            in_part.add(item.key)
            unreadable.append(Unreadable(item.key, why.first))
    known_ids = {i for k in before for i in ids_of_date(k)}
    unread = [u.key for u in (*answer.unreadable, *(c.named for c in answer.cancelled))]
    unknown: list[_Cancelled] = []
    listed = {i.key for i in items} | elsewhere
    for event in answer.cancelled:
        if taken := event.takes(before, listed, unread.count(event.named.key) == 1):
            cancelled |= set(taken)
        elif event.named.key in known_ids:
            unreadable.append(event.named)
        else:
            unknown.append(event)
    elsewhere |= cancelled
    given = {i.key for i in items} | elsewhere
    left_out = {u.key for u in unreadable} - given
    held = {k for k in before if k not in given and _under(k, left_out)}
    lost = {k: saved for k, saved in before.items() if k not in given | held | removed and saved.after(now)}
    earlier, unplaced = _dict(state.get("unplaced")), {}
    named = {id(c.event): c.named for c in unknown}
    for event in (*answer.unplaced, *(c.event for c in unknown)):
        if event.key is not None and event.key in known_ids:
            continue  # its id says which it is
        mark = _unique(event.mark, set(unplaced))
        may_be = [k for k in _keys_in(earlier[mark]) if k in lost] if mark in earlier else event.may_be(lost)
        unplaced[mark] = may_be
        if event.key is None:
            why_kept = "an event with no id may be this one, so it was kept as it was"
            unreadable += [Unreadable(k, why_kept) for k in may_be if k not in held]
        elif may_be and id(event) in named:
            unreadable.append(named[id(event)])
        held |= set(may_be)
    # A changed date of a series that is held back or listed is part of it, not an event of its own.
    whole = held | {i.key for i in items if not _detached(i)}
    items = [i for i in items if not (_detached(i) and i.event is not None and i.event.uid in whole)]
    # A series left out that keeps the dates it had is said to, as one cut to its first date is.
    kept_whole = {k: why.kept for k, why in answer.left_whole.items() if k in held and before[k].series}
    unreadable = [replace(u, reason=kept_whole[u.key]) if u.key in kept_whole else u for u in unreadable]
    kept = replace(answer, items=items, unreadable=unreadable, elsewhere=frozenset(elsewhere))
    return kept, _Back(frozenset(held), frozenset(in_part), unplaced, frozenset(cancelled))


def _had_more(saved: _Saved | None, item: SourceItem, zone: tzinfo) -> bool:
    """Whether an earlier read knew more of a series than its first date, which is all this one lists. Something known
    as a single event is more: it isn't one with a rule that can't be read."""
    now = _Saved.of(item, zone)
    return saved is not None and (now is None or not saved.series or not set(saved.starts) <= set(now.starts))


def _detached(item: SourceItem) -> bool:
    """Whether an item is a changed date of a series, listed on its own: its key is its id, `#` and the date."""
    return item.event is not None and item.event.uid is not None and item.key.startswith(f"{item.event.uid}#")


def _under(key: str, ids: Collection[str]) -> bool:
    """Whether a key is one of these ids or a date of one."""
    return any(i in ids for i in ids_of_date(key))


def _keys_in(value: Any) -> list[str]:
    return [str(k) for k in value] if isinstance(value, list) else []


def _listing(
    answer: _Answer,
    before: dict[str, _Saved],
    now: datetime,
    settings: CalendarSettings,
    missed: set[str],
    held: frozenset[str],
) -> tuple[dict[str, _Saved], list[str], list[str]]:
    """What this read lists, kept for the next one; the keys of what an earlier read listed that this one doesn't
    (`missing_of`); and those among them that are gone.

    An event that isn't listed is missing only while it is still ahead (one that has started can't be cancelled by
    leaving a list: many calendars list only what is to come) and inside the window this read lists (a shorter window
    set since hides it, and says nothing about it). It is gone when it lies before the latest start the calendar still
    lists, or when the calendar holds it at a time outside the window. Past the end of the list it may only have been
    pushed off by a nearer event, so there it is gone only when the calendar can't have done that: it still holds events
    long over, or it lists fewer events ahead than the last read did (`missed`: what that read already missed), where a
    list of the next few is always full again. When the calendar lists nothing at all, each missing event is named, for
    the core to hold. A series is judged by its next date. A missing key stays kept while it is ahead, so a later read
    names it again until it is listed again or its time comes.
    An event this read couldn't work out (`held`) is still there: never missing, and kept until a read works it out."""
    listed = {i.key: saved for i in answer.items if (saved := _Saved.of(i, answer.zone)) is not None}
    missing: list[str] = []
    removed: list[str] = []
    there = {i.key for i in answer.items}

    def until(saved: _Saved) -> datetime:
        return answer.at + timedelta(days=settings.expand_days if saved.series else settings.days_ahead)

    def counts(saved: _Saved) -> bool:
        ahead = saved.after(now)
        return bool(ahead) and ahead[0] < until(saved)

    unclear = (answer.elsewhere | held) - there
    still = sum(1 for saved in (*listed.values(), *(before[k] for k in unclear if k in before)) if counts(saved))
    had = sum(1 for key, saved in before.items() if key not in missed and counts(saved))
    whole = answer.keeps_past or still < had
    for key, saved in before.items():
        if key in held:
            listed[key] = saved
            continue
        ahead = saved.after(now) if key not in there else []
        if not ahead:
            continue
        listed[key] = saved
        if ahead[0] >= until(saved):
            continue
        missing.append(key)
        if whole or key in answer.elsewhere or answer.reach is None or ahead[0] < answer.reach:
            removed.append(key)
    return listed, missing, removed
