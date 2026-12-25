"""Whether a quote proves anything: the exact words, whole, and more than the plainest ones (design 6.7).

The words an op quotes from an input justify what it claims. A few letters of a longer word ("art" in "started") or
words every message holds ("the", "it is") are in almost any text, so finding them there proves nothing. A short
quote that says something ("Friday", "yes", an amount, a name) counts like a long one, and so do plain words that are
all somebody said at that point ("Will do.", "I can, thanks")."""

from __future__ import annotations

import re
from collections.abc import Collection

from engine.cleaning import normalize

_WORDS = re.compile(r"\w+(?:'\w+)*")
#: What ends the part of a text that is said in one go: the end of a sentence, a line or a clause.
_PART_ENDS = re.compile(r"[.!?;:,\n()\u2026]+|\s[-\u2013\u2014]+\s")
#: What a quote may leave off a word: a possessive ending.
_POSSESSIVE = re.compile(r"'s(?!\w)")
_SHORT_FORM = re.compile(r"'[^\W\d_]")


def _runs_on(a: str, b: str) -> bool:
    """Whether two characters side by side are inside one word or number: two letters or two digits. Letters of a
    writing without capitals (many of which put no space between words) never are."""
    return (a.isdigit() and b.isdigit()) or (a.lower() != a.upper() and b.lower() != b.upper())


def _whole_at(text: str, start: int, end: int) -> bool:
    if start > 0 and _runs_on(text[start - 1], text[start]):
        return False
    if end >= len(text):
        return True
    if _runs_on(text[end - 1], text[end]):
        return False
    # "we can" out of "we can't" says the opposite of what was written.
    cut = text[end - 1].isalpha() and _SHORT_FORM.match(text, end) and not _POSSESSIVE.match(text, end)
    return not cut


def in_whole_words(quote: str, text: str) -> bool:
    """Whether `text` holds the quote with no word or number cut at either end. Case, spacing and the shape of quote
    marks and dashes don't count."""
    q, held = normalize(quote), normalize(text)
    at = held.find(q) if q else -1
    while at != -1:
        if _whole_at(held, at, at + len(q)):
            return True
        at = held.find(q, at + 1)
    return False


def _bare(text: str) -> str:
    return " ".join(_WORDS.findall(normalize(text)))


def proves(quote: str, text: str, plain: Collection[str]) -> bool:
    """Whether the quote is in `text` as whole words and says something: it holds a word that isn't one of the `plain`
    ones (lowercase), or it is all that was said at that point."""
    if not in_whole_words(quote, text):
        return False
    if any(word not in plain for word in _WORDS.findall(normalize(quote))):
        return True
    return _all_said(quote, text)


def _all_said(quote: str, text: str) -> bool:
    """Whether the quote is all that was said at that point of the text: whole lines, sentences or clauses of it."""
    said = {_bare(part) for part in _PART_ENDS.split(text)}
    return all(_bare(part) in said for part in _PART_ENDS.split(quote) if _bare(part))


#: The most words of a quote that can be a short answer ("Yes, go ahead"), whose question holds what it is about.
BRIEF_WORDS = 4


def brief_answer(quote: str, text: str) -> bool:
    """Whether the quote is a few words that are all somebody said at that point: what they are about is in the
    question they answer, not in them."""
    return len(_WORDS.findall(normalize(quote))) <= BRIEF_WORDS and _all_said(quote, text)


_SAYS = re.compile(r"[^\W\d_]+|\d+")


def shares_nothing(quote: str, text: str, plain: Collection[str]) -> bool:
    """Whether no word, number or stem is in both a quote and the text drawn from it, the `plain` words left out. Two
    words share a stem when they start with the same four letters. A quote in another language than the text can't be
    compared with it and is never judged: one in a writing with no capitals, or a phrase with none of the `plain`
    words of the language."""
    if any(c.isalpha() and c.lower() == c.upper() for c in f"{quote}{text}"):
        return False
    words = _SAYS.findall(normalize(quote))
    if len(words) > BRIEF_WORDS and not any(w in plain for w in words):
        return False

    def told(found: list[str]) -> set[str]:
        return {w if w.isdigit() else w[:4] for w in found if w not in plain}

    mine, theirs = told(words), told(_SAYS.findall(normalize(text)))
    return bool(mine) and bool(theirs) and not mine & theirs
