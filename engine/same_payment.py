"""Whether two lines of the schedule say one payment (design 7.7, "Timeline"): a bill a calendar holds, and the same
bill in another calendar or read from a message. Same day, same amount, and the same payee or the same words once the
day, the amount and the words any payment is told with are taken off. Less than that is two. Plain rules over the words
and the language's lists; nothing is stored, joined or changed, and nothing calls AI."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from engine.cleaning import normalize
from engine.dated_facts import locale_of
from engine.dated_scan import pattern
from engine.document_dates import dates_with_places
from engine.due_phrases import date_phrases
from engine.language_words import language_words
from engine.receipts import Money, take_amounts
from engine.today import AgendaItem

_WORD = re.compile(r"\w+(?:['’.,/-]\w+)*")
#: The lists whose words any payment may be told with: they never say which payment it is.
_SAYS_NOTHING = (
    "name_skip_words",
    "receipt_bill_words",
    "receipt_line_words",
    "payment_words",
    "dated_deadline_words",
    "dated_renewal_words",
)


@dataclass(frozen=True)
class Payment:
    """What a line says of a payment: the amounts it names, the words left beside them, the names among those, and
    whether it is money coming back."""

    amounts: frozenset[Money]
    words: frozenset[str]
    names: frozenset[str]
    back: bool


@lru_cache(maxsize=64)
def _pattern(words: tuple[str, ...]) -> re.Pattern[str] | None:
    return pattern(list(words))


def _of(cfg: Any, *names: str) -> re.Pattern[str] | None:
    return _pattern(tuple(str(w) for name in names for w in language_words(cfg.language, name)))


def without_days(cfg: Any, text: str) -> str:
    """A text without the days it names."""
    for _, start, end in reversed(dates_with_places(text, locale_of(cfg) or "en-us")):
        text = f"{text[:start]} {text[end:]}"
    for phrase in date_phrases(text):
        text = re.sub(rf"(?<!\w){re.escape(phrase)}(?!\w)", " ", text, flags=re.IGNORECASE)
    return text


def of(cfg: Any, text: str) -> Payment | None:
    """What a line says of a payment; None when it names no amount."""
    amounts, rest = take_amounts(text)
    if not amounts:
        return None
    rest = without_days(cfg, rest)
    nothing, back = _of(cfg, *_SAYS_NOTHING), _of(cfg, "money_back_words")
    found = [
        (w.group(0), w.start())
        for w in _WORD.finditer(nothing.sub(lambda m: "." * len(m[0]), rest) if nothing else rest)
    ]
    first = next((m.start() for m in _WORD.finditer(rest)), -1)
    words, names = set(), set()
    for n, (word, at) in enumerate(found):
        plain = normalize(word).removesuffix("'s").rstrip("s") or normalize(word)
        words.add(plain)
        after = found[n + 1] if n + 1 < len(found) else None
        # A capital opens every sentence, so the first word is a name only with another beside it ("Glass Orchard").
        beside = after is not None and after[0][:1].isupper() and not rest[at + len(word) : after[1]].strip()
        if word[:1].isupper() and (at != first or beside):
            names.add(plain)
    return Payment(frozenset(amounts), frozenset(words), frozenset(names), bool(back and back.search(text)))


def same(a: Payment | None, b: Payment | None) -> bool:
    """Whether two lines of one day say one payment: the same amounts, and the same words, or the payee one names with
    nothing of its own beside what the other says. Two lines that each say something the other doesn't are two."""
    if a is None or b is None or a.amounts != b.amounts or a.back != b.back or not a.words or not b.words:
        return False
    if a.words == b.words:
        return True
    fewer, more = (a, b) if len(a.words) < len(b.words) else (b, a)
    return fewer.words < more.words and bool(fewer.names)


def of_a_payment(cfg: Any, text: str) -> bool:
    """Whether a line's own words say it is about a payment or a bill."""
    said = _of(cfg, "payment_words", "receipt_bill_words")
    return bool(said and said.search(text))


def asks_money_or_a_day(cfg: Any, text: str) -> bool:
    """Whether a line's own words say it is a payment or a deadline: it names an amount, or says so."""
    said = _of(cfg, "payment_words", "dated_deadline_words")
    return bool(take_amounts(text)[0] or (said and said.search(text)))


def where(item: AgendaItem) -> str:
    """The calendar an entry is in: the app's own, or a connected one."""
    return "own" if item.own else f"calendar {item.source}"


def first_told(item: AgendaItem) -> tuple[Any, ...]:
    """The order one payment's entries are taken in: one with a time before one without, then the earliest."""
    return item.all_day, item.start, item.title.casefold(), item.snapshot


def may_be_one(item: AgendaItem) -> bool:
    """Whether an entry may be one payment told in two places: on one day, still on and no parcel."""
    return len(item.days) == 1 and not item.cancelled and item.delivery is None


def on_sides(view: Any, cfg: Any, kind: str, record_id: str | None, shown: Iterable[str]) -> frozenset[str]:
    """The sides the words of a line belong to: those it is shown on, else those of what it was read from."""
    from engine.provenance import sides_of_item

    return frozenset(shown) or (record_id and sides_of_item(view, cfg, kind, record_id)) or frozenset()


def one_each[T](
    cfg: Any, lines: Sequence[T], told: Callable[[T], tuple[str, str]], sides: Callable[[T], Iterable[str]]
) -> list[list[T]]:
    """The lines of one day, in the order given, those that say one payment together. `told` gives where a line is and
    its words, and `sides` the sides it is on. Two lines in one place are two, and so are two on different sides, whose
    words never stand together; a line joins the others only when it is one payment with each."""
    groups: list[list[tuple[T, str, frozenset[str], Payment | None]]] = []
    for line in lines:
        place, text = told(line)
        mine = of(cfg, text)
        on = frozenset(sides(line)) if mine else frozenset()
        for group in groups:
            if all(
                place != other and (not on or not theirs_on or on == theirs_on) and same(mine, theirs)
                for _, other, theirs_on, theirs in group
            ):
                group.append((line, place, on, mine))
                break
        else:
            groups.append([(line, place, on, mine)])
    return [[line for line, *_ in group] for group in groups]
