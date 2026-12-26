"""What an earlier version left waiting for the person's OK, settled once (design 6.22).

Nothing learned waits in a list now: it is in use, or a step held for a yes says why it isn't. A workspace made before
that may hold entries in the status `proposed`. `settle` gives each its end, in one change the person can read and Undo
step by step: what only describes, and what the person's own acts taught, is in use; what would grant power or say
something else than what is in use, what repeats another entry, and what is only a value from one item is closed as not
used, where "Use again" brings it back. It runs at every start and once a day, so a workspace loaded from a file is
settled too, and changes nothing when nothing waits.

`settle_words` does the same for the questions an earlier version asked about what a word means in somebody else's
words, which are never asked now: each comes to what it would were its message read now, in use when it only describes
and otherwise kept as not used, with why.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from engine import addresses, held_lapse, knowledge, learning_effects, proposals
from engine.sides import word
from engine.storage import StoreError, WriteContext

VIA = "settle"
#: The op the ledger names a waiting step's own end by, with the step's place, so an Undo of it is never done over.
_TAKEN_IN = "word.taken_in"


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
        postal=addresses.address_patterns(cfg.language),
    ):
        return None
    twin = proposals.duplicate_of(view, found.kind, data, own_id=found.stored.id, cfg=cfg)
    if twin is not None and twin.data.get("status") == "active":
        return None  # it is in use already, or something else is in use for the same word
    return "correction" if corrected else "input"


def _said(used: int, closed: int) -> str:
    """The line that says how many came into use and how many were set aside."""
    return "learned.settled" if used and closed else "learned.settled_used" if used else "learned.settled_closed"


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
    return apply_as_engine(store, cfg, ops, word(cfg, _said(used, closed)).format(used=used, closed=closed), via=VIA)


def _outside_words(tx: Any, store: Any, cfg: Any, people: Any) -> list[tuple[Any, dict[str, Any], Any, Any, Any]]:
    """Each step that waits for a yes to what a word means in somebody else's words: its change, the step, and the op,
    the context and the standing it is judged with. Not one the person asked back, nor one that only explains a word
    in use, which is closed as settled (`held_lapse.settle`)."""
    from engine.applier import Context, Inputs, _standing
    from engine.ops import CHANGESET

    found = []
    for change in tx.shared_mentioning("changeset", '"glossary.add"'):
        for outcome in change.data.get("ops") or []:
            if not held_lapse.asks_a_word(outcome) or held_lapse.asked_back(tx, change, outcome):
                continue
            taken_in = f"{_TAKEN_IN}.{outcome['index']}#"
            if any(e["op"].startswith(taken_in) for e in tx.ledger(kind="changeset", record_id=change.id)):
                continue  # it was settled here once, and the person took that back
            if held_lapse.word_known(tx, cfg, change, outcome):
                continue
            request = tx.get("request", change.data["request"]) if change.data.get("request") else None
            source = request.data.get("source") if request is not None else None
            inputs = Inputs(change.data.get("request") or "", source, "", "", change.data["trust"])
            ctx = Context(store, cfg, people, (), inputs, actor="engine", via=VIA)
            try:
                op = CHANGESET.validate_python({"ops": [outcome["op"]]}).ops[0]
            except ValidationError:
                continue  # a step that can't be read any more is the person's to answer
            standing = _standing(tx, ctx, op)
            if knowledge.from_outside("glossary_entry", standing):
                found.append((change, outcome, op, ctx, standing))
    return found


def settle_words(store: Any, cfg: Any, now: datetime | None = None) -> str | None:
    """Give each question about what a word means in somebody else's words the end it would have were its message read
    now (`knowledge.apply`): in use, marked as learned from that message, or kept as not used with why. One change,
    with Undo for each. Then close the questions left about a word in use. A question that an Undo brought back stays.
    Returns the change's id, or None when nothing waited."""
    from engine.applier import Context, Inputs, OpOutcome, _record_changeset, _wctx
    from engine.names import People
    from engine.ops import CHANGESET

    now = now or datetime.now(UTC)
    made: str | None = None
    if any(
        held_lapse.asks_a_word(o)
        for change in store.read().shared_mentioning("changeset", '"glossary.add"')
        for o in change.data.get("ops") or []
    ):
        with store.transaction() as tx:
            people = People(store, cfg)
            waiting = _outside_words(tx, store, cfg, people)
            changeset_id = tx.new_id("changeset") if waiting else ""
            # Every question is closed before any is judged, so none is kept back as one the person already has.
            for step, (change, outcome, op, ctx, _) in enumerate(waiting):
                ends = _wctx(ctx, changeset_id, step, op)
                ends = replace(ends, trust="trusted", op=f"{_TAKEN_IN}.{outcome['index']}#{step}", evidence=None)
                held_lapse.close(tx, tx.get("changeset", change.id), {outcome["index"]: None}, now, ends)
            outcomes: list[Any] = []
            used = 0
            for step, (_, outcome, op, ctx, standing) in enumerate(waiting):
                label = outcome.get("label")
                try:
                    with tx.part():
                        records = knowledge.apply(tx, op, _wctx(ctx, changeset_id, step, op), standing)
                except StoreError as err:
                    outcomes.append(
                        OpOutcome(step, outcome["op"], "refused", f"op{step}", reason=str(err), label=label)
                    )
                    continue
                used += any(tx.get(r["kind"], r["id"]).data["status"] == "active" for r in records)
                outcomes.append(OpOutcome(step, outcome["op"], "applied", f"op{step}", records=records, label=label))
            if waiting:
                closed = len(waiting) - used
                key = _said(used, closed)
                summary = word(cfg, key).format(used=used, closed=closed)
                asked = {"task": "notes", "origin": "schedule", "state": "done", "note": summary}
                request = tx.create(
                    "request",
                    {**asked, "changeset": changeset_id, "created_at": store.clock()},
                    WriteContext("engine", "trusted", f"{VIA}.request"),
                )
                inputs = Inputs(request.id, None, "", "", "trusted")
                ctx = Context(store, cfg, people, (), inputs, actor="engine", via=VIA)
                answer = CHANGESET.validate_python({"summary": summary})
                seen = {"reviewed": True, "reviewed_by": "app"}
                _record_changeset(tx, changeset_id, answer, outcomes, "applied", [], ctx, None, now, seen)
                made = changeset_id
    held_lapse.settle(store, now)
    return made
