"""Whether two calendar entries are one appointment (design 6.32, 6.18).

The same appointment reaches the app twice when a calendar holds it and a booking confirmation for it makes the app's
own entry. Two entries are one appointment only when they start at the same moment, one title (case, spacing and
punctuation set aside) equals or contains the other, and they also share something of their own: an id (the id a
source gives the event, or the confirmation a booking carries) or the saved input they were made from. Similar words
at one time are never enough, and entries on different known sides are never one: a job meeting and a business meeting
of the same name at the same time are a real double booking. Plain rules; nothing is read from outside."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, tzinfo

from engine.records import entry_time

_NOT_WORDS = re.compile(r"[\W_]+", re.UNICODE)


def normalized(title: str | None) -> str:
    """A title as lower-case words separated by single spaces."""
    return _NOT_WORDS.sub(" ", (title or "").casefold()).strip()


def _moment(value: str | date | datetime, zone: tzinfo) -> date | datetime | None:
    if isinstance(value, (date, datetime)):
        found = value
    else:
        try:
            found = entry_time(value)
        except ValueError:
            return None
    if isinstance(found, datetime) and found.tzinfo is None:
        found = found.replace(tzinfo=zone)
    return found


def same_start(a: str | date | datetime, b: str | date | datetime, zone: tzinfo = UTC) -> bool:
    """Whether two starts are the same instant (or the same day, for entries with no time). A start with no offset is
    in `zone`."""
    first, second = _moment(a, zone), _moment(b, zone)
    return first is not None and type(first) is type(second) and first == second


@dataclass(frozen=True)
class Held:
    """What an entry carries of its own, apart from its words and time: `ids` (the id a source gave the event, the
    record's own key, a booking's confirmation), `source` (the saved input it was made from) and `sides` (the sides it
    is on, when they are known)."""

    ids: frozenset[str] = field(default_factory=frozenset)
    source: str | None = None
    sides: frozenset[str] | None = None
    #: Its title and place, which may carry the other's id (a calendar entry that names the booking's confirmation).
    words: str = ""


def code_of(quote: str | None) -> str | None:
    """A booking's confirmation as the words that quote it: one word of four letters or more (a code), else none (a
    provider's or a place's name is no identity)."""
    word = (quote or "").strip()
    return word.casefold() if len(word) >= 4 and not any(c.isspace() for c in word) else None


def shares_identity(a: Held, b: Held) -> bool:
    """Whether two entries share an id (or one names the other's) or a saved input, and are on no known sides that
    differ."""
    if a.sides and b.sides and not (a.sides & b.sides):
        return False
    if a.ids & b.ids or (a.source is not None and a.source == b.source):
        return True
    return any(_in(i, b.words) for i in a.ids) or any(_in(i, a.words) for i in b.ids)


def _in(identity: str, words: str) -> bool:
    shown = normalized(identity)
    return bool(shown) and f" {shown} " in f" {normalized(words)} "


def same_entry(
    a_title: str | None,
    a_start: str | date | datetime,
    b_title: str | None,
    b_start: str | date | datetime,
    zone: tzinfo = UTC,
    a: Held | None = None,
    b: Held | None = None,
) -> bool:
    """Whether the two entries are one appointment: the same moment, one title holding the other, and (`a`, `b`) an id
    or saved input they share. Without what each carries of its own, two entries are never one."""
    first, second = normalized(a_title), normalized(b_title)
    if not first or not second or not same_start(a_start, b_start, zone):
        return False
    if not (f" {first} " in f" {second} " or f" {second} " in f" {first} "):
        return False
    return a is not None and b is not None and shares_identity(a, b)
