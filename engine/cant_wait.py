"""The words that say a to-do can't wait (design 6.7, 7.7, S-3231).

Whether somebody says so is the assistant's reading: it copies the exact words into `cant_wait` on `action.add`, and no
list of words here decides it. What is certain narrows it: the words must stand in the input, as evidence does, and are
let go, the to-do kept, when the message is automatic or was sent to a list, when they stand only in an older message it
quotes or in its signature, or when the to-do is somebody else's. What
is kept shows the to-do on Today, and nothing else: it sends, pays, moves and ranks nothing.

Plain functions; nothing here calls AI."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from engine import reply_lines
from engine.automatic_mail import classify_automatic
from engine.quoted_words import in_whole_words


def _snapshot_message(view: Any, watched: Mapping[str, Any]) -> Mapping[str, Any]:
    """What the mail service said about the message, or nothing for anything else."""
    if not (watched.get("source") and watched.get("key")):
        return {}
    where = {"source": watched["source"], "key": watched["key"]}
    snap = next(iter(view.find("snapshot", where)), None)
    return (snap.data.get("message") or {}) if snap is not None else {}


def from_no_person(view: Any, text: str, watched: Mapping[str, Any] | None) -> bool:
    """Whether the message was sent by a program or to a list, by the marks its service or its header lines give it. A
    text that is no message, and one with no such mark, is not."""
    kept = watched or {}
    message = _snapshot_message(view, kept)
    if kept.get("automatic") or message.get("automatic") or message.get("bulk"):
        return True
    head = reply_lines.leading_headers(text)
    if head is None:
        return False
    headers = head[0]
    return classify_automatic(headers, "", headers.get("content-type") or "text/plain").kind != "none"


def only_quoted(view: Any, cfg: Any, text: str, words: str) -> bool:
    """Whether the words stand only in what a message quotes, passes on or signs with, not in what its sender wrote.
    What the person sent themselves is never that: passing it on is how they say it."""
    read = reply_lines.read_message(text)
    if read is None or reply_lines.sent_by_me(view, cfg, read.sender):
        return False
    return not (in_whole_words(words, read.new_text) or in_whole_words(words, read.subject))


def who_says(
    view: Any, cfg: Any, people: Any, text: str, words: str, *, said_by: str | None, own_note: bool
) -> tuple[str | None, str | None]:
    """Who says it can't wait: a person's id, or the address of a sender nobody on file has. The person the answer names
    comes first, then the writer: the person for their own note and for mail from any address of theirs, else the
    sender. A sender nobody knows is named by the address alone, since anyone can write any name beside it, and what
    they say of somebody else names nobody. Words that stand only in what the message quotes or passes on aren't its
    sender's, so nobody is named for them."""
    if own_note:
        return said_by or people.pm, None
    read = reply_lines.read_message(text)
    mine = read is not None and reply_lines.sent_by_me(view, cfg, read.sender)
    known = reply_lines.asker_of(people, text) if read is not None and not mine else None
    if said_by:
        return (said_by if read is None or mine or known else None), None
    if read is None or not (in_whole_words(words, read.new_text) or in_whole_words(words, read.subject)):
        return None, None
    if mine:
        return people.pm, None
    return (known, None) if known else (None, read.sender.email or None)
