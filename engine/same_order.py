"""Facts about one order, parcel or booking (design 6.32, "What the first days say is about the person").

An order's mails come one by one: placed, shipped, refunded. The facts read from them are about one thing, so they sit
on one side: the one its first fact was filed on, or the one the person moved one of them to. Two facts are about one
thing when they hold the same order or booking number (`engine.related_mail.references_in`), in their own words or in
the mail they came from; facts of one mail that was sorted as an order, a bill or a delivery are about one thing too.

A fact one message says twice is one fact: when everything one says the other says too, only the fuller one is kept.
Words alone never decide that two facts from different messages are the same: that is the assistant's to say.

Plain functions over what is stored; nothing here calls AI."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Iterable, Mapping
from functools import lru_cache
from math import ceil
from typing import Any

from engine import secret_marks, sides
from engine.cleaning import normalize
from engine.language_words import language_words
from engine.mail_kinds import is_tracked, kind_of_input
from engine.ops import FactOp
from engine.records import FiledBy
from engine.related_mail import references_in
from engine.secret_words import Finder, bare, finder

#: A mail with more numbers than this lists several orders: none of them is the one its facts are about.
MOST_NUMBERS = 2
#: A longer run of digits is a parcel's tracking number, which no line on a screen repeats.
_LONGEST_SHOWN = 11
_LINK = re.compile(r"https?://\S+")
_SUBJECT = re.compile(r"^subject:\s*(.+)$", re.IGNORECASE | re.MULTILINE)
_TOKEN = re.compile(r"\w+(?:[.,:/-]\w+)*")
#: What the facts of one order's mail share when no number is in reach.
_THIS_MAIL = "this mail"


def numbers_of(text: str, quote: str | None, raw_input: str | None, cfg: Any, view: Any) -> list[str]:
    """The order or booking numbers a fact is about: those in its words and quote, else those in the subject of the mail
    it came from, else the one or two the mail itself names. None is a password or a code."""
    whole = (f"{text}\n{quote or ''}", raw_input or "")
    for part in (whole[0], "\n".join(_SUBJECT.findall(raw_input or "")), whole[1]):
        found = _none_secret(references_in(_LINK.sub(" ", part), cfg.language), whole, cfg, view)
        if found:
            return sorted(found, key=lambda n: (len(n), n)) if len(found) <= MOST_NUMBERS else []
    return []


@lru_cache(maxsize=8)
def _held_in(find: Finder, text: str) -> frozenset[str]:
    """The passwords and codes a text holds: one message is asked about for each fact in it."""
    return frozenset(bare(s.value) for s in find.find(text))


def _none_secret(found: set[str], texts: Iterable[str], cfg: Any, view: Any) -> set[str]:
    """The numbers without a password or a code the whole message or the fact holds, wherever the number was read: a
    subject repeats a code with no word beside it. What a record's words leave out is in none of its other fields."""
    if not found:
        return found
    marked, none = secret_marks.values(view)
    held = {value for text in texts for value in _held_in(finder(cfg), text)} - none
    return {
        n for n in found if bare(n) not in marked and not any(bare(n) in value or value in bare(n) for value in held)
    }


def _home(view: Any, cfg: Any, numbers: Collection[str]) -> str | None:
    """The project the order's facts are filed under: where the person last moved one of them, else where the first one
    is. None when no fact on a side holds one of the numbers."""
    wanted = set(numbers)
    held = [
        fact
        for fact in view.shared_mentioning_any("fact", [*wanted, *(n.lower() for n in wanted)])
        if sides.side_of_project(view, cfg, fact.data.get("project")) is not None
        and wanted
        & (
            set(fact.data.get("numbers") or [])
            | set(numbers_of(fact.data["text"], (fact.data.get("evidence") or {}).get("quote"), None, cfg, view))
        )
    ]
    if not held:
        return None
    moved = []
    for fact in held:
        written = view.ledger(kind="fact", record_id=fact.id, fields=("project",))
        if written and written[-1]["actor"] == "pm":
            moved.append((written[-1]["seq"], fact.data["project"]))
    return max(moved)[1] if moved else held[0].data["project"]


def file_together(
    ops: list[Any],
    view: Any,
    cfg: Any,
    raw_input: str | None,
    *,
    source: str | None = None,
    settled: str | None = None,
    mail_kind: str | None = None,
) -> list[Any]:
    """The ops with each fact about an order that already has a home filed there, whatever project it was given. A
    project the person settled for the hand-in stands, and a fact is never put on a side its watched source doesn't
    serve. The same ops always give the same result."""
    if settled or not sides.side_list(view, cfg) or not any(isinstance(op, FactOp) for op in ops):
        return ops
    served, _ = sides.source_sides(view, cfg, source)
    # The kind the assistant's sorting gave the mail; the word lists stand in when no sorting gave one.
    tracked = is_tracked(mail_kind) if mail_kind else kind_of_input(cfg.watch.mail_kinds, raw_input) is not None
    one_order = [_THIS_MAIL] if tracked else []
    homes: dict[str, str] = {}
    out: list[Any] = []
    for op in ops:
        if not isinstance(op, FactOp):
            out.append(op)
            continue
        numbers = numbers_of(op.text, op.evidence.quote, raw_input, cfg, view)
        keys = [*numbers, *one_order]
        home = next((homes[k] for k in keys if k in homes), None) or (_home(view, cfg, numbers) if numbers else None)
        side = sides.side_of_project(view, cfg, home)
        if side is not None and side != sides.side_of_project(view, cfg, op.project) and (not served or side in served):
            shown = next((n for n in numbers if len(n) <= _LONGEST_SHOWN), None)
            why = FiledBy(by="word", word=shown, project=home) if shown else None
            op = sides.filed(op, project=home, filed_by=why)
        if op.project:
            for key in keys:
                homes.setdefault(key, op.project)
        out.append(op)
    return out


