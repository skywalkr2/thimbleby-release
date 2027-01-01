"""An action handed to the assistant (design 6.7, 7.5): the person asks for the work an action stands for (a message, a
list, a page) to be drafted.

Handing one over queues one request for the `action-work` kind, which goes the usual way: estimated, held for the
person's go above the configured amount, run on the account the work's tier names. The answer is prose, filed as a
pending draft of the action's `work` text; nothing else changes. The action's words, owners, day and status stay the
person's, and the draft is theirs only once they accept it. Whatever the person does with the draft (keep part of it,
set it aside) is a correction, recorded where the text ops are applied.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from engine import asked_again, promises
from engine.storage import StoreError, WriteContext
from engine.texts import current, read_text, versions
from engine.untrusted import neutralize

TASK = "action-work"
_QUEUE = WriteContext(actor="pm", trust="trusted", op="action.hand_over")


def _handed_over(view: Any) -> list[Any]:
    """Every request for work on a to-do, matched in the database: the requests for other work are never parsed."""
    return view.find("request", {"task": TASK})


def _requests(view: Any, action_id: str) -> list[Any]:
    return [
        r
        for r in _handed_over(view)
        if (r.data.get("about") or {}).get("id") == action_id and not r.data.get("dismissed")
    ]


def pending_draft(view: Any, action_id: str) -> Any | None:
    """The draft of the action's work that waits for the person's review, if there is one."""
    waiting = [v for v in versions(view, "action", action_id, "work") if v.data["status"] == "pending"]
    return waiting[-1] if waiting else None


def _has_text(view: Any, action_id: str) -> bool:
    """Whether a text was written for the action: one the person took, or a draft that waits for their review."""
    return any(v.data["status"] in ("pending", "accepted") for v in versions(view, "action", action_id, "work"))


def two_texts(view: Any, kept: str, other: str) -> bool:
    """Whether a merge leaves the other to-do's text where it is, because the kept one has work of its own."""
    return _has_text(view, other) and (_has_text(view, kept) or with_the_assistant(view, kept))


def carry_over(tx: Any, kept: str, other: str, w: WriteContext) -> None:
    """A merge takes the work along: every version of the text written for the to-do merged away, and the requests for
    it, are the kept one's from now on, so a finished draft still waits for the person and one being written is filed
    where they look. A kept to-do with work of its own keeps that, and nothing is moved."""
    if _has_text(tx, kept) or with_the_assistant(tx, kept):
        return
    w = replace(w, op="work.moved" + (f"#{w.op.partition('#')[2]}" if "#" in w.op else ""))
    for version in versions(tx, "action", other, "work"):
        tx.update("text_version", version.id, {"owner_id": kept}, w, read_version=version.version)
    for r in _requests(tx, other):
        tx.update("request", r.id, {"about": {**r.data["about"], "id": kept}}, w, read_version=r.version)
    taken = tx.get("action", other)
    if taken.data.get("work"):
        mine = tx.get("action", kept)
        tx.update("action", kept, {"work": taken.data["work"]}, w, read_version=mine.version)
        tx.update("action", other, {"work": None}, w, read_version=taken.version)


def undo_problem(tx: Any, entries: list[dict[str, Any]]) -> str | None:
    """Why a merge that moved a text can't be taken back, or None: the text was used, changed or set aside where it
    went, or another was written there, so moving it back would leave the to-do with words of no version."""
    moved = [e for e in entries if e["kind"] == "text_version" and e["field"] == "owner_id" and e["version"] > 1]
    if not moved:
        return None
    ids = {e["record_id"] for e in moved}
    for e in moved:
        now = tx.get("text_version", e["record_id"], include_deleted=True)
        if now is None or now.deleted:
            return f"text_version {e['record_id']} changed since (deleted)"
        rows = tx.ledger(kind="text_version", record_id=now.id, fields=["status"])
        later = sorted((r for r in rows if r["version"] > e["version"]), key=lambda r: r["seq"])
        if later and later[0]["before"] != now.data["status"]:
            return f"text_version {now.id} changed since (status)"
        newer = [v for v in versions(tx, "action", now.data["owner_id"], "work") if v.id not in ids]
        if newer:
            return f"text_version {newer[0].id} was written since"
    return None


