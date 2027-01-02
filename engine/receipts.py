"""A message that says something is paid (design 6.32, "What arrives", S-2868).

A receipt often carries the invoice it settles, with its "due" line, and a due day that is paid is no deadline. By plain
rules over the words of the message, its files' words included: one that says it is a receipt, or that something was
paid, and says nowhere that something is still owed, makes no dated fact, no payment to-do and so no reminder or
question out of a line of the very bill that is paid. A line is of that bill only when nothing in it speaks of anything
else: its amount is the one paid, in the same currency (or the message bills one amount and names none as paid), its
invoice is the one paid, it isn't about a later payment, and any other words it has are of a bill it names and in what
the message says of the payment: "the application is due" is no bill, whatever fee was paid. Another bill, a rest still
to pay and any other deadline keep their day, and so does every day of a message whose one sentence speaks of a payment
and of a second bill or amount. When it isn't sure the day stays: one question too many is
better than a bill nobody sees. The message, its amount and its number stay where they were, found by search. No AI
runs and nothing is written here."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import pairwise
from typing import Any

from engine.dated_facts import locale_of
from engine.dated_scan import pattern, sentences
from engine.document_dates import dates_with_places
from engine.language_words import language_words
from engine.ops import ActionAddOp, FactOp, OpModel

#: The kinds of day of a fact that a paid bill no longer has.
_KINDS = ("deadline", "bill")
_AMOUNT = re.compile(
    r"(?<![\w.,])(?:(?:US|CA|AU|NZ)?[$€£]\s?\d[\d,]*(?:\.\d{1,2})?(?:\s(?:USD|EUR|GBP|CAD|AUD|NZD))?"
    r"|(?:USD|EUR|GBP|CAD|AUD|NZD)\s?\d[\d,]*(?:\.\d{1,2})?|\d[\d,]*(?:\.\d{1,2})?\s?(?:USD|EUR|GBP|CAD|AUD|NZD))(?![\w])"
)


#: The hyphens a file writes inside a number (a non-breaking one, a dash, one its text lost): all the same.
_HYPHEN = re.compile(r"(?<=\w)[\u2010-\u2015\u2212\x00\xad](?=\w)")


_DIGITS_ALONE = re.compile(r"[\s\d.,]*")
#: A reference that is all a line holds.
_NUMBER_ALONE = re.compile(r"\s*#?\s*((?=[\w/-]*\d)[A-Za-z0-9][\w/-]*)\s*")


def _plain_hyphens(text: str) -> str:
    return _HYPHEN.sub("-", text)


def amounts(text: str) -> list[str]:
    """The amounts of money a text names, as it writes them."""
    return [" ".join(found.group(0).split()) for found in _AMOUNT.finditer(text)]


#: What an amount's sign stands for; a code beside it ("$60 CAD") says it better.
_SIGNS = {"CA$": "CAD", "AU$": "AUD", "NZ$": "NZD", "€": "EUR", "£": "GBP"}
Money = tuple[str, float]


def _value(amount: str) -> Money:
    """An amount as its currency and number, so 60 euros are never taken for 60 dollars."""
    code = re.search(r"USD|EUR|GBP|CAD|AUD|NZD", amount)
    currency = code.group(0) if code else next((c for sign, c in _SIGNS.items() if sign in amount), "USD")
    return currency, float(re.sub(r"[^\d.]", "", amount))


def take_amounts(text: str) -> tuple[set[Money], str]:
    """The amounts of money a text names, each as its currency and number, and the text without them."""
    return {_value(a) for a in amounts(text)}, _AMOUNT.sub(" ", text)


@dataclass(frozen=True)
class _Line:
    """One sentence of a message, as far as a bill goes: its text, the amounts in it, the invoices it names, the last
    one named up to it, and the words left when all that belongs to a bill's line is taken out."""

    text: str
    amounts: frozenset[Money]
    names: frozenset[str]
    under: str | None
    rest: frozenset[str]
    due: bool
    bill: bool


