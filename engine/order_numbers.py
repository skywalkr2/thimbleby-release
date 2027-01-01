"""The numbers that name one order, parcel or case, and what they prove (design 6.32, "What arrives").

Two rules rest on them. A number the assistant gives for a delivery is the one its input writes: compared by its letters
and digits alone, it stands in the words or in one of their link addresses, and is kept the way it is written there. One
that stands nowhere may still be a delivery's number on file, which a mail that only says "it arrived" is about; any
other is sent back once and then left out. And a step on a to-do that names numbers of its own belongs to
it only when the step's words name one of them or none: with other numbers and none in common, the message is about
another order, so it is sent back once and then asked about, never added. Ending a to-do asks more: there a short
number after the word that leads it counts too ("invoice 4471")."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

#: How many digits make a number the name of one order, parcel or case, and never a price, a year or a short count.
_DIGITS = 8
#: A number in groups of digits with a space between ("9334 6110 ..."), or one run of letters, digits and dashes.
_WRITTEN = re.compile(
    r"(?<![0-9A-Za-z])(?:\d{3,4}(?: \d{2,4}){2,}|[0-9A-Za-z](?:[0-9A-Za-z]|[-\u2010\u2011](?=[0-9A-Za-z]))+)"
    r"(?![0-9A-Za-z])"
)
#: What may stand after a word that leads a number, when it is a short one: marked as a number ("invoice no. 47"),
#: of four digits or more with no mark ("invoice 4471"), or one capital letter ("order B"), never "I" or "A".
_SHORT = (
    r"(?:\s*(?:#|no\.|nr\.|number)\s*:?\s*#?\s*([0-9A-Z-]*\d[0-9A-Z-]*)|:?\s+([0-9A-Z-]*\d{4}[0-9A-Z-]*)|\s+([B-HJ-Z]))"
)
_YEAR = re.compile(r"(?:19|20)\d\d")
_DATE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}(?:T[\d:.]+(?:Z|[+-]\d{2}:?\d{2})?)?\b"
    r"|\b(?:0?[1-9]|[12]\d|3[01])([-/.])(?:0?[1-9]|[12]\d|3[01])\1(?:20)?\d\d\b"
)
_ALONE = re.compile(r"[^0-9a-z]")


def key(value: str | None) -> str:
    """A number as compared: its letters and digits, capitals ignored."""
    return _ALONE.sub("", (value or "").casefold())


def named(*texts: str | None) -> dict[str, str]:
    """The long numbers in some words, each by its key with the way it is first written."""
    found: dict[str, str] = {}
    for text in texts:
        for match in _WRITTEN.finditer(_DATE.sub(" ", text or "")):
            if sum(c.isdigit() for c in match[0]) >= _DIGITS:
                found.setdefault(key(match[0]), match[0])
    return found


#: A phone number as people write one: groups of digits with a space or a dash between, or one run after a plus sign.
_PHONE = re.compile(
    r"(?<![\w-])(?:\+\d{1,3}[ -]?)?(?:\(\d{2,5}\)[ -]?|0\d{2,4}[ -]|\d{3}[ -](?=\d{3}[ -]))\d{3,4}[ -]?\d{3,4}(?![\w-])"
    r"|(?<!\w)\+\d{9,15}(?!\w)"
)


def orders(texts: Iterable[str | None], others: Iterable[str]) -> dict[str, str]:
    """The long numbers in some words that may name an order: not a phone number, nor one that stands right after a word
    for another kind of number ("account 40021877", `others`)."""
    kept = [_PHONE.sub(" ", _DATE.sub(" ", text or "")) for text in texts]
    led, plain = _led(kept, others)
    return {k: v for k, v in named(*kept).items() if k not in led - plain}


def own_references(texts: Iterable[str], words: Iterable[str], second: Iterable[str] = ()) -> set[str]:
    """The numbers an input only ever gives as the reference of a request or a case ("Service Request # 40871262"), each
    by its key. From a company other than the one a to-do's number came from, such a number is that company's own name
    for the matter and says nothing about another order."""
    led, plain = _led(texts, words, second)
    return led - plain


def given_as(texts: Iterable[str], words: Iterable[str], second: Iterable[str] = ()) -> set[str]:
    """The numbers some texts give right after one of these words at least once ("Order number: 27-10482-55310"), each
    by its key: never a customer number or a phone number that stands at the foot of every mail. After another number,
    a word of `second` starts a number of its own: in "order 48213977 (tracking 5520884103)" only the first is an
    order."""
    return _led(texts, words, second)[0]


def nearest(texts: Iterable[str], quote: str | None, numbers: Mapping[str, str]) -> dict[str, str]:
    """Of some numbers a message gives, the one written closest to the words quoted from it, by its key with the way it
    is written: what a line that names none of them is about. Empty when the quote stands in none of the texts."""
    said = " ".join((quote or "").split())
    for text in texts:
        flat = " ".join((text or "").split())
        at = flat.find(said) if said else -1
        if at < 0:
            continue
        ends = at + len(said)
        away = {
            k: min(max(m.start() - ends, at - m.end(), 0) for m in re.finditer(re.escape(written), flat))
            for k, written in numbers.items()
            if written in flat
        }
        if away:
            close = min(away, key=away.__getitem__)
            return {close: numbers[close]}
    return {}


def _led(texts: Iterable[str], words: Iterable[str], second: Iterable[str] = ()) -> tuple[set[str], set[str]]:
    """The long numbers that stand right after one of these words, and those that stand elsewhere, each by its key."""
    leads, anew = {w.casefold() for w in words}, {w.casefold() for w in second}
    led: set[str] = set()
    plain: set[str] = set()
    for text in texts:
        clean, past = _DATE.sub(" ", text or ""), 0
        for match in _WRITTEN.finditer(clean):
            if sum(c.isdigit() for c in match[0]) < _DIGITS:
                continue
            between = re.findall(r"[^\W\d_]+", clean[max(past, match.start() - 30) : match.start()].casefold())
            before = re.findall(r"[^\W\d_]+", clean[max(0, match.start() - 30) : match.start()].casefold())[-2:]
            if past and anew.intersection(between):
                before = between[-2:]
            past = match.end()
            (led if leads.intersection(before) else plain).add(key(match[0]))
    return led, plain


def another_order(
    todo: str,
    step: list[str | None],
    references: Iterable[str] = (),
    others: Iterable[str] = (),
    message: Mapping[str, str] | None = None,
) -> tuple[str, str] | None:
    """A number the step's words name and one the to-do names, when both name some and none is shared: the message is
    about another order. None when either names no number. The to-do's own words are asked, never what was heard about
    it since: news that landed on it by mistake would make the next mistake look right. `references` are numbers that
    say nothing of an order (`own_references` of another company), and `others` the words that lead another kind of
    number (`orders`). A step that names none is judged by the numbers its `message` gives as an order's."""
    mine, theirs = orders([todo], others), orders(step, others) or dict(message or {})
    theirs = {k: v for k, v in theirs.items() if k not in set(references)}
    if not mine or not theirs or any(a in b or b in a for a in mine for b in theirs):
        return None
    return next(iter(theirs.values())), next(iter(mine.values()))


