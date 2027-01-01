"""The same proposal made by several messages is one thing to answer (design 7.6, 7.7). When four messages each make the
assistant propose the same close of the same to-do, the person sees one row, with the words each message rests on, and
their one answer applies to every copy: none is left waiting, and none is answered a second time by hand.

Two held steps are copies when their ops are identical apart from the evidence and the group they carry: the same
operation on the same record with the same values. A step that waits on a question, an organization or a side has its
own question and is never a copy. A person named by several messages is not here (`engine.people_to_add` joins those
by name). Answering a step applies the same answer to each other copy that still waits; a copy that can't take it stays
held and is the person's to answer, never lost."""

from __future__ import annotations

import json
from typing import Any

from engine import people_to_add, side_needed
from engine.new_refs import referenced
from engine.storage import StoreError

#: The fields of an op that say where it came from, not what it does.
_SOURCE_FIELDS = ("evidence", "more_evidence", "group")
#: The ops that end a to-do.
_ENDINGS = frozenset({"action.close", "action.drop"})
#: Ops whose answer has more than a yes or a no, or that carry content of their own: a copy of one is answered itself.
_ANSWERED_APART = frozenset({"act.draft", "project.add", "rule.add"})


def step_key(op: dict[str, Any]) -> str:
    """What a step does, whatever message or words it came from. Closing a to-do and dropping it are one question to the
    person, whether it is over, whatever reason each message gives in its own words."""
    if op.get("op") in _ENDINGS and op.get("id"):
        return json.dumps({"ends": str(op["id"])})
    kept = {k: v for k, v in op.items() if k not in _SOURCE_FIELDS and v is not None}
    return json.dumps(kept, sort_keys=True, default=str)


def key_of(outcome: dict[str, Any]) -> str | None:
    """What a held step does, as a key two copies share, or None when the step is not one that can be a copy: it is not
    held, it waits on its own question, organization or side, it names what another step of its answer makes, it adds a
    person (that has its own list), or it is a draft, a project or a rule, answered itself."""
    op = outcome.get("op") or {}
    if (
        outcome.get("status") != "held"
        or outcome.get("question")
        or (outcome.get("asks") and "delivery" not in outcome["asks"])
        or side_needed.is_waiting(outcome)
        or people_to_add.is_hold(outcome)
        or outcome.get("waits_for") is not None
        or not op
        or op.get("op") in _ANSWERED_APART
        or referenced(op)
    ):
        return None
    return step_key(op)


def ends_a_todo(outcome: dict[str, Any]) -> bool:
    """Whether a step of a change ends a to-do, whatever became of it."""
    op = outcome.get("op") or {}
    return op.get("op") in _ENDINGS and bool(op.get("id"))


def endings_asked(view: Any) -> set[str]:
    """The to-dos whose ending already waits for the person's yes, so no later message has it asked again."""
    asked = set()
    for change in view.shared_mentioning("changeset", '"held"'):
        for outcome in change.data.get("ops") or []:
            op = outcome.get("op") or {}
            if outcome.get("status") == "held" and op.get("op") in _ENDINGS and op.get("id"):
                asked.add(str(op["id"]))
    return asked


def others(view: Any, changeset: str, index: int) -> list[tuple[str, int]]:
    """The other held steps that are copies of this one (held or answered), the oldest change first."""
    cs = view.get("changeset", changeset)
    outcomes = (cs.data["ops"] if cs is not None else []) or []
    if not 0 <= index < len(outcomes):
        return []
    mine = dict(outcomes[index])
    mine["status"] = "held"
    key = key_of({k: v for k, v in mine.items() if k not in ("question", "asks")})
    if key is None:
        return []
    found: list[tuple[str, int]] = []
    for change in sorted(view.shared_mentioning("changeset", '"held"'), key=lambda c: c.id):
        for outcome in change.data.get("ops") or []:
            if (change.id, outcome["index"]) == (changeset, index):
                continue
            if key_of(outcome) == key:
                found.append((change.id, outcome["index"]))
    return found


def made_by(view: Any, changeset: str, index: int) -> dict[str, str] | None:
    """What the person's answer to a held step made, by record kind (`{"person": "PER-7"}`; empty when it changed a
    record and made none), or None when they said no (the step was kept out)."""
    cs = view.get("changeset", changeset)
    outcomes = (cs.data["ops"] if cs is not None else []) or []
    if not 0 <= index < len(outcomes) or outcomes[index].get("status") != "applied":
        return None
    return {str(r["kind"]): str(r["id"]) for r in outcomes[index].get("records") or [] if r.get("kind") and r.get("id")}


def settle_others(store: Any, cfg: Any, changeset: str, index: int, *, ws: Any = None) -> int:
    """Settle each other copy of a step the person answered with that answer, never applying it a second time
    (`engine.applier.settle_copy`). A copy that can't be settled stays held and is the person's to answer, never lost.
    Returns how many were settled."""
    from engine.applier import settle_copy

    made = made_by(store.read(), changeset, index)
    taken = 0
    for other_cs, other_index in others(store.read(), changeset, index):
        try:
            settle_copy(store, cfg, other_cs, other_index, made=made, ws=ws)
        except StoreError:
            continue
        taken += 1
    return taken


def fold(rows: list[Any]) -> tuple[list[Any], list[tuple[Any, Any]]]:
    """The rows (lines with a `copy_key` and a `held` question) with each set of copies shown once: the first
    stays, says
    how many messages made it (`copies`) and carries the words each rests on (`held["quotes"]`, the distinct quotes in
    the order the copies come). Every other row stays as it is. Returns the rows and each row folded into another,
    with the one it joined."""
    first: dict[str, Any] = {}
    kept: list[Any] = []
    folded: list[tuple[Any, Any]] = []
    for row in rows:
        key = getattr(row, "copy_key", None)
        if key is None or getattr(row, "held", None) is None:
            kept.append(row)
            continue
        head = first.get(key)
        if head is None:
            first[key] = row
            row.copies = 1
            kept.append(row)
            continue
        head.copies += 1
        folded.append((row, head))
        quotes = list(head.held.get("quotes") or ([head.held["quote"]] if head.held.get("quote") else []))
        said = row.held.get("quote")
        if said and said not in quotes:
            quotes.append(said)
        if quotes:
            head.held = {**head.held, "quotes": quotes}
    return kept, folded
