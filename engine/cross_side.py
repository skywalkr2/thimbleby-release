"""The assistant never associates records across sides (design 6.18, 6.32).

An op the assistant writes may name records that already exist: the project a to-do, a question, a fact, a note or a
calendar entry is filed to, the parent of a project, the meeting a to-do is due at, the item an agenda takes up, the
fact one replaces. When the run is on a known side (its project, source, record or side says so), an op that names a
record on another side is refused with a plain reason naming both sides: looking alike is never a reason to link them.
When the run is on no side in a workspace with several, a to-do or a question is made with nothing on it that is on a
side (`made_open`), and any other op that would link to a record on a side is held; the person says which side the run
was for (`engine/side_needed.py`), and after their pick what was left off and each held op is checked again against
that side.

The person's own changes are never checked here. A record on no side can't be told apart from the item's side, so it is
never "another side". A project the engine filed an item under by its own rules (`OpModel._engine_filed`) is the
filing's, which already asks the person when the people or words point at more than one side."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from engine import provenance, sides
from engine.ops import (
    ActionAddOp,
    ActionTieOp,
    AgendaAddOp,
    EventAddOp,
    FactOp,
    GlossaryAddOp,
    GlossaryUpdateOp,
    NoteOp,
    ProjectAddOp,
    QuestionAddOp,
    RecordLogOp,
    RecordSetOp,
    SeriesAddOp,
)
from engine.records import ref_fields, values_at

#: The check's name on a problem, and the one on a held op that waits for the person's side.
REFUSED = "cross-side"
WAITING = "side-needed"
#: The check's name on a held op of a run on one side that would change an item on another.
CHANGE_WAITS = "cross-side-change"
#: The check's name on a held op of a run that would rewrite what a side is, from anything but the person's own words.
SUMMARY_WAITS = "side-summary"

#: The kinds of item an op may change by id, by the first word of the op's name.
_CHANGED_KINDS = frozenset({"action", "question", "event", "fact", "note"})

_NEW = "$new:"


@dataclass(frozen=True)
class Named:
    """A record an op names: its kind, id and the sides it is on (empty when none can be told)."""

    kind: str
    id: str
    sides: frozenset[str]


def _refs(op: Any) -> list[tuple[str, str]]:
    """The existing records an op names, as (kind, id): an id some earlier step of the same answer makes is not one."""
    found: list[tuple[str, str]] = []

    def add(kind: str, value: Any) -> None:
        if isinstance(value, str) and value and not value.startswith(_NEW):
            found.append((kind, value))

    # A project the engine filed the item under by its own rules is the filing's, not the assistant's.
    if isinstance(op, (NoteOp, FactOp, EventAddOp, SeriesAddOp, ActionAddOp, QuestionAddOp, RecordLogOp)) and (
        not op._engine_filed
    ):
        add("project", op.project)
    if isinstance(op, (FactOp, ActionAddOp, QuestionAddOp, EventAddOp)):
        add("series", getattr(op, "series", None))
    if isinstance(op, (FactOp, ActionAddOp, QuestionAddOp)):
        add("event", getattr(op, "event", None))
    if isinstance(op, FactOp):
        add("fact", op.supersedes)
    if isinstance(op, RecordSetOp):
        if op.kind == "project" and op.field == "parent":
            add("project", op.value)
        elif op.field in ("event", "series"):
            add(op.field, op.value)
    if isinstance(op, ProjectAddOp):
        add("project", op.parent)
        for child in op.children:
            add("project", child)
    if isinstance(op, ActionTieOp):
        add("action", op.id)
        add("event", op.event)
    if isinstance(op, AgendaAddOp):
        add("event", op.event)
        add("series", op.series)
        for kind in ("action", "question", "note"):
            add(kind, getattr(op, kind, None))
    if isinstance(op, (GlossaryAddOp, GlossaryUpdateOp)):
        add("project", op.project)
    if "/" in op.op:
        # An add-on's op names records in the fields of its own model that are marked `RefTo`, and in its `project`.
        for path, kind in ref_fields(type(op)):
            for value in values_at(op.model_dump(), path):
                add(kind, value)
        add("project", getattr(op, "project", None))
    return list(dict.fromkeys(found))


def changed_item(op: Any) -> tuple[str, str] | None:
    """The existing item an op changes in place (closes, drops, moves, answers, cancels, sets a field of), as (kind,
    id): what `_refs` leaves out, since changing an item links it to nothing. None for an op that changes none."""
    if isinstance(op, ActionTieOp):
        return None  # a tie links the to-do to a meeting, and `_refs` already names both
    if isinstance(op, RecordSetOp):
        kind, record_id = op.kind, op.id
    else:
        kind, record_id = op.op.split(".")[0], getattr(op, "id", None)
    if kind not in _CHANGED_KINDS or not isinstance(record_id, str) or not record_id or record_id.startswith(_NEW):
        return None
    return kind, record_id


def record_refs(model: Any, data: dict[str, Any]) -> list[tuple[str, str]]:
    """The existing records the values written to an add-on's record name: every `RefTo` of its model."""
    found = [
        (kind, value)
        for path, kind in ref_fields(model)
        for value in values_at(data, path)
        if isinstance(value, str) and value and not value.startswith(_NEW)
    ]
    return list(dict.fromkeys(found))


