"""Whether two calendar entries that look like one appointment are one, asked of the person (design 6.32, 7.7).

An entry made from a saved input (a booking mail, say) at the same moment as a calendar event, with nearly the same
title and nothing of its own that they share, is only a candidate pair: a rule narrows what the person looks at and
never merges on a near match. Today asks "Are these the same?"; until the person answers, the pair never counts as
a clash. "Same" links the entry to the event (`same_as` on the entry, the person's own change with Undo), so the two
are one entry on the schedule and in the clash rules, and the entry's source stays on it. "Different" records that
this pair is two entries, so it may clash, and `engine.suggestions.take_back` undoes it. An entry the person typed, or
one that shares an id or an input with the event (`engine.same_entry`), is never a candidate.

An entry the assistant would make from a calendar event's own text, at that event's own time and under its name, is that
event and never a second entry (`without_copies`); one already kept is listed as the event (`is_copy`)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any, NamedTuple

from engine import sides
from engine.day_calendar import Timed, timed
from engine.records import entry_time
from engine.same_entry import normalized, same_start, shares_identity
from engine.storage import StoreError
from engine.today import event_dates, zone

KIND = "same"


class Pair(NamedTuple):
    """An entry made from an input and the calendar event it looks like."""

    own: Timed
    other: Timed


def entry_id(entry: Timed) -> str:
    """The id of an entry among the others on a day: its item and when it starts (`engine.day_clashes.entry_id`)."""
    return f"{entry.item.snapshot}#{entry.item.start}"


def subject(own: Timed, other: Timed) -> str:
    return f"same:{own.item.snapshot}:{entry_id(other)}"


def declined(view: Any) -> set[str]:
    """The pairs the person said are different and hasn't taken back, as `subject` names them."""
    found: set[str] = set()
    for signal in view.list("signal"):
        note = signal.data.get("note")
        if signal.data["kind"] != "suggestion_dismissed" or note in (None, "taken back"):
            continue
        try:
            said = json.loads(note)
        except ValueError:
            continue
        if isinstance(said, dict) and said.get("kind") == KIND:
            found.add(str(said["subject"]))
    return found


def near_title(a: str | None, b: str | None, percent: int) -> bool:
    """Whether two titles are nearly the same: one holds the other, or they share at least `percent` of the words of the
    longer one (case, spacing and punctuation set aside)."""
    first, second = normalized(a), normalized(b)
    if not first or not second:
        return False
    if f" {first} " in f" {second} " or f" {second} " in f" {first} ":
        return True
    one, two = set(first.split()), set(second.split())
    return len(one & two) * 100 >= percent * max(len(one), len(two))


def _named_alike(title: str | None, event: str | None, whole_day: bool, percent: int) -> bool:
    """Whether an entry's title only names the event it was read from. At one moment, nearly the same title is enough
    (`near_title`). On a day with no time it isn't, since the check-in stands on the day the trip begins: there the
    entry's title may add no word of its own (three letters or more, or a number) to the event's."""
    if not whole_day:
        return near_title(title, event, percent)
    words, there = set(normalized(title).split()), set(normalized(event).split())
    return bool(words & there) and not any(len(w) >= 3 or w.isdigit() for w in words - there)


def _read_from(view: Any, source_id: str | None) -> tuple[str, str] | None:
    """The watched item a saved input holds the text of, as its source and its key there; none for any other input."""
    saved = view.get("source", source_id) if source_id else None
    watched = (saved.data.get("watched") or {}) if saved is not None else {}
    return (watched["source"], watched["key"]) if watched.get("source") and watched.get("key") else None


def _events(view: Any, found: tuple[str, str]) -> list[Any]:
    """The calendar events a saved input holds the text of: its own, or for what was missed while the app was off, which
    comes as one input (`watch._hand_in_burst`), those of that calendar."""
    source, key = found
    where = {"source": source} if key.startswith("burst:") else {"source": source, "key": key}
    return [snap for snap in view.find("snapshot", where) if snap.data.get("event")]


def is_copy(view: Any, title: str | None, source_id: str | None, event: Any, percent: int) -> bool:
    """Whether an entry made from a saved input is only a copy of a calendar event (its item in the agenda) that starts
    at the same moment: the input is that very event's own text, and the two are named alike."""
    found = _read_from(view, source_id)
    if found is None:
        return False
    snapshot = view.get("snapshot", event.snapshot)
    return (
        snapshot is not None
        and snapshot.data["source"] == found[0]
        and (snapshot.data["key"] == found[1] or found[1].startswith("burst:"))
        and _named_alike(title, event.title, event.all_day, percent)
    )


def copied_before(view: Any, title: str | None, source_id: str | None, start: str, cfg: Any) -> str | None:
    """The calendar event (its snapshot) an entry was a copy of before that event moved: the entry was made from its
    text, is named like it and stands where it stood then. None for any other entry."""
    found = _read_from(view, source_id)
    if found is None:
        return None
    here, percent = zone(cfg), cfg.steward.clashes.same_words_percent
    whole_day = not isinstance(entry_time(start), datetime)
    for snap in _events(view, found):
        if not _named_alike(title, snap.data["title"], whole_day, percent):
            continue
        for row in view.ledger(kind="snapshot", record_id=snap.id, fields=("event",)):
            before = row["before"]
            if before and any(
                same_start(start, date["start"], here) for date in event_dates(before, snap.data["title"], "")
            ):
                return snap.id
    return None


