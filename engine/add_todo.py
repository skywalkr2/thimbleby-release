"""Adding a to-do by hand (design 6.32): the words, a day said in plain words, who does it, a project and how it
repeats.

No assistant reads anything. The day is read by the due-date rules (`engine/due_phrases.py`) from today on the person's
own clock, and the repeat by the repeat grammar (`engine/repeats.py`); both are read before anything is kept, so words
that aren't clear save nothing. The to-do is the person's own `action.add`, applied at once; a repeat is the person's
own `action.repeat` on it, and an effort the person gave is their own edit of it. Each is its own change, returned in
the order made so Undo takes them back last first.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Any

from engine import repeats, sides
from engine.applier import apply_as_person
from engine.clock import is_clock_12
from engine.due_phrases import Due, load_holidays, resolve
from engine.language_words import language_words
from engine.storage import StoreError
from engine.today import zone


class TodoProblem(ValueError):
    """Why the to-do can't be added as typed, in plain words for the person."""


@dataclass(frozen=True)
class DayReading:
    """What words typed for a day are read as. `ok`: `day` is the day. `unclear`: the rules decline them, and nothing is
    guessed. `none`: no words were typed, so the to-do has no day."""

    status: str
    day: date | None = None


#: How long ago a day named with no year may be and still be the one meant. A day further back is the coming one: it is
#: nearer to be planned for than to be remembered.
JUST_PASSED = timedelta(days=62)
#: Words that name a day by its month and day or by two numbers, with no year.
_NO_YEAR = re.compile(
    r"[a-z]{3,}\.? \d{1,2}(?:st|nd|rd|th)?|\d{1,2}(?:st|nd|rd|th)?(?: of)? [a-z]{3,}\.?|\d{1,2}/\d{1,2}"
)


#: A day typed as three numbers with a year of two digits.
_SHORT_YEAR = re.compile(r"(?<![\w/])(\d{1,2}/\d{1,2})/(\d{2})(?![\w/])")


def nearest_year(day: date, today: date) -> date:
    """The day a reader takes for one named with no year, given its next occurrence (`day`): that one, or the last one
    when it has only just passed ("Dec 30" said in the first days of January)."""
    try:
        before = day.replace(year=day.year - 1)
    except ValueError:  # February 29
        return day
    return before if today - JUST_PASSED <= before < today else day


def resolve_day(store: Any, cfg: Any, words: str) -> Due | None:
    """The words read by the due-date rules from today on the person's own clock, with the language settings' own words;
    None in a language the rules don't read."""
    language = (cfg.workspace.language or "en-US").replace("_", "-")
    if not language.lower().startswith("en"):
        return None
    settings = cfg.language
    # In a day the person types for themselves a year of two digits is this century's, as the date box reads it. The
    # rules refuse one in other people's words, where the order of three short numbers is anybody's.
    words = _SHORT_YEAR.sub(r"\1/20\2", words)
    where = zone(cfg)
    now = datetime.fromisoformat(store.clock()).astimezone(where)
    found = resolve(
        words.strip(),
        now,
        where,
        locale="en_US" if language.lower().startswith("en-us") else "en_GB",
        lead_words=language_words(settings, "due_lead_words"),
        before_words=language_words(settings, "due_before_words"),
        span_words=language_words(settings, "due_span_words"),
        ordinal_suffixes=language_words(settings, "due_ordinal_suffixes"),
        phrase_words=language_words(settings, "due_phrase_words"),
        number_words=language_words(settings, "due_number_words"),
        time_zones=language_words(settings, "time_zone_abbreviations"),
        sender_zone=where,
        holidays=load_holidays(settings.holiday_calendar or language),
        clock_12=is_clock_12(cfg),
    )
    if found.time_unread:
        return Due(None, None, None, False, found.note)  # the box would show a day and lose the words of the time
    said = " ".join(words.lower().split())
    if found.start is None or found.start != found.end or re.search(r"\d{4}", said) or not _NO_YEAR.search(said):
        return found
    day = nearest_year(found.start, now.date())
    return replace(found, start=day, end=day)


