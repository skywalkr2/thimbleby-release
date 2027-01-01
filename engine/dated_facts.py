"""Dated facts and the reminders proposed for them (design 6.32, "What arrives").

A deadline, renewal, expiry, warranty end or bill that an input states with a full date becomes a fact carrying that
day (`on`) and its kind (`on_kind`). The rules then propose a reminder for it: a `record.set` of `remind_at` that waits
for the person's yes, because only the person sets a reminder. The same is proposed for a to-do whose day is one of the
labeled days of its input. Nothing is worked out from words that are not a full date, and a bill is a reminder only:
no amount, balance or account is kept anywhere.

Everything here is plain rules over explicit inputs; no AI runs and nothing is written."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from engine.document_dates import explicit_dates, find_dates
from engine.due_phrases import date_phrases
from engine.storage import WriteContext

#: The kinds of day a fact can carry, in the order the settings list them.
KINDS = ("deadline", "renewal", "expiry", "warranty", "bill")
#: The days of a project itself: shown with it and never a reminder.
PROJECT_DAYS = ("started", "finished")

#: What the day of a fact asks of the person (`on_asks`): something they have to do by then, something of theirs they
#: may use until then, or nothing at all.
ACT, USE, NOTHING = "act", "use", "nothing"

#: What a labeled day in a document (`engine.document_dates`) means as a kind of dated fact. A check-in or an
#: appointment is a calendar entry's business, not a fact's, so it has no kind here.
FROM_LABEL = {
    "warranty_end": "warranty",
    "cancel_by": "deadline",
    "valid_until": "expiry",
    "payment_due": "bill",
    "renewal": "renewal",
    "expiry": "expiry",
}


#: The longest a day told in everyday words may be: two lines of Today at the most.
LINE_CHARS = 100
_TOLD = re.compile(r"[^\W_]+(?:['’.,-][^\W_]+)*")


#: A day named by where it stands from today, which the screen says itself and which is wrong tomorrow.
_DAY_NAMED = re.compile(r"\b(?:today|tonight|yesterday|this (?:week|month|year))\b", re.IGNORECASE)


def plain_line(text: str, line: str | None) -> str | None:
    """The day told in everyday words (`Fact.on_line`), while it can be trusted to say what the fact says: short, with
    no day of its own (the screen adds it), and with no number or name the fact doesn't give. None otherwise, and the
    fact's own words are shown. Asked again each time it is shown, since the person may have corrected the fact."""
    words = " ".join((line or "").split()).rstrip(" .:;,")
    if not words or len(words) > LINE_CHARS or date_phrases(words) or _DAY_NAMED.search(words):
        return None
    given = {w.casefold() for w in _TOLD.findall(text)}
    for place, word in enumerate(_TOLD.findall(words)):
        number = any(c.isdigit() for c in word)
        named = place > 0 and word[:1].isupper()
        if (number and not _amount_in(word, given)) or (named and word.casefold().removesuffix("'s") not in given):
            return None
    return words


def _amount_in(word: str, given: set[str]) -> bool:
    """Whether a number is one the fact gives, a round amount written with or without its ".00"."""
    return bool({word.casefold(), f"{word}.00", word.removesuffix(".00")} & given)


def line(group: list[Any]) -> str | None:
    """What facts about one thing (oldest first) are told as on Today: the newest plain words that hold."""
    return next((said for f in reversed(group) if (said := plain_line(f.data["text"], f.data.get("on_line")))), None)


def locale_of(cfg: Any) -> str | None:
    """The numeric-date order the workspace's language reads (en-US or en-GB); none for a language these rules don't
    read, in which case a quote's date is not checked against the day written beside it."""
    language = (cfg.workspace.language or "en-US").replace("_", "-").lower()
    if not language.startswith("en"):
        return None
    return "en-us" if language.startswith("en-us") else "en-gb"


def states_the_day(cfg: Any, quote: str, day: date) -> bool:
    """Whether a quote states `day` as a full date. A workspace whose language the rules don't read accepts any."""
    locale = locale_of(cfg)
    return True if locale is None else day in explicit_dates(quote, locale)


def lead_days(cfg: Any, kind: str) -> int:
    return int(getattr(cfg.steward.dates.lead_days, kind))


def reminder_moment(cfg: Any, day: date, kind: str, now: datetime, view: Any = None) -> datetime | None:
    """When the reminder offer for a day is placed (`_reminder_moment`), moved to where a routine the person kept ends
    when it would land inside one (`view` is where the routines are read); None when that leaves it after the day."""
    from engine import routines
    from engine.today import zone

    moment = _reminder_moment(cfg, day, kind, now)
    if moment is None or view is None:
        return moment
    here = zone(cfg)
    clear = routines.clear_of(routines.kept(view), moment, here)
    return clear if clear.astimezone(here).date() <= day else None


