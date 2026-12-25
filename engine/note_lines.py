"""What changed between two versions of a note, line by line, by counting (design 6.32, "What arrives").

A line is new when the note holds it more times than the version read before did, so moving lines about, a different
line ending, other white space or a byte-order mark is no change, and a line written a second time is one. Counting is
done in one pass over each version, so a long note rewritten from top to bottom is compared at once. No AI and nothing
of the workspace is used here."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

#: The mark some programs put before the first letter of a text file.
_BYTE_ORDER_MARK = "\ufeff"


@dataclass(frozen=True)
class Changes:
    """`added`: the lines the new version has that the earlier one didn't, in order. `kept`: the lines both have.
    `replaced`: for a line that went and one that came in the same place, the earlier wording and the new one (which
    is among the added lines too)."""

    added: tuple[str, ...]
    kept: tuple[str, ...]
    replaced: tuple[tuple[str, str], ...]


def _lines(text: str) -> list[tuple[str, str]]:
    """The note's lines, blank ones left out: each as it is compared (trimmed, white space inside it collapsed) and as
    it is written (its indent kept, which says what it belongs to)."""
    lines = ((" ".join(line.split()), line.rstrip()) for line in text.removeprefix(_BYTE_ORDER_MARK).splitlines())
    return [(line, written) for line, written in lines if line]


def _count(lines: Iterable[tuple[str, str]]) -> Counter[str]:
    return Counter(line for line, _written in lines)


def same_lines(text: str, earlier: str) -> bool:
    """Whether two texts hold the same lines, whatever their order."""
    return _count(_lines(text)) == _count(_lines(earlier))


def holds_every_line(text: str, earlier: str) -> bool:
    """Whether every line of the earlier text is in this one, as many times."""
    return not _count(_lines(earlier)) - _count(_lines(text))


#: A line both versions have, with which of its repeats it is; "" and 0 stand for the start of the note.
_Place = tuple[str, int]


def _split(
    lines: Iterable[tuple[str, str]], other: Counter[str]
) -> tuple[list[str], dict[tuple[_Place, _Place], list[str]]]:
    """The lines the other version has as well, and the rest by where each stands: between which two of those."""
    met: Counter[str] = Counter()
    both: list[str] = []
    rest: dict[tuple[_Place, _Place], list[str]] = {}
    here: list[str] = []
    last: _Place = ("", 0)
    for line, written in lines:
        met[line] += 1
        if met[line] > other[line]:
            here.append(written)
            continue
        both.append(written)
        place = (line, met[line])
        if here:
            rest[(last, place)] = here
            here = []
        last = place
    if here:
        rest[(last, ("", 0))] = here
    return both, rest


def changes(earlier: str, now: str) -> Changes:
    """What is new in a note against the version read before."""
    old, new = _lines(earlier), _lines(now)
    _, went = _split(old, _count(new))
    kept, came = _split(new, _count(old))
    replaced = [
        (went[place][0].strip(), lines[0].strip())
        for place, lines in came.items()
        if len(lines) == 1 and len(went.get(place, ())) == 1
    ]
    return Changes(tuple(line for lines in came.values() for line in lines), tuple(kept), tuple(replaced))
