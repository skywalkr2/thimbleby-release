"""One message held by several of the person's mailboxes (design 6.2, 7.2).

A message the person sends from one of their mailboxes to another is kept by both, each copy under its mailbox's own
key and all with one Message-ID. It is one message: read once, whole, and as the person's own words. Two things can go
wrong, and this module holds the rule for each:

- **A copy that is only header lines** (a mailbox read by who, to whom and the subject alone) says nothing of what the
  message says, so it never stands for a copy that has the text.
- **The copy that arrived** carries no proof by itself that the person wrote it: any mail can say it is from them. It
  is theirs when the receiving service proved the sender and one of the mailboxes they send from holds the same
  message, with the same sender, among its sent mail (`sent_by_person`).
- **What the person sent** is always read. Whoever got it knows its Message-ID and can write the person's address, so
  only a copy known to be the same message stands in for one in their sent mail (`stands_for`)."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import Any

from engine import reply_lines, sides
from engine.mail_addresses import name_and_address, split


def headers_alone(text: str) -> bool:
    """Whether a message's text is nothing but its header lines."""
    head = reply_lines.leading_headers(text)
    return head is not None and bool(head[0].get("from")) and not head[1].strip()


def _sender(message: Mapping[str, Any] | None, author: str | None = None) -> str:
    written = str((message or {}).get("sender") or author or "")
    return name_and_address(written)[1].strip().casefold()


def sender_of_item(item: Any) -> str:
    """The address a message being read says it is from."""
    return _sender({"sender": item.message.sender if item.message is not None else None}, item.author)


def saved_sender(copy: Any) -> str:
    """The address a saved copy of a message says it is from."""
    return _sender(copy.data.get("message"), copy.data.get("author"))


def sent_by_person(view: Any, cfg: Any, item: Any) -> bool:
    """Whether a message read from a mailbox that received it is one the person sent from another of theirs: the service
    that received it proved its sender, and a mailbox read in the sent role holds a message with its Message-ID from the
    same sender. A message that only says it is from the person, or reuses the id of one they sent, is not."""
    message = item.message
    if message is None or not message.message_id or message.sender_verified is not True:
        return False
    sender = _sender({"sender": message.sender}, item.author)
    sending = {s.id for s in cfg.watch.sources if getattr(s, "role", None) == "sent"}
    return bool(sender) and any(
        copy.data["source"] in sending and saved_sender(copy) == sender
        for copy in view.snapshots_of_message(str(message.message_id))
    )


def to_themselves(view: Any, cfg: Any, source: Any, item: Any) -> bool:
    """Whether a message goes from one of the person's own addresses to nobody but them, by what its header lines and
    its source say of who is on it. Any mail can say it is from them, so it is one only when it was read from their
    sent mail or the service that received it proved its sender."""
    message = item.message
    sender = (message.sender if message is not None else None) or item.author
    if message is None or not sender:
        return False
    if message.sender_verified is not True and getattr(source, "role", None) != "sent":
        return False
    if not reply_lines.sent_by_me(view, cfg, sender):
        return False
    head = reply_lines.leading_headers(item.text)
    return goes_to_them_alone(view, cfg, head[0] if head else {}, message.participants)


def goes_to_them_alone(view: Any, cfg: Any, headers: Mapping[str, str], others: Iterable[str] = ()) -> bool:
    """Whether everybody a message's header lines name as getting it, and everybody else known to be on it, is the
    person; not when nobody is named."""
    named = [entry for line in ("to", "cc") for entry in split(headers.get(line, "")) if entry.strip()]
    everyone = [*others, *named]
    return bool(everyone) and all(reply_lines.sent_by_me(view, cfg, entry) for entry in everyone)


def other_copies(view: Any, source: str, message_id: str | None) -> list[Any]:
    """The saved copies of a message that sources other than this one hold."""
    if not message_id:
        return []
    return [c for c in view.snapshots_of_message(str(message_id)) if c.data["source"] != source]


def also_held(view: Any, source: str, item: Any) -> list[str]:
    """The other sources that hold this message, from the same sender, as it is handed in."""
    if item.message is None:
        return []
    sender = _sender({"sender": item.message.sender}, item.author)
    held = other_copies(view, source, item.message.message_id)
    return sorted({c.data["source"] for c in held if sender and saved_sender(c) == sender})


def same_message(copy: Any, item: Any) -> bool:
    """Whether a saved copy with an item's Message-ID is from the same sender, so it is the same message."""
    sender = _sender({"sender": item.message.sender}, item.author)
    return bool(sender) and saved_sender(copy) == sender


def _body(text: str) -> str:
    head = reply_lines.leading_headers(text)
    return " ".join((head[1] if head is not None else text).split())


