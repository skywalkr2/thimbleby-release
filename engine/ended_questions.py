"""The questions about a to-do end with it (design 6.8).

A question says what its answer would change (`would_change`), and one that asks who does a to-do names the to-do it
waits for. When a to-do ends (done or dropped, by a button, an input or a merge), nobody needs the answer any more, so
every open question about it alone closes in the same change, with the reason, and one already sent to someone stops
being chased. A question that holds something else, or that another to-do waits for, stays.

A to-do that goes on as another one passes its questions on instead: all of them when it was merged into another, and
the ones about the whole series (who does it, how often, its words) when its next occurrence was made.

Whatever undoes the ending brings the questions back: a change's Undo through the ledger, and reopening the to-do
through `bring_back`. `settle_standing` closes, once, the ones an earlier version left open.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

#: Why a question closed. Nobody answered or dropped it, so the same words may be asked again about other work.
TODO_DONE = "The to-do it was about is done"
TODO_DROPPED = "The to-do it was about is no longer needed"
REASONS = frozenset({TODO_DONE, TODO_DROPPED})
#: What an occurrence of a repeating to-do holds for itself alone. A question about anything else is about the series.
ONE_OCCURRENCE = frozenset(
    {"due", "due_words", "due_check", "remind_at", "status", "on_hold", "event", "notes", "done_by", "news"}
)
VIA = "ended_questions"
_LIVE = ("open", "sent")


def closed_with_todo(question: Mapping[str, Any]) -> bool:
    """Whether a question closed because the to-do it was about ended."""
    return question.get("status") == "dropped" and question.get("dropped_reason") in REASONS


def todo_of(question: Mapping[str, Any]) -> str | None:
    """The one record a question's answer would change (a field or the owner of it), or None: it names none, or its
    answer releases something else as well."""
    change, resolves = question.get("would_change") or {}, question.get("resolves") or {}
    named = change.get("record") if change.get("what") in ("field", "owner") else None
    if change and named is None:
        return None
    if resolves:
        owner_of = resolves.get("action") if resolves.get("kind") == "owner" else None
        return owner_of if owner_of is not None and named in (None, owner_of) else None
    return named


def _waited_for(view: Any, question_id: str, but: str) -> bool:
    """Whether another to-do that is still open is on hold for the answer."""
    return any(
        a.id != but and (a.data.get("on_hold") or {}).get("on") == question_id
        for status in ("open", "held")
        for a in view.find("action", {"status": status})
    )


def _about(tx: Any, action_id: str, skip: Collection[str]) -> list[Any]:
    return [
        q
        for status in _LIVE
        for q in tx.find("question", {"status": status})
        if q.id not in skip and todo_of(q.data) == action_id and not _waited_for(tx, q.id, action_id)
    ]


def _passed_on(question: Mapping[str, Any], old: str, new: str) -> dict[str, Any]:
    """The fields of a question that now asks about another to-do."""
    changes: dict[str, Any] = {}
    if (change := question.get("would_change")) and change.get("record") == old:
        changes["would_change"] = {**change, "record": new}
    if (resolves := question.get("resolves")) and resolves.get("action") == old:
        changes["resolves"] = {**resolves, "action": new}
    return changes


def end(
    tx: Any,
    action_id: str,
    w: Any,
    *,
    done: bool,
    merged_into: str | None = None,
    next_one: str | None = None,
    skip: Collection[str] = (),
) -> list[str]:
    """Close the questions about a to-do that has just ended, in the caller's own transaction and as part of its
    change, or pass them on to the to-do it goes on as. `skip` are questions the same change answers, drops or moves
    itself. Returns the ids of the questions changed."""
    changed = []
    for question in _about(tx, action_id, skip):
        about_one = (question.data.get("would_change") or {}).get("field") in ONE_OCCURRENCE
        on = merged_into or (next_one if not about_one else None)
        changes = (
            _passed_on(question.data, action_id, on)
            if on is not None
            else {"status": "dropped", "dropped_reason": TODO_DONE if done else TODO_DROPPED}
        )
        tx.update("question", question.id, changes, w, read_version=question.version)
        changed.append(question.id)
    return changed


def closed_count(tx: Any, questions: Collection[str]) -> int:
    """How many of the questions an ending changed it closed, for what the person is told; the rest were passed on."""
    return sum(closed_with_todo(q.data) for q in (tx.get("question", qid) for qid in questions) if q is not None)


def bring_back(tx: Any, action_id: str, w: Any, *, next_taken_back: str | None = None) -> list[str]:
    """Open again the questions that closed with a to-do the person now reopens, each as it was (one that was sent is
    waiting again), and bring back the ones its next occurrence took, when that one goes. Returns their ids."""
    back = []
    for question in tx.find("question", {"status": "dropped"}):
        if not closed_with_todo(question.data) or todo_of(question.data) != action_id:
            continue
        was = [e for e in tx.ledger(kind="question", record_id=question.id) if e["field"] == "status"]
        before = was[-1]["before"] if was and was[-1]["before"] in _LIVE else "open"
        tx.update("question", question.id, {"status": before, "dropped_reason": None}, w, read_version=question.version)
        back.append(question.id)
    if next_taken_back is not None:
        for question in _about(tx, next_taken_back, ()):
            changes = _passed_on(question.data, next_taken_back, action_id)
            tx.update("question", question.id, changes, w, read_version=question.version)
            back.append(question.id)
    return back


def left_standing(view: Any) -> list[tuple[Any, str]]:
    """The open and sent questions whose to-do has already ended, each with the reason it closes. One that was closed
    before and opened again is the person's own choice and stays, and so is one a project's ending left."""
    from engine.endings import PROJECT_ENDED

    found = []
    for question in view.shared_valued("question", "status", _LIVE):
        about = todo_of(question.data)
        todo = view.get("action", about) if about else None
        if todo is None or todo.data.get("status") not in ("done", "dropped"):
            continue
        if todo.data.get("dropped_reason") == PROJECT_ENDED or _waited_for(view, question.id, todo.id):
            continue
        rows = view.ledger(kind="question", record_id=question.id)
        if any(e["field"] == "status" and e["after"] == "dropped" for e in rows):
            continue
        found.append((question, TODO_DONE if todo.data["status"] == "done" else TODO_DROPPED))
    return found


def upkeep(view: Any, op: Mapping[str, Any]) -> bool:
    """Whether an edit is `settle_standing`'s own: it closes a question whose to-do has ended, and changes nothing
    else."""
    ends = {q.id: reason for q, reason in left_standing(view)}
    reason = ends.get(op["record"]["id"])
    return reason is not None and op["fields"] == {"status": "dropped", "dropped_reason": reason}


def settle_standing(store: Any, cfg: Any) -> str | None:
    """Close the questions an earlier version left open about to-dos that had ended, as one change with Undo. Returns
    its id, or None when there are none."""
    from engine.applier import apply_as_engine
    from engine.sides import word

    ops = [
        {
            "op": "record.edit",
            "record": {"kind": "question", "id": question.id},
            "fields": {"status": "dropped", "dropped_reason": reason},
            "read_version": question.version,
        }
        for question, reason in left_standing(store.read())
    ]
    if not ops:
        return None
    key = "questions.ended_with_todo_one" if len(ops) == 1 else "questions.ended_with_todo"
    return apply_as_engine(store, cfg, ops, word(cfg, key).format(count=len(ops)), via=VIA)