def without_copies(changeset: Any, cfg: Any, view: Any, source_id: str | None) -> Any:
    """The changeset without an `event.add` that only repeats the calendar event it was read from: the event is on the
    schedule already, and a copy would stay behind when it moves. An entry for another moment in the event's notes, or
    for something else on an all-day event's first day, is kept, and so is every step when a later one names a record an
    earlier step makes. One that gives a place the event has none of is kept too: it is listed as the event, which then
    says the place (`today._one_entry_when_same`). When nothing else is left, the summary says so."""
    found = _read_from(view, source_id)
    if found is None or not any(getattr(op, "op", None) == "event.add" for op in changeset.ops):
        return changeset
    dates = [
        (date, snap.data["event"].get("where"))
        for snap in _events(view, found)
        if not snap.data.get("gone")
        for date in event_dates(snap.data["event"], snap.data["title"], snap.data["key"])
    ]
    here, percent = zone(cfg), cfg.steward.clashes.same_words_percent

    def copy(op: Any) -> bool:
        if getattr(op, "op", None) != "event.add" or op.delivery is not None or not isinstance(op.start, str):
            return False
        return any(
            same_start(op.start, d["start"], here)
            and _named_alike(op.title, d["title"], not isinstance(entry_time(op.start), datetime), percent)
            and (where or not op.where)
            for d, where in dates
        )

    ops = [op for op in changeset.ops if not copy(op)]
    if len(ops) == len(changeset.ops) or any("$new:" in op.model_dump_json() for op in ops):
        return changeset
    left = {"ops": ops} if ops else {"ops": ops, "summary": sides.word(cfg, "read.on_calendar_already")}
    return changeset.model_copy(update=left)


def linked(view: Any, first: Timed, second: Timed) -> bool:
    """Whether the person said these two are one appointment."""
    for own, other in ((first, second), (second, first)):
        if own.item.own and own.item.same_as and own.item.same_as == entry_id(other) and not other.item.own:
            return True
    return False


def candidates(view: Any, cfg: Any, entries: list[Timed], refused: set[str] | None = None) -> list[Pair]:
    """Every pair still to ask about among `entries`, earliest first: an entry made from an input (not the person's
    own typing, not a window, not already linked) and a calendar event at the same moment with nearly its title, that
    share no id or input and are on no sides that differ, and the person hasn't said are different."""
    from engine.day_clashes import held_of

    refused = declined(view) if refused is None else refused
    percent = cfg.steward.clashes.same_words_percent
    made = []
    for entry in entries:
        item = entry.item
        if not item.own or item.window or item.same_as or not item.source:
            continue
        record = view.get("event", item.snapshot)
        if record is None or record.data.get("key"):
            continue
        made.append(entry)
    found: list[Pair] = []
    for own in made:
        for other in entries:
            if other.item.own or other.start != own.start or not near_title(own.item.title, other.item.title, percent):
                continue
            if subject(own, other) in refused:
                continue
            if shares_identity(held_of(view, cfg, own), held_of(view, cfg, other)):
                continue  # already one appointment by what they share, never a question
            found.append(Pair(own, other))
            break  # one question for each entry
    return sorted(found, key=lambda p: (p.own.start, p.own.item.snapshot))


def asked(pairs: list[Pair]) -> set[frozenset[str]]:
    """The two entries of each pair, as ids, so a clash between them is left out until the person answers."""
    return {frozenset({entry_id(p.own), entry_id(p.other)}) for p in pairs}


def proposals(store: Any, cfg: Any, now: datetime) -> list[Pair]:
    """The pairs to ask about from today through the configured days ahead whose later entry hasn't ended."""
    today = now.astimezone(zone(cfg)).date()
    last = today + timedelta(days=cfg.steward.clashes.days_ahead)
    entries = [t for t in timed(store, cfg, now, through=last, start=today) if not t.tentative and t.end > now]
    return candidates(store.read(), cfg, entries)


def _pair_of(store: Any, cfg: Any, own_id: str, now: datetime) -> Pair:
    for pair in proposals(store, cfg, now):
        if pair.own.item.snapshot == own_id:
            return pair
    raise StoreError("There is nothing to say is the same as that entry now.")


def confirm(store: Any, cfg: Any, own_id: str, now: datetime | None = None) -> str:
    """Say the entry is the same appointment as the event it was asked about, as the person's own change: they are one
    entry from now on, keeping both sources. Returns the changeset's id, which Undo takes. Raises `StoreError` saying
    why when there is nothing to ask."""
    from engine.applier import apply_as_person

    pair = _pair_of(store, cfg, own_id, now or datetime.now(UTC))
    record = store.read().get("event", own_id)
    op = {
        "op": "record.edit",
        "record": {"kind": "event", "id": own_id},
        "fields": {"same_as": entry_id(pair.other)},
        "read_version": record.version,
    }
    return apply_as_person(
        store, cfg, [op], f"Made {record.data['title']} one entry with the calendar's", note=str(record.data["title"])
    )


def decline(store: Any, cfg: Any, own_id: str, now: datetime | None = None) -> str:
    """Record that the entry and the event it was asked about are different: both stay, and they may clash. Returns the
    signal's id, which `engine.suggestions.take_back` undoes. Raises `StoreError` when there is nothing to ask."""
    from engine.dispatcher import signal

    now = now or datetime.now(UTC)
    pair = _pair_of(store, cfg, own_id, now)
    note = json.dumps({"kind": KIND, "subject": subject(pair.own, pair.other), "change": ""})
    return signal(store, "suggestion_dismissed", [own_id], note=note, now=now)