def _reminder_moment(cfg: Any, day: date, kind: str, now: datetime) -> datetime | None:
    """When to offer to remind the person of a day: the morning their working hours start, `lead_days` before it (the
    working day before when that one is not a working day). When that moment has passed and the day is still ahead,
    the next working morning, up to the day itself. None for a day that is today or past, and for a setting that
    turns the offer off."""
    from engine.reminder_lines import rules
    from engine.today import zone

    if not cfg.steward.dates.suggest_reminders:
        return None
    here = zone(cfg)
    working = rules(cfg).working
    today = now.astimezone(here).date()
    if day <= today:
        return None

    def morning(on: date) -> datetime:
        return datetime.combine(on, working.start, here)

    start = day - timedelta(days=lead_days(cfg, kind))
    while start.weekday() not in working.days and start > today:
        start -= timedelta(days=1)
    moment = morning(start)
    if moment > now:
        return moment
    following = today + timedelta(days=1)
    while following.weekday() not in working.days and following < day:
        following += timedelta(days=1)
    return morning(following) if following <= day and morning(following) > now else None


def finished_projects(view: Any, today: date) -> set[str]:
    """The projects with a day on file, today or earlier, that they were published, launched or done. Only facts with a
    day, and the few that replace another, are opened."""
    finished = [
        f
        for f in view.marked("fact", "on")
        if f.data.get("on_kind") == "finished"
        and f.data.get("project")
        and date.fromisoformat(str(f.data["on"])) <= today
    ]
    if not finished:
        return set()
    replaced = {f.data["supersedes"] for f in view.marked("fact", "supersedes")}
    return {f.data["project"] for f in finished if f.id not in replaced}


def fact_reminder(
    cfg: Any, fact: dict[str, Any], fact_id: str, now: datetime, view: Any = None
) -> dict[str, Any] | None:
    """The `record.set` that proposes a reminder for a dated fact just made, as the op's own fields, or None when no
    reminder is offered (no day, a day that asks nothing of the person, the offer is off, the day has come, or the fact
    already has one)."""
    day, kind = fact.get("on"), fact.get("on_kind")
    if day is None or kind not in KINDS or fact.get("remind_at") or fact.get("on_asks") == NOTHING:
        return None
    moment = reminder_moment(cfg, day if isinstance(day, date) else date.fromisoformat(str(day)), kind, now, view)
    if moment is None:
        return None
    return {
        "op": "record.set",
        "kind": "fact",
        "id": fact_id,
        "field": "remind_at",
        "value": moment.isoformat(),
        "evidence": {"quote": fact["quote"]},
    }


def reminds(op: Mapping[str, Any]) -> bool:
    """Whether an op of a change sets a reminder: it is said with the thing the reminder is for."""
    return op.get("op") == "record.set" and op.get("field") == "remind_at" and bool(op.get("value"))


def labeled_day(cfg: Any, text: str, day: date, now: datetime) -> tuple[str, str] | None:
    """For a to-do due on `day`: the kind of day and the exact words of the input that label that same day, when the
    input states one in a labeled sentence (a renewal date, an expiry, a warranty end, a cancel-by day, a bill's due
    day) and is sure of it. None when no sentence labels that day, or it is stated with doubt."""
    from engine.today import zone

    locale = locale_of(cfg)
    if locale is None or not text.strip():
        return None
    for found in find_dates(text, now, zone(cfg), locale):
        kind = FROM_LABEL.get(found.kind)
        if kind and found.certain and found.date == day and found.evidence:
            return kind, found.evidence
    return None


def action_reminder(
    cfg: Any, text: str, action_id: str, due: date | None, remind_at: Any, now: datetime, view: Any = None
) -> dict[str, Any] | None:
    """The `record.set` that proposes a reminder for a to-do just made whose day an input labels, or None."""
    if due is None or remind_at:
        return None
    labeled = labeled_day(cfg, text, due, now)
    if labeled is None:
        return None
    kind, quote = labeled
    moment = reminder_moment(cfg, due, kind, now, view)
    if moment is None:
        return None
    return {
        "op": "record.set",
        "kind": "action",
        "id": action_id,
        "field": "remind_at",
        "value": moment.isoformat(),
        "evidence": {"quote": quote},
    }


