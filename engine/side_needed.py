"""Outward work asked on no side: asking which side it is for, then drafting it on that side (design 6.18).

The same line asks for the side of the steps a run on no side proposed that would link to a record on a side (file a
to-do under a project, tie it to a meeting, put it on an agenda; `engine/cross_side.py`). A to-do or a question is made
at once with those links left off, and any other step is held. Both are kept on the request and checked again against
the side the person picks: links that are only to that side's records are put on and such held steps apply, the rest is
left off, or dropped with a note.

A note the person hands in on no side, or an Ask that spans every side, reads the whole workspace for the person alone,
so it is offered no op that makes content for another person. When the person asked for such work, the run says so with
one `request.needs_side` op: one short plain sentence of the work asked for. The engine keeps it on the request (as the
run's own words, untrusted), and Today asks which side it is for, the choices being the person's own sides. The person's
pick (`request.pick_side`, theirs alone, with Undo while nothing was drafted) sets the side and queues one drafting run
(`side-draft`) limited to that side, with the person's own words and what was asked, so they never repeat the request.
Leaving it with no side ends the line and drafts nothing. The model never names the side.

The drafting run is offered only the ops that make outward content; it never files or creates what the first run did.
Its packet carries the person's own note and the chosen side's context, never the first run's `wants` text: that was
written on no side and may name another side's content, so it is shown to the person on their line and nowhere else.
Its request carries the side, so its packet is bound to it and its acts carry provenance bound to it (design 6.12).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from datetime import date
from typing import Any

from engine import cross_side, provenance, sides
from engine.storage import StoreError, WriteContext
from engine.untrusted import neutralize

TASK = "side-draft"
#: What the drafting run may do: the ops that make content for someone else, and nothing that files.
OPS = ("act.draft", "question.add", "report.draft")

WAITING = "With the assistant, starting now"
_ENGINE = WriteContext(actor="engine", trust="trusted", op="side_needed.queue")


def _one_line(text: str) -> str:
    return " ".join(str(text).split())


def is_waiting(outcome: Mapping[str, Any]) -> bool:
    """Whether a held step waits for the person to say which side its run was for (and so has no line of its own)."""
    return outcome.get("status") == "held" and any(
        p.get("check") == cross_side.WAITING for p in outcome.get("problems") or []
    )


def is_open(outcome: Mapping[str, Any]) -> bool:
    """Whether an item was made with its side left open, and still stands."""
    return outcome.get("status") == "applied" and bool(outcome.get("side_open"))


def asks_for_side(request: Mapping[str, Any] | None) -> bool:
    """Whether a request is waiting for the person to say which side its outward work is for."""
    need = (request or {}).get("needs_side")
    return bool(need) and not need.get("side") and not need.get("left")


# ---- what a run on no side may not make ----------------------------------------------------------------------------

_SAY_SO = (
    'say what was asked with one "request.needs_side" ("wants": one short sentence of the work asked for). The person '
    "is asked which side it is for, and it is written for that side"
)
#: Why an op that makes something for another person is refused on no side, naming the step that works.
NOT_HERE = "{op} isn't an op this task may use: this is on no side, and nothing for someone else is made here. " + (
    "In its place, " + _SAY_SO + ". Say in the summary that it waits for the side, never that it was drafted"
)
NOT_TO_OTHERS = (
    "question.add may only ask the user here: this is on no side, and nothing for someone else is made here. For a "
    "question to anyone else, " + _SAY_SO
)
INSTEAD_OF_TODO = _SAY_SO + ", in place of a to-do to write it"


def waits_for_side(ctx: Any, name: str) -> bool:
    """Whether an op makes something for another person and the run is one on no side, which asks for the side instead:
    it is offered `request.needs_side` and, of the ops that make something for others, at most a question to the
    person."""
    offered = provenance.OUTWARD_OPS.intersection(ctx.allowed_ops)
    return (
        ctx.actor == "assistant"
        and name in provenance.OUTWARD_OPS
        and provenance.NEEDS_SIDE_OP in ctx.allowed_ops
        and offered <= {provenance.OWN_QUESTION_OP}
    )


def asks_someone_else(ctx: Any, op: Any) -> bool:
    """Whether a question of a run on no side is for anyone but the person. A name that can't be placed is someone
    else."""
    return waits_for_side(ctx, op.op) and ctx.people.resolve(op.to).person != ctx.people.pm


def with_side_asked(changeset: Any, ctx: Any) -> Any:
    """The answer of a run on no side, with the side asked for when the person's own words wanted something for someone
    else and the answer neither says so nor made it: an answer of the run tried to make it and was refused, or the words
    ask for a message to someone on file. What was asked is then said in the person's words, so nothing they asked for
    ends with no line on Today."""
    from engine.applier import _asked_by_pm, _asks_for_a_message, message_recipients
    from engine.ops import RequestNeedsSideOp

    if not waits_for_side(ctx, "act.draft") or any(isinstance(o, RequestNeedsSideOp) for o in changeset.ops):
        return changeset
    said = _one_line(ctx.inputs.note or ctx.inputs.raw_input or "")
    if not said or not _asked_by_pm(ctx.store.read(), ctx):
        return changeset
    if not ctx.outward_refused and _asks_for_a_message(ctx.cfg, said, message_recipients(ctx.people)) is None:
        return changeset
    op = RequestNeedsSideOp(op="request.needs_side", wants=_one_line(neutralize(said))[:200])
    return changeset.model_copy(update={"ops": [*changeset.ops, op]})


def choices(view: Any, cfg: Any) -> list[tuple[str, str]]:
    """The sides the person may pick from, as (id, their own name), Personal first."""
    names = sides.side_names(view, cfg)
    return [(i, names.get(i) or i) for i in sides.side_ids(view, cfg)]


# ---- the op the run uses -----------------------------------------------------------------------------------------


def check(ctx: Any, op: Any) -> list[str]:
    """The problems with a `request.needs_side` op as the applier sees it: it belongs to a run on no side, and says what
    was asked in one line."""
    request = ctx.store.read().get("request", ctx.inputs.request) if ctx.inputs.request else None
    if request is None:
        return ["only a run on no side says that work waits for a side"]
    if not provenance.spans_sides(ctx.store, ctx.cfg, request.data, request.data["task"]):
        return ["this run is on a side already, so it has no side to ask for; leave this op out"]
    if "\n" in op.wants.strip():
        return ["say what was asked in one short sentence"]
    return []


def apply(tx: Any, op: Any, ctx: Any, w: Any) -> list[dict[str, Any]]:
    """Keep what the run said was asked on the request it served, as its own untrusted words, and wait for the person's
    pick. A side the person already picked is not undone by a later run's words."""
    request = tx.get("request", ctx.inputs.request) if ctx.inputs.request else None
    if request is None:
        raise StoreError("the request this was said for is gone")
    held = request.data.get("needs_side") or {}
    if held.get("side") or held.get("left"):
        return [{"kind": "request", "id": request.id}]
    need = {
        "wants": _one_line(neutralize(op.wants))[:200],
        "asked_at": held.get("asked_at") or ctx.store.clock(),
        "proposed": held.get("proposed") or [],
    }
    tx.update("request", request.id, {"needs_side": need}, w, read_version=request.version)
    return [{"kind": "request", "id": request.id}]


