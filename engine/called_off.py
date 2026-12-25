"""A called-off calendar entry is held, not done (design 6.33, "Called off is held, not done").

An entry that is called off (the calendar's own cancellation, or the person's own Call off) keeps its place and waits
for a new date. The to-dos tied to it (`due_event`) are put on hold by the same change and come back, with the
entry's new date, in the change that moves it. When the person drops the entry (with a reason, never counted as done
or as missed) one line asks what to do with the to-dos still held for it: keep them, with no date, or drop them with the
entry's reason. The core only moves its own records and never writes the person's calendar.

`sync` is what the applier calls inside the change that edits an entry, so one change, one Undo.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from engine import series, sides
from engine.local_day import day_of, zone_of
from engine.storage import StoreError, WriteContext

WAITING_KEY = "entry.called_off.waiting"
_WRITER = WriteContext(actor="pm", trust="trusted", op="record.edit")


def waiting_text(cfg: Any, title: str) -> str:
    """What a to-do waits for while the entry it is tied to is called off."""
    return sides.word(cfg, WAITING_KEY).format(title=" ".join(title.split()))


def is_held(data: dict[str, Any]) -> bool:
    """Whether an entry is called off and waits for a new date: not dropped, and not a reminder or a delivery."""
    return (
        bool(data.get("cancelled"))
        and not data.get("dropped")
        and not data.get("reminder")
        and not data.get("delivery")
    )


def own_day(data: dict[str, Any], changes: dict[str, Any], by_person: bool) -> dict[str, Any]:
    """What giving a to-do a day of its own does besides the day, for every op that sets one: it no longer hangs on the
    calendar entry it was due at, so the entry moving never writes over the day; the day is marked as the person's when
    it is theirs; the words the old day was read from go, unless new ones came with it; and a hold that entry made ends
    (`off_the_entry`). `data` is the to-do as it is and `changes` what the op writes."""
    own = {"due_words": None, **changes, "due_event": None, "due_by_person": bool(changes.get("due")) and by_person}
    return off_the_entry(data, own)


def off_the_entry(data: dict[str, Any], changes: dict[str, Any]) -> dict[str, Any]:
    """`changes` with the hold a called-off entry made ended, when they take the to-do off that entry: only the entry it
    hangs on can end that hold, so it would otherwise stand for good. A hold made for any other reason stays."""
    entry = (data.get("on_hold") or {}).get("entry")
    if not entry or "on_hold" in changes or changes.get("due_event", entry) == entry:
        return changes
    return {**changes, "on_hold": None}


def sync(tx: Any, event_id: str, w: WriteContext, cfg: Any = None) -> list[str]:
    """Bring the to-dos tied to an entry in step with what happened to it: called off, they are put on hold; with a new
    date (called off no more), the holds this entry made end. A to-do the person held for another reason is never
    touched. What is open for a meeting of a series that is off goes to the series' next one
    (`engine.series.move_on`). Returns the to-dos changed."""
    entry = tx.get("event", event_id)
    if entry is None:
        return []
    held = is_held(entry.data)
    dropped = bool(entry.data.get("dropped"))
    here = zone_of(cfg)
    since = day_of(tx._clock(), here)
    changed = []
    if held:
        _tie_siblings(tx, entry, w, cfg)
    for action in tx.find("action", {"due_event": event_id}):
        data = action.data
        if data["status"] != "open":
            continue
        hold = data.get("on_hold")
        if held and not hold:
            put = {"waiting_for": waiting_text(cfg, entry.data["title"]), "since": since.isoformat(), "entry": event_id}
            tx.update("action", action.id, {"on_hold": put}, w, read_version=action.version)
            changed.append(action.id)
        elif not held and not dropped and hold and hold.get("entry") == event_id:
            tx.update("action", action.id, {"on_hold": None}, w, read_version=action.version)
            changed.append(action.id)
    moved = series.move_on(tx, entry, since, here, w)
    return [*changed, *(item for kind, item in moved if kind == "action" and item not in changed)]


def _tie_siblings(tx: Any, entry: Any, w: WriteContext, cfg: Any) -> None:
    """When an entry is called off, the other open to-dos made from the same notes as one tied to it are checked for a
    tie: one whose due words follow this entry outright is tied to it now, so it is held with the rest and doesn't go
    overdue. A to-do whose words don't follow it is left alone."""
    from engine.entry_ties import follows

    tied = tx.find("action", {"due_event": entry.id})
    sources = {a.data.get("source") for a in tied if a.data["status"] == "open" and a.data.get("source")}
    if not sources:
        return
    for action in tx.list("action"):
        d = action.data
        if d["status"] != "open" or d.get("due_event") or d.get("source") not in sources:
            continue
        if follows(cfg, d.get("due_words"), entry):
            tx.update(
                "action",
                action.id,
                {"due_event": entry.id, "due_check": False, "proposed_event": None},
                w,
                read_version=action.version,
            )


