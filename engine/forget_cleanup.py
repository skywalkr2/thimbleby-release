"""Finishing a forget after the change is saved: the files nothing holds any more, the private evaluation cases and
the readable export with its history.

What is left to do is written down before the change is saved, so a crash, or a file another program holds, never
leaves the person's copies behind unnoticed: the next start, or the next forget request, carries on, and Today says so
while anything is left (design 5.2). It is kept for each forgotten person on their own, oldest first, so forgetting a
second person neither replaces nor clears what the first one left."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from engine.forget_reach import EvalChanges, Hashes, apply_evals, drop_gone, held_by
from engine.state_file import changing, write_whole

STATE_FILE = "forget-pending.json"
EXPORT = "export"
_NOTHING = Hashes(frozenset(), frozenset(), frozenset())


@dataclass(frozen=True)
class Pending:
    """What a forget has left. `person` is empty when only the copies opened from a forgotten file are left."""

    person: str
    before: Hashes
    evals: EvalChanges
    export: bool
    since: str
    left: tuple[str, ...]


def _path(ws: Any) -> Any:
    return ws.private_dir / STATE_FILE


def _without(before: Hashes, held: Hashes) -> Hashes:
    """What was held before and isn't any more: what a forget let go of. What is still held, a later forget's own among
    it, is never this one's to delete."""
    return Hashes(before.sources - held.sources, before.texts - held.texts, before.files - held.files)


def _as_data(pending: Pending) -> dict[str, Any]:
    return {
        "person": pending.person,
        "before": {
            "sources": sorted(pending.before.sources),
            "texts": sorted(pending.before.texts),
            "files": sorted(pending.before.files),
        },
        "remove": list(pending.evals.remove),
        "rewrite": pending.evals.rewrite,
        "export": pending.export,
        "since": pending.since,
        "left": list(pending.left),
    }


def _as_pending(data: Any) -> Pending | None:
    try:
        before = data["before"]
        return Pending(
            person=str(data["person"]),
            before=Hashes(frozenset(before["sources"]), frozenset(before["texts"]), frozenset(before["files"])),
            evals=EvalChanges(tuple(data.get("remove") or ()), dict(data.get("rewrite") or {})),
            export=bool(data.get("export", True)),
            since=str(data.get("since") or ""),
            left=tuple(data.get("left") or ()),
        )
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def _write(ws: Any, pending: list[Pending]) -> None:
    if not pending:
        _path(ws).unlink(missing_ok=True)
        return
    write_whole(_path(ws), json.dumps({"forgets": [_as_data(p) for p in pending]}) + "\n")