def holds_words_of(text: str, other: str) -> bool:
    """Whether a message's text has all that another one says, whatever its service put above or under it."""
    return _body(other) in _body(text)


def stands_for(
    cfg: Any,
    source: str,
    sender: str,
    proven: bool | None,
    *,
    of: str,
    by: str,
    same_words: Callable[[], bool] | None = None,
) -> bool:
    """Whether a copy held by `source`, from `sender`, may be read in the place of the copy that `of` holds, from `by`.
    For a copy in the person's sent mail it must be from the same sender and also be sent mail, or have its sender
    proven by its service (`proven`). One whose service proves nothing either way does when it says the same
    (`same_words`; without it there are no words to compare, so it doesn't). Any other copy is not judged here."""
    sending = {s.id for s in cfg.watch.sources if getattr(s, "role", None) == "sent"}
    if of not in sending:
        return True
    if not sender or sender != by:
        return False
    if source in sending or proven is True:
        return True
    return proven is None and same_words is not None and same_words()


def headers_waiting(tx: Any, cfg: Any, source: str, item: Any) -> list[Any]:
    """The requests, not yet started, for copies of this message that are header lines alone: the copy with the text is
    read in their place. A message from another sender that only bears the same id is another message."""
    if item.message is None or headers_alone(item.text):
        return []
    sender = _sender({"sender": item.message.sender}, item.author)
    pairs = [
        (c.data["source"], c.data["key"])
        for c in other_copies(tx, source, item.message.message_id)
        if c.data.get("headers_only")
        and sender
        and saved_sender(c) == sender
        and stands_for(cfg, source, sender, item.message.sender_verified, of=c.data["source"], by=saved_sender(c))
    ]
    return [r for made in tx.requests_of_watched(pairs).values() for r in made if r.data["state"] == "queued"]


def note_copy(tx: Any, source: Any, item: Any, ctx: Any) -> None:
    """Another mailbox of the person's holds a message this source has too, and that copy is the one that was handed in:
    its saved input says this source holds it as well, so both mailboxes' sides show it. When this source is the
    person's sent mail and the other copy's service proved the sender, that copy is marked as their own from now on. A
    message from another sender that only bears the same id is another message."""
    if item.message is None:
        return
    sender = _sender({"sender": item.message.sender}, item.author)
    copies = {
        (c.data["source"], c.data["key"]): c.data
        for c in other_copies(tx, source.id, item.message.message_id)
        if sender and saved_sender(c) == sender
    }
    for pair, made in tx.requests_of_watched(copies).items():
        proven = (copies[pair].get("message") or {}).get("sender_verified") is True
        own = proven and getattr(source, "role", None) == "sent"
        for source_id in sorted({r.data["source"] for r in made if r.data.get("source")}):
            record = tx.get("source", source_id)
            watched = (record.data.get("watched") if record is not None else None) or {}
            now = {
                **watched,
                "by_you": bool(watched.get("by_you")) or own,
                "also_in": list(dict.fromkeys([*(watched.get("also_in") or []), source.id])),
            }
            if watched and now != watched:
                tx.update("source", record.id, {"watched": now}, ctx, read_version=record.version)


def shown_on(
    view: Any, cfg: Any, source: Mapping[str, Any] | None, project: str | None, changeset: Mapping[str, Any]
) -> tuple[str | None, list[str]]:
    """Where a finished request's row is listed: the project it is under and the other sides that show it too. Work
    that names one project is under that one. A message whose work went to several is under the side of the mailbox it
    was read from, and shows on each other side it put something on, never on one it has nothing to do with."""
    watched = (source or {}).get("watched") or {}
    home = sides.watch_source_side(view, cfg, watched["source"]) if project is None and watched.get("source") else None
    named = {(outcome.get("op") or {}).get("project") for outcome in changeset.get("ops") or []} - {None}
    if home in (None, sides.UNASSIGNED) or not named:
        return project, also_on(view, cfg, source, project)
    changed = sorted({side for p in named if (side := sides.side_of_project(view, cfg, p))})
    return home, list(dict.fromkeys([*(s for s in changed if s != home), *also_on(view, cfg, source, home)]))


def also_on(view: Any, cfg: Any, source: Mapping[str, Any] | None, project: str | None) -> list[str]:
    """The sides, other than that of the project a message's work is filed under, that show it too: that of each mailbox
    that holds it, for a mailbox that serves one side alone. Empty for what is on no side, which every side shows, and
    for anything that isn't mail in a mailbox."""
    watched = (source or {}).get("watched") or {}
    home = sides.side_of_project(view, cfg, project)
    if home is None or not watched.get("source"):
        return []
    held = [sides.watch_source_side(view, cfg, box) for box in (watched["source"], *(watched.get("also_in") or []))]
    return [s for s in dict.fromkeys(held) if s and s not in (home, sides.UNASSIGNED)]