def asks(group: list[Any]) -> str | None:
    """What the day of facts about one thing (oldest first) asks of the person: what the newest that says it says. None
    when none does."""
    return next((f.data["on_asks"] for f in reversed(group) if f.data.get("on_asks")), None)


def coming(reader: Any, cfg: Any, now: datetime) -> list[Any]:
    """The dated facts whose reminder has come, one for each thing (`coming_groups`), soonest first by their day."""
    return [group[0] for group in coming_groups(reader, cfg, now)]


def coming_groups(reader: Any, cfg: Any, now: datetime) -> list[list[Any]]:
    """The dated facts whose reminder has come: a `remind_at` that has passed while the day it is for has not, soonest
    first by their day. A fact a newer one replaced, one the person put away (`put_away`) and a day that asks nothing of
    them are left out. What two messages say of one thing is one group, its oldest fact first (`one_each`)."""
    from engine import routines
    from engine.today import zone

    here = zone(cfg)
    slots = routines.kept(reader)
    found = []
    for group in one_each(reader, cfg, _ahead(reader, now.astimezone(here).date())):
        reminders = [f.data["remind_at"] for f in group if f.data.get("remind_at")]
        if not reminders or asks(group) == NOTHING:
            continue
        # A reminder never reaches the person inside a routine they kept: it waits until the routine ends.
        if min(routines.clear_of(slots, datetime.fromisoformat(str(r)), here) for r in reminders) <= now:
            found.append(group)
    away = put_away(reader)
    kept = [g for g in found if not any(f.id in away for f in g)]
    return sorted(kept, key=lambda g: (str(g[0].data["on"]), g[0].id))


def _ahead(reader: Any, today: date) -> list[Any]:
    """The dated facts whose day is today or later and that no newer fact replaced."""
    from engine.facts import superseded_by

    return [
        f
        for f in reader.shared_having("fact", ("on",))
        if f.data.get("on") and date.fromisoformat(str(f.data["on"])) >= today and superseded_by(reader, f.id) is None
    ]


# ---- one thing, told twice -------------------------------------------------------------------------------------------


def one_each(view: Any, cfg: Any, facts: list[Any]) -> list[list[Any]]:
    """The facts, those about one thing together, oldest first in each group. Two facts are about one thing when they
    give the same day and the same kind of day, come from one message or one sender, and each says nothing the other's
    own words, quote or title doesn't; and when what is left of both messages names nothing different (another key,
    another order, another product). Anything less sure is two."""
    groups: list[list[Any]] = []
    said: dict[str, _Said] = {}
    for fact in sorted(facts, key=lambda f: (len(f.id), f.id)):
        mine = said.setdefault(fact.id, _said(view, cfg, fact))
        for group in groups:
            if all(_one_thing(fact, mine, other, said[other.id]) for other in group):
                group.append(fact)
                break
        else:
            groups.append([fact])
    return groups


@dataclass(frozen=True)
class _Said:
    """What a fact and its message say, without the day itself: the words of the fact, those with its quote and its
    message's title, the names and numbers among them, the source and the sender."""

    words: frozenset[str]
    around: frozenset[str]
    naming: frozenset[str]
    source: str | None
    sender: str | None


_WORD = re.compile(r"\w+(?:[.,:/@-]\w+)*")


def _said(view: Any, cfg: Any, fact: Any) -> _Said:
    from engine import filing
    from engine.language_words import language_words

    d = fact.data
    day = date.fromisoformat(str(d["on"]))
    small = {str(w).casefold() for w in language_words(cfg.language, "name_skip_words")}
    source = view.get("source", d["source"]) if d.get("source") else None
    title = str(source.data.get("title") or "") if source is not None else ""
    quote = str((d.get("evidence") or {}).get("quote") or "")

    def words(text: str) -> list[str]:
        return [w for w in _WORD.findall(text) if w.casefold() not in small and not _is_the_day(w, day)]

    own = words(str(d["text"]))
    around = [*own, *words(quote), *words(title)]
    return _Said(
        frozenset(w.casefold() for w in own),
        frozenset(w.casefold() for w in around),
        frozenset(w.casefold() for w in around if any(c.isdigit() for c in w) or w[:1].isupper()),
        d.get("source"),
        filing.sender_of(view, d),
    )


def _is_the_day(word: str, day: date) -> bool:
    """Whether a word only says the day itself: its month's name, or numbers that are all parts of the date."""
    if word.casefold() in {day.strftime("%B").casefold(), day.strftime("%b").casefold()}:
        return True
    parts = re.split(r"[.,:/-]", re.sub(r"(?<=\d)(st|nd|rd|th)$", "", word.casefold()))
    return all(p.isdigit() and int(p) in {day.year, day.year % 100, day.month, day.day} for p in parts)


