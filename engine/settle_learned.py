"""What an earlier version left waiting for the person's OK, settled once (design 6.22).

Nothing learned waits in a list now: it is in use, or a step held for a yes says why it isn't. A workspace made before
that may hold entries in the status `proposed`. `settle` gives each its end, in one change the person can read and Undo
step by step: what only describes, and what the person's own acts taught, is in use; what would grant power or say
something else than what is in use, what repeats another entry, and what is only a value from one item is closed as not
used, where "Use again" brings it back. It runs at every start and once a day, so a workspace loaded from a file is
settled too, and changes nothing when nothing waits.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from engine import learning_effects, proposals
from engine.sides import word

VIA = "settle"


def in_use(view: Any, cfg: Any, found: proposals.Proposal) -> str | None:
    """How a waiting entry comes into use (`KnowledgeRecord.activated`), or None when it is closed as not used."""
    data = found.stored.data
    if found.kind == "rule":
        # A rule is the person's to make: only the one their own moves of a sender's mail stated is.
        return "person" if data.get("origin") == "assistant" and data["name"].startswith("filing-") else None
    # A marked guess was only ever made from one of the person's corrections, whether or not its signal is still kept.
    corrected = found.came_from == proposals.FROM_CORRECTION or bool(data.get("guess_until_kept"))
    if learning_effects.needs_yes(
        found.kind,
        data,
        corrected=corrected,
        own=data.get("origin") == "person",
        assistant=cfg.workspace.assistant_name,
    ):
        return None
    twin = proposals.duplicate_of(view, found.kind, data, own_id=found.stored.id, cfg=cfg)
    if twin is not None and twin.data.get("status") == "active":
        return None  # it is in use already, or something else is in use for the same word
    return "correction" if corrected else "input"


def settle(store: Any, cfg: Any, now: datetime | None = None) -> str | None:
    """Give every waiting entry its end, in one change. Returns the change's id, or None when nothing waited."""
    from engine.applier import apply_as_engine
    from engine.names import People

    view = store.read()
    every = [s for kind in proposals.KINDS for s in view.shared_valued(kind, "status", ("proposed",))]
    if not every:
        return None
    first = {
        p.stored.id: p for p in proposals.every_waiting(view, alike=cfg.dispatch.knowledge.discard_similarity, cfg=cfg)
    }
    when = (now or datetime.now(UTC)).isoformat()
    person = People(store, cfg).pm
    ops, used = [], 0
    for stored in every:
        how = in_use(view, cfg, first[stored.id]) if stored.id in first else None
        if how is None or (how == "person" and person is None):
            fields: dict[str, Any] = {"status": "expired"}
        else:
            own = how == "person"
            fields = {"status": "active", "kept_at": when, **({"kept_by": person} if own else {"activated": how})}
            used += 1
        ops.append(
            {
                "op": "record.edit",
                "record": {"kind": stored.kind, "id": stored.id},
                "fields": fields,
                "read_version": stored.version,
            }
        )
    closed = len(ops) - used
    key = "learned.settled" if used and closed else "learned.settled_used" if used else "learned.settled_closed"
    return apply_as_engine(store, cfg, ops, word(cfg, key).format(used=used, closed=closed), via=VIA)
