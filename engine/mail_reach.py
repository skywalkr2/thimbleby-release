"""Whose mail a lesson is for (design 6.22).

What one correction of a message teaches is kept for that message's sender and that conversation, never for every
message of its kind. The app writes the sender and the conversation on the lesson itself (`KnowledgeRecord.mail`), from
the message that was corrected, so the assistant's answer can't widen them. A lesson with none is for any mail.

A run is given such a lesson only when its input is from that sender or in that conversation (`covers`), so nothing a
stranger sends is ever handled by it. Plain functions over a read of the records, with no AI.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from typing import Any

#: An address as a lesson's line may show it: nothing in it can close a marking or start a sentence.
_ADDRESS = re.compile(r"^[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9.-]+$")


@dataclass(frozen=True)
class Mail:
    """The message a run reads: its sender's address (none for the person's own mail or an unknown sender), the ids of
    the message and of those it answers, and the projects it is about."""

    sender: str | None = None
    messages: frozenset[str] = frozenset()
    projects: frozenset[str] = field(default_factory=frozenset)

    def __bool__(self) -> bool:
        return bool(self.sender or self.messages)


def of_item(view: Any, cfg: Any, data: Mapping[str, Any], projects: Collection[str] = ()) -> Mail:
    """The message an item (a request, a to-do, anything that names its source) came from."""
    from engine import filing

    talk = filing.talk_of(view, cfg, dict(data))
    sender = next((s for s in talk["senders"] if _ADDRESS.match(s)), None)
    return Mail(sender, frozenset(talk["messages"]), frozenset(projects))


def of_snapshot(view: Any, cfg: Any, snapshot: Any) -> Mail:
    """The message a held mail item is, whether or not it was handed in."""
    from engine.mail_addresses import name_and_address
    from engine.reply_lines import sent_by_me

    message = snapshot.data.get("message") or {}
    header = str(message.get("sender") or "")
    address = name_and_address(header)[1].strip().lower()
    known = bool(_ADDRESS.match(address)) and not sent_by_me(view, cfg, header)
    ids = [i for i in (message.get("message_id"), *(message.get("references") or [])) if i]
    return Mail(address if known else None, frozenset(str(i) for i in ids))


def stored(mail: Mail) -> dict[str, Any] | None:
    """What a lesson keeps of the message it was learned from, or None when nothing names it."""
    return {"sender": mail.sender, "messages": sorted(mail.messages)} if mail else None


def same_sender(one: Mapping[str, Any] | None, two: Mapping[str, Any] | None) -> bool:
    """Whether two lessons are for the same mail: the same sender, or, where no sender is known, one conversation."""
    if not one or not two:
        return not one and not two
    if one.get("sender") or two.get("sender"):
        return one.get("sender") == two.get("sender")
    return bool(set(one.get("messages") or []) & set(two.get("messages") or []))


def covers(reach: Mapping[str, Any] | None, scope_projects: Collection[str], mail: Mail | None) -> bool:
    """Whether a lesson kept for some mail is for this message: it is in that conversation, or from that sender and not
    about other projects than the lesson's."""
    if not reach:
        return True
    if mail is None:
        return False
    if mail.messages & set(reach.get("messages") or []):
        return True
    if not mail.sender or mail.sender != reach.get("sender"):
        return False
    return not scope_projects or not mail.projects or bool(set(scope_projects) & mail.projects)


def line_words(reach: Mapping[str, Any] | None) -> str:
    """What a lesson's line in a packet says of whose mail it is for; empty for a lesson for any mail."""
    if not reach:
        return ""
    sender = str(reach.get("sender") or "")
    return f" (only for mail from {sender})" if _ADDRESS.match(sender) else " (only for the conversation it came from)"
