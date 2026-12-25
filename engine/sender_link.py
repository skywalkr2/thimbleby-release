"""A sender a person saved with only a name, offered by rule (design 6.34, S-1008).

A message from "Name <address>" whose name is one person saved with no address, on the input's side, never matches
them on the name's word (`engine/names.py`). Instead their address is offered as an ordinary `person.contact` op, which
waits for the person's yes like any way to reach someone; the hold says it saves the address and links the message.
Once saved, the address finds them in every view that reads the message. A rule on the From line, with no AI.

Until the answer, nothing in the message is taken as theirs: a step that names them waits on that one question and comes
in with the yes (`waiting_on`). A no is kept as a fact about the person that holds the address (`other_sender`), so mail
from it is never theirs and is never asked about again (S-1989)."""

from __future__ import annotations

from typing import Any

from engine import reply_lines
from engine.names import entry_parts
from engine.ops import (
    ActDraftOp,
    ActionAddOp,
    ActionOwnersOp,
    EvidenceIn,
    FactOp,
    OpModel,
    PersonAwayOp,
    PersonContactOp,
    QuestionAddOp,
    RecordSetOp,
)
from engine.sides import word

#: Why a sender's address offered for a person saved with only a name waits: what yes does.
WAITS = "This may be someone you saved with only a name. Save their email and link this message?"


def from_line(raw_input: str) -> str:
    """The From entry a message starts with, or an empty string."""
    head = reply_lines.leading_headers(raw_input)
    return ((head[0].get("from") if head else None) or "").strip()


def doubts(view: Any, people: Any, sender: str) -> tuple[str | None, str | None]:
    """Whether the sender of an input may be someone on file that only shares their name: (the person they may be,
    None) while the person hasn't said, (None, the person they are not) once they said no, (None, None) otherwise."""
    if not sender:
        return None, None
    named = people.named_beside_new_address(sender)
    if named is None:
        return None, None
    if answered_no(view, named, sender):
        return None, named
    return people.saved_by_name_only(sender), None


def _address_of(entry: str) -> str:
    return entry_parts(entry)[1].strip().lower()


def answered_no(view: Any, person: str, sender: str) -> Any | None:
    """The fact that keeps the person's answer that mail from this sender's address is not from this person, or
    None."""
    address = _address_of(sender)
    kept = view.find("fact", {"about": person}) if address else []
    return next((f for f in kept if f.data.get("other_sender") == address), None)


def keep_no(tx: Any, cfg: Any, outcome: dict[str, Any], source: str | None, w: Any, today: Any) -> None:
    """Keep the person's no to a sender's address offered for someone (one fact per person and address)."""
    op = outcome["op"]
    person = tx.get("person", op["person"])
    if person is None or answered_no(tx, op["person"], op["value"]) is not None:
        return
    text = word(cfg, "sender.someone_else").format(address=op["value"], name=person.data["full_name"])
    tx.create(
        "fact",
        {
            "text": text,
            "about": op["person"],
            "other_sender": _address_of(op["value"]),
            "basis": "person",
            "source": source,
            "as_of": today,
        },
        w,
    )


def step_in(outcomes: list[dict[str, Any]]) -> int | None:
    """The place of the step that offers the sender's address for someone among a change's steps, or None."""
    return next((o["index"] for o in outcomes if is_offer(o)), None)


def is_offer(outcome: dict[str, Any]) -> bool:
    """Whether a change's step is the question of whether the sender is someone on file."""
    return (outcome.get("op") or {}).get("op") == "person.contact" and any(
        p.get("message") == WAITS for p in outcome.get("problems") or []
    )


def waiting_on(outcomes: list[dict[str, Any]], outcome: dict[str, Any]) -> bool:
    """Whether a held step waits only on that question, which is still open: it is asked once, on its own row."""
    n = outcome.get("waits_for")
    return (
        outcome.get("status") == "held"
        and n is not None
        and 0 <= n < len(outcomes)
        and outcomes[n].get("status") == "held"
        and is_offer(outcomes[n])
    )


def said_yes(outcomes: list[dict[str, Any]]) -> str | None:
    """The person the sender of a change's input is on the person's word: they said yes to the question, or None."""
    n = step_in(outcomes)
    return outcomes[n]["op"]["person"] if n is not None and outcomes[n]["status"] == "applied" else None


