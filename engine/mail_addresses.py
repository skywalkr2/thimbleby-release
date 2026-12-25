"""One reading of a mail address, for every place that takes one (design 6.35).

An address is read once, from what the message or its source gave, into an `Address` (the bare address and the name
beside it), and passed on as that. It is never written out as text to be read again: a name holding a comma ("Last,
First") only reads back when it is quoted, and an entry that doesn't read back is a person left out without a word."""

from __future__ import annotations

import re
from email.utils import getaddresses, parseaddr

from engine.replies_owed import Address

#: What a message's text says on its From line when the message named nobody.
NO_SENDER = "unknown"
_BARE = re.compile(r"[^\s<>@,;]+@[^\s<>@,;]+")


def _unquoted(name: str) -> str:
    """A name without the quotes around it and the backslashes inside them."""
    if len(name) >= 2 and name[0] == name[-1] == '"':
        return re.sub(r"\\(.)", r"\1", name[1:-1]).strip()
    return name


def _bracketed(text: str) -> Address | None:
    """`Name <address>` whose name isn't quoted though it holds a comma or an "@": the address in the last angle
    brackets, and what is before it as the name. None when what is before it holds another person's entry."""
    head, opened, rest = text.rpartition("<")
    email, closed, tail = rest.partition(">")
    email = email.strip()
    if not opened or not closed or tail.strip() or not _BARE.fullmatch(email):
        return None
    if "<" in head or any(_BARE.fullmatch(piece.strip()) for piece in re.split("[,;]", head)[:-1]):
        return None
    return Address(email, _unquoted(head.strip()) or None)


def one(written: Address | str | None) -> Address:
    """One person as a header or a source names them: `Name <address>`, an address alone, or a name alone (then with no
    address). A name written "Last, First" is read whether or not it is quoted. Text naming several people is nobody's
    address: it comes back as a name."""
    if isinstance(written, Address):
        return written
    text = " ".join(str(written or "").split())
    if "@" in text:
        name, email = parseaddr(text)
        if email.count("@") == 1:
            return Address(email.strip(), name or None)
        if (found := _bracketed(text)) is not None:
            return found
    return Address("", _unquoted(text) or None)


def name_and_address(written: str | None) -> tuple[str, str]:
    """The name and the address of one entry, as `email.utils.parseaddr` gives them, and also for a name written "Last,
    First" with no quotes, which that refuses."""
    text = str(written or "")
    name, email = parseaddr(text)
    if name or email:
        return name, email
    found = one(text)
    return (found.name or "", found.email) if found.email else ("", "")


def split(value: str) -> list[str]:
    """A header value cut at each comma that is outside a quoted name and outside an address's angle brackets, in one
    pass however long it is. A quote that never closes quotes nothing."""
    ends: list[int] = []
    quoted = _quoted_spans(value)
    ahead = ""
    at_span = len(quoted) - 1
    for at in range(len(value) - 1, -1, -1):
        while at_span >= 0 and quoted[at_span][0] > at:
            at_span -= 1
        if at_span >= 0 and at <= quoted[at_span][1]:
            continue
        ch = value[at]
        if ch in "<>":
            ahead = ch
        elif ch == "," and ahead != ">":
            ends.append(at)
    pieces, start = [], 0
    for at in reversed(ends):
        pieces.append(value[start:at])
        start = at + 1
    pieces.append(value[start:])
    return pieces


def _quoted_spans(value: str) -> list[tuple[int, int]]:
    """Where each quoted stretch of a header value starts and ends (its quotes included)."""
    spans: list[tuple[int, int]] = []
    start: int | None = None
    escaped = False
    for at, ch in enumerate(value):
        if escaped:
            escaped = False
        elif ch == "\\" and start is not None:
            escaped = True
        elif ch == '"':
            if start is None:
                start = at
            else:
                spans.append((start, at))
                start = None
    return spans


def listed(value: str) -> tuple[Address, ...]:
    """Everyone with an address in a header's value, in order. When one entry is written in a way the strict reader
    refuses, which would lose the whole line, each entry is read on its own, so one odd entry never drops the rest."""
    found = tuple(Address(email, name or None) for name, email in getaddresses([value]) if email.count("@") == 1)
    if found or "@" not in value:
        return found
    pieces = [part for piece in split(value) for part in piece.split(";")]
    return tuple(a for a in _joined(pieces) if a.email)


def unread(value: str) -> tuple[str, ...]:
    """The entries of a header's value that give no address `listed` can read, each as it was written: the people an
    answer to everyone can't reach. The name of a group with nobody in it is not one, and a name alone before
    `Name <address>` is taken for the first half of that name ("Last, First"), as `listed` takes it."""
    known = {a.email.casefold() for a in listed(value)}
    found: list[str] = []
    before: list[str] = []
    for piece in (part.strip() for whole in split(value) for part in whole.split(";")):
        if "@" not in piece:
            if re.search(r"\w", piece) and not piece.endswith(":"):
                before.append(piece)
            if piece.endswith(">") and before:  # an entry of its own, whose brackets hold no address
                found.append(", ".join(before))
                before = []
            continue
        low = piece.casefold()
        reads = not known.isdisjoint(_BARE.findall(low)) or any(email in low for email in known)
        if _BARE.fullmatch(piece):  # an address alone: what is before it is an entry of its own, never its name
            found += [", ".join(before)] if before else []
            found += [] if reads else [piece]
        elif not reads:
            found.append(", ".join([*before, piece]))
        before = []
    return (*found, *([", ".join(before)] if before else []))


def _joined(pieces: list[str]) -> list[Address]:
    """The entries of pieces cut at every comma: a piece with no address is the start of the name in the next one."""
    found: list[Address] = []
    before = ""
    for piece in pieces:
        text = f"{before}, {piece.strip()}" if before else piece.strip()
        if "@" not in piece:
            before = text
            continue
        read = one(text)
        found.append(read if read.email else one(piece))
        before = ""
    return found
