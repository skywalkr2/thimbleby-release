"""An answer that puts a question off to a later day holds that question to that day (design 6.8, 6.32).

When the person answers a question put to them "let's follow up on this in 2 days", the words say when to come back to
it, not what the answer is. The same question waits until that working day: it leaves Today and the decisions list, is
not chased, shows when it comes back where it is listed, and is there again on that day. Nothing is closed, no note goes
to the assistant, and so no second to-do is made for the same thing.

A plain function only reads the words: a word of the language settings' `answer_later_words`, as whole words, and a day
the date reader (`engine/due_phrases.py`) reads after it, ahead of today on the person's own clock: a weekday or date,
a span ("in 2 days") or the day of the meeting named after "after". Words with no such day change nothing and are
handled as any answer is.

The question is put off only when that is the whole answer. What is left once those words are taken out may only be the
words such a sentence is made of (`answer_later_fill_words`); anything else, a yes, a name, a second day, is something
the person said, so the answer is an ordinary one and the run reads all of it, the later day included. "Not yet" says
nothing either beside a day: it may stand by any put-off, and with a bare day it is one ("Not yet, Friday"). With no day
it says that nobody can tell yet, as "I can't answer yet" does: the question is asked again after
`steward.attention.question_again_days`. The words that put a question off are kept with the hold.

An answer may also say what has to happen first: "The parcel hasn't come yet, so I can't say". Which words say that is
the judging run's to tell (`question.keep_open`, `waits_for`), and the question waits `answer_waits_days` (`waits`), or
until there is news: an input in the same conversation, or one that changes what the question is about (`news`).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Any

from engine.clock import is_clock_12
from engine.due_phrases import after_marker, date_phrases, load_holidays, named_entry, resolve
from engine.language_words import language_words
from engine.local_day import day_of, zone_of
from engine.names import People
from engine.storage import Store, StoreError
from engine.today import zone

#: Questions whose answer is itself the change, or that are answered where the item waits: never put off by words.
NOT_PUT_OFF = ("owner", "held-op", "away", "routing", "watch", "document_author")
_EDGE = ',.;:!?"“”()'


@dataclass(frozen=True)
class Hold:
    """What the answer put the question off to: the hold as the question keeps it, the day it comes back, and what it
    was held for before when that day is still ahead (what Undo puts back)."""

    held_for: dict[str, str]
    day: date
    before: dict[str, Any] | None = field(default=None)


def _reader(cfg: Any, today: date) -> Any:
    language = (cfg.workspace.language or "en-US").replace("_", "-")
    settings = cfg.language
    where = zone(cfg)
    received = datetime(today.year, today.month, today.day, 12, tzinfo=where)

    def read(phrase: str) -> date | None:
        found = resolve(
            phrase,
            received,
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
        return None if found.time_unread else found.end or found.start

    return read


def _day_in(words: str, read: Any) -> tuple[date, str] | None:
    """The first day the words name and the words that name it, reading windows of up to four words from the start of
    the words on."""
    tokens = words.split()
    for i in range(len(tokens)):
        for size in range(4, 0, -1):
            phrase = " ".join(tokens[i : i + size]).strip(_EDGE)
            if phrase and (day := read(phrase)) is not None:
                return day, phrase
    return None


#: What the words that say when are replaced with, so the sentence they stood in is known once they are gone.
_TAKEN = "\N{OBJECT REPLACEMENT CHARACTER}"
_WORD = re.compile(r"[^\W_](?:[\w']*[^\W_])?")
#: Where one part of an answer ends and the next begins.
_PART = re.compile(r"[,;:.!?\n()\N{EN DASH}\N{EM DASH}]+|\s-+\s")


def _words(text: str) -> list[str]:
    return [w.removesuffix("'s") for w in _WORD.findall(text)]


def _without(text: str, phrase: str) -> str:
    """The text with the first standing of a phrase, matched word for word whatever stands between, taken out."""
    inside = r"[\W_]+".join(re.escape(w) for w in _WORD.findall(phrase))
    return re.sub(rf"(?<![\w'])(?:{inside})(?![^\W_])", _TAKEN, text, count=1) if inside else text


def _says_only_when(text: str, said: Sequence[str], after: str | None, fill: dict[str, list[str]], bare: bool) -> bool:
    """Whether an answer says nothing but when to come back: with the words in `said` (the marker, the day or the
    meeting) taken out, the part of the answer they stood in may hold only the words such a sentence is made of, and any
    other part only a courtesy. `after` is the word that led a meeting, when one did. A `bare` one has no word that asks
    to come back, only "not yet" and a day, so nothing but a courtesy may stand beside them: "not yet, I'll have it by
    Friday" says when it will be there."""
    rest = text
    for phrase in [*said, *([after] if after else [])]:
        rest = _without(rest, phrase)
    if any(unicodedata.category(c).startswith("S") for c in rest if c != _TAKEN):
        return False  # a thumbs up is an answer too
    polite = _folded(fill.get("polite", ()))
    sentence = polite | (frozenset() if bare else _folded(fill.get("sentence", ())))
    sentence |= _folded(fill.get("meeting", ())) if after else frozenset()
    return all(set(_words(part)) <= (sentence if _TAKEN in part else polite) for part in _PART.split(rest))