def called(text: str | None, words: Iterable[str]) -> dict[str, str]:
    """What some words name one order, invoice or case by: its long numbers, and a short one right after a word that
    leads it ("invoice 4471", "order B"), each by its key with the way it is written. A year is never one."""
    found = named(text)
    leads = "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
    if leads:
        for match in re.finditer(rf"(?<!\w)((?i:{leads})){_SHORT}(?![\w-])", _DATE.sub(" ", text or "")):
            short = next(part for part in match.groups()[1:] if part)
            if not _YEAR.fullmatch(short):
                found.setdefault(key(short), f"{match[1]} {short}")
    return found


def _bare(number: str) -> str:
    """A number without the letters and noughts some systems write before it ("INV-4471", "0004471"); one of fewer than
    four digits as it is, since "A7" and "B7" are two."""
    digits = re.sub(r"^[a-z]*0*", "", number)
    return digits if digits.isdigit() and len(digits) >= _BARE else number


#: How many digits two numbers share before the letters in front of them stop telling them apart.
_BARE = 4


def another_of_its_kind(
    todo: str, step: list[str | None], words: list[str], read: Iterable[str]
) -> tuple[str, str] | None:
    """A short number a step names and the one the to-do names after the very same word ("order 1002" and "order 1001"),
    when they differ and the message being `read` names none of the to-do's own."""
    here = {_bare(k) for text in read for k in called(text, words)}
    for word in words:
        mine, theirs = _short_after(word, [todo]), _short_after(word, step)
        bare = {_bare(k) for k in mine}
        if mine and theirs and not bare & (here | {_bare(k) for k in theirs}):
            return next(iter(theirs.values())), next(iter(mine.values()))
    return None


def _short_after(word: str, texts: Iterable[str | None]) -> dict[str, str]:
    """The short numbers that stand right after one word, each by its key with the way it is written."""
    found = {k: v for text in texts for k, v in called(text, [word]).items()}
    return {k: v for k, v in found.items() if v.casefold().startswith(f"{word.casefold()} ") and len(k) > 1}


def _lists_several(text: str, words: Iterable[str]) -> bool:
    """Whether a message gives two different numbers after the same word: two orders, two cases."""
    for word in words:
        short = {k for k, written in called(text, [word]).items() if written.casefold().startswith(word.casefold())}
        if len(short | given_as([text], [word])) > 1:
            return True
    return False