class _Words:
    """The language lists this pass reads, as patterns."""

    def __init__(self, cfg: Any) -> None:
        def of(*names: str) -> re.Pattern[str] | None:
            return pattern([w for name in names for w in language_words(cfg.language, name)])

        self.paid, self.owed = of("receipt_paid_words"), of("receipt_owed_words")
        self.open_yet = of("dated_doubt_words", "not_yet_words")
        self.earlier, self.later = of("receipt_earlier_words"), of("receipt_next_words")
        self.due = of("dated_deadline_words")
        # What calls a line a bill's: "due date" alone says only that it has a day.
        named = [w for w in language_words(cfg.language, "receipt_bill_words") if not (self.due and self.due.search(w))]
        self.bill = pattern(named)
        self.plain = of("receipt_bill_words", "dated_deadline_words", "receipt_paid_words", "receipt_line_words")
        self.locale = locale_of(cfg)
        bill = "|".join(re.escape(w) for w in language_words(cfg.language, "receipt_bill_words") if w.strip())
        # An invoice's own name: "Invoice number 7F3A-0042", "Invoice B", "bill #12".
        self.name = (
            re.compile(
                rf"(?<![\w'-])(?i:{bill})s?(?:\s+(?i:number|no\.?|nr\.?|id))?\s*[:#]?\s*#?"
                r"((?=[\w/-]*\d)[A-Za-z0-9][\w/-]*|[A-Z])(?![\w'/-]|[.,]\d)"
            )
            if bill
            else None
        )
        # A file writes the heading on one line and the number on the next.
        self.heading = re.compile(rf"\s*(?i:{bill})s?\s+(?i:number|no\.?|nr\.?|id)\s*[:#]?\s*") if bill else None

    def _named_below(self, texts: list[str]) -> dict[int, str]:
        """The invoice numbers that stand alone on the line under their heading, by the place of that line."""
        found: dict[int, str] = {}
        for place, (above, text) in enumerate(pairwise(texts), start=1):
            number = _NUMBER_ALONE.fullmatch(text)
            if number and self.heading and self.heading.fullmatch(above):
                found[place] = number.group(1).casefold()
        return found

    def lines(self, texts: list[str]) -> list[_Line]:
        found: list[_Line] = []
        under: str | None = None
        below = self._named_below(texts)
        # Such a number alone names its invoice elsewhere too ("QX7PLMNO-0001 · $10.00 due January 1" at a page's foot).
        known = [re.compile(rf"(?<![\w/-]){re.escape(n)}(?![\w/-])", re.I) for n in {*below.values()} if len(n) >= 6]
        for place, text in enumerate(texts):
            left = _AMOUNT.sub(" ", text)
            for _, start, end in reversed(dates_with_places(left, self.locale) if self.locale else []):
                left = left[:start] + " " + left[end:]
            names = [n.group(1).casefold() for n in self.name.finditer(left)] if self.name else []
            names += [below[place]] if place in below else []
            for number in known:
                names += [n.group(0).casefold() for n in number.finditer(left) if n.group(0).casefold() not in names]
            under = names[-1] if names else under
            if self.name:
                left = self.name.sub(" ", left)
            for number in known:
                left = number.sub(" ", left)
            if self.plain:
                left = self.plain.sub(" ", left)
            # A number left over may be a second bill's ("17 was paid, 18 is due"), so it counts as a word.
            rest = frozenset(w.casefold() for w in re.findall(r"[^\W_]{2,}|\d", left))
            amounts_here = frozenset(map(_value, amounts(text)))
            due = bool(self.due and self.due.search(text))
            bill = bool(self.bill and self.bill.search(text))
            found.append(_Line(text, amounts_here, frozenset(names), under, rest, due, bill))
        return found


def _largest(found: Iterable[Money]) -> dict[str, float]:
    """The largest amount in each currency."""
    most: dict[str, float] = {}
    for currency, number in found:
        most[currency] = max(number, most.get(currency, 0.0))
    return most


