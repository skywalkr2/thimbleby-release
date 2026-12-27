"""Which suggested area a message is about (design 6.32, "Personal life").

A sender may write about several of the person's interests, so the sender only narrows which suggested areas a message
could wait with: its subject says which one. The words of an area are those of its name, of the items it would take and
of the messages these came from. A message is about the area whose words its subject holds most of, and about none when
no area is told by more than one ordinary word, or when two are told equally well. What a sender writes in most of its
subjects ("your saved search", "has shipped") is its own wording and says nothing of what one message is about. In doubt
a message is about none and stays where the sorting put it.

`told_once` lists what an area would take, one row for one thing.

Plain functions over words; nothing here calls AI."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from engine.knowledge_section import _overlap_words, _stem
from engine.language_words import language_words
from engine.related_mail import references_in

#: What a word of the area's name, or a number its items hold (an order, a case), counts for; any other word counts one.
_TELLING = 2
#: In what part of a sender's subjects a word is before it is the sender's own wording, and how many there have to be to
#: tell.
_OWN_WORDING = 1 / 3
_ENOUGH = 4
#: The least a subject has to hold of an area to be about it: one telling word, or two others.
_LEAST = 2


@dataclass(frozen=True)
class Words:
    """The words that tell an area: `telling` (its name's, and the numbers its items hold) and `other`."""

    telling: frozenset[str]
    other: frozenset[str]


def _everyday(cfg: Any) -> frozenset[str]:
    lists = ("everyday_words", "delivery_words")
    return frozenset(_stem(str(w).strip()) for name in lists for w in language_words(cfg.language, name))


def own_wording(subjects: Iterable[str]) -> frozenset[str]:
    """The words a sender writes in most of its subjects, whatever they are about."""
    said = [_overlap_words(subject) for subject in subjects]
    if len(said) < _ENOUGH:
        return frozenset()
    counted = Counter(word for words in said for word in words)
    return frozenset(word for word, many in counted.items() if many > len(said) * _OWN_WORDING)


def words_of(cfg: Any, name: str, texts: Iterable[str]) -> Words:
    """The words of an area called `name` whose items, and the messages they came from, say `texts`."""
    everyday = _everyday(cfg)
    named = _overlap_words(name)
    said: set[str] = set().union(*(_overlap_words(text) for text in texts))
    numbers = {w for w in said if sum(c.isdigit() for c in w) >= 4}
    plain = {w for w in said if w.isalpha() and w not in everyday}
    return Words(frozenset(named | numbers), frozenset(plain - named))


#: A long run of digits is the number of a case, an order or a parcel; eight that begin a century are a day.
_NUMBER = re.compile(r"(?<![\d.,/-])(?!(?:19|20)\d{6}(?!\d))\d{6,}(?![\d/-]|[.,]\d)")
#: What a mail program puts before a subject it answers or passes on, and a count that opens a subject ("3 new ...").
_BEFORE = re.compile(r"^(?:(?:re|fwd?|aw|wg)\s*:\s*|\d{1,3}\s+(?=\D))+", re.IGNORECASE)


@dataclass(frozen=True)
class Told:
    """One thing as a list shows it: its words, and of how many items or messages it is one row."""

    text: str
    count: int


def told_once(cfg: Any, said: Iterable[tuple[str, Iterable[str]]]) -> list[Told]:
    """These items or messages, each as its words and the names of the conversations it is in, with one thing told
    several times as one row: they hold the same case, order or parcel number, are in one conversation, or have the same
    words (a saved search that writes every day). The first stands for the rest; anything less sure is a row of its
    own."""
    rows: list[tuple[str, set[str], int]] = []
    for text, conversations in said:
        same = " ".join(_BEFORE.sub("", text.strip()).casefold().split())
        marks = {f"number:{n.upper()}" for n in {*_NUMBER.findall(text), *references_in(text, cfg.language)}}
        marks |= {f"conversation:{c}" for c in conversations} | ({f"words:{same}"} if same else set())
        met = [row for row in rows if row[1] & marks]
        if not met:
            rows.append((text, marks, 1))
            continue
        joined = (met[0][0], marks.union(*(row[1] for row in met)), 1 + sum(row[2] for row in met))
        rows[rows.index(met[0])] = joined
        for row in met[1:]:
            rows.remove(row)
    return [Told(text, count) for text, _, count in rows]


def about(
    subject: str, areas: Mapping[str, Words], sender: str = "", wording: frozenset[str] = frozenset()
) -> str | None:
    """The key of the area a message with this subject is about, or None. The words of the sender's own name and address
    say nothing about the subject, and neither does its `wording` unless it is telling."""
    said = _overlap_words(subject) - _overlap_words(sender.replace(".", " ").replace("@", " "))
    told = {
        key: _TELLING * len(said & words.telling) + len((said - wording) & words.other) for key, words in areas.items()
    }
    most = max(told.values(), default=0)
    if most < _LEAST:
        return None
    first, *rest = [key for key, much in told.items() if much == most]
    return None if rest else first
