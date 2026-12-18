"""From a private discussion to scoped work (design 6.25, "From a private discussion to scoped work").

A conversation is private: its messages, answers and summaries never become work by themselves. The person turns it into
work on one side by confirming an instruction (it starts as their own latest message, never the assistant's words) and
ticking the originals that may go with it, which are saved inputs the conversation drew on and that sit on that side.
The server decides what goes: whatever the screen sent is checked here, against what the conversation drew on and the
side's own reading rule (`engine.pointed_parts`, through `engine.provenance.search_sides`), and again when the
work runs.

The request it makes is a note bound to the side (`origin: pm`, the instruction as its note, the originals as
`included`). Its packet holds the instruction and those originals and nothing of the conversation. The conversation
stays open and unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from engine import conversation_sources as sources
from engine import pointed_parts, provenance, sides
from engine.conversation_sources import Drew
from engine.storage import StoreError, WriteContext

_PM = WriteContext(actor="pm", trust="trusted", op="conversation.work")
#: The longest instruction one piece of work takes; the request route declares the same limit.
INSTRUCTION_CHARS = 4000


@dataclass(frozen=True)
class Step:
    side: str
    side_name: str
    #: The person's own latest message, to edit and confirm.
    instruction: str
    #: The originals that may go: on the side, each ticked by the person.
    goes: list[Drew]
    #: Originals on another side, each by its title when the person may see it there, else None.
    stays_out: list[str | None]
    #: What stays private: how many messages and answers the conversation holds.
    messages: int
    answers: int


def _side(view: Any, cfg: Any, choice: str | None) -> str:
    found = sides.resolve_side(view, cfg, choice)
    if found is None:
        raise StoreError("Pick a side to make this work on.")
    return found


def _bound(side: str) -> dict[str, Any]:
    return {"task": "notes", "origin": "pm", "side": side}


def _visible(store: Any, cfg: Any, kind: str, record_id: str | None, thread: str | None, side: str | None) -> bool:
    """Whether the person may see an input on `side` from this conversation: its own reach includes the side."""
    if thread is not None or record_id is None:
        reach = provenance.search_sides(store, cfg, {"task": "ask"})
    else:
        reach = provenance.search_sides(store, cfg, {"task": "ask", "about": {"kind": kind, "id": record_id}})
    return reach is None or (side is not None and side in reach)


def step(
    ws: Any, store: Any, cfg: Any, kind: str, record_id: str | None, side: str | None, *, thread: str | None = None
) -> Step:
    """What the person is shown before anything is made: the instruction, the originals that may go, the ones that stay
    out, and what stays private. Nothing is made and nobody is called."""
    view = store.read()
    chosen = _side(view, cfg, side)
    turns = sources.turns_of(view, kind, record_id, thread=thread)
    drew = sources.drew_on(ws, store, cfg, kind, record_id, thread=thread)
    goes = [d for d in drew if d.side == chosen]
    out = [d for d in drew if d.side != chosen]
    latest = str(turns[-1].data.get("note") or "") if turns else ""
    return Step(
        side=chosen,
        side_name=sides.side_name_of(view, cfg, chosen) or "",
        instruction=latest,
        goes=goes,
        stays_out=[d.title if _visible(store, cfg, kind, record_id, thread, d.side) else None for d in out],
        messages=len(turns),
        answers=sum(1 for t in turns if view.find("answer", {"request": t.id})),
    )


def make(
    ws: Any,
    store: Any,
    cfg: Any,
    kind: str,
    record_id: str | None,
    *,
    side: str | None,
    instruction: str,
    originals: list[str],
    now: str,
    thread: str | None = None,
) -> str:
    """Confirm the step: one request bound to the side, with the instruction as its note and the ticked originals as its
    parts. Refused, with nothing made, when the instruction is empty or too long, an original is not one the
    conversation drew on, or one is not on the side (the side's own reading rule decides, never the screen). Returns the
    request's id."""
    view = store.read()
    chosen = _side(view, cfg, side)
    words = instruction.strip()
    if not words:
        raise StoreError("Say what the work is before making it.")
    if len(words) > INSTRUCTION_CHARS:
        raise StoreError(f"Keep the instruction to {INSTRUCTION_CHARS} characters.")
    wanted = list(dict.fromkeys(originals))
    drew = {d.source for d in sources.drew_on(ws, store, cfg, kind, record_id, thread=thread)}
    maximum = cfg.steward.conversation.pointed_parts
    if len(wanted) > maximum:
        raise StoreError(f"At most {maximum} originals can go with one piece of work.")
    request = {**_bound(chosen), "note": words, "included": wanted}
    read = pointed_parts.carried(ws, store, cfg, request, wanted)
    allowed = {r.source for r in read.read}
    if any(s not in drew or s not in allowed for s in wanted):
        raise StoreError("One of those originals can't go with work on that side.")
    with store.transaction() as tx:
        made = tx.create(
            "request",
            {
                **_bound(chosen),
                "note": words,
                "state": "queued",
                "waiting": "With the assistant, starting now",
                "created_at": now,
                "included": wanted,
                **({"pointed": read.as_record()} if wanted else {}),
            },
            _PM,
        )
    return made.id
