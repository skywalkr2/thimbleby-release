"""The records a sentence of the assistant's names, said the way the person knows them (design 7.0): the number of a
record is its title in quotes, with what the screen needs to link it, and one that names nothing the person can see is
left out in plain words. A number that stands in the message's own words (an order, a ticket) is the message's, and
stays.

Used for the account of a change wherever it is shown, so a sentence written with a number reads the same in a list, in
the change and in what is copied. Reads only; the stored sentence is never changed."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from engine.id_words import BOOKKEEPING_KINDS, ID, given_ids, kind_words, quotes_in, title_of, whole_title

#: Numbers in round brackets behind the words they stand for: "the printer's quote (ACT-3, ACT-4)".
_BRACKETS = re.compile(r"\s*\(\s*(" + ID.pattern + r"(?:\s*(?:,|;|and|&)\s*" + ID.pattern + r")*)\s*\)")
#: A number with the marks that set it off from the words beside it.
_LOOSE = re.compile(r",?\s*" + ID.pattern + r"(?:\s*[,:])?")


@dataclass(frozen=True, slots=True)
class Named:
    """One record a sentence names: `words` as they stand in it, the record, its side, and `instead`, what to say where
    that side isn't shown."""

    words: str
    kind: str
    id: str
    side: str | None
    instead: str


@dataclass(frozen=True, slots=True)
class Said:
    text: str
    named: tuple[Named, ...] = ()


def _one(kind: str) -> str:
    """One record of a kind that isn't named: "a to-do"."""
    words = kind_words(kind)
    if not words.startswith("the "):
        return words
    bare = words.removeprefix("the ")
    return f"{'an' if bare[0] in 'aeiou' else 'a'} {bare}"


def _behind_its_kind(before: str, kind: str) -> bool:
    """Whether the words before a number already say what it is ("the to-do ACT-3")."""
    said = before.rstrip().casefold()
    bare = kind_words(kind).removeprefix("the ")
    return any(re.search(rf"\b{re.escape(w)}$", said) for w in {bare, kind.replace("_", " "), "task", "item"})


def said(
    text: str,
    view: Any,
    by_prefix: Mapping[str, str],
    *,
    own: Callable[[], Iterable[str]] = tuple,
    side_of: Callable[[Any], str | None] = lambda _record: None,
) -> Said:
    """`text` with no record's number in it. `own` gives the texts the sentence was written from (the message, the
    quotes): a number that stands in one is theirs and stays. It is called only when the sentence holds a number."""
    if not text or not ID.search(text):
        return Said(text)
    theirs = given_ids(*own())
    named: dict[str, Named] = {}

    def ours(record_id: str) -> tuple[str, Any] | None:
        """The kind a number names and its record (None when it is gone), or None for a word that is not ours."""
        kind = by_prefix.get(record_id.rsplit("-", 1)[0])
        if kind is None or record_id in theirs:
            return None
        found = view.get(kind, record_id)
        return None if found is None and kind in BOOKKEEPING_KINDS else (kind, found)

    def told(kind: str, record: Any) -> bool:
        whole = whole_title(record.data)
        return whole is not None and whole.casefold() in text.casefold()

    def bracket(match: re.Match[str]) -> str:
        """A bracket that only numbers what the words before it name goes; any other is read below."""
        found = [ours(i) for i in ID.findall(match.group(1))]
        gone = all(f is not None and (f[1] is None or told(*f)) for f in found)
        return "" if gone else match.group(0)

    def loose(match: re.Match[str]) -> str:
        """The number of a record whose words stand right beside it goes: the words say it."""
        found = ours(match.group(1))
        if found is None or found[1] is None:
            return match.group(0)
        words = (whole_title(found[1].data) or "").casefold()
        before = match.string[: match.start()].rstrip(" \"'”’").casefold()
        after = match.string[match.end() :].lstrip(" \"'“‘").casefold()
        return "" if words and (before.endswith(words) or after.startswith(words)) else match.group(0)

    def word(match: re.Match[str]) -> str:
        record_id = match.group(1)
        found = ours(record_id)
        if found is None:
            return record_id
        kind, record = found
        title = title_of(record.data) if record is not None else None
        if title is None:
            words = (
                "that is gone"
                if _behind_its_kind(match.string[: match.start()], kind)
                else f"{_one(kind)} that is gone"
            )
        else:
            words = title if kind == "person" else f"“{title}”"
            named.setdefault(record_id, Named(words, kind, record_id, side_of(record), f"{_one(kind)} on another side"))
        return words[:1].upper() + words[1:] if match.start() == 0 else words

    return Said(ID.sub(word, _LOOSE.sub(loose, _BRACKETS.sub(bracket, text))).strip(), tuple(named.values()))


def side_of(store: Any, cfg: Any, record: Any) -> str | None:
    """The side a record is on: itself for a side's own record."""
    from engine import sides

    view = store.read()
    return record.id if record.id in sides.side_ids(view, cfg) else sides.side_of_item(view, cfg, record)


def one(store: Any, cfg: Any, kind: str, record_id: str) -> Named | None:
    """One record as a line names it, by its title; None when it is gone or has none."""
    record = store.read().get(kind, record_id)
    title = title_of(record.data) if record is not None else None
    if title is None:
        return None
    words = title if kind == "person" else f"“{title}”"
    return Named(words, kind, record_id, side_of(store, cfg, record), f"{_one(kind)} on another side")


def of_change(store: Any, cfg: Any, text: str, changeset: Mapping[str, Any], message: Callable[[], str] = str) -> Said:
    """The account of a change (`change_account`) as it is shown. `message` reads the words that came in."""
    from engine.id_words import prefixes

    return said(
        text,
        store.read(),
        prefixes(store.plugins.records),
        own=lambda: (message(), *quotes_in(changeset.get("ops") or [])),
        side_of=lambda record: side_of(store, cfg, record),
    )