def held_entries(view: Any, today: date, here: Any) -> list[Any]:
    """The called-off entries that wait for a new date, soonest first: one that hasn't passed, or one whose day has
    passed while a to-do is still held for it (that hold has no end of its own, so the question stays)."""
    found = [
        e
        for e in view.list("event")
        if is_held(e.data) and (day_of(e.data["start"], here) >= today or held_todos(view, e.id))
    ]
    return sorted(found, key=lambda e: (str(e.data["start"]), e.id))


def held_todos(view: Any, entry_id: str) -> list[Any]:
    """The open to-dos on hold because this entry was called off."""
    return [
        a
        for a in view.find("action", {"due_event": entry_id})
        if a.data["status"] == "open" and (a.data.get("on_hold") or {}).get("entry") == entry_id
    ]


def asking_about_todos(view: Any) -> list[Any]:
    """The dropped entries that still have to-dos held for them: one line asks what to do with them."""
    return sorted(
        (e for e in view.list("event") if e.data.get("dropped") and held_todos(view, e.id)), key=lambda e: e.id
    )


def _entry(store: Any, entry_id: str) -> Any:
    found = store.read().get("event", entry_id)
    if found is None:
        raise StoreError("There is no such calendar entry.")
    return found


def _edit(entry: Any, fields: dict[str, Any]) -> dict[str, Any]:
    return {
        "op": "record.edit",
        "record": {"kind": "event", "id": entry.id},
        "fields": fields,
        "read_version": entry.version,
    }


def call_off(store: Any, cfg: Any, entry_id: str) -> str:
    """The person calls an entry off: it is held, with its tied to-dos. Returns the changeset's id (Undo takes it)."""
    from engine.applier import apply_as_person

    entry = _entry(store, entry_id)
    if entry.data.get("cancelled"):
        raise StoreError("That entry is called off already.")
    return apply_as_person(store, cfg, [_edit(entry, {"cancelled": True})], f"Called off {entry.data['title']}")


def new_date(store: Any, cfg: Any, entry_id: str, start: str, end: str | None = None) -> str:
    """The person gives a called-off entry a new date: it is on again, its tied to-dos come off hold and follow the new
    day, all in one change."""
    from engine.applier import apply_as_person

    entry = _entry(store, entry_id)
    if not is_held(entry.data):
        raise StoreError("That entry isn't waiting for a new date.")
    fields: dict[str, Any] = {"cancelled": False, "start": start, "end": end}
    return apply_as_person(
        store, cfg, [_edit(entry, fields)], f"Gave {entry.data['title']} a new date", note=f"New date {start}"
    )


def drop(store: Any, cfg: Any, entry_id: str, reason: str) -> str:
    """The person drops a called-off entry with a reason in their words. It is closed, never counted as done or missed;
    the to-dos held for it are asked about once."""
    from engine.applier import apply_as_person

    entry = _entry(store, entry_id)
    why = " ".join((reason or "").split())
    if not why:
        raise StoreError("Say why it is dropped.")
    if not entry.data.get("cancelled"):
        raise StoreError("Only an entry that is called off can be dropped.")
    if entry.data.get("dropped"):
        raise StoreError("That entry is dropped already.")
    return apply_as_person(
        store, cfg, [_edit(entry, {"dropped": why[:500]})], f"Dropped {entry.data['title']}", note=why
    )


def keep_todos(store: Any, cfg: Any, entry_id: str) -> str:
    """Keep the to-dos held for a dropped entry: they come off hold and lose the entry's date, one change."""
    from engine.applier import apply_as_person

    entry = _entry(store, entry_id)
    view = store.read()
    todos = held_todos(view, entry_id)
    if not todos:
        raise StoreError("Nothing is held for that entry.")
    ops = [
        {
            "op": "record.edit",
            "record": {"kind": "action", "id": a.id},
            "fields": {"on_hold": None, "due_event": None, "due": None, "due_words": None, "due_check": False},
            "read_version": a.version,
        }
        for a in todos
    ]
    return apply_as_person(store, cfg, ops, f"Kept the to-dos of {entry.data['title']}")


def drop_todos(store: Any, cfg: Any, entry_id: str) -> str:
    """Drop the to-dos held for a dropped entry, with the entry's reason, one change."""
    from engine.applier import apply_as_person

    entry = _entry(store, entry_id)
    todos = held_todos(store.read(), entry_id)
    if not todos:
        raise StoreError("Nothing is held for that entry.")
    reason = str(entry.data.get("dropped") or "called off")
    ops = [{"op": "action.drop", "id": a.id, "reason": reason, "evidence": {"quote": reason}} for a in todos]
    return apply_as_person(store, cfg, ops, f"Dropped the to-dos of {entry.data['title']}", note=reason)