def _load(ws: Any) -> list[Pending]:
    """Every forget written down, oldest first. A file written before each person had their own entry holds one, by
    itself. A file that is there and can't be opened raises: writing over it would lose what it says is left."""
    try:
        data = json.loads(_path(ws).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except ValueError:
        return []
    found = data.get("forgets") if isinstance(data, dict) and "forgets" in data else [data]
    return [p for p in map(_as_pending, found if isinstance(found, list) else []) if p is not None]


def read(ws: Any) -> list[Pending]:
    """What is left of each forget, oldest first; empty when nothing is."""
    try:
        return _load(ws)
    except OSError:
        return []


@contextmanager
def one_at_a_time(ws: Any) -> Iterator[None]:
    """Hold this while a person is forgotten, from writing down what is left to finishing it: a clean-up running at the
    same moment would take a forget that isn't saved yet for one that never was, and clear it."""
    with changing(_path(ws)):
        yield


def evals_as_left(ws: Any) -> EvalChanges:
    """What the forgets written down still have to do to the private evaluation cases. The next forget plans its own
    from the files as these will leave them, not from what a locked file still says."""
    remove: set[str] = set()
    rewrite: dict[str, str] = {}
    for pending in read(ws):
        remove |= set(pending.evals.remove)
        rewrite |= pending.evals.rewrite
    return EvalChanges(tuple(sorted(remove)), {name: text for name, text in rewrite.items() if name not in remove})


def note(ws: Any, person: str, before: Hashes, evals: EvalChanges, *, now: datetime | None = None) -> None:
    """Write down what forgetting `person` leaves to do once the change is saved. Called before it is saved. What
    forgetting anyone else left stays."""
    stamp = (now or datetime.now(UTC)).isoformat()
    with one_at_a_time(ws):
        others = [replace(p, before=_without(p.before, before)) for p in _load(ws) if p.person != person]
        _write(ws, [*others, Pending(person, before, evals, True, stamp, ())])


def drop(ws: Any, person: str) -> None:
    """Forget what was written down for `person` (the change was not saved). Anyone else's stays."""
    with one_at_a_time(ws):
        _write(ws, [p for p in _load(ws) if p.person != person])


def _latest_text(forgets: list[Pending]) -> list[Pending]:
    """The forgets with one text for each shared evaluation file. Each was planned as a whole file, the later one from
    the earlier one's text, so the last is the one without any of them: an earlier text written after it would bring
    the later person back, and so would any text for a file a later forget removes."""
    texts: dict[str, str] = {}
    gone: set[str] = set()
    for pending in forgets:
        texts |= pending.evals.rewrite
        gone |= set(pending.evals.remove)
    return [
        replace(p, evals=EvalChanges(p.evals.remove, {n: texts[n] for n in p.evals.rewrite if n not in gone}))
        for p in forgets
    ]


def _opened_left(ws: Any, view: Any) -> list[str]:
    """Delete the copies opened from forgotten files; the paths of those a program still has open."""
    from engine.kept_files import clear_forgotten

    left = clear_forgotten(ws.private_dir, view)
    return [(p.relative_to(ws.root) if p.is_relative_to(ws.root) else p).as_posix() for p in left]


def finish(ws: Any, store: Any, *, now: datetime | None = None) -> list[str]:
    """Carry out what each forget left to do, oldest first. A file another program holds is skipped and the rest go on;
    what is still left stays written down for its person with its paths, relative to the workspace, and is returned.
    Nothing is left of a forget whose change was never saved (the person is not forgotten). The copies opened from
    forgotten files are found from the files' own records, so they go whether or not anything was written down; those a
    program still has open are kept as an entry of their own, with no person."""
    from engine.extract import health
    from engine.redactions import rebuild_export
    from engine.storage.export import export_lock

    with one_at_a_time(ws):
        written = read(ws)
        view = store.read()
        opened = _opened_left(ws, view)
        if not written and not opened:
            return []

        def saved(person: str) -> bool:
            record = view.get("person", person, include_deleted=True)
            return record is not None and bool(record.data.get("forgotten_on"))

        since = next((p.since for p in written if not p.person), "") or (now or datetime.now(UTC)).isoformat()
        after = [Pending("", _NOTHING, EvalChanges((), {}), False, since, tuple(opened))] if opened else []
        people = [p for p in written if p.person and saved(p.person)]
        if people:
            health.forget_names(ws)
        held = held_by(view) if people else _NOTHING
        for pending in _latest_text(people):
            gone = _without(pending.before, held)
            left = drop_gone(ws.root, gone, held)
            evals = apply_evals(ws.root, pending.evals)
            after.append(replace(pending, before=gone, evals=evals, left=(*left, *evals.remove, *evals.rewrite)))
        if any(p.export for p in after):
            try:
                with export_lock:
                    rebuild_export(ws, store)
                after = [replace(p, export=False) for p in after]
            except Exception:  # noqa: BLE001 - an export that can't be written is reported, never lost
                after = [replace(p, left=(*p.left, EXPORT)) if p.export else p for p in after]
        after = [p for p in after if p.left]
        _write(ws, after)
        return [name for p in after for name in p.left]


def unfinished(ws: Any) -> list[Pending]:
    """The forgets with something left after a finish that couldn't do everything, for Today: one for each person.
    One still running (nothing tried yet) isn't among them."""
    return [p for p in read(ws) if p.left]
