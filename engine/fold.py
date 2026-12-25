"""How words are compared when somebody looks for something: one form for a name however it is typed.

The search box and the assistant's own search both compare through here (design 7.12, 6.22), so "Jose" finds José,
"O'Brien" finds O’Brien and OBrien, and case never matters. Accents come off letters that have a plain letter under
them; the marks other scripts need to say a different sound stay.
"""

from __future__ import annotations

import re
import unicodedata

#: Letters with no plain letter under them in Unicode, as people type them on a keyboard that lacks them.
_LETTERS = str.maketrans({"ø": "o", "ł": "l", "đ": "d", "ð": "d", "þ": "th", "æ": "ae", "œ": "oe", "ı": "i"})
#: The characters written for an apostrophe: the straight one, the two curly ones, the accents typed in their place.
APOSTROPHES = "'\u2018\u2019\u02bc\u0060\u00b4\uff07"
_APOSTROPHE = re.compile(f"[{APOSTROPHES}]")
#: The accents of Latin, Greek and Cyrillic letters.
_ACCENT = re.compile("[\u0300-\u036f]+")


def _marks() -> str:
    """The marks that belong to the letter before them (vowel signs, tones), as the ranges of a character class."""
    found = [i for i in range(0x300, 0x10000) if unicodedata.category(chr(i)) in ("Mn", "Mc")]
    ranges: list[list[int]] = []
    for i in found:
        if ranges and ranges[-1][1] == i - 1:
            ranges[-1][1] = i
        else:
            ranges.append([i, i])
    return "".join(f"{chr(a)}-{chr(b)}" if a != b else chr(a) for a, b in ranges)


_LETTER = f"(?:[^\\W_]|[{_marks()}])"
#: A word as written: letters and digits of any script, with an apostrophe inside it.
_WORD = re.compile(f"{_LETTER}+(?:[{APOSTROPHES}]{_LETTER}+)*")
#: Scripts written with no space between words: a word in one is found by each pair of letters that stand together.
_UNSPACED = re.compile(
    "[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff]+"
)


def _plain(text: str) -> str:
    """Lower case, with the accents taken off. The apostrophes stay."""
    if text.isascii():
        return text.lower()
    apart = unicodedata.normalize("NFD", text.casefold())
    return unicodedata.normalize("NFKC", _ACCENT.sub("", apart)).translate(_LETTERS)


def folded(text: str) -> str:
    """A text as names are compared: no case, no accents, no apostrophes."""
    return _APOSTROPHE.sub("", _plain(text))


def unspaced(word: str) -> bool:
    """Whether a word is in a script written with no space between words, so a pair of letters is a whole word of it."""
    return not word.isascii() and _UNSPACED.search(word) is not None


def _forms(word: str) -> frozenset[str]:
    """The forms a word (already plain) is found by. One with an apostrophe is found without it ("obrien") and by the
    parts of it ("brien"), so "the client's" still finds "client"."""
    if unspaced(word):
        pairs = {run[i : i + 2] for run in _UNSPACED.findall(word) for i in range(max(1, len(run) - 1))}
        return frozenset({*pairs, *(part for part in _UNSPACED.split(word) if part)})
    parts = _APOSTROPHE.split(word)
    return frozenset(parts) if len(parts) == 1 else frozenset({"".join(parts), *(p for p in parts if len(p) > 1)})


def words(text: str, shortest: int = 1, joined: bool = True) -> set[str]:
    """Every form of every word of a text, of at least `shortest` characters. With `joined` false a word with an
    apostrophe counts only by its parts."""
    found: set[str] = set()
    for word in set(_WORD.findall(_plain(text))):
        if word.isalnum() and word.isascii():
            found.add(word)
        elif joined or not _APOSTROPHE.search(word):
            found |= _forms(word)
        else:
            found.update(_APOSTROPHE.split(word))
    return {w for w in found if len(w) >= shortest}


def terms(text: str, shortest: int = 1) -> dict[str, frozenset[str]]:
    """The words of a text that asks for something, in the order they come: each as it reads and the forms any one of
    which is a match for it. A word that comes again in another form ("client", "client's") is one word."""
    found: dict[str, frozenset[str]] = {}
    for word in _WORD.findall(_plain(text)):
        forms = frozenset(f for f in _forms(word) if len(f) >= shortest)
        if not forms:
            continue
        if unspaced(word):
            for form in sorted(forms):
                found.setdefault(form, frozenset({form}))
            continue
        same = next((k for k, held in found.items() if held & forms), None)
        if same is None:
            found[_APOSTROPHE.sub("", word)] = forms
        else:
            found[same] = found[same] | forms
    return found


def places(text: str, wanted: frozenset[str]) -> list[tuple[int, int, str]]:
    """Where the wanted forms stand in a text as written: the start and end of each word that has one, and the form."""
    out = []
    for match in _WORD.finditer(text):
        for form in _forms(_plain(match.group(0))) & wanted:
            at = match.start()
            if len(form) < len(match.group(0)) and _UNSPACED.search(form):
                at += max(match.group(0).find(form), 0)
                out.append((at, at + len(form), form))
            else:
                out.append((match.start(), match.end(), form))
    return out
