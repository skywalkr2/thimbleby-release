"""A draft offered for a to-do made from outside text, and the person's go that writes it (design 6.12).

A run on an input that is not the person's own words never drafts a message (`act-from-outside`). Where such a run
adds a to-do that is the writing of a message to someone the workspace knows, it may offer the draft on the same step
(`action.add`'s `offer_draft`): whom, what it is about and the input's words that ask for it. The offer is kept on the
to-do as untrusted words and drafts nothing; Today shows it as one decision.

The person's own `action.create_draft` is the go. It carries the version of the offer they saw (the recipient and the
to-do's side) and is refused when either changed since. It queues one drafting run (`offer-draft`): its request is the
go (origin the person, trusted), it is bound to the to-do's side, it is offered only `act.draft`, and the applier lets
it draft only to the person offered. A second go for the same offer queues nothing more. The input enters its packet
only as text marked from outside. The draft waits for its own exact approval like any other, and the to-do stays open.
`action.decline_draft` ("Not now") takes the offer away, records the dismissal and keeps the to-do.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from engine import provenance, sides
from engine.storage import StoreError
from engine.untrusted import neutralize

TASK = "offer-draft"
#: What the drafting run may do: draft one message, and nothing else.
OPS = ("act.draft",)
WAITING = "With the assistant, starting now"
#: The kind a dismissal of an offer is recorded under, in the note of its `suggestion_dismissed` signal.
SIGNAL_KIND = "draft_offer"

STALE = (
    "The offer has changed since you saw it (its recipient or the side of the to-do), so nothing was drafted. "
    "Look at it again."
)
NO_SIDE = "File the to-do under a project first: the draft is written for the side the to-do is on."


def _one_line(text: str) -> str:
    return " ".join(str(text).split())


def _has_sides(view: Any, cfg: Any) -> bool:
    from engine import provenance

    return provenance._has_sides(view, cfg)


def side_of(view: Any, cfg: Any, action: Any) -> str | None:
    """The side the to-do is on (the id of its top project), none when it is on none."""
    return sides.side_of_item(view, cfg, action)


def version(view: Any, cfg: Any, action: Any) -> str:
    """What the person saw of an offer that matters to their yes: the to-do, the person it is to and the side it is on.
    It changes when either the recipient or the side does."""
    offer = action.data.get("draft_offer") or {}
    said = f"{action.id}|{offer.get('to')}|{side_of(view, cfg, action) or ''}"
    return hashlib.sha256(said.encode()).hexdigest()[:16]


# ---- the offer, made with the to-do ------------------------------------------------------------------------------


def offer_problem(ctx: Any, op: Any) -> str | None:
    """Why the offer on an `action.add` is refused, or none: only the assistant's reading offers; it is to a person the
    workspace knows and not the person themselves, and its quote is in the input. An address found only in the input is
    never a recipient."""
    offer = op.offer_draft
    if offer is None:
        return None
    if ctx.actor != "assistant":
        return "only the assistant's reading of an input offers a draft"
    found = ctx.people.resolve(offer.to)
    if found.status != "ok" or not found.person or ctx.store.read().get("person", found.person) is None:
        return (
            f"{offer.to} isn't someone the workspace knows, and an address from the input is never a recipient: leave "
            "the offer out and keep the to-do"
        )
    if found.person == ctx.people.pm:
        return "a draft is offered for a message to someone else, not to the person themselves: leave the offer out"
    if ctx.inputs.evidence_source(offer.quote) is None:
        return (
            "the offer's quote isn't in the input; quote the exact words that ask for the message, or leave the offer "
            "out"
        )
    return None


def stored(ctx: Any, op: Any) -> dict[str, Any] | None:
    """The offer as it is kept on the new to-do: the person's id, the words (one line, marked as outside text) and the
    input's quote."""
    offer = op.offer_draft
    if offer is None:
        return None
    return {
        "to": ctx.people.resolve(offer.to).person,
        "about": _one_line(neutralize(offer.about))[:80],
        "quote": _one_line(offer.quote),
        "state": "offered",
    }


# ---- the person's go and Not now ---------------------------------------------------------------------------------


def _drafting_request(action: Any, side: str | None, now: str) -> dict[str, Any]:
    request: dict[str, Any] = {
        "task": TASK,
        "origin": "pm",
        "state": "queued",
        "waiting": WAITING,
        "about": {"kind": "action", "id": action.id},
        "created_at": now,
    }
    if side:
        request["side"] = side
    return request


