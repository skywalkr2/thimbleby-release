"""What a file made to be read outside the app shows where a record holds a password, a code or an account number
(design 5.0): a plain marker, never the value.

It covers the readable export (`data/`) and every readable file of the synced folder; the database, the backups and the
folder's locked copy keep the value. Every value the records mark as one is found first, so the same value with no word
beside it is covered too, and so is one the person marked. What they marked shows only what it is for.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import replace
from functools import lru_cache
from typing import Any

from engine import problems, secret_marks
from engine.secret_words import Finder, Secret, bare, finder, is_part, places_of, replaced
from engine.secrets_kept import none_of, whole
from engine.sides import word
from engine.workspace import Workspace

#: A line break or a tab inside a text written out as JSON.
_BREAKS = re.compile(r"\\[nrt]")
#: The longest text whose finds are remembered; longer ones are read each time.
_SHORT = 400
#: The fields of a record that hold a person's words: one that is nothing but a marked value is that value. Anywhere
#: else a single word is an id, a day, a name or a state.
_WORDS = frozenset({"text", "title", "notes", "quote", "note", "body", "subject", "message", "work", "summary"})


@lru_cache(maxsize=100_000)
def _found(find: Finder, text: str) -> tuple[Secret, ...]:
    return tuple(find.find(text))


def written(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)


def _plain(value: Any) -> bool:
    """Whether a value is one no secret can be told in: nothing, a number, a yes or no, or a short text of one word."""
    if isinstance(value, str):
        # Nothing stands beside such a value to mark it: it is an id, a day or the name of a state.
        return len(value) < 14 and not any(c.isspace() for c in value)
    return not value or isinstance(value, (bool, int, float))


#: The words of a text, and the marks a quoted one stands between.
_A_WORD = re.compile(r"[^\W_]+")
#: How many words on one side of a value say that a sentence is the one it was picked in.
_NEAR = 3
_QUOTES = "'\"\u2018\u2019\u201c\u201d"


def _beside(text: str, start: int, end: int) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The words just before a place in a text and just after it, fewer where the text begins or ends there."""
    before = [w.casefold() for w in _A_WORD.findall(text, max(0, start - 80), start)][-_NEAR:]
    after = [w.casefold() for w in _A_WORD.findall(text, end, end + 80)][:_NEAR]
    return tuple(before), tuple(after)


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, (dict, list, tuple)):
        for inner in value.values() if isinstance(value, dict) else value:
            yield from _strings(inner)