def _only_cannot_say(text: str, fill: dict[str, list[str]]) -> bool:
    """Whether an answer says nothing but that it can't be given yet: "Not yet", "I can't answer yet, sorry"."""
    rest = text
    for phrase in sorted([*fill.get("not_yet", ()), *fill.get("cannot_say", ())], key=len, reverse=True):
        rest = _without(rest, phrase.casefold())
    if _TAKEN not in rest or any(unicodedata.category(c).startswith("S") for c in rest if c != _TAKEN):
        return False
    return set(_words(rest)) <= _folded([*fill.get("polite", ()), *fill.get("cannot_say_beside", ())])


def _folded(words: Iterable[str]) -> frozenset[str]:
    return frozenset(w for word in words for w in _words(word.casefold()))


def read(view: Any, cfg: Any, text: str, today: date, sides: frozenset[str] | None = None) -> Hold | None:
    """The hold the words ask for, or None when they name no later day to come back on (or are not in a language the
    date reader knows)."""
    language = (cfg.workspace.language or "en-US").replace("_", "-")
    if not language.lower().startswith("en"):
        return None
    settings = cfg.language
    plain = text.casefold().replace("\N{RIGHT SINGLE QUOTATION MARK}", "'")
    fill = language_words(settings, "answer_later_fill_words")
    not_yet = [w.casefold() for w in fill.get("not_yet", ())]
    markers = language_words(settings, "answer_later_words")
    tail = after_marker(plain, markers)
    bare = tail is None
    if bare and _only_cannot_say(plain, fill):
        day = today + timedelta(days=cfg.steward.attention.question_again_days)
        return Hold({"on": day.isoformat()}, day)
    if tail is None:
        markers = not_yet
        tail = after_marker(plain, markers)
    if tail is None:
        return None
    one_line = " ".join(plain.split())
    head = one_line[: len(one_line) - len(tail)].rstrip()
    marker = max((m.casefold() for m in markers if m.strip() and head.endswith(m.casefold())), key=len, default="")
    reader = _reader(cfg, today)

    def whole(*said: str, after: str | None = None) -> bool:
        return _says_only_when(plain, [marker, *said, *(w for w in not_yet if w != marker)], after, fill, bare)

    # "after Thursday's meeting": the day of that meeting, as the entry itself when the words name one.
    holds = language_words(settings, "due_hold_words")
    meeting = after_marker(tail, holds)
    if meeting:
        from engine.provenance import kept_to

        led = tail[: len(tail) - len(meeting)].rstrip()
        after = max((h.casefold() for h in holds if h.strip() and led.endswith(h.casefold())), key=len, default="")
        entry = named_entry(
            view.list("event"), meeting, today.isoformat(), zone(cfg), kept_to(view, cfg, sides, "event")
        )
        if entry is not None and (day := day_of(entry.data["start"], zone_of(cfg))) > today:
            title = str(entry.data["title"]).casefold()
            return Hold({"event": entry.id}, day) if whole(title, after=after) else None
        for phrase in date_phrases(meeting):
            if (day := reader(phrase)) is not None and day > today:
                return Hold({"on": day.isoformat()}, day) if whole(phrase, after=after) else None
        return None
    found = _day_in(tail, reader)
    if found is None or found[0] <= today or not whole(found[1]):
        return None
    return Hold({"on": found[0].isoformat()}, found[0])


