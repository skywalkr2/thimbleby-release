"""Tying a to-do to the calendar entry it is due at (design 6.32).

A plain entry whose title and an open to-do's words contain one another, on the to-do's day, only makes a proposal
(`proposed_event` on the to-do, written by `engine.entry_rules.link`): word overlap narrows what the person looks at
and decides nothing. The person's yes ("Tie it") makes the tie, the to-do's `due_event`, as their own change with Undo;
"Not this" records that the pair is not the one, so it is never proposed again. Only a tie moves the to-do's date when
the entry moves, or tells it the entry was called off (`engine.applier.follow_event`, `engine.source_entries`). A to-do
the assistant makes at an entry by its own op is tied from the start. When due words follow one calendar entry still
ahead ("after Thursday's meeting", `followed`) the applier points the assistant at the entry, which ties it or not; when
that entry is called off, the other open to-dos from the same notes whose words follow it are tied and held with it
(`engine.called_off.sync`). The assistant can tie one itself with `action.tie` (the applier uses `tied_fields`), as a
run that sees the proposal or the words that show it."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from engine.applier import apply_as_person
from engine.due_phrases import after_marker, named_entry, names_title
from engine.language_words import language_words
from engine.local_day import day_text, zone_of
from engine.storage import StoreError

KIND = "tie"
TAKEN_BACK = "taken back"


def subject(action_id: str, event_id: str) -> str:
    return f"tie:{action_id}:{event_id}"


def declined(view: Any) -> set[str]:
    """The pairs the person said are not the one and hasn't taken back, as `subject` names them."""
    found: set[str] = set()
    for signal in view.list("signal"):
        note = signal.data.get("note")
        if signal.data["kind"] != "suggestion_dismissed" or note in (None, TAKEN_BACK):
            continue
        try:
            said = json.loads(note)
        except ValueError:
            continue
        if isinstance(said, dict) and said.get("kind") == KIND:
            found.add(str(said["subject"]))
    return found


def pending(view: Any, action: Any, refused: set[str] | None = None, here: Any = None) -> Any | None:
    """The calendar entry a to-do is proposed to be tied to, or None: the proposal stands while the to-do is open and
    untied, the entry is kept, not called off and on the to-do's day, and the person hasn't said it isn't this one."""
    d = action.data
    entry_id = d.get("proposed_event")
    if not entry_id or d.get("status") != "open" or d.get("due_event"):
        return None
    entry = view.get("event", entry_id)
    if (
        entry is None
        or entry.data.get("cancelled")
        or day_text(entry.data["start"], here or UTC) != str(d.get("due") or "")
    ):
        return None
    refused = declined(view) if refused is None else refused
    return None if subject(action.id, entry_id) in refused else entry


def proposals(view: Any, here: Any = None) -> list[tuple[Any, Any]]:
    """Every open proposal, as (to-do, entry), the earliest day first."""
    refused = declined(view)
    found = [
        (a, e)
        for a in view.shared_having("action", ("proposed_event",))
        if (e := pending(view, a, refused, here)) is not None
    ]
    return sorted(found, key=lambda pair: (str(pair[1].data["start"]), pair[0].id))


def view_of(view: Any, action: Any, here: Any = None) -> dict[str, Any] | None:
    """The proposal as the to-do's page shows it: the entry, its title and its day; None when there is none."""
    entry = pending(view, action, None, here)
    if entry is None:
        return None
    return {"entry": entry.id, "title": entry.data["title"], "day": day_text(entry.data["start"], here or UTC)}


def _step_words(cfg: Any, words: str | None) -> str | None:
    """The words after the first of the language's condition markers that point at a step ("after", "before", "once":
    the hold and before words), or None when the due words have none."""
    from engine.config.schema import LanguageFile

    settings = cfg.language if cfg is not None else LanguageFile()
    markers = [*language_words(settings, "due_hold_words"), *language_words(settings, "due_before_words")]
    return after_marker(" ".join((words or "").split()), markers)


def followed(view: Any, cfg: Any, words: str | None, today: str, sides: frozenset[str] | None = None) -> Any | None:
    """The one calendar entry still ahead that a to-do's due words follow ("after Thursday's meeting", "before the print
    sync"), or None when they name none or several. A rule on the words (whole title, in order), so a to-do made from
    notes is tied to the step it follows when it is made, not found out when that step is called off. With the to-do's
    `sides`, an entry on a known side other than theirs is never the step."""
    from engine.provenance import kept_to

    named = _step_words(cfg, words)
    if not named:
        return None
    return named_entry(view.list("event"), named, today, zone_of(cfg), kept_to(view, cfg, sides, "event"))


def follows(cfg: Any, words: str | None, entry: Any) -> bool:
    """Whether a to-do's due words follow this entry, called off or not."""
    named = _step_words(cfg, words)
    return bool(named) and names_title(named, str(entry.data["title"]))


def tied_fields(entry: Any, here: Any = None) -> dict[str, Any]:
    """What tying a to-do to an entry sets, for the person's tie and the assistant's `action.tie` alike: the entry it is
    due at, its day as the to-do's date (no longer a date to check) and no proposal left."""
    return {
        "due_event": entry.id,
        "due": day_text(entry.data["start"], here or UTC),
        "due_check": False,
        "proposed_event": None,
    }


def tie(store: Any, cfg: Any, action_id: str) -> str:
    """Tie the to-do to the entry proposed for it, as the person's own change: its `due_event` set and its date the
    entry's. Returns the changeset's id, which Undo takes. Raises `StoreError` saying why when nothing is proposed."""
    view = store.read()
    action = view.get("action", action_id)
    entry = pending(view, action, None, zone_of(cfg)) if action is not None else None
    if action is None or entry is None:
        raise StoreError("There is no calendar entry proposed for that to-do now.")
    op = {
        "op": "record.edit",
        "record": {"kind": "action", "id": action_id},
        "fields": tied_fields(entry, zone_of(cfg)),
        "read_version": action.version,
    }
    return apply_as_person(store, cfg, [op], f"Tied a to-do to {entry.data['title']}", note=str(action.data["text"]))


def decline(store: Any, cfg: Any, action_id: str, now: datetime | None = None) -> str:
    """Record that the entry proposed for the to-do is not its one: it is never proposed for it again. Returns the
    signal's id, which `engine.suggestions.take_back` undoes. Raises `StoreError` when nothing is proposed."""
    from engine.dispatcher import signal

    view = store.read()
    action = view.get("action", action_id)
    entry = pending(view, action) if action is not None else None
    if action is None or entry is None:
        raise StoreError("There is no calendar entry proposed for that to-do now.")
    note = json.dumps({"kind": KIND, "subject": subject(action_id, entry.id), "change": ""})
    return signal(store, "suggestion_dismissed", [action_id, entry.id], note=note, now=now or datetime.now(UTC))
