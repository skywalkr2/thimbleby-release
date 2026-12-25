"""What the assistant learned from one correction, as the correction's own card shows it (design 7.18).

Plain functions over a read of the records, with no AI. A correction's card shows one line: the learning is still
being worked on, what was learned is in use, or the run found nothing to learn from a to-do. The
signal links a correction to the changeset it corrects and to the entry learned from it; this module follows those
links, so the screens never have to.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from engine import knowledge, learn
from engine.records import REGISTRY
from engine.storage.store import id_number

#: The states of the learning request that mean the assistant is still working on a correction.
PENDING_STATES = ("queued", "running", "needs_you")
#: The kinds of record an entry the assistant said it applied can be.
APPLIED_KINDS: tuple[str, ...] = (*knowledge.KINDS, "rule", "fact")

LEARNING, LEARNED, NOTHING = "learning", "learned", "nothing"


@dataclass(frozen=True)
class Line:
    """The learning of one correction: its `signal`, what state it is in, the waiting request's words while it is
    being learned, and the entry once there is one."""

    signal: str
    state: str
    waiting: str | None = None
    entry: Any | None = None
    kind: str | None = None


def _pending(view: Any) -> dict[str, Any]:
    """The learning requests still being worked on, by the signal each learns from."""
    # Every pending state is an unfinished one, and a learning request is of one of a few task kinds, so the ones to
    # read are found by their state and task, not by reading every request.
    requests = [
        request
        for state in PENDING_STATES
        for task in learn.LEARNING_TASKS
        for request in view.find("request", {"state": state, "task": task})
    ]
    found: dict[str, Any] = {}
    for request in sorted(requests, key=lambda r: (id_number(r.id) or 0, r.id)):
        signal_id = learn.signal_of(request.data)
        if signal_id and not request.data.get("dismissed"):
            found[signal_id] = request
    return found


def _candidates(view: Any, kind: str) -> list[tuple[str, str]]:
    """The entries of a kind that were learned from a correction and are in use, each with the correction it came
    from, in id order. Read in the database: the entries with no correction, most of them, are never parsed."""
    fields = ("evidence", "status", "origin", "activated")
    with_signal = "signal" in REGISTRY[kind].model_fields
    found = []
    for row in view.project(kind, (*fields, "signal") if with_signal else fields):
        entry_id, evidence, status, origin, activated = row[:5]
        signal_id = (evidence or {}).get("signal") or (row[5] if with_signal else None)
        if signal_id is None:
            continue
        if status == "active" and (origin == "person" or activated == "correction"):
            found.append((entry_id, signal_id))
    return found


def lines(view: Any) -> list[Line]:
    """One line for each correction the assistant is learning from or has learned from. Corrections with nothing to
    show, learned from with nothing to propose, have no line."""
    out: dict[str, Line] = {}
    for kind in knowledge.KINDS:
        found = [(i, s) for i, s in _candidates(view, kind) if view.get("signal", s) is not None]
        entries = view.get_many(kind, [i for i, _ in found])
        for entry_id, signal_id in found:
            stored = entries.get(entry_id)
            if stored is not None:
                out[signal_id] = Line(signal_id, LEARNED, entry=stored, kind=kind)
    for signal_id, request in _pending(view).items():
        if signal_id not in out and view.get("signal", signal_id) is not None:
            out[signal_id] = Line(signal_id, LEARNING, waiting=request.data.get("waiting"))
    for signal in view.shared_list("signal"):
        if signal.id not in out and _taught_nothing(view, signal.data):
            out[signal.id] = Line(signal.id, NOTHING)
    return sorted(out.values(), key=lambda line: _number(line.signal))


def _taught_nothing(view: Any, signal: dict[str, Any]) -> bool:
    """Whether the learning run for a correction of a to-do ended with nothing proposed and the to-do has not changed
    since: its row says nothing could be learned from it."""
    at = signal.get("nothing_learned_at")
    refs = signal.get("refs") or []
    if at is None or not refs or learn.kind_of_id(REGISTRY, refs[0]) != "action":
        return False
    about = view.get("action", refs[0])
    return about is not None and about.version == at


def _number(record_id: str) -> int:
    tail = record_id.rpartition("-")[2]
    return int(tail) if tail.isdigit() else 0


def applied_entries(view: Any, ids: list[str]) -> list[tuple[str, Any]]:
    """The entries a run said it applied that still exist, in the order named, each with its record kind: a piece of
    what was learned, a standing rule or a fact."""
    found: list[tuple[str, Any]] = []
    for entry_id in ids:
        kind = learn.kind_of_id(REGISTRY, entry_id)
        stored = view.get(kind, entry_id) if kind in APPLIED_KINDS else None
        if stored is not None:
            found.append((str(kind), stored))
    return found


def request_changeset(view: Any, request_id: str | None) -> str | None:
    """The changeset a request produced, when it has one."""
    found = view.get("request", request_id) if request_id else None
    return found.data.get("changeset") if found is not None else None