# ---- steps held for the side ---------------------------------------------------------------------------------------


#: The fields a step says what it is about in, the first that holds words counting.
_SAYS = ("text", "title", "name", "full_name", "subject", "term", "topic", "summary", "value")


def step_words(outcome: Mapping[str, Any], request: Mapping[str, Any]) -> str:
    """What a step that waits for its side is about, in words a person reads: its own, else the person's note it came
    from. A step's inside name is never shown."""
    op = outcome.get("op") or {}
    own = (op.get(f) for f in _SAYS)
    said = [outcome.get("label"), *(v for v in own if isinstance(v, str)), request.get("note")]
    return next((line for s in said if s and (line := _one_line(neutralize(str(s))))), "Something you handed in")[:200]


def keep_proposed(tx: Any, ctx: Any, changeset_id: str, outcomes: list[Any]) -> None:
    """Keep the steps of a change that wait for a side (`is_waiting`), and the items made with theirs left open
    (`is_open`), on the request that made them, so Today asks for the side once and names what was proposed. A request
    whose side was already answered keeps nothing: its steps were checked against that side and are not held."""
    request = tx.get("request", ctx.inputs.request) if ctx.inputs.request else None
    waiting = [o for o in outcomes if is_waiting(asdict(o)) or is_open(asdict(o))]
    if request is None or not waiting:
        return
    held = request.data.get("needs_side") or {}
    if held.get("side") or held.get("left"):
        return
    made = [
        {
            "changeset": changeset_id,
            "index": o.index,
            "text": step_words(asdict(o), request.data),
        }
        for o in waiting
    ]
    need = {
        "wants": held.get("wants") or "",
        "asked_at": held.get("asked_at") or ctx.store.clock(),
        "proposed": [*(held.get("proposed") or []), *made],
    }
    tx.update(
        "request",
        request.id,
        {"needs_side": need},
        WriteContext(actor="engine", trust="trusted", op="side_needed.keep"),
        read_version=request.version,
    )


