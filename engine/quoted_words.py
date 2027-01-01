"""Whether a quote proves anything: the exact words, whole, and more than the plainest ones (design 6.7).

The words an op quotes from an input justify what it claims. A few letters of a longer word ("art" in "started") or
words every message holds ("the", "it is") are in almost any text, so finding them there proves nothing. A short
quote that says something ("Friday", "yes", an amount, a name) counts like a long one, and so do plain words that are
all somebody said at that point ("Will do.", "I can, thanks"). One of a letter or two ("ok", "no") counts only so."""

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


#: Marks that take no room on a page: zero-width characters and soft hyphens, which mail puts between and inside words.
_INVISIBLE = dict.fromkeys((0x200B, 0x200C, 0x200D, 0x200E, 0x200F, 0x2060, 0xFEFF, 0x034F, 0x00AD))
#: The address behind a linked word, as a message's text writes it after the word: "delivery (https://...) today".
_LINK_BEHIND = re.compile(r"(?<![^\S\n])[^\S\n]*(?:\(https?://[^\s()<>]*\)|<https?://[^\s<>]*>)", re.IGNORECASE)

#: Stars a plain message puts around words to stand for bold: "*Out for delivery* today".
_STARRED = re.compile(r"(?<![\w*])\*{1,3}(?=\S)([^*\n]+)(?<=\S)\*{1,3}(?![\w*])")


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


def _readings(quote: str, text: str) -> list[tuple[str, str]]:
    """The quote and the text as they are, and as a reader sees them: without the marks that take no room, the stars
    that stand for bold and the addresses behind the text's linked words. A quote that gives an address itself is only
    looked for as written, so one that isn't in the text never passes."""
    as_seen = tuple(_STARRED.sub(r"\1", words.translate(_INVISIBLE)) for words in (quote, text))
    if "://" not in quote:
        as_seen = as_seen[0], _LINK_BEHIND.sub("", as_seen[1])
    return [(quote, text)] if as_seen == (quote, text) else [(quote, text), as_seen]


def after(quote: str, text: str) -> str | None:
    """What a text says right after a quote in it, comparable (`normalize`), wherever the evidence check finds the
    quote (`_readings`); None when it isn't there."""
    for q, held in _readings(quote, text):
        _, found, rest = normalize(held).partition(normalize(q))
        if found:
            return rest
    return None


def in_whole_words(quote: str, text: str) -> bool:
    """Whether `text` holds the quote with no word or number cut at either end. Case, spacing, the shape of quote
    marks and dashes, marks that take no room,
    stars for bold and the addresses behind linked words don't count (`_readings`)."""
    return any(_held(q, held) for q, held in _readings(quote, text))


def _held(quote: str, text: str) -> bool:
    q, held = normalize(quote), normalize(text)
    at = held.find(q) if q else -1
    while at != -1:
        if _whole_at(held, at, at + len(q)):
            return True
        at = held.find(q, at + 1)
    return False


def _bare(text: str) -> str:
    return " ".join(_WORDS.findall(normalize(text)))


#: A quote of fewer letters and figures than this ("ok", "no", "5") says something only when it is all that was said.
_TINY = 3


def proves(quote: str, text: str, plain: Collection[str]) -> bool:
    """Whether the quote is in `text` as whole words and says something: it holds a word that isn't one of the `plain`
    ones (lowercase), or it is all that was said at that point. One of a letter or two must always be all that was
    said: in a longer sentence it is in almost any text."""
    for q, held in _readings(quote, text):
        words = _WORDS.findall(normalize(q))
        if not words or not _held(q, held):
            continue
        if (sum(map(len, words)) >= _TINY and any(word not in plain for word in words)) or _all_said(q, held):
            return True
    return False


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


def says(text: str, plain: Collection[str]) -> set[str]:
    """The words of a text that say something: its words and numbers without the `plain` ones."""
    return {w for w in _SAYS.findall(normalize(text)) if w not in plain}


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