def another_matter(
    todo: str, step: list[str | None], words: list[str], made_from: str, read: Iterable[str]
) -> tuple[str, str] | None:
    """What a step that would end a to-do names and what the to-do names, when both name something and nothing is
    shared, short numbers too: the message may be about something else. None when the message being `read` names the
    to-do's anywhere, or the one it was `made_from` already named the other: the two are then one matter. A message that
    lists several orders says nothing of which goes with the to-do, and neither does a letter, which only tells one of
    several apart ("order B")."""
    mine = called(todo, words)
    theirs = {k: v for text in step for k, v in called(text, words).items()}
    here = {k for text in read for k in called(text, words)}
    bare = {_bare(k) for k in mine}
    if any(_bare(k) in bare for k in [*theirs, *here]):
        return None  # one number, with the letters or the noughts a system puts before it
    told = set() if _lists_several(made_from, words) else {k for k in called(made_from, words) if len(k) > 1}
    if not mine or not theirs or mine.keys() & (theirs.keys() | here) or theirs.keys() & told:
        return None
    long = ((a, b) for a in mine for b in theirs if min(len(a), len(b)) >= _DIGITS)
    if any(a in b or b in a for a, b in long):
        return None
    return next(iter(theirs.values())), next(iter(mine.values()))


def goes_with(ended: Any, left: Iterable[Any], cases: Iterable[str] = ()) -> list[tuple[Any, str]]:
    """The open to-dos whose own words name a number that was heard about a to-do now ending, each with that number:
    what a carrier still owes on its request once the parcel is refunded. `cases` are words that name other numbers of
    the same matter. Empty for one nothing was heard about."""
    news = [n["text"] for n in ended.data.get("news") or []]
    if not news:
        return []
    known = named(ended.data["text"], *news, *cases)
    found = []
    for todo in left:
        shared = named(todo.data["text"]).keys() & known.keys()
        if shared and todo.id != ended.id:
            found.append((todo, known[min(shared)]))
    return found


def on_file(view: Any) -> set[str]:
    """The numbers the deliveries on the calendar hold, each by its key."""
    held = [e.data["delivery"] for e in view.list("event") if e.data.get("delivery")]
    return {k for d in held for part in ("order", "tracking") if (k := key(d.get(part)))}


def _make(number: str) -> str:
    """How a number is built: which of its characters are digits and which are letters."""
    return "".join("0" if c.isdigit() else "a" for c in number)


def made_like(numbers: dict[str, str], others: dict[str, str], real: set[str]) -> set[str]:
    """The numbers built the way one of these orders' own is, digit for digit and dash for dash: another order's of the
    same shop, though nothing calls it one."""
    makes = {_make(written) for k, written in others.items() if k in real}
    return {k for k, written in numbers.items() if _make(written) in makes}


def as_written(value: str | None, texts: list[str], known: set[str]) -> str | None:
    """A number the way the input writes it, in its words or inside a link address. One the input doesn't write is kept
    when a delivery on file has it (`known`), unless the input writes another number built the same way: then the
    message names its own order, and the one on file is somebody else's. None for any other."""
    wanted = key(value)
    if not wanted:
        return None
    spelled = re.compile(r"[^0-9A-Za-z]?".join(map(re.escape, wanted)), re.IGNORECASE)
    bounded = re.compile(rf"(?<![0-9A-Za-z]){spelled.pattern}(?![0-9A-Za-z])", re.IGNORECASE)
    for text in texts:
        if (found := bounded.search(text)) is not None:
            return " ".join(found[0].split())  # a number broken over two lines is still one number
    # Inside a link address a number may stand right against other letters ("trk9400..."), never against more digits:
    # that is a longer number, copied short.
    inside = re.compile(rf"(?<![0-9]){spelled.pattern}(?![0-9])", re.IGNORECASE)
    if any(inside.search(text) for text in texts):
        return value
    return value if wanted in known and _make(wanted) not in map(_make, named(*texts)) else None


def not_written(delivery: Any, texts: list[str], view: Any) -> list[str]:
    """The numbers of a delivery that stand neither in its input nor on file (`as_written`)."""
    known = on_file(view)
    given = [n for n in (delivery.order, delivery.tracking) if n]
    return [n for n in given if as_written(n, texts, known) is None]


def with_written_numbers(changeset: Any, texts: list[str], view: Any) -> Any:
    """The changeset with each delivery's numbers as the input writes them, and without any that `as_written` refuses,
    so a number copied wrong never makes a second parcel or opens somebody else's page."""
    ops = []
    for op in changeset.ops:
        delivery = getattr(op, "delivery", None) if getattr(op, "op", None) == "event.add" else None
        if delivery is None:
            ops.append(op)
            continue
        known = on_file(view)
        kept = {f: as_written(getattr(delivery, f), texts, known) for f in ("order", "tracking")}
        same = all(kept[f] == getattr(delivery, f) for f in kept)
        ops.append(op if same else op.model_copy(update={"delivery": delivery.model_copy(update=kept)}))
    return changeset.model_copy(update={"ops": ops})
