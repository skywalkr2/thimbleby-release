"""The two names one learned word may go by: its full name and its initials (design 6.22). Two entries are one thing
when the initials of one are the other's word and their meanings agree; two that only share initials stay two. The
longer name is the one kept, its meaning says the initials, and the entry is then found in a text by either."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from engine import plain_wording, proposals
from engine.sides import word
from engine.storage.store import id_number

_PART = re.compile(r"[^\W_]+")
_MOST_INITIALS = 6
#: How an entry from a message came into use: read in one, or once several agreed.
_ALONE = ("input", "agreement")


def _of(term: str) -> set[str]:
    """The initials a name of several words has, lowercased: of every word, and without the small joining ones."""
    words = [w.lower() for w in _PART.findall(plain_wording.plain(term).replace("'", ""))]
    small = plain_wording.small_words()
    return {"".join(w[0] for w in kept) for kept in (words, [w for w in words if w not in small]) if len(kept) > 1}


def _short(term: str) -> str | None:
    """The word as initials, lowercased, or None when it can be none: two to six letters written in capitals."""
    letters = "".join(_PART.findall(term))
    bare = re.sub(r"[.\s&]", "", term)
    return letters.lower() if letters == bare and letters.isupper() and 2 <= len(letters) <= _MOST_INITIALS else None


def longer_first(one: str, two: str) -> bool | None:
    """Whether the second is the first one's initials (True), the first the second's (False), or neither (None)."""
    for name, initials, answer in ((one, two, True), (two, one, False)):
        if (short := _short(initials)) is not None and short in _of(name):
            return answer
    return None


def _says(text: str, name: str) -> bool:
    return bool(name.strip()) and re.search(rf"(?<!\w){re.escape(name.strip())}(?!\w)", text, re.IGNORECASE) is not None


def agree(one: Mapping[str, Any], two: Mapping[str, Any]) -> bool:
    """Whether two meanings are of one thing: one says the other's word, or they share a word that says something.
    A word nobody has explained agrees with nothing."""
    if "unknown" in (one.get("confidence"), two.get("confidence")):
        return False
    meanings = [str(d.get("meaning") or "") for d in (one, two)]
    if _says(meanings[0], str(two.get("term") or "")) or _says(meanings[1], str(one.get("term") or "")):
        return True
    a, b = (plain_wording.telling_words(m) for m in meanings)
    return bool(a & b)


def names_of(data: Mapping[str, Any]) -> list[str]:
    """Every name an entry is known by: its word, and its initials when its meaning says them."""
    term, meaning = str(data.get("term") or ""), str(data.get("meaning") or "")
    found = re.findall(r"(?<!\w)[^\W\d_]{2,6}(?!\w)", meaning) if " " in term.strip() else []
    short = {w for w in found if w.isupper() and w.lower() in _of(term)}
    return [term, *sorted(short)]


def used_in(data: Mapping[str, Any], text: str) -> bool:
    """Whether a text uses the entry's word, by either of its names."""
    return any(_says(text, name) for name in names_of(data))


def with_initials(cfg: Any, longer: Mapping[str, Any], initials: str) -> dict[str, str]:
    """The fields of the entry with the longer name once its meaning says the initials too."""
    term, meaning = str(longer["term"]), str(longer["meaning"])
    if not re.search(rf"(?<!\w){re.escape(initials)}(?!\w)", meaning):
        meaning = word(cfg, "learned.also_called").format(meaning=meaning.rstrip(" ."), initials=initials)
    return {"term": term, "meaning": meaning, "text": f"{term}: {meaning}"}


def learned_alone(data: Mapping[str, Any]) -> bool:
    """Whether an entry came from messages alone: not the person's words, nothing they kept or corrected, and no slot
    they keep each week."""
    return (
        data.get("origin") == "input"
        and not data.get("kept_by")
        and data.get("activated") in _ALONE
        and not data.get("routine")
    )


def other_of(view: Any, cfg: Any, data: dict[str, Any], own_id: str | None = None) -> Any | None:
    """The entry in use that is this one under its other name, over the same work and the same sides, if any; the
    oldest first."""
    if data.get("routine"):
        return None
    return next(
        (
            s
            for s in sorted(view.list("glossary_entry"), key=lambda s: id_number(s.id) or 0)
            if s.id != own_id
            and s.data.get("status") == "active"
            and not s.data.get("routine")
            and longer_first(s.data["term"], data["term"]) is not None
            and agree(s.data, data)
            and proposals.scopes_overlap(s.data.get("applies_to") or {}, data.get("applies_to") or {})
            and proposals.same_reach(view, cfg, s.data, data)
        ),
        None,
    )
