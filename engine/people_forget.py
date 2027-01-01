"""Forgetting a person (design 5.2, 12.4; S-0443 part 1): a recorded redaction of the person's own record.

The record stays, with its id, so every reference by id still holds. Its values are replaced by a marker, the ledger
gives up their earlier values, the earlier changes that quote them are scrubbed, and the readable export's history is
rebuilt as a fresh one. Nothing here brings a value back: an Undo of an earlier change to the person is refused
(`engine/redactions.py`). What else holds the person (their mail's text, the knowledge and the records that mention
them, evaluation cases) is reached by the same change (`engine/forget_reach.py`).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from engine.storage import Store, StoreError, WriteContext
from engine.storage.store import Tx

#: The name every forgotten person shows under; the screen says when they were forgotten.
FORGOTTEN_NAME = "Forgotten person"
#: The person's own values the forget blanks, each to its empty state. `full_name` takes the marker instead. The
#: registry of redacting ops (`engine/redactions.py`) reads this list, so the ledger gives up the same fields.
BLANKED: dict[str, Any] = {
    "first_name": None,
    "aliases": [],
    "alias_sides": [],
    "role": None,
    "how_to_reach": {},
    "why_they_matter": None,
    "relation": None,
    "away": [],
    "ext": {},
    # What they were on each side: the memberships, the flat values not yet on a side, and the sides themselves.
    "memberships": [],
    "org": None,
    "stands_for": None,
    "team": None,
    "stance": None,
    "track_only": False,
    "facts_side": None,
    "sides": [],
    "side": None,
    "not_same_as": [],
}
FORGET_FIELDS = ["full_name", *BLANKED]
#: What of an earlier change the same redaction reaches: the values its ops set and the words that name the person.
CHANGESET_FIELDS = ["ops", "summary", "topic"]
#: The field of a request that holds the summary of the change it answered, which the same redaction reaches.
REQUEST_FIELDS = ["note"]
#: The parts of an op that only say which record it is about; the rest of a touched change's op is blanked.
_OP_KEEPS = ("op", "record", "id", "person", "kind", "field", "read_version")


def forgotten_problem(view: Any, kind: str, record_id: str) -> str | None:
    """Why a change to this record is refused because the person was forgotten, or None."""
    if kind != "person":
        return None
    held = view.get("person", record_id)
    if held is not None and held.data.get("forgotten_on"):
        return f"person {record_id} was forgotten; their record can't be changed"
    return None


def forget_record(
    tx: Tx,
    person_id: str,
    ctx: WriteContext,
    *,
    read_version: int,
    today: str,
    store: Any,
    root: Path,
    you: str | None = None,
    with_named_mail: bool = False,
) -> None:
    """Forget a person inside the applier's transaction: the record's values are blanked and marked forgotten, the
    ledger gives up their earlier values, every earlier change that quotes them is scrubbed, and everything else that
    holds them is reached (`engine/forget_reach.py`). Refused when they were forgotten already."""
    from engine import forget_reach

    held = tx.get("person", person_id)
    if held is None:
        raise StoreError(f"there is no person {person_id}")
    if held.data.get("forgotten_on"):
        raise StoreError(f"person {person_id} was forgotten already")
    plan = forget_reach.plan_of(tx, person_id, root, you=you, with_named_mail=with_named_mail)
    names = plan.ids

    def weak_of(cs: Any) -> bool:
        return forget_reach.refers_to(cs.data.get("ops", []), plan.them)

    # Every ledger entry the forget gives up also loses its evidence quote.
    tx.blank_evidence = True
    tx.update(
        "person",
        person_id,
        {**BLANKED, "full_name": FORGOTTEN_NAME, "forgotten_on": today, "name_verified": True},
        ctx,
        read_version=read_version,
    )
    tx.redact_ledger("person", person_id, FORGET_FIELDS)
    _forget_joined(tx, plan.them - {person_id}, ctx, today)
    for cs in tx.list("changeset"):
        scrubbed = _scrub_changeset(cs.data, plan.them, names)
        if scrubbed:
            tx.update("changeset", cs.id, scrubbed, ctx, read_version=cs.version)
            tx.redact_ledger("changeset", cs.id, CHANGESET_FIELDS)
        # The request a change answered carries the same one-line summary as its note.
        request = tx.get("request", cs.data.get("request") or "")
        note = _say(request.data.get("note"), names, weak=weak_of(cs)) if request is not None else None
        if request is not None and note != request.data.get("note"):
            tx.update("request", request.id, {"note": note}, ctx, read_version=request.version)
            tx.redact_ledger("request", request.id, REQUEST_FIELDS)
    forget_reach.reach(tx, store, person_id, plan, ctx, root=root)
    # The ledger keeps the list of what was given up (ids and field names, never values), so the other computer's
    # comparison and an Undo read exactly what this forget redacted.
    tx.note_ledger(
        ctx,
        "person",
        person_id,
        tx.get("person", person_id).version,
        forget_reach.REACH_FIELD,
        forget_reach.reach_list(tx),
    )


def _forget_joined(tx: Tx, entries: frozenset[str], ctx: WriteContext, today: str) -> None:
    """Blank the removed entries that were joined into the forgotten person's own (`person.same`): they are theirs too.
    Each stays removed, and still says whose entry it became."""
    for entry in sorted(entries):
        held = tx.get("person", entry, include_deleted=True)
        if held is None or held.data.get("forgotten_on"):
            continue
        tx.undelete("person", entry, ctx, read_version=held.version)
        blank = {**BLANKED, "full_name": FORGOTTEN_NAME, "forgotten_on": today, "name_verified": True}
        done = tx.update("person", entry, blank, ctx, read_version=held.version + 1)
        tx.delete("person", entry, ctx, read_version=done.version)
        tx.redact_ledger("person", entry, FORGET_FIELDS)


def forget_person(
    ws: Any,
    store: Store,
    cfg: Any,
    person_id: str,
    *,
    read_version: int,
    summary: str,
    with_named_mail: bool = False,
) -> str:
    """The person's own forgetting of someone: one change, then the saved texts and stored files nothing holds any
    more are deleted, the private evaluation cases that hold them are removed, and the readable export is written again
    and its history rebuilt (`forget_cleanup.finish`; what a locked file or a crash leaves is finished at the next
    start). Refused before anything changes when the history can't be rebuilt. Returns the changeset id."""
    from engine import forget_cleanup, forget_reach
    from engine.applier import apply_as_person
    from engine.redactions import rebuild_problem

    why = rebuild_problem(ws)
    if why is not None:
        raise StoreError(why)
    with forget_cleanup.one_at_a_time(ws):
        view = store.read()
        before = forget_reach.held_by(view)
        plan = forget_reach.plan_of(
            view, person_id, ws.root, you=cfg.workspace.user.person, with_named_mail=with_named_mail
        )
        # What is left to do once the change is saved is written down first, so a crash or a file another program holds
        # is finished at the next start instead of leaving the person's copies behind.
        evals = forget_reach.plan_evals(ws.root, plan, as_left=forget_cleanup.evals_as_left(ws))
        forget_cleanup.note(ws, person_id, before, evals)
        try:
            with store.wiping():
                op = {"op": "person.forget", "person": person_id, "read_version": read_version}
                if with_named_mail:
                    op["with_named_mail"] = True
                cs_id = apply_as_person(store, cfg, [op], summary)
        except BaseException:
            forget_cleanup.drop(ws, person_id)
            raise
        forget_cleanup.finish(ws, store)
    return cs_id


