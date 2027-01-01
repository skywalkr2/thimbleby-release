"""Whether the words of an input say a step plainly enough to do it without asking (design 6.7, "Act, or ask one
thing").

The assistant decides what a step is; this only reads the words it quotes. They say it when they name the item and no
other open one as well, say that it happened (or give the new day or owner), and hold nothing that turns it round or
leaves it open: a "not", an "if", a "might", a "will be", a question. A step whose words fall short of that is a match,
which is asked about. The words are the language's own lists (`engine/language_words.py`), so a language that ships none
is always asked about.

It never says whose record may be changed: a change to what the person made or set is asked about whatever the words
say (`engine.applier._made_record_holds`)."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from engine import endings, typed_note
from engine.cleaning import normalize
from engine.language_words import language_words
from engine.quoted_words import after

_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
_CLAUSE = re.compile(r"[,;:]\s|\s+(?:and|but|or|while)\s+")


@dataclass(frozen=True)
class Words:
    """The words a step rests on. `quote` is what it quotes and `subject` the title of the message they came in, which
    may be the only place the item is named. `tied` is true when something other than the words says which item they are
    about: they answer the message the item was read from, or were typed on the item itself. `after` is the sentence
    that follows the quote in the message, which may say that the rest is still to come."""

    quote: str
    subject: str = ""
    tied: bool = False
    after: str = ""


def following(text: str, quote: str) -> str:
    """The sentence of a text that comes right after a quote in it, or nothing."""
    rest = after(quote, text)
    left = sentences(rest.lstrip(" .!?")) if rest else []
    return left[0] if left else ""


def _without(text: str, phrases: Iterable[str]) -> str:
    """A text with every one of these phrases taken out, folded."""
    said = normalize(text)
    for phrase in sorted((normalize(p) for p in phrases if p), key=len, reverse=True):
        said = re.sub(rf"(?<![\w']){re.escape(phrase)}(?![\w'])", " ", said)
    return said


def _open_ended(text: str, language: Any, *, yet: bool = False) -> bool:
    """Whether a text leaves what it says open or turns it round: it asks, doubts, sets a condition or says no. With
    `yet`, also when it speaks of something still to come."""
    lists = ["unsure_words", *(["not_yet_words"] if yet else [])]
    return (
        "?" in text
        or typed_note.limited(text, language)
        or any(endings.has(text, language_words(language, name)) for name in lists)
    )


def sentences(text: str) -> list[str]:
    """The sentences and lines of a text."""
    return [s for s in _SENTENCE.split(text) if s.strip()]


def settled(text: str, language: Any) -> bool:
    """Whether a text leaves nothing open: no question, doubt, condition or "not"."""
    return not _open_ended(text, language)


#: The words of a note for each way an item ends or waits (`asked_field_words`), and the lists that say it happened.
_CLOSE, _DROP, _HOLD = "action.close", "action.drop", "action.hold"
_SAID_BY = {
    _CLOSE: ("delivery_words", "closed_words"),
    _DROP: ("called_off_words",),
    _HOLD: ("hold_request_words",),
}


def says_not_to(
    typed: str, way: str, title: str, language: Any, elsewhere: Callable[[str], bool | None]
) -> tuple[str, bool] | None:
    """The part of a note the person typed that says not to end or pause an item ("Don't close the report yet"), with
    whether another part of it says to, or None when none says not to. Only a "not" beside a word for it counts: "The
    van isn't needed, drop it" says to drop it. A "not" beside a word for finishing or dropping stops a pause too,
    unless the note says what it waits for ("I can't finish it until Friday"). `way` is the change (`action.close`,
    `action.drop` or `action.hold`), `title` the item's own words, and `elsewhere(part)` whether a part is about another
    item (True), this one (False) or names none, so it is about the one before it (None)."""
    asked = language_words(language, "asked_field_words")
    words = {each: asked.get(each, [each.rsplit(".", 1)[-1]]) for each in _SAID_BY}
    if way != _CLOSE:
        # Not doing what the item says is dropping or leaving it: "Don't cancel the gym", said of "Cancel the gym".
        its_own = typed_note.stems(title)
        words = {
            each: [w for w in found if not _any_form(typed_note.stems(w), its_own)] for each, found in words.items()
        }
    so = [*words[way], *(w for name in _SAID_BY[way] for w in language_words(language, name))]
    if (found := _not_and_so(typed, words[way], so, language, elsewhere)) is not None:
        return found
    # A "not" beside another way of ending it ("Don't drop it, it's done") stops this one too, unless the note says it.
    found = _not_and_so(typed, [*words[_CLOSE], *words[_DROP]], so, language, elsewhere)
    if found is None or found[1]:
        return None
    waits = [w for name in ("due_hold_words", "hold_condition_words") for w in language_words(language, name)]
    waits += language_words(language, "limiting_words").get("without", [])
    return None if way == _HOLD and endings.has(typed, waits) else found


def _any_form(words: Iterable[str], of: Iterable[str]) -> bool:
    return any(typed_note.same_word(a, b) for a in words for b in of)


def _not_and_so(
    typed: str,
    ending: list[str],
    saying: list[str],
    language: Any,
    elsewhere: Callable[[str], bool | None],
) -> tuple[str, bool] | None:
    """`says_not_to` for these words: the first part about the item with a "not" beside one of `ending`, and whether a
    part of it says one of `saying` with none."""
    not_needed = [w for w in language_words(language, "called_off_words") if typed_note.says_no(w, language)]
    parts: list[tuple[str, bool, bool]] = []  # each part of the note, whether it says not to and whether it says to
    for sentence in sentences(typed):
        turned = False
        joined = ["", *(m.group().strip() for m in _CLAUSE.finditer(sentence))]
        for join, clause in zip(joined, _CLAUSE.split(sentence), strict=True):
            no = typed_note.says_no(_without(clause, not_needed), language)
            turned = no or (turned and join == "or")  # "don't close or drop it" says neither
            parts.append((clause, turned and endings.has(clause, ending), not turned and endings.has(clause, saying)))
    if not any(says_not for _, says_not, _ in parts):
        return None
    away, stopped, wanted = False, None, False
    for clause, says_not, says_so in parts:
        about = elsewhere(clause)
        away = away if about is None else about
        if away:
            continue
        stopped = stopped or (clause.strip() if says_not else None)
        wanted = wanted or says_so
    return (stopped, wanted) if stopped else None


def _orders(clause: str, language: Any) -> bool:
    """Whether a clause starts by telling someone to do something ("Return the signed form")."""
    first = re.match(r"\W*(?:please\s+)?([\w'-]+)", normalize(clause))
    return first is not None and first.group(1) in {normalize(v) for v in language_words(language, "task_verbs")}


class Reader:
    """What the words of one step say about one item. `note(text)` reads a text for the items, days and people it names
    (`engine.typed_note.TypedNote`)."""

    def __init__(self, language: Any, words: Words, note: Any) -> None:
        self.language, self.words, self._note = language, words, note
        self.on_quote = note(words.quote)

    def _names(self, kind: str, record_id: str, text: str) -> bool:
        return self._note(text).names(kind, record_id)

    def names(self, kind: str, record_id: str) -> bool:
        """Whether the words are about this item and no other: they name it, or the message's title does, or something
        other than the words ties them to it and they name no other item."""
        if self.on_quote.names(kind, record_id):
            return True
        if self.words.tied:
            return not self.on_quote.names_another(kind, record_id)
        subject = self.words.subject.strip()
        return bool(subject) and (
            not self.on_quote.names_another(kind, record_id) and self._names(kind, record_id, subject)
        )

    def _clauses(self, kind: str, record_id: str) -> list[tuple[str, str]]:
        """The parts of the quote about the item, each with the sentence it is in: those that name it, or every one when
        the quote itself names nothing."""
        found = [
            (clause, sentence)
            for sentence in sentences(self.words.quote)
            for clause in _CLAUSE.split(sentence)
            if clause.strip()
        ]
        own = [each for each in found if self._names(kind, record_id, each[0])]
        return own or ([] if self.on_quote.names(kind, record_id) and len(found) > 1 else found)

    def happened(self, kind: str, record_id: str) -> bool:
        """Whether the words say plainly that this item was done or delivered."""
        if not self.names(kind, record_id) or endings.reading(self.words.quote, self.language) != "done":
            return False
        return any(
            endings.reading(clause, self.language) == "done"
            and not _open_ended(sentence, self.language, yet=True)
            and not _orders(clause, self.language)
            for clause, sentence in self._clauses(kind, record_id)
        )

    def whole(self, text: str) -> bool:
        """Whether the words are about all of an item with this text and not a part of it: they give no other number
        than its own ("two" of "three"), and neither they nor the sentence after them speak of a part or of the rest."""
        said = f"{self.words.quote} {self.words.after}"
        parts = [w for w in language_words(self.language, "part_words") if not endings.has(text, [w])]
        if endings.has(said, parts):
            return False
        numbers = {
            normalize(word): count for word, count in (language_words(self.language, "due_number_words") or {}).items()
        }

        def counts(of: str) -> set[int]:
            words = re.findall(r"(?<![\w-])[a-z]+(?![\w-])|(?<![\w.:/-])\d{1,3}(?![\w:/-]|\.\d)", normalize(of).lower())
            return {int(w) if w.isdigit() else numbers[w] for w in words if w.isdigit() or w in numbers} - {1}

        asked = counts(text)
        return not asked or counts(self.words.quote) <= asked

    def came(self) -> bool:
        """Whether the words say plainly that something happened, whatever it was."""
        return endings.reading(self.words.quote, self.language) == "done" and not _open_ended(
            self.words.quote, self.language, yet=True
        )

    def called_off(self, kind: str, record_id: str) -> bool:
        """Whether the words say plainly that this item is no longer needed."""
        if not self.names(kind, record_id) or endings.reading(self.words.quote, self.language) != "called_off":
            return False
        phrases = language_words(self.language, "called_off_words")
        return any(
            endings.reading(clause, self.language) == "called_off"
            and not _open_ended(f"{_without(sentence, phrases)}{'?' if '?' in sentence else ''}", self.language)
            for clause, sentence in self._clauses(kind, record_id)
        )

    def of_it_alone(self, kind: str, record_id: str, text: str) -> bool:
        """Whether what was called off is the item with this text and nothing beside it: every telling word of a part
        that says so is one of the item's own. "The lamp in order 27 was canceled" says more than "Return the rug,
        order 27", and "Your broadband renewal was canceled" more than "Choose a broadband plan"."""
        phrases = language_words(self.language, "called_off_words")
        leads = [w for name in ("code_lead_words", "case_lead_words") for w in language_words(self.language, name)]
        own = " ".join([text, *leads])
        parts = [c for c, _ in self._clauses(kind, record_id) if endings.reading(c, self.language) == "called_off"]
        return all(typed_note.no_more_than(_without(clause, phrases), own, self.language) for clause in parts)

    def over(self, kind: str, record_id: str) -> bool:
        """Whether the words say plainly that a project has ended."""
        phrases = language_words(self.language, "project_over_words")
        return self.names(kind, record_id) and any(
            endings.has(clause, phrases)
            and not _open_ended(sentence, self.language, yet=True)
            and not _orders(clause, self.language)
            for clause, sentence in self._clauses(kind, record_id)
        )

    def settled(self) -> bool:
        """Whether the words leave nothing open: no question, doubt, condition or "not"."""
        return settled(self.words.quote, self.language)

    def gives(self, op: Any, target: tuple[str, str]) -> bool:
        """Whether the words are about this item, give every value a change to it carries and leave nothing open."""
        return self.settled() and self.names(*target) and self.on_quote.gives_values(op, target)

    def tells(self, text: str, *beside: str) -> bool:
        """Whether every word of a text is in the quote or in one of the other texts it may be drawn from."""
        return typed_note.drawn_from(text, " ".join([self.words.quote, *beside]), self.language)