def filed_on(view: Any, request_id: str, draft: dict[str, Any]) -> dict[str, Any]:
    """Where a draft that is ready is filed: the record its request is about now, which is another one when the to-do
    it was asked for was merged away while it was written."""
    request = view.get("request", request_id)
    about = (request.data.get("about") or {}) if request is not None else {}
    if draft["kind"] != "action" or about.get("kind") != "action" or not about.get("id"):
        return draft
    return {**draft, "id": about["id"]}


def with_the_assistant(view: Any, action_id: str) -> bool:
    """Whether the assistant has this action's work in hand: a request it works on or that waits for the go, or a draft
    awaiting review. One that stopped is not: the work can be asked for again."""
    for r in _requests(view, action_id):
        if asked_again.in_hand(r.data) or (r.data["state"] == "review" and pending_draft(view, action_id) is not None):
            return True
    return False


def queue_in(tx: Any, action_id: str, note: str | None, clock: Any, ctx: WriteContext = _QUEUE) -> str:
    """Queue the request for the work an open action stands for inside a transaction already open; returns its id.
    Nothing about the action changes."""
    words = " ".join((note or "").split())[:2000] or None
    found = tx.get("action", action_id)
    if found is None:
        raise StoreError(f"there is no action {action_id}")
    if found.data["status"] != "open":
        raise StoreError("Only an open action can be handed to the assistant.")
    if with_the_assistant(tx, action_id):
        raise StoreError("The assistant already has this action's work in hand.")
    earlier = _requests(tx, action_id)
    made = tx.create(
        "request",
        {
            "task": TASK,
            "about": {"kind": "action", "id": action_id},
            "note": words or asked_again.note_of(earlier),
            "origin": "pm",
            "state": "queued",
            "waiting": "With the assistant, starting now",
            "created_at": clock(),
        },
        ctx,
    ).id
    asked_again.replace(tx, earlier, made)
    return made


def hand_over(store: Any, action_id: str, note: str | None = None) -> str:
    """Queue the request for the work an open action stands for; returns its id. Nothing about the action changes."""
    with store.transaction() as tx:
        return queue_in(tx, action_id, note, store.clock)


def draft_problem(view: Any, action_id: str) -> str | None:
    """Why the work of an action can't be drafted now, or None."""
    found = view.get("action", action_id)
    if found is None:
        return f"there is no action {action_id}"
    if found.data["status"] != "open":
        return "Only an open action can be handed to the assistant."
    if with_the_assistant(view, action_id):
        return "The assistant already has this action's work in hand."
    return None


def apply_op(tx: Any, op: Any, ctx: Any, w: WriteContext) -> list[dict[str, Any]]:
    """The `work.draft` op: queue the drafting request for the action, as the person's own."""
    made = queue_in(tx, op.id, op.note, ctx.store.clock, w)
    return [{"kind": "request", "id": made}]


@dataclass(frozen=True)
class Handed:
    """An action the assistant has in hand. `state`: working (queued or running), needs_go (held for the person's go,
    with the estimate when there is one) or draft (a draft waits for the person's review: `draft` is its version)."""

    action: str
    request: str
    state: str
    draft: str | None = None
    estimate_usd: float | None = None


def handed(view: Any) -> list[Handed]:
    """Every action the assistant has in hand, in the order they were handed over."""
    found = []
    for r in sorted(_handed_over(view), key=lambda r: (str(r.data["created_at"]), r.id)):
        about = r.data.get("about") or {}
        if r.data["task"] != TASK or about.get("kind") != "action" or r.data.get("dismissed"):
            continue
        action = about["id"]
        draft = pending_draft(view, action)
        if r.data["state"] in ("queued", "running"):
            found.append(Handed(action, r.id, "working"))
        elif r.data["state"] == "needs_you" and r.data.get("approval") == "required":
            found.append(Handed(action, r.id, "needs_go", estimate_usd=r.data.get("estimate_usd")))
        elif r.data["state"] == "review" and draft is not None:
            found.append(Handed(action, r.id, "draft", draft=draft.id))
    return found


def _marked(text: str) -> str:
    """Text that can't close the marking it sits in."""
    return neutralize(text)


def _day(value: Any) -> str:
    return value.isoformat() if isinstance(value, date) else str(value)