def _say(text: Any, ids: Any, *, weak: bool = False) -> Any:
    """A text with the person's full name, addresses and numbers replaced by their markers (and their first name and
    aliases, with `weak`)."""
    if not isinstance(text, str) or not text:
        return text
    return ids.say(text, weak=weak)


def _scrub_changeset(data: dict[str, Any], them: frozenset[str], names: Any) -> dict[str, Any]:
    """The fields of an earlier change to write so it no longer holds the person, or an empty dict when it holds
    nothing of them. An op that is about the person keeps only which record it was about; every op's words (its label
    and the reason it was held) lose the person's names, and so do the change's summary and topic."""
    from engine.forget_reach import refers_to

    out: dict[str, Any] = {}
    outcomes = []
    # A change that refers to them by id is about them, so their first name and aliases in it are theirs too.
    weak = refers_to(data.get("ops", []), them)
    for outcome in data.get("ops", []):
        op = outcome.get("op") or {}
        about = any(
            i in them
            for i in ((op.get("record") or {}).get("id"), op.get("id"), op.get("person"))
            if isinstance(i, str)
        ) or any(r.get("id") in them for r in outcome.get("records") or [])
        new = {**outcome}
        if about:
            new["op"] = {k: v for k, v in op.items() if k in _OP_KEEPS}
        for key in ("label", "reason"):
            if about and key == "label":
                new[key] = None
            elif key in new:
                new[key] = _say(new[key], names, weak=weak)
        outcomes.append(new)
    if outcomes != data.get("ops", []):
        out["ops"] = outcomes
    for field in ("summary", "topic"):
        said = _say(data.get(field), names, weak=weak)
        if said != data.get(field):
            out[field] = said
    return out
