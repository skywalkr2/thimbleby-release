"""Choosing what a packet section holds within a bound (design 6.6), before the section is written.

A section of a packet (lessons, people, open to-dos, open questions, calendar entries) grows with a workspace's history.
Each is given a budget in characters. While its entries fit, all of them go in, as they always have. Past it, the
entries a run must never miss stay, and the rest are ranked by how closely they match what the input is about, up to
the budget. Three things hold, whatever the sizes:

- the choice is deterministic: the same input and records give the same entries, in the same order;
- a section with anything relevant to the input keeps at least one such entry;
- what each section looked at, kept and left out, and why, is returned for the run's knowledge log, never put in the
  packet.

Plain functions over what the caller reads; nothing here decides what an entry means, it only narrows what is looked at
by relevance (a plain function may narrow, never decide).
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any, NamedTuple

from engine.records import SectionBound

#: The reasons an entry is left out, as the run's log says them.
OVER_BUDGET = "over the section's budget"
NO_MATCH = "no match to the input"
#: How many left-out ids one section's log keeps (the count is always whole).
LEFT_OUT_IDS = 100


#: The longest text whose words are kept for the next packet. Record texts (lessons, people, to-dos) are short and
#: scored for every input; an input's own text is scored once, so it is never kept.
KEPT_TEXT_CHARS = 2_000
#: The most characters of text whose words are kept at once; the least recently used go first past it.
KEPT_CHARS = 2_000_000

_kept: OrderedDict[str, frozenset[str]] = OrderedDict()
_kept_chars = 0
_kept_lock = threading.Lock()


def words_of(text: str) -> frozenset[str]:
    """The words and ids of a text worth matching on (`knowledge_section._overlap_words`). A short text's are kept for
    the next packet, since the same lessons and people are scored for every input, up to `KEPT_CHARS` characters of
    text in all; a longer one's (an input's own text) are worked out each time, so reading many long mails never keeps
    their words."""
    global _kept_chars
    if len(text) > KEPT_TEXT_CHARS:
        return _words(text)
    with _kept_lock:
        found = _kept.get(text)
        if found is not None:
            _kept.move_to_end(text)
            return found
    found = _words(text)
    with _kept_lock:
        if text not in _kept:
            _kept[text] = found
            _kept_chars += len(text)
            while _kept_chars > KEPT_CHARS and _kept:
                old, _ = _kept.popitem(last=False)
                _kept_chars -= len(old)
    return found


def kept_chars() -> int:
    """How many characters of text have their words kept now."""
    with _kept_lock:
        return _kept_chars


def _words(text: str) -> frozenset[str]:
    from engine.knowledge_section import _overlap_words

    return frozenset(_overlap_words(text))


class Match(NamedTuple):
    """How closely an entry matches what the input is about: the people it names that the input names, the projects it
    belongs to that the input is about, and the words and ids they share. Compared in that order."""

    people: int = 0
    projects: int = 0
    words: int = 0

    def __bool__(self) -> bool:
        return any(self)


@dataclass(frozen=True)
class Focus:
    """What an input is about: the people and projects it names and the words and ids it uses."""

    people: frozenset[str] = frozenset()
    projects: frozenset[str] = frozenset()
    words: frozenset[str] = frozenset()

    @classmethod
    def of(cls, people: Iterable[str], projects: Iterable[str], text: str) -> Focus:
        return cls(frozenset(people), frozenset(projects), words_of(text or ""))

    def match(self, text: str = "", people: Iterable[str] = (), projects: Iterable[str] = ()) -> Match:
        return Match(
            len(self.people.intersection(people)),
            len(self.projects.intersection(projects)),
            len(self.words & words_of(text)) if self.words and text else 0,
        )

    def names(self, *person_ids: str | None) -> bool:
        """Whether any of these people is one the input names."""
        return any(p in self.people for p in person_ids if p)


@dataclass(frozen=True)
class Chosen[T]:
    kept: list[T]
    bound: SectionBound


def id_order(record_id: str) -> tuple[str, int, str]:
    """An id as a person reads the order: LES-2 before LES-10."""
    prefix, _, number = record_id.rpartition("-")
    return prefix, int(number) if number.isdigit() else 0, record_id


def id_number(record_id: str) -> int:
    """The number an id ends in (0 for none): a larger one was made later."""
    return id_order(record_id)[1]


def choose[T](
    section: str,
    items: Sequence[T],
    *,
    budget: int,
    size: Callable[[T], int],
    ident: Callable[[T], str],
    match: Callable[[T], Match],
    newest: Callable[[T], Any] = lambda _item: 0,
    always: Callable[[T], bool] = lambda _item: False,
    urgency: Callable[[T], Any | None] | None = None,
    urgent_share: float = 0.5,
) -> Chosen[T]:
    """The entries of a section within its `budget` (characters, by `size`). Everything stays while it fits. Past it
    the entries `always` is true for stay, then the rest by how closely they `match` (people, then projects, then
    words), newest first (`newest`, larger is newer), then by id, until the next one would pass the budget. If the
    section had a relevant entry and none was kept, the best one is kept anyway. The entries come back in the order
    they were given; `bound` says what was looked at, kept and left out, and why.

    With `urgency`, a past-budget section sets aside up to `urgent_share` of its budget, after `always` and before the
    match, for the entries it gives a key (none for the rest), smallest key first, then by id; the rest of the budget,
    and any of that share not used, goes by match as above. The budget as a whole does not change."""
    total = sum(size(i) for i in items)
    if total <= budget:
        return Chosen(list(items), SectionBound(section=section, candidates=len(items), kept=len(items)))
    matches = {id(i): match(i) for i in items}
    keep: set[int] = {id(i) for i in items if always(i)}
    used = sum(size(i) for i in items if id(i) in keep)
    rest = [i for i in items if id(i) not in keep]
    if urgency is not None:
        urgent = [(urgency(i), i) for i in rest]
        urgent = sorted(
            ((key, i) for key, i in urgent if key is not None), key=lambda pair: (pair[0], id_order(ident(pair[1])))
        )
        spent = 0
        for _key, item in urgent:
            cost = size(item)
            if spent + cost > budget * urgent_share or used + cost > budget:
                break
            keep.add(id(item))
            spent += cost
            used += cost
        rest = [i for i in rest if id(i) not in keep]
    # Three stable passes: by id, then newest first, then by closeness, so ties fall to recency and then to id.
    rest.sort(key=lambda i: id_order(ident(i)))
    rest.sort(key=newest, reverse=True)
    rest.sort(key=lambda i: matches[id(i)], reverse=True)
    for item in rest:
        cost = size(item)
        if used + cost > budget:
            break
        keep.add(id(item))
        used += cost
    if not any(matches[id(i)] for i in items if id(i) in keep):
        relevant = next((i for i in rest if matches[id(i)]), None)
        if relevant is not None:
            keep.add(id(relevant))
    kept = [i for i in items if id(i) in keep]
    out = [i for i in items if id(i) not in keep]
    why: dict[str, int] = {}
    for item in out:
        reason = OVER_BUDGET if matches[id(item)] else NO_MATCH
        why[reason] = why.get(reason, 0) + 1
    return Chosen(
        kept,
        SectionBound(
            section=section,
            candidates=len(items),
            kept=len(kept),
            left_out=len(out),
            why=why,
            left_out_ids=[ident(i) for i in out[:LEFT_OUT_IDS]],
        ),
    )


def merged(*groups: Iterable[SectionBound]) -> list[SectionBound]:
    """The section records of several parts of a packet in one list, a section named twice added together."""
    found: dict[str, SectionBound] = {}
    for group in groups:
        for one in group:
            before = found.get(one.section)
            if before is None:
                found[one.section] = one
                continue
            why = dict(before.why)
            for reason, count in one.why.items():
                why[reason] = why.get(reason, 0) + count
            found[one.section] = SectionBound(
                section=one.section,
                candidates=before.candidates + one.candidates,
                kept=before.kept + one.kept,
                left_out=before.left_out + one.left_out,
                why=why,
                left_out_ids=[*before.left_out_ids, *one.left_out_ids][:LEFT_OUT_IDS],
            )
    return list(found.values())


class Bound:
    """One packet's choices within its budgets: what the input is about, the settings, and the records of every section
    chosen so far, with the people the kept entries name (so the people section keeps them too)."""

    def __init__(self, focus: Focus, settings: Any) -> None:
        self.focus = focus
        self.settings = settings
        self.sections: list[SectionBound] = []
        self.named: set[str] = set()
        #: The record of each section as it was last chosen, so the section's text can say it was cut.
        self.cut: dict[str, SectionBound] = {}

    def cut_note(self, section: str, noun: str) -> str:
        """The line a cut section starts with: how many of its entries are shown. Empty for a section that fit (or was
        not chosen), so a packet inside its budgets reads as it always did."""
        found = self.cut.get(section)
        if found is None or not found.left_out:
            return ""
        return f"({found.kept} of {found.candidates} {noun} shown; the list is cut, so it is partial)"

    def choose(
        self,
        section: str,
        items: Sequence[Any],
        budget: int,
        size: Callable[[Any], int],
        match: Callable[[Any], Match],
        always: Callable[[Any], bool] = lambda _item: False,
        people_of: Callable[[Any], Iterable[str]] = lambda _item: (),
        newest: Callable[[Any], Any] | None = None,
        urgency: Callable[[Any], Any | None] | None = None,
    ) -> list[Any]:
        """The records of a section within `budget`, as `choose` picks them (larger id numbers are newer unless `newest`
        says otherwise); the people they name are remembered in `named`."""
        chosen = choose(
            section,
            items,
            budget=budget,
            size=size,
            ident=lambda i: i.id,
            match=match,
            newest=newest or (lambda i: id_number(i.id)),
            always=always,
            urgency=urgency,
        )
        self.sections.append(chosen.bound)
        self.cut[section] = chosen.bound
        for item in chosen.kept:
            self.named.update(people_of(item))
        return chosen.kept