def read_day(store: Any, cfg: Any, words: str | None) -> DayReading:
    """The day the words name, read from today on the person's own clock with the language settings' own words. A day
    with no year is the one a reader would take: the next one, or the last when it has only just passed."""
    if not (words or "").strip():
        return DayReading("none")
    found = resolve_day(store, cfg, words)
    day = (found.end or found.start) if found is not None else None
    return DayReading("ok", day) if day is not None else DayReading("unclear")


def add(
    store: Any,
    cfg: Any,
    *,
    text: str,
    when: str | None = None,
    owners: list[str] | None = None,
    project: str | None = None,
    repeat: str | None = None,
    effort_minutes: int | None = None,
) -> tuple[str, list[str]]:
    """Add the to-do as the person's own. Returns its id and the changes made (the to-do, then its repeat), in order.
    Raises `TodoProblem` saying what to fix, before anything is kept, when the words, the day or the repeat aren't clear
    or the repeat doesn't fall on the day."""
    words = " ".join(text.split())
    if not words:
        raise TodoProblem("Say what to do.")
    who = list(dict.fromkeys(owners or []))
    if not who:
        raise TodoProblem("Pick who does it.")
    view = store.read()
    for person in who:
        if view.get("person", person) is None:
            raise TodoProblem("That person isn't on file.")
    if project and view.get("project", project) is None:
        raise TodoProblem("That project isn't on file.")
    # A to-do typed by a person who has only their own life belongs to it: it is on Personal's page and under its side.
    project = project or sides.only_side(view, cfg)
    day = read_day(store, cfg, when)
    if day.status == "unclear":
        raise TodoProblem("That day isn't clear. Try something like 'Friday' or 'next Tuesday', or leave it empty.")
    phrase = " ".join((repeat or "").split())
    found = None
    if phrase:
        found = repeats.read_phrase(phrase, day.day, repeats.local_today(store, cfg))
        if found.status == "unclear":
            raise TodoProblem("That repeat isn't clear. Try something like 'every Tuesday'.")
        if found.status == "off_start":
            raise TodoProblem(f"The day isn't one of those days. The first that is: {found.start}.")
    op: dict[str, Any] = {
        "op": "action.add",
        "text": words,
        "owners": who,
        "due": day.day.isoformat() if day.day else None,
        "project": project or None,
        "evidence": {"quote": words},
    }
    made = apply_as_person(store, cfg, [op], f"Added a to-do: {words}", note=words)
    outcome = store.read().get("changeset", made).data["ops"][0]
    if outcome["status"] != "applied":
        raise TodoProblem(outcome.get("reason") or "That couldn't be added.")
    action = next(r["id"] for r in outcome["records"] if r["kind"] == "action")
    changes = [made]
    if effort_minutes:
        # The person's own estimate is their own edit of the new to-do, so Undo can take it back by itself.
        fresh = store.read().get("action", action)
        edit_op = {
            "op": "record.edit",
            "record": {"kind": "action", "id": action},
            "fields": {"effort_minutes": effort_minutes},
            "read_version": fresh.version,
        }
        try:
            changes.append(apply_as_person(store, cfg, [edit_op], "Set how long a to-do takes"))
        except StoreError:
            from engine.dispatcher import undo_changeset

            undo_changeset(store, made)
            raise
    if found is not None:
        repeat_op = {
            "op": "action.repeat",
            "id": action,
            "rule": found.rule,
            "phrase": phrase,
            "start": found.start.isoformat(),
        }
        try:
            changes.append(apply_as_person(store, cfg, [repeat_op], "Set how a to-do repeats"))
        except StoreError:
            from engine.dispatcher import undo_changeset

            undo_changeset(store, made)  # a to-do whose repeat wasn't kept is not left half-made
            raise
    return action, changes