def describe(store: Any, cfg: Any, found: Any) -> str:
    """The action as the assistant is shown it: its words, day, project, who does it and is owed it, its notes and the
    words it came from. It is data, never instruction. Each free text in it can't close the marking it sits in, and a
    name read from outside is marked as outside content."""
    from engine.names import PacketPeople
    from engine.origin import marked_name

    view = store.read()
    people = PacketPeople(store, cfg)
    d = found.data
    project = view.get("project", d["project"]) if d.get("project") else None
    lines = [f"Action {found.id}: {_marked(d['text'])}"]
    if d.get("due"):
        lines.append(f"Due: {_day(d['due'])}")
    if project is not None:
        lines.append(f"Project: {marked_name(view, project, _marked(project.data['name']))}")
    owners = [people.name(o["person"]) for o in d.get("owners") or [] if o.get("person")]
    if owners:
        lines.append("Done by: " + ", ".join(owners))
    owed_to = [people.name(p) for p in d.get("promised_to") or []]
    if owed_to:
        lines.append(("Promised to: " if promises.promised(d) else "For: ") + ", ".join(owed_to))
    if d.get("notes"):
        lines.append(f"Notes: {_marked(d['notes'])}")
    quote = (d.get("evidence") or {}).get("quote")
    if quote:
        lines.append(f'The words it came from: "{_marked(quote)}"')
    return "\n".join(lines)


def build(ws: Any, store: Any, cfg: Any, req: Any, kind: Any, today: date) -> Any:
    """The packet for one run. Stable first: the instructions, the practice, what has been learned, the people and the
    projects. Then the request: the action as it is now (data, marked as from outside), the text kept so far when there
    is one, and the person's note."""
    from engine import areas
    from engine.cleaning import Cleaned
    from engine.dispatcher import _data_level
    from engine.names import PacketPeople
    from engine.packet import (
        DRAFT_RULE,
        Packet,
        PacketRefused,
        _guidance,
        _learned,
        _people,
        _projects,
        _task,
        note_blocks,
    )
    from engine.prompts import render

    about = req.data.get("about") or {}
    found = store.read().get("action", about.get("id")) if about.get("kind") == "action" else None
    if found is None:
        raise PacketRefused("the action this work was for is gone")
    if found.data["status"] != "open":
        raise PacketRefused("the action is no longer open")
    note = req.data.get("note") or ""
    shown = describe(store, cfg, found)
    kept = current(store.read(), "action", found.id, "work")
    kept_text = read_text(store, kept.data["sha256"]) if kept is not None else ""
    people = PacketPeople(store, cfg)
    learned = _learned(
        store,
        cfg,
        kind,
        people,
        projects=[found.data["project"]] if found.data.get("project") else [],
        source=None,
        text=f"{shown}\n{note}",
        today=today,
    )
    instructions = render(kind.prompt, {"assistant_name": cfg.workspace.assistant_name}, ws.root, kind.prompt_file)
    stable = "\n\n".join(
        part
        for part in (
            "# Practice\n" + _guidance(kind),
            learned.stable,
            "# People\n" + _people(store, cfg),
            "# Projects\n" + _projects(store, cfg, None, areas.reach(store.read(), [found.data.get("project")])),
        )
        if part.strip()
    )
    parts = [
        f"Today is {today.isoformat()} ({today.strftime('%A')}).",
        learned.per_input,
        f'# The action\n<untrusted source="records">\n{shown}\n</untrusted>',
        f"# The text so far, which you revise\n<text>\n{kept_text.strip()}\n</text>" if kept_text.strip() else "",
        *note_blocks(req.data, "# The person's note\n"),
        DRAFT_RULE,
    ]
    request = "\n\n".join(p for p in parts if p)
    task = replace(_task(cfg, store, kind, instructions, stable, request), knowledge=learned.log.model_dump())
    return Packet(
        task,
        request,
        Cleaned("", 0, 0, False, 0),
        note,
        too_long=False,
        untrusted_material=True,
        cites=f"action:{found.id}",
        about=("action", found.id),
        draft_base=kept.data["number"] if kept is not None else None,
        data_level=_data_level(store, req.data),
        knowledge=learned.log,
    )