DROPPED_FOR_SIDE = "Not applied: it names {what}, which is on another side than the one you picked ({side})."
LEFT_FOR_SIDE = "Not applied: you left this for no side."


def _drop(store: Any, changeset_id: str, index: int, why: str) -> None:
    cs = store.read().get("changeset", changeset_id)
    if cs is None:
        return
    outcomes = cs.data["ops"]
    outcome = outcomes[index]
    if outcome["status"] != "held":
        return
    outcome.update(status="refused", reason=why, records=[])
    status = "held" if any(o["status"] == "held" for o in outcomes) else "applied"
    with store.transaction() as tx:
        tx.update(
            "changeset",
            changeset_id,
            {"ops": outcomes, "status": status},
            WriteContext(actor="engine", trust="trusted", op="side_needed.drop"),
            read_version=cs.version,
        )


def _put_on(store: Any, cfg: Any, outcome: Mapping[str, Any], side: str) -> str:
    """Put on an item made with its side left open what was left off it, as the person's own change with Undo: each
    project and calendar entry that is on the side they picked. One that is on another side stays off."""
    from engine.applier import apply_as_person

    view = store.read()
    made = next((r for r in outcome.get("records") or [] if r["kind"] in ("action", "question")), None)
    found = view.get(made["kind"], made["id"]) if made is not None else None
    if found is None:
        return "dropped"
    fields = {
        name: value
        for name, value in outcome["side_open"].items()
        if not _holds(found, name) and not cross_side.off_side(view, cfg, name, value, frozenset([side]))
    }
    if made["kind"] == "question" and "project" in fields:
        # A question keeps a list of projects.
        fields["projects"] = [fields.pop("project")]
    if not fields:
        return "dropped"
    edit = {"op": "record.edit", "record": made, "fields": fields, "read_version": found.version}
    apply_as_person(
        store, cfg, [edit], f"Filed what waited for a side: {_one_line(found.data.get('text') or '')}"[:200]
    )
    return "applied"


def settle(store: Any, cfg: Any, request_id: str) -> list[str]:
    """After the person's pick (or their leaving it with no side): each step held for the side is checked again against
    that side, as the checks do for a run on a side. A step that names only records on that side is applied as the
    person approved it by picking; any other is dropped, with its reason kept in What changed. Returns what was done,
    one line per step."""
    from engine.applier import release
    from engine.ops import CHANGESET

    view = store.read()
    request = view.get("request", request_id)
    need = (request.data.get("needs_side") or {}) if request is not None else {}
    side = need.get("side")
    if not (side or need.get("left")):
        return []
    done: list[str] = []
    for ref in need.get("proposed") or []:
        cs = store.read().get("changeset", ref["changeset"])
        if cs is None or ref["index"] >= len(cs.data["ops"]):
            continue
        outcome = cs.data["ops"][ref["index"]]
        if is_open(outcome):
            done.append(_put_on(store, cfg, outcome, side) if side else "left")
            continue
        if not is_waiting(outcome):
            continue
        if not side:
            _drop(store, ref["changeset"], ref["index"], LEFT_FOR_SIDE)
            done.append("left")
            continue
        try:
            op = CHANGESET.validate_python({"ops": [outcome["op"]]}, context={"op_models": store.plugins.ops}).ops[0]
        except ValueError:
            continue  # its add-on is off; the step stays held
        found = cross_side.refusals(store.read(), cfg, op, frozenset([side]))
        if found:
            named = ", ".join(f"{n.kind} {n.id}" for n in cross_side.named_by(store.read(), cfg, op))
            shown = sides.side_names(store.read(), cfg).get(side, side)
            _drop(store, ref["changeset"], ref["index"], DROPPED_FOR_SIDE.format(what=named, side=shown))
            done.append("dropped")
            continue
        try:
            release(store, cfg, ref["changeset"], ref["index"], answered_a_part=True)
            done.append("applied")
        except StoreError as err:
            _drop(store, ref["changeset"], ref["index"], f"Not applied: {err}")
            done.append("dropped")
    return done