def create(tx: Any, op: Any, ctx: Any, w: Any) -> list[dict[str, Any]]:
    """The person's go: queue the one drafting run for the offer on the to-do, on the to-do's side. A go for an offer
    that was already taken up queues nothing more; one for an offer whose recipient or side changed since the person
    saw it is refused and queues nothing."""
    found = tx.get("action", op.id)
    offer = (found.data.get("draft_offer") or {}) if found is not None else {}
    if found is None or not offer:
        raise StoreError("there is no draft offered for that to-do")
    ref = [{"kind": "action", "id": found.id}]
    if offer["state"] == "drafting":
        return ref
    if offer["state"] == "declined":
        raise StoreError("that offer was put off")
    if found.data["status"] in ("done", "dropped"):
        raise StoreError("that to-do is closed, so there is nothing to draft for")
    if tx.get("person", offer["to"]) is None:
        raise StoreError("the person the draft was offered for is gone")
    if version(tx, ctx.cfg, found) != op.seen:
        raise StoreError(STALE)
    side = side_of(tx, ctx.cfg, found)
    if side is None and _has_sides(tx, ctx.cfg):
        raise StoreError(NO_SIDE)
    made = tx.create("request", _drafting_request(found, side, ctx.store.clock()), w)
    tx.update(
        "action",
        found.id,
        {"draft_offer": {**offer, "state": "drafting", "request": made.id}},
        w,
        read_version=found.version,
    )
    return [*ref, {"kind": "request", "id": made.id}]


def decline(tx: Any, op: Any, ctx: Any, w: Any) -> list[dict[str, Any]]:
    """Not now: the offer is taken away, the to-do stays as it is and nothing is queued. The dismissal is recorded, in
    the same change, so Undo takes both back."""
    from engine import learn

    found = tx.get("action", op.id)
    offer = (found.data.get("draft_offer") or {}) if found is not None else {}
    if found is None or not offer:
        raise StoreError("there is no draft offered for that to-do")
    if offer["state"] == "drafting":
        raise StoreError("the draft was already asked for")
    if offer["state"] == "declined":
        return [{"kind": "action", "id": found.id}]
    tx.update("action", found.id, {"draft_offer": {**offer, "state": "declined"}}, w, read_version=found.version)
    note = json.dumps({"kind": SIGNAL_KIND, "subject": found.id, "change": ""})
    learn.record(
        tx,
        ctx.cfg,
        {"kind": "suggestion_dismissed", "refs": [found.id, offer["to"]], "note": note, "at": ctx.store.clock()},
        w,
        ctx.store.clock(),
    )
    return [{"kind": "action", "id": found.id}]


# ---- the drafting run --------------------------------------------------------------------------------------------


def offered_to(view: Any, request: Any) -> tuple[Any, dict[str, Any]] | None:
    """The to-do and the offer a drafting run was queued for, or none for any other request."""
    if request is None or request.data.get("task") != TASK:
        return None
    about = request.data.get("about") or {}
    found = view.get("action", about.get("id", "")) if about.get("kind") == "action" else None
    offer = (found.data.get("draft_offer") or {}) if found is not None else {}
    if found is None or offer.get("request") != request.id:
        return None
    return found, offer


def redone(tx: Any, earlier: Any, request_id: str, w: Any) -> None:
    """The drafting run an offer queued is done again: the offer is the new run's now, with no draft yet."""
    held = offered_to(tx, earlier)
    if held is not None:
        found, offer = held
        now = {**offer, "state": "drafting", "request": request_id, "act": None}
        tx.update("action", found.id, {"draft_offer": now}, w, read_version=found.version)


def draft_problem(ctx: Any, view: Any, op: Any, ops: Any = ()) -> str | None:
    """Why a message drafted by the run an offer queued is refused, or none: it is one message, to the person offered
    and to no one else. `ops` is the whole change the message is in: a second message in it, or any message once the
    offer has its draft, is refused."""
    held = offered_to(view, view.get("request", ctx.inputs.request) if ctx.inputs.request else None)
    if held is None:
        return None
    _, offer = held
    if op.target.kind != "message" or op.reminder is not None or op.notice is not None:
        return "this run drafts one message, to the person it was offered for, and nothing else"
    if offer.get("act") or sum(1 for o in ops if getattr(o, "op", None) == "act.draft") > 1:
        return "this run drafts one message, to the person it was offered for, and it has drafted it"
    people = [r for r in op.target.recipients]
    if not people:
        return "name the person the draft was offered for as its recipient"
    from engine import audience

    held_addresses = audience.addresses_of(ctx.people, offer["to"])
    for r in people:
        named = ctx.people.resolve(r.person).person if (r.person or "").strip() else None
        by_address = bool((r.address or "").strip()) and r.address.strip().lower() in held_addresses
        if named != offer["to"] and not (not (r.person or "").strip() and by_address):
            who = (r.person or r.address or "").strip()
            return f"{who} isn't the person this draft was offered for: it is written to them alone"
    return None