def asks_for_hold(store: Store, cfg: Any, question_id: str, text: str | None, today: date) -> Hold | None:
    """The hold the person's words ask for on this question, or None when it is not one they can put off: an open
    question to them (not about who, a held op or a routing) with no hold that already reaches that day."""
    if not (text or "").strip():
        return None
    view = store.read()
    question = view.get("question", question_id)
    if question is None:
        return None
    d = question.data
    if d.get("status") != "open" or d.get("to") != People(store, cfg).pm:
        return None
    if (d.get("resolves") or {}).get("kind") in NOT_PUT_OFF:
        return None
    from engine.provenance import sides_of_data

    # "After Thursday's meeting" is the meeting on the question's own side, never a same-titled one of another side.
    found = read(view, cfg, text, today, sides_of_data(view, cfg, d))
    if found is None:
        return None
    earlier = d.get("held_for") if is_put_off(view, d, today, zone(cfg)) else None
    return replace(found, held_for={**found.held_for, "words": text.strip()}, before=earlier)


def hold(store: Store, cfg: Any, question_id: str, text: str | None, today: date | None = None) -> Hold | None:
    """Hold the question when the person's words put it off to a later day, as their own change. Returns the hold, or
    None when the words ask for none (nothing is changed). The question stays open, so a hold taken back or ended
    brings it to Today as any open question."""
    from engine.followups import FollowUpError, hold_question

    today = today or datetime.fromisoformat(store.clock()).astimezone(zone(cfg)).date()
    found = asks_for_hold(store, cfg, question_id, text, today)
    if found is None:
        return None
    try:
        hold_question(store, question_id, found.held_for, today=today, here=zone(cfg))
    except FollowUpError as err:
        raise StoreError(str(err)) from None
    return found


def is_put_off(view: Any, data: dict[str, Any], today: date, here: Any) -> bool:
    """Whether an open question is held to a day after today, so Today, the decisions list and the week leave it out
    until then."""
    from engine.followups import held_until_day

    if not data.get("held_for") or data.get("status") != "open":
        return False
    until, _ = held_until_day(view, data["held_for"], today, here)
    return until is not None and until > today


def waits(tx: Any, ctx: Any, question_id: str, words: str, w: Any) -> list[dict[str, Any]]:
    """Put a question off that the person's answer says can't be answered until something has happened, in the change of
    the run that judged the answer. Only a question to the person, which never went out. Returns what was changed."""
    question = tx.get("question", question_id)
    here = zone(ctx.cfg)
    if question is None or question.data.get("sent_at") or question.data.get("to") != ctx.cfg.workspace.user.person:
        return []
    today = datetime.fromisoformat(ctx.store.clock()).astimezone(here).date()
    until = today + timedelta(days=ctx.cfg.steward.attention.answer_waits_days)
    held = {"on": until.isoformat(), "since": today.isoformat(), "words": " ".join(words.split()), "waits": True}
    tx.update("question", question_id, {"held_for": held}, w, read_version=question.version)
    return [{"kind": "question", "id": question_id}]


def _mentions(value: Any, wanted: str) -> bool:
    if isinstance(value, dict):
        return any(_mentions(v, wanted) for v in value.values())
    if isinstance(value, list | tuple):
        return any(_mentions(v, wanted) for v in value)
    return value == wanted


def news(tx: Any, source: str | None, changeset_id: str, w: Any) -> list[str]:
    """End the wait of each question that waits for something an input has just brought news of: the input is in the
    conversation the question came from, or the change made from it touches what the question is about or something that
    came from the same message. Returns the questions asked again."""
    from engine import ended_questions, whose

    waiting = [q for q in tx.find("question", {"status": "open"}) if (q.data.get("held_for") or {}).get("waits")]
    if not source or not waiting:
        return []
    change = tx.get("changeset", changeset_id)
    steps = [o for o in (change.data["ops"] if change is not None else ()) if o.get("status") in ("applied", "held")]
    refs = {(r["kind"], r["id"]) for o in steps for r in o.get("records") or []}
    changed = [found for kind, ref in sorted(refs) if (found := tx.get(kind, ref)) is not None]
    back = []
    for question in waiting:
        came_from = question.data.get("source")
        about = ended_questions.todo_of(question.data)
        if (
            (came_from and came_from != source and whose.same_conversation(tx, came_from, source))
            or any(r.id == about for r in changed)
            or (came_from and came_from != source and any(_mentions(r.data, came_from) for r in changed))
        ):
            tx.update("question", question.id, {"held_for": None}, w, read_version=question.version)
            back.append(question.id)
    return back