class Cover:
    """Puts the marker in place of each value. `learn` every text first; `covered` counts the values left out."""

    def __init__(self, cfg: Any):
        self.find, self.marker = finder(cfg), word(cfg, "secrets.in_file")
        self.left_out = word(cfg, "secrets.in_message")
        self.known: dict[str, Secret] = {}
        #: What the person marked, by value, and what they said is no password or code.
        self.marks: list[Secret] = []
        self.marked: frozenset[str] = frozenset()
        self.none: frozenset[str] = frozenset()
        #: The facts written down with one: they tell of it as the person marked it, not as one the app told itself.
        self.own: dict[str, frozenset[str]] = {}
        #: Each value the person picked out of a record, with the words that ever stood beside it there: the record may
        #: have been worded anew or deleted since, and the log and what quotes it still hold the sentence.
        self.picked: list[tuple[Secret, set[tuple[tuple[str, ...], tuple[str, ...]]]]] = []
        #: The records that say a value is none, which may show it.
        self.shown: frozenset[str] = frozenset()
        #: The records whose text leaves a value out, of those that keep the numbers their message holds.
        self.unnumbered: set[tuple[str, str]] = set()
        self.covered = 0

    def _in(self, text: str) -> tuple[Secret, ...] | list[Secret]:
        if _plain(text):
            return ()
        found = _found(self.find, text) if len(text) <= _SHORT else self.find.find(text)
        return [s for s in found if bare(s.value) not in self.none] if self.none and found else found

    def take_marks(self, view: Any) -> None:
        """Take in what the person said is one or is none, before any record is learned."""
        read = [m for r in view.list(secret_marks.KIND) if (m := secret_marks.of(view, r, self.marker)) is not None]
        self.none, self.shown = none_of(read), frozenset(m.id for m in read if not m.is_one)
        self.marks = [m.secrets(self.find)[0] for m in read if m.is_one]
        self.marked = frozenset(bare(s.value) for s in self.marks)
        for mark in read:
            if mark.own_fact and mark.stands_in:
                self.own[mark.stands_in] = self.own.get(mark.stands_in, frozenset()) | {mark.value}
            kind = (
                secret_marks.kind_of(mark.stands_in) if mark.is_one and mark.stands_in and not mark.own_fact else None
            )
            if kind:
                said = {
                    text
                    for entry in view.ledger(kind=kind, record_id=mark.stands_in)
                    for text in _strings([entry["before"], entry["after"]])
                }
                beside = {_beside(text, *place) for text in said for place in places_of(text, mark.value)}
                self.picked.append((mark.secrets(self.find)[0], beside))

    def learn(self, value: Any, record_id: str = "") -> None:
        """Take in the values a record, a value of the log or a text holds."""
        if not _plain(value) and self.find.may_hold(written(value)):
            self._learn(value, self.own.get(record_id, frozenset()))

    def touches(self, value: Any) -> bool:
        """Whether a record or a value of the log could hold anything to cover, once every value is known."""
        if not isinstance(value, str) and _plain(value):
            return False
        line = written(value)
        plain = bare(_BREAKS.sub("", line))
        if any(v in plain for v in self.known) or any(v in plain for v in self.marked):
            return True
        return not _plain(value) and self.find.may_hold(line)

    def _learn(self, value: Any, own: frozenset[str]) -> None:
        if isinstance(value, str):
            for secret in self._in(value):
                if not any(bare(secret.value) == bare(v) or is_part(secret.value, v) for v in own):
                    self.known[bare(secret.value)] = secret
        elif isinstance(value, dict):
            for inner in value.values():
                self._learn(inner, own)
        elif isinstance(value, (list, tuple)):
            for inner in value:
                self._learn(inner, own)

    def held(self, text: str) -> list[Secret]:
        """The values in a text, in order."""
        every = [*self.marks, *self.known.values()]
        known = list(self.find.alone(text, every)) if every else []
        return whole([*self._in(text), *known, *self._where_picked(text)])

    def _where_picked(self, text: str) -> Iterator[Secret]:
        """A picked value where the sentence it was picked in stands, whole or quoted in part."""
        plain = bare(text) if self.picked else ""
        for secret, beside in self.picked:
            if bare(secret.value) not in plain:
                continue
            for start, end in places_of(text, secret.value):
                before, after = _beside(text, start, end)
                quoted = text[max(0, start - 1) : start] in _QUOTES and text[end : end + 1] in _QUOTES
                for lead, tail in beside:
                    short = before[len(before) - len(lead) :] == lead and after[: len(tail)] == tail
                    if (
                        (len(lead) == _NEAR and before == lead)
                        or (len(tail) == _NEAR and after == tail)
                        or (short and (lead or tail or quoted or text.strip() == text[start:end]))
                    ):
                        yield replace(secret, start=start, end=end, value=text[start:end])
                        break

    def text(self, text: str) -> str:
        found = self.held(text)
        self.covered += len(found)
        return replaced(text, found, self.marker) if found else text

    def value(self, value: Any, name: str | None = None) -> Any:
        """A field's value with every text in it covered, at any depth. `name` is the field's own."""
        if isinstance(value, str):
            if name in _WORDS and bare(value) in self.marked:
                self.covered += 1
                return self.marker
            return self.text(value)
        if isinstance(value, dict):
            covered = {k: self.value(v, k) for k, v in value.items()}
            if self._keeps_a_number(value):
                covered["numbers"] = []
            return covered
        if isinstance(value, (list, tuple)):
            if name == "numbers":
                value = [v for v in value if not isinstance(v, str) or bare(v) not in self.marked]
            return [self.value(v, name) for v in value]
        return value

    def _keeps_a_number(self, data: dict[str, Any]) -> bool:
        """Whether a record holds numbers read from a message whose value its text leaves out: one may be that value."""
        return bool(data.get("numbers")) and self.left_out in str(data.get("text"))

    def field(self, kind: str, record_id: str, name: str | None, value: Any) -> Any:
        """One field of a record, or of its line in the log, with every text in it covered."""
        if name == "numbers" and value and (kind, record_id) in self.unnumbered:
            return []
        if self.marks_one(kind) and record_id not in self.shown:
            if name == "value" and value:
                self.covered += 1
                return self.marker
            if name is None and isinstance(value, dict) and value.get("value"):
                value = {**value, "value": self.marker}
        return self.value(value, name)

    @staticmethod
    def marks_one(kind: str) -> bool:
        """Whether records of a kind say themselves what is a password or a code."""
        return kind == secret_marks.KIND

    def put_back(self, text: str, original: str) -> str | None:
        """A changed text with the values its covered form left out back in their places, or None when a marker was
        added or taken out, so nothing says which value goes where."""
        held = self.held(original)
        if text.count(self.marker) != len(held):
            return None
        for secret in held:
            text = text.replace(self.marker, secret.value, 1)
        return text

    def moved(self, text: str, at: int) -> int:
        """Where a place in a text is once the text is covered."""
        shift = 0
        for secret in self.held(text):
            if at >= secret.end:
                shift += len(self.marker) - len(secret.value)
            elif at > secret.start:
                return secret.start + shift + len(self.marker)
        return at + shift


def of(store: Any, view: Any, texts: Iterable[str] = ()) -> Cover:
    """The cover for a workspace's files, knowing every value its records and long texts hold, and the keys of its own
    accounts and sources."""
    cover = Cover(store.plugins.cfg)
    for key in problems.resolved_secrets(Workspace(store.path.parent), store.plugins.cfg):
        cover.known[bare(key)] = Secret(0, 0, key, shape="key")
    cover.take_marks(view)
    for kind in view.kinds():
        for record in view.list(kind, include_deleted=True):
            cover.learn(record.data, record.id)
            if cover._keeps_a_number(record.data):
                cover.unnumbered.add((kind, record.id))
    for text in texts:
        cover.learn(text)
    return cover