class Paid:
    """What a message says was paid, to ask of each of its lines whether it is of the bill that is settled."""

    def __init__(self, words: _Words, lines: list[_Line], paid: list[_Line]) -> None:
        self._words, self._lines = words, lines
        self._amounts = frozenset(a for line in paid for a in line.amounts)
        self._names = frozenset(n for line in paid for n in (line.names or ([line.under] if line.under else [])))
        self._said = frozenset(w for line in paid for w in line.rest)
        self._all_names = frozenset(n for line in lines for n in line.names)
        #: The amounts the message bills: those with "due" beside them, or all of them when none has.
        self._billed = frozenset(a for x in lines if x.due and not self._later(x) for a in x.amounts)
        self._most = _largest(a for x in lines if not self._later(x) for a in x.amounts)

    def _later(self, line: _Line) -> bool:
        return bool(self._words.later and self._words.later.search(line.text))

    def _settles_line(self, line: _Line) -> bool:
        if self._later(line) or line.rest - self._said:
            return False
        if line.rest and not (line.bill and (line.amounts or line.names)):
            return False
        names = line.names or (frozenset([line.under]) if line.under else frozenset())
        if names and not (names <= self._names if self._names else len(self._all_names) == 1):
            return False
        if self._amounts:
            # A line with no amount is of the bill that is paid only when all the message bills was paid.
            if line.amounts:
                return line.amounts <= self._amounts
            most = _largest(self._amounts)
            return all(number <= most.get(currency, 0.0) for currency, number in self._most.items())
        return len(self._billed) <= 1 and (line.amounts <= self._billed or not self._billed)

    def settles(self, quote: str) -> bool:
        """Whether words of the message are of the bill it says is paid: each sentence of them, wherever it stands."""
        asked = sentences(_plain_hyphens(quote))
        for text in asked:
            # The lines that hold these words; only when none does, the lines these words were put together from. A
            # number alone on its line (a table's quantity) is no part of them: "1" stands in every "January 1".
            here = [line for line in self._lines if text in line.text] or [
                line for line in self._lines if line.text in text and not _DIGITS_ALONE.fullmatch(line.text)
            ]
            (alone,) = self._words.lines([text])
            if not (alone.rest or alone.due or alone.bill):
                # A day or an amount and no word, as a table's cell gives it, is no part of each line it stands in.
                here = [line for line in here if line.text == text] or here
            if not all(map(self._settles_line, here or [alone])):
                return False
        return bool(asked)


def read(cfg: Any, title: str, text: str) -> Paid | None:
    """What a message says was paid; None when it doesn't say it is a receipt or that something was paid, or says that
    something is still owed. One with a sentence that names a payment beside a second amount or invoice ("$25 of the
    $100", "invoice 17 was paid, but invoice 18 isn't") is None too: which of them is settled isn't sure. A sentence
    that only speaks of paying ("once it is paid", "not paid"), that is about an earlier bill ("your last payment") or
    that names an amount of nothing says neither."""
    words = _Words(cfg)
    if words.paid is None:
        return None
    lines = words.lines([*sentences(_plain_hyphens(title)), *sentences(_plain_hyphens(text))])
    # "Balance due $0.00" owes nothing.
    if words.owed and any(words.owed.search(x.text) and (not x.amounts or any(n for _, n in x.amounts)) for x in lines):
        return None
    paid = [
        x
        for x in lines
        if words.paid.search(x.text)
        and not (words.open_yet and words.open_yet.search(x.text))
        and not (words.earlier and words.earlier.search(x.text))
        and all(number for _, number in x.amounts)
    ]
    if any(
        len(x.amounts) > 1
        or (len(x.names) > 1 and (x.due or x.rest))
        or (x.due and any(w.isdigit() for w in x.rest))  # "invoice 17 was paid. 18 is due"
        for x in paid
    ):
        return None
    return Paid(words, lines, paid) if paid else None


def without_paid_days(paid: Paid, ops: list[OpModel]) -> list[OpModel]:
    """The steps of an answer to a message that is paid: a fact resting on the paid bill's line keeps its words and
    loses its day, and a to-do with a day resting on it is left out."""

    def settled(op: FactOp | ActionAddOp) -> bool:
        return op.evidence is not None and bool(op.evidence.quote) and paid.settles(op.evidence.quote)

    kept: list[OpModel] = []
    for op in ops:
        if isinstance(op, FactOp) and op.on_kind in _KINDS and settled(op):
            op = op.model_copy(update={"on": None, "on_kind": None, "on_asks": None, "on_line": None})
        elif isinstance(op, ActionAddOp) and (op.due or op.due_words) and settled(op):
            continue
        kept.append(op)
    return kept