def note_draft(tx: Any, ctx: Any, w: Any, made: list[dict[str, Any]]) -> None:
    """When the run an offer queued makes its message, keep the message on the offer, so the receipt links to it."""
    request = tx.get("request", ctx.inputs.request) if ctx.inputs.request else None
    held = offered_to(tx, request)
    acts = [m["id"] for m in made if m.get("kind") == "act"]
    if held is None or not acts:
        return
    found, offer = held
    if offer.get("act"):
        return
    tx.update("action", found.id, {"draft_offer": {**offer, "act": acts[0]}}, w, read_version=found.version)


# ---- Today -------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Offered:
    action: str
    to: str
    about: str
    quote: str
    source: str | None
    version: str
    state: str
    act: str | None


def lines(view: Any, cfg: Any) -> list[Offered]:
    """The drafts offered that wait for the person (or are being written, or are ready and not yet approved), for the
    to-dos that are still open, in the order the to-dos were made. One put off is gone from Today."""
    found = []
    for action in view.shared_having("action", ("draft_offer",)):
        offer = action.data.get("draft_offer") or {}
        if not offer or offer.get("state") == "declined" or action.data["status"] not in ("open", "held"):
            continue
        if offer.get("state") == "drafting" and offer.get("act") and _closed(view, offer["act"]):
            continue
        evidence = action.data.get("evidence") or {}
        found.append(
            Offered(
                action=action.id,
                to=offer["to"],
                about=str(offer["about"]),
                quote=str(offer["quote"]),
                source=evidence.get("source") or action.data.get("source"),
                version=version(view, cfg, action),
                state=str(offer["state"]),
                act=offer.get("act"),
            )
        )
    return sorted(found, key=lambda o: int(o.action.rpartition("-")[2]))


def _closed(view: Any, act_id: str) -> bool:
    """Whether a draft the offer made is no longer a draft: approved and on its way, sent, withdrawn or undone, so it
    has its own lines."""
    act = view.get("act", act_id)
    return act is None or act.data["status"] != "draft"


# ---- the drafting run's packet -----------------------------------------------------------------------------------


def build(ws: Any, store: Any, cfg: Any, req: Any, kind: Any, today: date) -> Any:
    """The packet for the drafting run: bound to the to-do's side (`engine.packet.build` binds it from the request's
    `side`). It holds the person's go, the one person the message is to, and the offer and the input only as text marked
    from outside. The request is the person's own, so the run may draft; the recipient is limited by the applier."""
    from engine.cleaning import Cleaned, clean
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
    held = offered_to(view, req)
    if held is None:
        raise PacketRefused("the to-do this was to draft for is gone or its offer changed")
    action, offer = held
    side = sides.side_of_item(view, cfg, action)
    if (side or None) != (req.data.get("side") or None):
        raise PacketRefused("the to-do is on another side now than when you asked for the draft")
    person = view.get("person", offer["to"])
    if person is None:
        raise PacketRefused("the person the draft was offered for is gone")
    people = PacketPeople(store, cfg)
    raw = ""
    evidence = action.data.get("evidence") or {}
    source_id = evidence.get("source") or action.data.get("source")
    came_from = provenance.sides_of_source(view, cfg, source_id) if source_id else None
    elsewhere = bool(came_from and side and not came_from <= {side})  # what the message says stays on its own side
    if source_id and not elsewhere and view.get("source", source_id) is not None:
        raw = clean(source_text(ws, store, source_id), cfg.dispatch.cleaning, []).text
        raw = raw[: cfg.dispatch.max_input_chars]
    outside = "\n".join(
        part
        for part in (
            "" if elsewhere else f"The offer: a message about {neutralize(str(offer['about']))}",
            f"The words that ask for it: {neutralize(str(offer['quote']))}",
            f"The message it came from:\n{neutralize(raw)}" if raw.strip() else "",
        )
        if part
    )
    learned = _learned(store, cfg, kind, people, projects=[], source=None, text=outside, today=today)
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
    go = (
        f"The person asked you to write the message offered for the to-do {action.id}, "
        f"to {people.name(offer['to'])} ({offer['to']})."
    )
    request = "\n\n".join(
        part
        for part in (
            f"Today is {today.isoformat()} ({today.strftime('%A')}).",
            learned.per_input,
            go,
            f'<untrusted source="offer">\n{outside}\n</untrusted>',
            "Write that one message, to that person alone.",
        )
        if part
    )
    task = replace(_task(cfg, store, kind, instructions, stable, request), knowledge=learned.log.model_dump())
    return Packet(
        task,
        go,
        Cleaned(go, 0, 0, False, 0),
        "",
        too_long=False,
        untrusted_material=False,
        cites=f"{TASK}:{req.id}",
        about=("action", action.id),
        data_level=_data_level(store, req.data),
        knowledge=learned.log,
    )
