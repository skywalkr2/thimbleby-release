"""One record a list can't show never takes the list away (design 7.5).

A list is made from many records, and any of them may hold something no reader expected. When making a list raises, the
records it is made of are searched for the ones that cause it: the list is made again with some of them left out
(`Store.leaving_out`: seen as deleted for that read alone, nothing is written), halving what is left out until each one
is known. The rest is shown. What was left out is kept here, by list, for the list to say so with a way to open or
remove each one, and the log names it once. A fault no record explains stays the error it was."""

from __future__ import annotations

import logging
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from weakref import WeakKeyDictionary

from fastapi import HTTPException

from engine.app_log import log_place

log = logging.getLogger("engine.safe_lists")

#: The lists that are made this way, by the path that answers them.
FOLLOWUPS, OPEN_ITEMS, TODO, TODAY, BRIEF = "followups", "open-items", "today/todo", "today/queue", "brief"
LISTS = (FOLLOWUPS, OPEN_ITEMS, TODO, TODAY, BRIEF)
#: The kinds of record searched, those a person sees as rows first: hiding a to-do says more than hiding what it came
#: from. People, projects and settings are never left out, since most rows are about several of them.
_KINDS = (
    ("action", "question"),
    ("changeset", "request"),
    ("event", "series", "fact", "note", "person_offer", "area_offer", "signal", "lesson", "act", "copy"),
    ("source", "snapshot"),
)
#: How often a list is made again, at most, before the fault is given up as unexplained.
_MOST_TRIES = 120

Ref = tuple[str, str]


@dataclass(frozen=True)
class LeftOut:
    """A record a list couldn't show: its kind and id, and its words when they can be read."""

    kind: str
    id: str
    title: str


_lock = threading.Lock()
_kept: WeakKeyDictionary[Any, dict[str, tuple[int, tuple[LeftOut, ...]]]] = WeakKeyDictionary()


def left_out(store: Any, name: str) -> tuple[LeftOut, ...]:
    """What the list left out the last time it was made."""
    with _lock:
        return _kept.get(store, {}).get(name, (0, ()))[1]


def _keep(store: Any, name: str, position: int, items: tuple[LeftOut, ...]) -> None:
    with _lock:
        _kept.setdefault(store, {})[name] = (position, items)


def build[T](store: Any, name: str, make: Callable[[], T]) -> T:
    """The list `make` answers, without the records that make it raise."""
    try:
        made = make()
    except (HTTPException, sqlite3.Error):
        raise
    except Exception as fault:  # whatever a record holds, the rest of the list is still the person's work
        return _without(store, name, make, fault)
    if left_out(store, name):
        _keep(store, name, 0, ())
    return made


class _Tries[T]:
    """Makes the list with some records left out, and keeps the last answer that came."""

    def __init__(self, store: Any, make: Callable[[], T], fault: Exception):
        self._store, self._make, self._fault, self._left = store, make, fault, _MOST_TRIES
        self.answer: T

    def __call__(self, hidden: list[Ref]) -> bool:
        if not self._left:
            raise self._fault
        self._left -= 1
        try:
            with self._store.leaving_out(hidden):
                self.answer = self._make()
        except (HTTPException, sqlite3.Error):
            raise
        except Exception:  # noqa: BLE001 - the question is only whether it can be made this way
            return False
        return True


def _without[T](store: Any, name: str, make: Callable[[], T], fault: Exception) -> T:
    attempt = _Tries(store, make, fault)
    with _lock:
        position, before = _kept.get(store, {}).get(name, (0, ()))
    now = store.read().ledger_position()
    known = [(x.kind, x.id) for x in before]
    if known and attempt(known):
        found = known if position == now else _still_bad(attempt, known)
    else:
        found = _search(store, attempt, fault)
    attempt(found)  # the answer kept is the one with exactly these left out
    was = {(x.kind, x.id): x for x in before}
    items = tuple(was.get(ref) or LeftOut(*ref, _title(store, *ref)) for ref in found)
    for item in items:
        if (item.kind, item.id) not in was:
            log_place(log, f"the list {name} was shown without {item.kind} {item.id}, which it couldn't show", fault)
    _keep(store, name, now, items)
    return attempt.answer


def _still_bad(attempt: Callable[[list[Ref]], bool], known: list[Ref]) -> list[Ref]:
    """Those of the records left out before that still have to be."""
    found = list(known)
    for ref in known if len(known) > 1 else []:
        rest = [r for r in found if r != ref]
        if rest and attempt(rest):
            found = rest
    return found


def _search(store: Any, attempt: Callable[[list[Ref]], bool], fault: Exception) -> list[Ref]:
    """The records that make the list raise, found by halving."""
    if attempt([]):
        return []  # it passed: something changed meanwhile
    groups = [_refs(store, kinds) for kinds in _KINDS]
    everything = [ref for group in groups for ref in group]
    searched = next((group for group in [*groups, everything] if group and attempt(group)), None)
    if searched is None:
        raise fault
    bad: list[Ref] = []
    shown = 0  # with the first `shown` of them there (but for the bad ones) and the rest left out, the list can be made
    while not attempt(bad):
        high = len(searched)
        if shown >= high:
            raise fault
        while high - shown > 1:
            middle = (shown + high) // 2
            if attempt([*bad, *searched[middle:]]):
                shown = middle
            else:
                high = middle
        bad.append(searched[high - 1])
        shown = high
    return bad


def _refs(store: Any, kinds: tuple[str, ...]) -> list[Ref]:
    marks = ",".join("?" for _ in kinds)
    rows = store.read().sql(
        f"SELECT kind, id FROM records WHERE kind IN ({marks}) AND deleted = 0 ORDER BY kind, id", kinds
    )
    return [(row["kind"], row["id"]) for row in rows.fetchall()]


def _title(store: Any, kind: str, record_id: str) -> str:
    """The record's own words, or none when they can't be read either."""
    try:
        data = store.read().get(kind, record_id).data
        words = next((data[f] for f in ("text", "title", "summary", "name") if data.get(f)), "")
        return " ".join(str(words).split())[:200]
    except Exception:  # noqa: BLE001 - this is the record something couldn't read
        return ""