# ---- one message's fact, said twice ----------------------------------------------------------------------------------


def _says(text: str, cfg: Any) -> tuple[frozenset[str], frozenset[str]]:
    """What a fact's words say: the words that carry meaning, and apart from them those that turn it around or put it in
    doubt ("not", "may")."""
    words = set(_TOKEN.findall(normalize(_LINK.sub(" ", text)).replace("'", "")))
    turning = {str(w) for w in language_words(cfg.language, "limiting_words").get("no", [])}
    turning |= {str(w) for w in language_words(cfg.language, "dated_doubt_words")}
    small = {str(w) for w in language_words(cfg.language, "name_skip_words")}
    return frozenset(words - small - turning), frozenset(words & turning)


#: How much of a word its longer forms share with it at least.
_BEGINNING = 5


def _covers(more: frozenset[str], less: frozenset[str]) -> bool:
    """Whether every word of `less` is in `more`, a word and its longer form ("refund", "refunded") being one."""

    def same(a: str, b: str) -> bool:
        short, long = sorted((a, b), key=len)
        return a == b or (
            short.isalpha()
            and long.isalpha()
            and len(short) >= _BEGINNING
            and len(long) - len(short) <= 2
            and long.startswith(short)
        )

    return all(any(same(word, other) for other in more) for word in less)


#: What two facts agree on besides their words when they are one.
_ALIKE = ("on", "on_kind", "about", "basis", "said_by", "event", "series")


#: How much of two facts' words is the same when they may be one fact.
_LIKELY = 0.6


Said = tuple[frozenset[str], frozenset[str]]


def says(text: str, cfg: Any) -> Said:
    """What a fact's words say, to hold against another's (`alike`)."""
    return _says(text, cfg)


def alike(a: Said, b: Said) -> float:
    """How much of two facts' words is the same, or 0 when too little is for them to be one: all of it when one says
    everything the other does, and none when a word turns one of them around."""
    (mine, turned), (theirs, theirs_turned) = a, b
    if turned != theirs_turned or not mine or not theirs:
        return 0.0
    share = 1.0 if _covers(theirs, mine) or _covers(mine, theirs) else len(mine & theirs) / len(mine | theirs)
    return share if share >= _LIKELY else 0.0


#: How many facts are looked at between two moments where a screen may go first.
_AT_A_TIME = 50


def alike_pairs(said: Mapping[str, Said], give_way: Callable[[], None] = lambda: None) -> set[tuple[str, str]]:
    """Every two of these whose words are `alike`, each pair in the order given. Words start alike when they are one
    (`_covers`), and of two alike facts one has at least `_LIKELY` of its words in the other: so the word beginnings
    two facts share are counted first, which is quick, and only those with enough of them are held against each other.
    `give_way` is called every few facts, for a caller that shares its time with the screens."""
    having: dict[str, list[str]] = defaultdict(list)
    for key, (words, _) in said.items():
        for beginning in {word[:_BEGINNING] for word in words}:
            having[beginning].append(key)
    place = {key: n for n, key in enumerate(said)}
    pairs: set[tuple[str, str]] = set()
    for key, (words, _) in said.items():
        if place[key] % _AT_A_TIME == 0:
            give_way()
        shared: Counter[str] = Counter()
        for word in words:
            shared.update(having[word[:_BEGINNING]])
        enough = ceil(_LIKELY * len(words))
        for other in [other for other, n in shared.items() if n >= enough and other != key]:
            pair = (key, other) if place[key] < place[other] else (other, key)
            if pair not in pairs and alike(said[key], said[other]):
                pairs.add(pair)
    return pairs


def likely_repeat(view: Any, cfg: Any, data: Mapping[str, Any]) -> Any | None:
    """The fact on file, whatever input it came from, that this one may only say again: about the same project and
    record, for the same day, with most of its words, none of them turned around. A hint for the assistant, which
    decides whether the two are one."""
    mine = _says(data["text"], cfg)
    if not mine[0]:
        return None
    on_file = view.find("fact", {"project": data.get("project")})
    replaced = {f.data["supersedes"] for f in on_file if f.data.get("supersedes")}
    best, closest = None, 0.0
    for fact in on_file:
        if fact.id in replaced or any(str(fact.data.get(k) or "") != str(data.get(k) or "") for k in ("about", "on")):
            continue
        if (share := alike(mine, _says(fact.data["text"], cfg))) > closest:
            best, closest = fact, share
    return best


def said_before(view: Any, cfg: Any, data: Mapping[str, Any]) -> tuple[Any, bool] | None:
    """The fact the same message already gave that says what this one says, and whether this one says more (it then
    replaces the other); None when there is none."""
    if not data.get("source"):
        return None
    mine, turned = _says(data["text"], cfg)
    if not mine:
        return None
    from_it = view.find("fact", {"source": data["source"]})
    replaced = {f.data["supersedes"] for f in from_it if f.data.get("supersedes")}
    for fact in from_it:
        if fact.id in replaced or any(str(fact.data.get(k) or "") != str(data.get(k) or "") for k in _ALIKE):
            continue
        theirs, theirs_turned = _says(fact.data["text"], cfg)
        if turned != theirs_turned or not theirs:
            continue
        if _covers(theirs, mine):
            return fact, False
        if _covers(mine, theirs):
            return fact, True
    return None