# ---- the person's pick -----------------------------------------------------------------------------------------


def _draft_request(original: Any, side: str, now: str) -> dict[str, Any]:
    """The drafting run's request: the original's words and source, the side picked, the person as its origin."""
    data = original.data
    return {
        "task": TASK,
        "origin": "pm",
        "state": "queued",
        "waiting": WAITING,
        "side": side,
        "drafts_for": original.id,
        "note": data.get("note"),
        "source": data.get("source"),
        "sensitivity": data.get("sensitivity"),
        "created_at": now,
    }


def pick(tx: Any, op: Any, ctx: Any, w: Any) -> list[dict[str, Any]]:
    """The person's pick of the side: record it on the request that asked, and queue the one drafting run limited to
    that side. With no side named, leave the work: nothing is drafted."""
    found = tx.get("request", op.id)
    held = (found.data.get("needs_side") or {}) if found is not None else {}
    if found is None or not held:
        raise StoreError("there is no work waiting for a side")
    if held.get("side") or held.get("left"):
        raise StoreError("that work already has its answer")
    if op.side is None:
        tx.update("request", found.id, {"needs_side": {**held, "left": True}}, w, read_version=found.version)
        return [{"kind": "request", "id": found.id}]
    side = sides.resolve_side(tx, ctx.cfg, op.side)
    if side is None:
        raise StoreError("that is not one of your sides")
    if not held.get("wants"):
        # Only steps were waiting: nothing outward was asked, so nothing is drafted.
        tx.update("request", found.id, {"needs_side": {**held, "side": side}}, w, read_version=found.version)
        return [{"kind": "request", "id": found.id}]
    made = tx.create("request", _draft_request(found, side, ctx.store.clock()), w)
    tx.update(
        "request",
        found.id,
        {"needs_side": {**held, "side": side, "drafting": made.id}},
        w,
        read_version=found.version,
    )
    return [{"kind": "request", "id": found.id}, {"kind": "request", "id": made.id}]


# ---- Today -----------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Waiting:
    request: str
    wants: str
    asked_at: str
    choices: tuple[tuple[str, str], ...]


def _asked_text(view: Any, need: Mapping[str, Any]) -> str:
    """What the line says is waiting: the outward work asked and each step proposed that still waits, in the run's own
    words."""
    still = []
    for each in need.get("proposed") or []:
        cs = view.get("changeset", each["changeset"])
        outcome = cs.data["ops"][each["index"]] if cs is not None and each["index"] < len(cs.data["ops"]) else {}
        if is_waiting(outcome) or (is_open(outcome) and _still_open(view, outcome)):
            still.append(each["text"])
    return "; ".join(x for x in [str(need.get("wants") or ""), *still] if x)


def _holds(found: Any, name: str) -> bool:
    """Whether an item has what was left off it by now; a question's project is in its list of projects."""
    return bool(found.data.get(name) or (name == "project" and found.data.get("projects")))


def _still_open(view: Any, outcome: Mapping[str, Any]) -> bool:
    """Whether an item made with its side left open is still there, unfinished and on nothing, so the side is asked."""
    ended = ("done", "dropped", "answered")
    return any(
        (found := view.get(r["kind"], r["id"])) is not None
        and found.data.get("status") not in ended
        and not any(_holds(found, name) for name in outcome["side_open"])
        for r in outcome.get("records") or []
    )