def settle_doubt(view: Any, people: Any, outcomes: list[dict[str, Any]]) -> int | None:
    """Give `people` what a change's own question of who the sender is came to, for when the input's text isn't at
    hand: still open, or answered no. Returns the place of the question while it is open."""
    n = step_in(outcomes)
    if n is None:
        return None
    offer = outcomes[n]
    person = offer["op"]["person"]
    if offer["status"] == "held":
        people.unsure_sender, people.other_sender = person, None
        return n
    if answered_no(view, person, offer["op"]["value"]) is not None:
        people.unsure_sender, people.other_sender = None, person
    return None


def without_their_id(op: OpModel, people: Any) -> OpModel | None:
    """A step of an input whose sender only shares the name of someone on file, with that person's id written as their
    name, so the name waits for the answer as any name does. What a fact says is credited to nobody meanwhile. Once the
    person said the sender is someone else, a fact isn't about them either, and a detail offered for them is left out
    (None)."""
    person = people.unsure_sender or people.other_sender
    if person is None or person not in people.records:
        return op
    name = people.records[person]["full_name"]

    def named(written: str | None) -> str | None:
        return name if written == person else written

    if isinstance(op, PersonContactOp):
        return None if people.other_sender == op.person else op
    if isinstance(op, FactOp):
        changed: dict[str, Any] = {}
        if op.said_by and people.means_sender(op.said_by):
            changed["said_by"] = None
        if op.about is not None and op.about == people.other_sender:
            changed["about"] = None
        return op.model_copy(update=changed) if changed else op
    if isinstance(op, ActionAddOp):
        changed = {"owners": [named(o) for o in op.owners], "promised_to": [named(o) for o in op.promised_to]}
        if op.said_by == person:
            changed["said_by"] = name
        return op.model_copy(update=changed)
    if isinstance(op, ActionOwnersOp):
        return op.model_copy(update={"owners": [named(o) for o in op.owners]})
    if isinstance(op, QuestionAddOp):
        return op.model_copy(update={"to": named(op.to)})
    if isinstance(op, ActDraftOp):
        to = [r.model_copy(update={"person": named(r.person)}) for r in op.target.recipients]
        return op.model_copy(update={"target": op.target.model_copy(update={"recipients": to})})
    return op


def is_about(op: OpModel, person: str | None) -> bool:
    """Whether a step changes what is kept about this person, or keeps a fact about them, by their id."""
    if person is None:
        return False
    if isinstance(op, FactOp):
        return op.about == person
    if isinstance(op, PersonAwayOp):
        return op.person == person
    return isinstance(op, RecordSetOp) and op.kind == "person" and op.id == person


def proposals(raw_input: str, view: Any, cfg: Any, people: Any, kind: str | None, ops: list[OpModel]) -> list[OpModel]:
    """The `person.contact` op that offers a message's From address for the one person saved with only that name, as a
    list of zero or one. None when the workspace has no email kind, the message has no From line or was sent by the
    person, the name is not exactly one such person, or the answer already offers an address for them."""
    sender = from_line(raw_input)
    if kind is None or not sender or reply_lines.sent_by_me(view, cfg, sender):
        return []
    person = people.saved_by_name_only(sender)
    if person is None or view.get("person", person) is None or answered_no(view, person, sender) is not None:
        return []
    address = sender.rpartition("<")[2].rstrip(">").strip() if "<" in sender else sender
    if "@" not in address:
        return []
    if any(isinstance(op, PersonContactOp) and op.person == person and "@" in op.value for op in ops):
        return []
    return [PersonContactOp(person=person, kind=kind, value=address, evidence=EvidenceIn(quote=f"From: {sender}"))]


def is_sender_link(view: Any, raw_input: str, op: Any) -> bool:
    """Whether a contact op offers the input's own From address for a person saved with no address: its hold says it
    links the message."""
    if not isinstance(op, PersonContactOp) or "@" not in op.value:
        return False
    sender = from_line(raw_input)
    found = view.get("person", op.person)
    if not sender or found is None or op.value.casefold() not in sender.casefold():
        return False
    from engine.contacts import all_values

    return not any("@" in v for v in all_values(found.data.get("how_to_reach")))