def named_by(view: Any, cfg: Any, op: Any) -> list[Named]:
    """The existing records an op names, each with the sides it is on."""
    return _named(view, cfg, _refs(op))


def _named(view: Any, cfg: Any, refs: list[tuple[str, str]]) -> list[Named]:
    out = []
    for kind, record_id in refs:
        if kind == "project":
            side = sides.side_of_project(view, cfg, record_id)
            held = frozenset([side]) if side else frozenset()
        else:
            held = provenance.sides_of_item(view, cfg, kind, record_id) or frozenset()
        out.append(Named(kind, record_id, held))
    return out


def _names(view: Any, cfg: Any, held: frozenset[str]) -> str:
    shown = sides.side_names(view, cfg)
    return " and ".join(shown.get(s, s) for s in sorted(held, key=lambda s: shown.get(s, s)))


def refusals(view: Any, cfg: Any, op: Any, mine: frozenset[str]) -> list[str]:
    """Why an op of a run on the sides `mine` can't stand: each record it names that is on a known side other than the
    run's, in plain words naming both sides."""
    return _refusals(view, cfg, named_by(view, cfg, op), mine)


def _refusals(view: Any, cfg: Any, named: list[Named], mine: frozenset[str]) -> list[str]:
    found = []
    for item in named:
        if provenance.elsewhere(mine, item.sides):
            found.append(
                f"{item.kind} {item.id} is on {_names(view, cfg, item.sides)}, but this work is on "
                f"{_names(view, cfg, mine)}: the assistant never files or links across sides. Leave it out, or use "
                f"what is on {_names(view, cfg, mine)}"
            )
    return found


def off_side(view: Any, cfg: Any, kind: str, record_id: str, mine: frozenset[str]) -> bool:
    """Whether one record is on a known side other than these."""
    (named,) = _named(view, cfg, [(kind, record_id)])
    return bool(provenance.elsewhere(mine, named.sides))


def on_a_side(view: Any, cfg: Any, op: Any) -> list[Named]:
    """The records an op names that are on a side: what a run on no side would link to by itself."""
    return [item for item in named_by(view, cfg, op) if item.sides]


def placement(view: Any, cfg: Any, ctx: Any) -> tuple[frozenset[str], bool]:
    """Where a run is: the sides its request is on, or, when it is on none, whether it spans every side (a bare note, an
    Ask about nothing in particular) in a workspace with several. A side the person picked for a request that asked is
    the side it is on. A run with no saved request is on none and spans nothing."""
    request = view.get("request", ctx.inputs.request) if ctx.inputs.request else None
    if request is None or not provenance.has_sides(view, cfg):
        return frozenset(), False
    reader = provenance._Reader(view)
    found, _ = provenance.request_sides(reader, cfg, request.data)
    if found:
        return found, False
    picked = (request.data.get("needs_side") or {}).get("side")
    if picked:
        return frozenset([picked]), False
    return frozenset(), provenance.spans_sides(reader, cfg, request.data, request.data["task"])


def problems(view: Any, cfg: Any, ctx: Any, i: int, op: Any) -> list[Any]:
    """The problems with one op of the assistant's: a refusal when the run is on a side and the op names a record on
    another, a hold for the person's side when the run is on none and the op names a record on any. Nothing for the
    person's own changes."""
    from engine.applier import Problem, _from_pm

    if ctx.actor != "assistant" or ctx.confirmed_by_pm:
        return []
    # What a side is steers where things are filed, so a message never rewrites it by itself.
    if _describes_a_side(view, cfg, op) and not _from_pm(view, ctx):
        name = _names(view, cfg, frozenset([op.id]))
        return [
            Problem(SUMMARY_WAITS, "hold", i, f"this would change what {name} says it is about: it waits for your yes")
        ]
    mine, spans = placement(view, cfg, ctx)
    if mine:
        found = [Problem(REFUSED, "refuse", i, why) for why in refusals(view, cfg, op, mine)]
        # Changing an item on another side links nothing, so it is not refused: a mailbox on one side often carries
        # news of an item the person keeps on another. It waits for the person's yes, so nothing on another side
        # changes by itself. The person's own words asking for the change are their yes.
        changed = changed_item(op)
        if not found and changed is not None and not _from_pm(view, ctx):
            for item in _named(view, cfg, [changed]):
                if provenance.elsewhere(mine, item.sides):
                    found.append(Problem(CHANGE_WAITS, "hold", i, change_waits(view, cfg, mine, item.sides)))
        return found
    if spans and (found := on_a_side(view, cfg, op)) and not _said_which_side(view, cfg, ctx, op, found):
        kinds = ", ".join(f"{n.kind} {n.id}" for n in found)
        return [
            Problem(
                WAITING,
                "hold",
                i,
                f"this run is on no side, and it would link to {kinds}: it waits for you to say which side it is for",
            )
        ]
    return []


