"""The numbers that name one order, parcel or case, and what they prove (design 6.32, "What arrives").

Two rules rest on them. A number the assistant gives for a delivery is the one its input writes: compared by its letters
and digits alone, it stands in the words or in one of their link addresses, and is kept the way it is written there. One
that stands nowhere may still be a delivery's number on file, which a mail that only says "it arrived" is about; any
other is sent back once and then left out. And a step on a to-do that names numbers of its own belongs to
it only when the step's words name one of them or none: with other numbers and none in common, the message is about
another order, so it is sent back once and then asked about, never added."""

from __future__ import annotations

import re
from typing import Any

#: How many digits make a number the name of one order, parcel or case, and never a price, a year or a short count.
_DIGITS = 8
#: A number in groups of digits with a space between ("9334 6110 ..."), or one run of letters, digits and dashes.
_WRITTEN = re.compile(
    r"(?<![0-9A-Za-z])(?:\d{3,4}(?: \d{2,4}){2,}|[0-9A-Za-z](?:[0-9A-Za-z]|[-\u2010\u2011](?=[0-9A-Za-z]))+)"
    r"(?![0-9A-Za-z])"
)
_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}(?:T[\d:.]+(?:Z|[+-]\d{2}:?\d{2})?)?\b")
_ALONE = re.compile(r"[^0-9a-z]")


def key(value: str | None) -> str:
    """A number as compared: its letters and digits, capitals ignored."""
    return _ALONE.sub("", (value or "").casefold())


def named(*texts: str | None) -> dict[str, str]:
    """The long numbers in some words, each by its key with the way it is first written."""
    found: dict[str, str] = {}
    for text in texts:
        for match in _WRITTEN.finditer(_DATE.sub(" ", text or "")):
            if sum(c.isdigit() for c in match[0]) >= _DIGITS:
                found.setdefault(key(match[0]), match[0])
    return found


def another_order(todo: str, step: list[str | None]) -> tuple[str, str] | None:
    """A number the step's words name and one the to-do names, when both name some and none is shared: the message is
    about another order. None when either names no number. The to-do's own words are asked, never what was heard about
    it since: news that landed on it by mistake would make the next mistake look right."""
    mine, theirs = named(todo), named(*step)
    if not mine or not theirs or any(a in b or b in a for a in mine for b in theirs):
        return None
    return next(iter(theirs.values())), next(iter(mine.values()))


def on_file(view: Any) -> set[str]:
    """The numbers the deliveries on the calendar hold, each by its key."""
    held = [e.data["delivery"] for e in view.list("event") if e.data.get("delivery")]
    return {k for d in held for part in ("order", "tracking") if (k := key(d.get(part)))}


def _make(number: str) -> str:
    """How a number is built: which of its characters are digits and which are letters."""
    return "".join("0" if c.isdigit() else "a" for c in number)


def as_written(value: str | None, texts: list[str], known: set[str]) -> str | None:
    """A number the way the input writes it, in its words or inside a link address. One the input doesn't write is kept
    when a delivery on file has it (`known`), unless the input writes another number built the same way: then the
    message names its own order, and the one on file is somebody else's. None for any other."""
    wanted = key(value)
    if not wanted:
        return None
    spelled = re.compile(r"[^0-9A-Za-z]?".join(map(re.escape, wanted)), re.IGNORECASE)
    bounded = re.compile(rf"(?<![0-9A-Za-z]){spelled.pattern}(?![0-9A-Za-z])", re.IGNORECASE)
    for text in texts:
        if (found := bounded.search(text)) is not None:
            return " ".join(found[0].split())  # a number broken over two lines is still one number
    # Inside a link address a number may stand right against other letters ("trk9400..."), never against more digits:
    # that is a longer number, copied short.
    inside = re.compile(rf"(?<![0-9]){spelled.pattern}(?![0-9])", re.IGNORECASE)
    if any(inside.search(text) for text in texts):
        return value
    return value if wanted in known and _make(wanted) not in map(_make, named(*texts)) else None


def not_written(delivery: Any, texts: list[str], view: Any) -> list[str]:
    """The numbers of a delivery that stand neither in its input nor on file (`as_written`)."""
    known = on_file(view)
    given = [n for n in (delivery.order, delivery.tracking) if n]
    return [n for n in given if as_written(n, texts, known) is None]


def with_written_numbers(changeset: Any, texts: list[str], view: Any) -> Any:
    """The changeset with each delivery's numbers as the input writes them, and without any that `as_written` refuses,
    so a number copied wrong never makes a second parcel or opens somebody else's page."""
    ops = []
    for op in changeset.ops:
        delivery = getattr(op, "delivery", None) if getattr(op, "op", None) == "event.add" else None
        if delivery is None:
            ops.append(op)
            continue
        known = on_file(view)
        kept = {f: as_written(getattr(delivery, f), texts, known) for f in ("order", "tracking")}
        same = all(kept[f] == getattr(delivery, f) for f in kept)
        ops.append(op if same else op.model_copy(update={"delivery": delivery.model_copy(update=kept)}))
    return changeset.model_copy(update={"ops": ops})
