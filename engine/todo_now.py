"""The person's own to-dos that are for today (design 7.7): each due today, or said by somebody not to be able to wait.

Each is a line of its own on Today, up to `ui.today.due_lines` of them, and one line holds the rest. A to-do that a line
on Today is already about gets no second one, and one the person put off (Later) stays away until the day it comes back.
This only picks and orders; the lines are drawn by `engine/today_queue.py`. Reads only."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from engine import action_reads, suggestions
from engine.blocked import standing_hold
from engine.firm_due import firm_due
from engine.records import entry_time
from engine.storage.store import id_number

KIND = "todo_now"
#: The key of the line that holds what the first lines leave over.
MORE = f"{KIND}:more"
#: What a line says of its to-dos: due today, said not to be able to wait, or (for the line of the rest) some of each.
DUE, URGENT, MIXED = "due", "urgent", "mixed"

#: The kinds of line that are about the to-do itself, through `actions`, so it needs no line of its own. One that only
#: counts to-dos, sends word of them to somebody or proposes to move them isn't about one of them.
ABOUT = frozenset(
    {"promise", "quiet_promise", "reminder", "reminder_digest", "reply", "work_draft", "draft_offer", "owner", "tie"}
)


@dataclass(frozen=True)
class Now:
    """One to-do for today: `state` says why (`due` or `urgent`), `at` is the clock time it is due at when it has one,
    and for an urgent one `by` is the person who says so, or `sender` their name as written when nobody known has it."""

    action: str
    text: str
    project: str | None
    state: str
    at: datetime | None = None
    by: str | None = None
    sender: str | None = None


def says_it_cant_wait(data: Mapping[str, Any]) -> dict[str, Any] | None:
    """What says an open to-do can't wait, while it has no day: once it has one, the day says when."""
    return data.get("cant_wait") if not data.get("due") else None


def mine(view: Any, people: Any, today: date, here: ZoneInfo, in_scope: Callable[[Any], bool]) -> list[Now]:
    """The person's own open to-dos for today, in order: those with a clock time first, then the oldest
    (ids are given in order). One that only somebody nobody knows says can't wait comes after all of them, so a
    stranger's words never take the place of what the person has to do today."""
    if people.pm is None:
        return []
    found: list[tuple[tuple[Any, ...], Now]] = []
    for action in action_reads.open_only(view):
        d = action.data
        due = firm_due(d) == today
        said = None if due else says_it_cant_wait(d)
        # A reply owed is its own line on Today, with its draft and its choices.
        if not (due or said) or d.get("reply_owed"):
            continue
        if not any(o.get("person") == people.pm for o in d.get("owners") or []) or not in_scope(action):
            continue
        if standing_hold(view, d, people, here, today=today):
            continue
        at = _clock_time(view, d.get("due_event"), today, here) if due else None
        one = Now(
            action.id,
            d["text"],
            d.get("project"),
            DUE if due else URGENT,
            at,
            (said or {}).get("by"),
            (said or {}).get("sender"),
        )
        strange = bool(said) and not said.get("by")
        found.append(((strange, at is None, at.isoformat() if at else "", id_number(action.id) or 0, action.id), one))
    return [one for _, one in sorted(found, key=lambda pair: pair[0])]


def without_a_line(view: Any, waiting: list[Now], lines: Iterable[Any], today: date) -> list[Now]:
    """The to-dos of `waiting` that no line of `lines` is about and that the person hasn't put off."""
    if not waiting:
        return []
    off = suggestions.snoozed_by(view, today)
    put_off = {key.removeprefix(f"{KIND}:") for key in off if key.startswith(f"{KIND}:")}
    if MORE in off:
        put_off |= set(json.loads(view.get("signal", off[MORE][1]).data["note"]).get("holds") or [])
    told = _told_by(view, [line for line in lines if line.key not in off], waiting)
    return [one for one in waiting if one.action not in put_off and one.action not in told]


def _told_by(view: Any, lines: list[Any], waiting: list[Now]) -> set[str]:
    """The to-dos a line is about: named by a line of a kind that is about its to-do, asked about by a held step or a
    question, told by a dated fact from the same message with the same day, or the prep of a meeting titled with the
    to-do's own words."""
    told: set[str] = set()
    facts: set[tuple[str, str]] = set()
    entries: dict[str, str] = {}
    for line in lines:
        if line.kind in ABOUT:
            told.update(line.actions)
        elif line.kind == "held" and isinstance(line.held, dict) and line.held.get("record"):
            told.add(line.held["record"])
        elif line.kind == "endings":
            told.update(line.actions)
        elif line.question and (asked := view.get("question", line.question)) is not None:
            told.add((asked.data.get("resolves") or {}).get("action") or "")
        elif line.kind == "date_reminder":
            for each in line.facts:
                fact = view.get("fact", each)
                if fact is not None and fact.data.get("source"):
                    facts.add((fact.data["source"], str(fact.data.get("on"))))
        elif line.kind == "meeting_prep" and line.event:
            entries[line.event] = _plain(line.text)
    if facts or entries:
        for one in waiting:
            d = view.get("action", one.action).data
            same_words = d.get("event") in entries and entries[d["event"]] == _plain(d["text"])
            if same_words or (d.get("source"), str(d.get("due"))) in facts:
                told.add(one.action)
    return told


def _plain(text: str | None) -> str:
    return " ".join((text or "").split()).casefold()


def _clock_time(view: Any, event_id: str | None, today: date, here: ZoneInfo) -> datetime | None:
    """When the calendar entry a to-do is due at starts, when that is a clock time today."""
    entry = view.get("event", event_id) if event_id else None
    if entry is None or not entry.data.get("start"):
        return None
    try:
        start = entry_time(str(entry.data["start"]))
    except ValueError:
        return None
    if not isinstance(start, datetime):
        return None
    local = (start if start.tzinfo else start.replace(tzinfo=here)).astimezone(here)
    return local if local.date() == today else None
