"""What a review on Today lists (design 7.7), read once more before it is shown: a word whose meaning could not be
recorded is no row of it, since there is nothing the person could do about it, and it is counted nowhere, so the count
in the title and on the line match the list. A word that waits for an answer is said with the whole of its meaning, a
reason to wait is said only when it is about the thing itself, and a row that could not be recorded carries the way on:
the message to open, or the to-do it was about."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from engine import knowledge, review_batches

_WORD_OPS = frozenset({"glossary.add", "glossary.update"})

#: What a reason that fits anything waiting starts with: the list of everything a yes could decide, which says nothing
#: of the thing asked about. A hold keeps the reason it was made with, so the words are matched, not the constant.
_ANY_POWER = "This could decide who gets something, who is trusted, what is paid,"


def own_reason(reason: str | None) -> str | None:
    """Why something waits, when the reason names what in it matters; None for the reason that would fit anything."""
    if reason is None or reason.startswith(_ANY_POWER) or reason == knowledge.WAITS[knowledge.GIVES_POWER]:
        return None
    return reason


def shown_lines(view: Any, lines: list[Any]) -> list[Any]:
    """The queue's lines as the screen shows them, in the same order. A line left with nothing to look over, or with
    only what was done, is not there; two reviews folded into one line of which one is left are that one's own line."""
    return [kept for line in lines if (kept := _shown(view, line)) is not None]


def _shown(view: Any, line: Any) -> Any | None:
    if line.kind == "batches":
        parts = shown_lines(view, line.parts)
        if len(parts) == len(line.parts):
            return replace(line, parts=parts)
        return replace(line, parts=parts, count=len(parts)) if len(parts) > 1 else (parts[0] if parts else None)
    if line.kind not in ("review", "intake_review"):
        return _as_asked(view, line)
    items = [_as_asked(view, item) for item in line.items if not _missed_word(view, item)]
    missed = len(line.items) - len(items)
    if not missed:
        return replace(line, items=items)
    outcome = {k: v for k, v in (line.outcome or {}).items() if k != "refused"}
    left = (line.outcome or {}).get("refused", 0) - missed
    if left > 0:
        outcome["refused"] = left
    if not items or not outcome or review_batches.only_done(outcome):
        return None
    if line.kind == "intake_review":
        # An intake counts the messages with something in them, so one that had nothing but the word is not counted.
        gone = {item.request for item in line.items} - {item.request for item in items}
        count = line.count - len(gone)
    else:
        # A review counts what was refused only when nothing else is in it.
        count = left if set(outcome) == {"refused"} else line.count
    return replace(line, items=items, outcome=outcome, count=max(count, 1))


def _op(view: Any, line: Any) -> dict[str, Any]:
    """The step a row stands for, as the change holds it."""
    change = view.get("changeset", line.changeset) if line.changeset is not None and line.op is not None else None
    found = next((o for o in change.data.get("ops") or [] if o.get("index") == line.op), None) if change else None
    return (found or {}).get("op") or {}


def _missed_word(view: Any, item: Any) -> bool:
    return item.what == "refused" and _op(view, item).get("op") in _WORD_OPS


def _as_asked(view: Any, line: Any) -> Any:
    if line.held and line.waiting:
        line = replace(line, waiting=own_reason(line.waiting))
    return _with_way_on(view, line) if line.what == "refused" else _with_meaning(view, line)


def _with_way_on(view: Any, item: Any) -> Any:
    """A row that could not be recorded, with the message it was found in, the words it rests on, and the to-do it would
    have changed or that is there already in the same words, so the person can do it from the row."""
    op, request = _op(view, item), view.get("request", item.request) if item.request else None
    about = view.get("action", op["id"]) if str(op.get("op")).startswith("action.") and op.get("id") else None
    return replace(
        item,
        quote=(op.get("evidence") or {}).get("quote") or None,
        evidence_source=(request.data.get("source") if request else None) or None,
        made=f"action:{about.id}" if about else item.made,
    )


def _with_meaning(view: Any, line: Any) -> Any:
    """A word that waits, with its meaning in the question: the entry's own words say both as a rule, and where they
    leave the meaning out it is put after the word."""
    if not line.held or line.held.get("step") != "learn":
        return line
    op = _op(view, line)
    meaning = " ".join(str(op.get("meaning") or "").split())
    said = " ".join(str(line.held.get("item") or "").split())
    if op.get("op") != "glossary.add" or not meaning or meaning.rstrip(".").lower() in said.lower():
        return line
    return replace(line, held={**line.held, "item": f"{op.get('term') or said}: {meaning}"})
