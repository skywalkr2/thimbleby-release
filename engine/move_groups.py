"""Questions after a move, as one thing to look at (design 7.7): the questions a follow-on run asked the person about
one move (a meeting moved, a date changed, a fact replaced) are one group line under the move, with a row inside
for each. A group of one stays a normal row that says what it came after. Questions the run asked other people are
not the person's to answer: they are counted in the group's words and wait in Follow-ups. A second move of the same
record closes what the first one's run asked (`follow_on.settle`), so one group is left, for the latest move. Reads
only."""

from __future__ import annotations

from typing import Any
from zoneinfo import ZoneInfo

from engine import follow_on
from engine.question_sent import unsent


def _after(view: Any, here: ZoneInfo, request: Any, move: follow_on.Move) -> dict[str, Any]:
    """What a move was, for the words of the group and of a single row: the record's own name, the day it moved to, and
    whether that is earlier than the day it left."""
    found = view.get(move.kind, move.record)
    title = ""
    if found is not None:
        title = " ".join(str(found.data.get("title") or found.data.get("text") or "").split())
    before, after = follow_on._day(move.before, here), follow_on._day(move.after, here)
    return {
        "kind": move.kind,
        "record": move.record,
        "title": title,
        "to": after.isoformat() if after else None,
        "earlier": bool(before and after and after < before),
        "by": "pm" if move.actor == "pm" else "assistant",
        "replaced": move.field == "supersedes",
        "request": request.id,
        "changeset": request.data.get("changeset"),
    }


def _check(view: Any, question: Any, move: follow_on.Move, after: dict[str, Any]) -> dict[str, Any] | None:
    """The one structured answer a question after a move can have, read from the record id the question says it matters
    for (the check on a follow-on run's question already made it name a tied action or the moved record): `date` when it
    names an open action with a day, which the move may bring to the day it moved to (`from_day` the action's own day,
    `to_day` the new one, with the action's `version` for the edit); `plan` when it names the moved record. None for any
    other question, which keeps its own answer form."""
    named = str(question.data.get("matters_for") or "")
    if not named:
        return None
    if after["to"]:
        for record in view.list("action"):
            data = record.data
            if (
                data.get("status") == "open"
                and data.get("due")
                and str(data["due"]) != after["to"]
                and follow_on._names(named, record.id)
            ):
                return {
                    "kind": "date",
                    "action": record.id,
                    "version": record.version,
                    "text": " ".join(str(data["text"]).split()),
                    "from_day": str(data["due"]),
                    "to_day": after["to"],
                }
    if follow_on._names(named, move.record):
        return {"kind": "plan", "record": move.record}
    return None


def group(view: Any, people: Any, here: ZoneInfo, lines: list[Any], make_line: Any) -> list[Any]:
    """`lines` with the person's questions that a follow-on run asked grouped by move. `make_line` builds a group line
    from its keyword fields (the queue's own `Line`). Returns the new list; lines that aren't such questions are kept
    as they are, in order, and a group stands where its first question stood."""
    made = view.creations("question")
    asked: dict[str, tuple[Any, follow_on.Move]] = {}
    replaced: set[str] = set()
    for line in lines:
        if not line.question or line.kind not in ("question", "decision"):
            continue
        _, request_id = made.get(line.question, (None, None))
        request = view.get("request", request_id) if request_id else None
        if request is None or request.data.get("task") != follow_on.TASK:
            continue
        moves = follow_on.moves_of_request(view, request.data)
        if not moves:
            continue
        question = view.get("question", line.question)
        if question is None or not follow_on.still_asks(view, question.data, moves):
            replaced.add(line.question)  # its run finished after a later move: the worker's next look closes it
            continue
        one = follow_on.about(view, question.data, moves)
        asked[line.question] = (request, next((m for m in moves if (m.kind, m.record) == one), moves[0]))
    if not asked and not replaced:
        return lines
    # What the run asked other people, or wrote for the person to send them, by move: both live in Follow-ups.
    to_others: dict[str, list[str]] = {}
    to_ask: dict[str, list[str]] = {}
    for q in view.list("question"):
        request_id = made.get(q.id, (None, None))[1]
        if request_id is None or q.data.get("to") == people.pm or q.data.get("status") not in ("open", "sent"):
            continue
        held = to_ask if unsent(q.data, people.pm) else to_others
        held.setdefault(request_id, []).append(people.name(q.data["to"]))
    members: dict[tuple[str, str], list[Any]] = {}
    kept: list[Any] = []
    for line in lines:
        if line.question in replaced:
            continue
        found = asked.get(line.question or "")
        if found is None:
            kept.append(line)
            continue
        request, move = found
        found_after = _after(view, here, request, move)
        line.after_move = {
            **found_after,
            "others": sorted(dict.fromkeys(to_others.get(request.id, []))),
            "to_ask": sorted(dict.fromkeys(to_ask.get(request.id, []))),
            "check": _check(view, view.get("question", line.question), move, found_after),
        }
        members.setdefault((request.id, move.record), []).append(line)
        kept.append(line)
    out: list[Any] = []
    placed: set[tuple[str, str]] = set()
    for line in kept:
        after = line.after_move
        if after is None or len(members[(after["request"], after["record"])]) < 2:
            out.append(line)
            continue
        moved = (after["request"], after["record"])
        if moved in placed:
            continue
        placed.add(moved)
        inside = members[moved]
        # A run that answered several moved records has a group for each, so each has a key of its own.
        several = sum(1 for request_id, _ in members if request_id == moved[0]) > 1
        out.append(
            make_line(
                key=f"moved:{moved[0]}:{moved[1]}" if several else f"moved:{moved[0]}",
                group="decide",
                kind="moved",
                count=len(inside),
                text=after["title"],
                due=after["to"],
                changeset=after["changeset"],
                questions=[m.question for m in inside],
                # One project is the line's only when every question in it is about that one.
                project=inside[0].project if len({m.project for m in inside}) == 1 else None,
                after_move={
                    **{k: v for k, v in after.items() if k != "check"},
                    "rows": [{"question": m.question, "check": m.after_move["check"]} for m in inside],
                },
                since=min(m.since for m in inside),
            )
        )
    return out