def waiting(view: Any, cfg: Any) -> list[Waiting]:
    """The outward work waiting for a side, oldest first, each with the sides to pick from."""
    found = [
        r
        for r in view.marked("request", "needs_side")
        if asks_for_side(r.data) and not r.data.get("dismissed") and not r.data.get("superseded_by")
    ]
    pick_from = tuple(choices(view, cfg))
    rows = [
        Waiting(r.id, text, str(r.data["needs_side"]["asked_at"]), pick_from)
        for r in found
        if (text := _asked_text(view, r.data["needs_side"]))
    ]
    return sorted(rows, key=lambda x: (x.asked_at, x.request))


# ---- the drafting run's packet ---------------------------------------------------------------------------------------


def build(ws: Any, store: Any, cfg: Any, req: Any, kind: Any, today: date) -> Any:
    """The packet for one drafting run. Bound to the side picked by the caller (`engine.packet.build` binds it before
    this runs, from the request's `side`): the records, people, projects and what was learned that it carries are that
    side's and the general ones. The request holds the person's own words only; what the first run said was asked
    stays on the person's line and never enters this packet."""
    from engine.cleaning import Cleaned
    from engine.dispatcher import _data_level
    from engine.intake import source_text
    from engine.names import PacketPeople
    from engine.ops import reach_choices, reference_for
    from engine.packet import (
        Packet,
        PacketRefused,
        _guidance,
        _learned,
        _open_actions,
        _open_questions,
        _people,
        _projects,
        _task,
    )
    from engine.prompts import render

    view = store.read()
    original = view.get("request", req.data.get("drafts_for")) if req.data.get("drafts_for") else None
    held = (original.data.get("needs_side") or {}) if original is not None else {}
    if original is None or held.get("side") != req.data.get("side") or not req.data.get("side"):
        raise PacketRefused("the work this was to draft is gone or has another side now")
    words = _one_line(req.data.get("note") or "")
    raw = ""
    saved = view.get("source", req.data["source"]) if req.data.get("source") else None
    if saved is not None and saved.data["trust"] == "trusted":
        raw = source_text(ws, store, req.data["source"])
    own = "\n".join(part for part in (str(req.data.get("note") or ""), raw) if part.strip())
    people = PacketPeople(store, cfg)
    learned = _learned(store, cfg, kind, people, projects=[], source=None, text=own, today=today)
    instructions = render(kind.prompt, {"assistant_name": cfg.workspace.assistant_name}, ws.root, kind.prompt_file)
    stable = "\n\n".join(
        part
        for part in (
            "# Op reference\n" + reference_for(list(kind.ops), store.plugins.ops, reach=reach_choices(store.plugins)),
            "# Practice\n" + _guidance(kind),
            learned.stable,
            "# Open actions\n" + _open_actions(store, people, today=today),
            "# Open questions\n" + _open_questions(store, people, None, cfg.dispatch.knowledge.question_body_chars),
            "# People\n" + _people(store, cfg),
            "# Projects\n" + _projects(store, cfg),
        )
        if part.strip()
    )
    side_name = sides.side_names(view, cfg).get(req.data["side"], req.data["side"])
    request = "\n\n".join(
        part
        for part in (
            f"Today is {today.isoformat()} ({today.strftime('%A')}).",
            learned.per_input,
            f"The person chose {neutralize(side_name)} as the side this work is for.",
            f"<note>\n{neutralize(own)}\n</note>" if own.strip() else "",
            "Write what was asked, for that side only.",
        )
        if part
    )
    task = replace(_task(cfg, store, kind, instructions, stable, request), knowledge=learned.log.model_dump())
    return Packet(
        task,
        own or words,
        Cleaned(own, 0, 0, False, 0),
        str(req.data.get("note") or ""),
        too_long=False,
        untrusted_material=False,
        cites=f"{TASK}:{req.id}",
        data_level=_data_level(store, req.data),
        knowledge=learned.log,
    )
