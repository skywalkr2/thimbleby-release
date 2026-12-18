"""A sender a person saved with only a name, offered by rule (design 6.34, S-1008).

A message from "Name <address>" whose name is one person saved with no address, on the input's side, never matches
them on the name's word (`engine/names.py`). Instead their address is offered as an ordinary `person.contact` op, which
waits for the person's yes like any way to reach someone; the hold says it saves the address and links the message.
Once saved, the address finds them in every view that reads the message. A rule on the From line, with no AI."""

from __future__ import annotations

from typing import Any

from engine import reply_lines
from engine.ops import EvidenceIn, OpModel, PersonContactOp

#: Why a sender's address offered for a person saved with only a name waits: what yes does.
WAITS = "This may be someone you saved with only a name. Save their email and link this message?"


def from_line(raw_input: str) -> str:
    """The From entry a message starts with, or an empty string."""
    head = reply_lines.leading_headers(raw_input)
    return ((head[0].get("from") if head else None) or "").strip()


def proposals(raw_input: str, view: Any, cfg: Any, people: Any, kind: str | None, ops: list[OpModel]) -> list[OpModel]:
    """The `person.contact` op that offers a message's From address for the one person saved with only that name, as a
    list of zero or one. None when the workspace has no email kind, the message has no From line or was sent by the
    person, the name is not exactly one such person, or the answer already offers an address for them."""
    sender = from_line(raw_input)
    if kind is None or not sender or reply_lines.sent_by_me(view, cfg, sender):
        return []
    person = people.saved_by_name_only(sender)
    if person is None or view.get("person", person) is None:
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