def _one_thing(a: Any, said_a: _Said, b: Any, said_b: _Said) -> bool:
    if (str(a.data["on"]), a.data.get("on_kind")) != (str(b.data["on"]), b.data.get("on_kind")):
        return False
    one_message = said_a.source is not None and said_a.source == said_b.source
    if not one_message and (said_a.sender is None or said_a.sender != said_b.sender):
        return False
    if not said_a.words or not (said_a.words <= said_b.around and said_b.words <= said_a.around):
        return False
    return not (said_a.naming - said_b.around and said_b.naming - said_a.around)


# ---- what the person put away ----------------------------------------------------------------------------------------

#: What the person can say of a dated fact on Today that takes it away: it is done, or they don't need it.
DONE = "done"
NOT_NEEDED = "not_needed"


def put_away(view: Any) -> dict[str, str]:
    """The dated facts the person put away and hasn't taken back: each id to what they said (`DONE`, `NOT_NEEDED`)."""
    from engine.suggestions import TAKEN_BACK

    found: dict[str, str] = {}
    for signal in view.list("signal"):
        d = signal.data
        if d.get("note") in (None, TAKEN_BACK):
            continue
        if d["kind"] == NOT_NEEDED:
            found.update(dict.fromkeys(d.get("refs") or [], NOT_NEEDED))
        elif d["kind"] == "suggestion_dismissed" and '"date_reminder"' in d["note"]:
            said = json.loads(d["note"])
            if said.get("kind") == "date_reminder" and said.get("change") == DONE:
                found.update(dict.fromkeys(d.get("refs") or [], DONE))
    return found


def off(view: Any, cfg: Any, today: date) -> set[str]:
    """The dated facts nothing on Today or in the brief tells about now: those put away, those said to be shown later
    and not back yet, and the others about the same thing."""
    from engine import suggestions

    away = set(put_away(view))
    for key in suggestions.snoozed(view, today):
        kind, _, fact = key.partition(":")
        if kind == "date_reminder":
            away.add(fact)
    if not away:
        return away
    groups = one_each(view, cfg, _ahead(view, today))
    return away | {f.id for group in groups if any(x.id in away for x in group) for f in group}


def later_days(cfg: Any, day: date, today: date) -> list[dict[str, Any]]:
    """The days "Remind me later" offers for a day still ahead: the ones the person's snoozes offer that come before it,
    then the day itself. None on the day."""
    ahead = (day - today).days
    offered = sorted({n for n in cfg.steward.people.snooze_days if 0 < n < ahead} | ({ahead} if ahead > 0 else set()))
    return [{"days": n, "on": (today + timedelta(days=n)).isoformat()} for n in offered]


def put_fact_away(store: Any, cfg: Any, facts: list[str], how: str, now: datetime) -> str:
    """Record that the person is done with a dated fact, or doesn't need it: no line tells about it any more, and the
    fact stays on record. What they don't need is a correction the assistant learns from, for that sender and that kind
    of day (`engine.learn`); a thing that is done teaches nothing. Returns the signal, which `take_back` undoes."""
    from engine.learn import record

    view = store.read()
    first = view.get("fact", facts[0])
    made = view.ledger(kind="fact", record_id=facts[0])
    changeset = next((e["changeset"] for e in made if e.get("changeset")), None)
    change = view.get("changeset", changeset) if changeset else None
    if how == NOT_NEEDED:
        kind, note = NOT_NEEDED, not_needed_note(view, first)
    else:
        kind = "suggestion_dismissed"
        note = json.dumps({"kind": "date_reminder", "subject": f"date_reminder:{facts[0]}", "change": DONE})
    data = {
        "kind": kind,
        "refs": facts,
        "changeset": changeset if kind == NOT_NEEDED else None,
        "run": change.data.get("run") if change is not None and kind == NOT_NEEDED else None,
        "note": note,
        "at": now.astimezone(UTC).isoformat(),
    }
    with store.transaction() as tx:
        return record(tx, cfg, data, WriteContext(actor="pm", trust="trusted", op=f"date_reminder.{how}"), now)


def not_needed_note(view: Any, fact: Any) -> str:
    """The app's own words for what the person put away: the kind of day, who told of it, and what it said."""
    from engine import filing

    sender = filing.sender_name_of(view, fact.data)
    told = f" from {sender}" if sender else ""
    return f"Said they don't need this reminder ({fact.data.get('on_kind')}{told}): {fact.data['text']}"