def _describes_a_side(view: Any, cfg: Any, op: Any) -> bool:
    """Whether an op writes the summary of one of the person's sides."""
    return (
        isinstance(op, RecordSetOp)
        and op.kind == "project"
        and op.field == "summary"
        and sides.is_side(view, cfg, op.id)
    )


def _said_which_side(view: Any, cfg: Any, ctx: Any, op: Any, found: list[Named]) -> bool:
    """Whether the person's own words already say which side an op is for, so it isn't asked: everything it links to is
    on one side, and their words name that side, or a project on it, and no other side or project of one. Words that
    name none, or two, say nothing sure. A new project that takes one already there into it is always asked about, and
    so is setting a field that links an existing item (a project moved under another, a to-do tied to a meeting): the
    item's own side isn't among what the step links to."""
    from engine.applier import _from_pm

    if isinstance(op, RecordSetOp) or (isinstance(op, ProjectAddOp) and op.children) or not _from_pm(view, ctx):
        return False
    theirs = frozenset().union(*(n.sides for n in found))
    said = f"{ctx.inputs.note or ''}\n{ctx.inputs.raw_input or ''}"
    return len(theirs) == 1 and _sides_named_in(view, cfg, said) == theirs


def _sides_named_in(view: Any, cfg: Any, text: str) -> frozenset[str]:
    """The sides a text names as whole words, whatever its case and spacing: by the side's own name, or by a project on
    it."""
    flat = " ".join(text.split())
    own = {
        side
        for side, name in sides.side_names(view, cfg).items()
        if name.strip() and re.search(rf"(?<!\w){re.escape(' '.join(name.split()))}(?!\w)", flat, re.IGNORECASE)
    }
    return frozenset(own | sides.sides_of_projects_called(view, cfg, flat))


#: The fields of a new item that put it on a side: what it is filed under and the calendar entries it is tied to.
_PLACED_BY = ("project", "event", "series")


def made_open(op: Any, problems: list[Any]) -> tuple[Any, dict[str, Any] | None]:
    """A new to-do or question that waits only for a side, without the project and calendar entries it named, and those
    by field, to be put on once the person says the side; any other op as it is, with None."""
    stops = {p.check for p in problems if p.severity in ("refuse", "hold")}
    if stops != {WAITING} or not isinstance(op, (ActionAddOp, QuestionAddOp)):
        return op, None
    left = {name: value for name in _PLACED_BY if (value := getattr(op, name, None))}
    return op.model_copy(update=dict.fromkeys(left)), left


def change_waits(view: Any, cfg: Any, mine: frozenset[str], theirs: frozenset[str]) -> str:
    """Why a change to an item on another side waits, in plain words naming both sides."""
    return (
        f"This came in on {_names(view, cfg, mine)} and would change something on {_names(view, cfg, theirs)}, so it "
        "waits for your yes."
    )


def check_record(view: Any, cfg: Any, ctx: Any, model: Any, data: dict[str, Any]) -> None:
    """The same rule for the values an add-on's op writes to its own record, which no check before the op runs can see:
    raises a refusal when the run is on a side and a record the values name is on another, and a hold for the person's
    side when the run is on none and one is on any. Nothing for the person's own changes."""
    from engine.plugin_api import NeedsPerson, StoreError

    if ctx.actor != "assistant" or ctx.confirmed_by_pm:
        return
    named = _named(view, cfg, record_refs(model, data))
    mine, spans = placement(view, cfg, ctx)
    if mine:
        if found := _refusals(view, cfg, named, mine):
            raise StoreError("; ".join(found), code="cross_side")
    elif spans and (held := [n for n in named if n.sides]):
        kinds = ", ".join(f"{n.kind} {n.id}" for n in held)
        raise NeedsPerson(
            f"this run is on no side, and it would link to {kinds}: it waits for you to say which side it is for"
        )
