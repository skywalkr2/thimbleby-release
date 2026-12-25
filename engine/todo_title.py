"""The day or the repeat said at the end of a to-do's title (design 7.5): where it starts, and what it means.

"Send the headcount by Friday", "Clean the house every Friday", "Buy a present for Friday". The title's last words are
tried as a repeat (`engine/repeat_phrases.py`), then as a day (`add_todo.resolve_day`, the one reader of due dates),
the longest run of words first, so what the add box shows and what is saved are one reading. The phrase is taken out
of the title only when the title stays whole without it: a title that would end on "for" or "the", or lose a time of
day it says, is kept as typed, and still gets its day. A day that isn't the to-do's own ("from Tuesday to Thursday",
"the second Friday") is none. No assistant reads anything, and nothing is guessed: words not read are left as typed,
and where they clearly mean a day ("by mid-June") the reading says so.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, time
from typing import Any

from engine import repeats
from engine.add_todo import resolve_day
from engine.clock import clock_time, is_clock_12
from engine.due_phrases import DEFAULT_PHRASE_WORDS, MONTH_NUMBERS
from engine.language_words import language_words
from engine.repeat_phrases import Shape

#: The most words a day or a repeat at the end of a title is looked for in ("on the first Friday of every other month").
LONGEST = 9
#: The marks between a title and the day after it, dropped with the day.
_JOINS = " \t,;:–—-("
_ENDS = " \t.!?,;)"
_CLOCK = r"\d{1,2}(?::\d{2})?\s*(?:[ap]\.?m\.?)?|noon|midday|midnight"
#: A time of day after its day ("Friday at 3", "Friday 5pm") or before it ("at 3 on Friday").
_TIME_LAST = re.compile(rf"(?P<rest>.+?),?\s+(?P<lead>at|by|around|before)?\s*(?P<clock>{_CLOCK})", re.IGNORECASE)
_TIME_FIRST = re.compile(rf"(?P<lead>at|by|around|before)?\s*(?P<clock>{_CLOCK}),?\s+(?P<rest>.+)", re.IGNORECASE)
_PART_LAST = re.compile(r"(?P<rest>.+?)\s+(?:morning|afternoon|evening|night)", re.IGNORECASE)
#: Words that say a part of the day beside the day itself, so the title keeps them.
_PART = re.compile(
    r"\b(?:morning|afternoon|evening|night|tonight|noon|midday|midnight|first thing|later)\b", re.IGNORECASE
)
#: The words before a time of day.
_TO_A_TIME = {"at", "by", "around", "before", "on"}
_EACH = re.compile(r"\b(?:every|each)\b", re.IGNORECASE)
#: A weekday or a month in short or alone ("Wed", "Sat", "May") is a word of its own too, and two numbers with a slash
#: are often a fraction or a score, so each counts as a day only after a word that leads to one.
_NEEDS_LEAD = re.compile(
    r"(?:mon|tues?|wed|thur?s?|fri|sat|sun|jan|feb|mar|apr|may|jun|jul|aug|sept?|oct|nov|dec)\.?|\d{1,2}/\d{1,2}",
    re.IGNORECASE,
)
#: The days said by where they are from today: a one-word title before one of them is still a title ("Gym tomorrow").
_RELATIVE = re.compile(r"(?:today|tomorrow|next \w+|in \w+ \w+|within .+)", re.IGNORECASE)
#: "Today" with its capital, after a word in all capitals, can be the end of a name ("USA Today").
_NAMED_DAY = "Today"
_WEEKDAY = re.compile(r"(?:mon|tues?|wed(?:nes)?|thu(?:r|rs)?|fri|sat(?:ur)?|sun)(?:day)?")
_NUMBER = re.compile(r"\d{1,4}(?:st|nd|rd|th)?")
_NUMBERS_DAY = re.compile(r"\d{1,4}[/.]\d{1,2}(?:[/.]\d{1,4})?")


@dataclass(frozen=True)
class TitleReading:
    """What a to-do's title is read as. `ok`: `phrase` is the words of it that say a day or a repeat, `title` the
    title to save, `day` the day they mean (a repeat's first), and `repeat` the words to set the repeat with, `shape`
    what they mean. `time` is the time of day the title says beside the day; it stays in the title. `none`: the title
    says no day of its own, and is saved as typed. `unread`: `phrase` clearly means a day and none could be read from
    it, so the title is saved as typed with no day."""

    status: str
    title: str
    phrase: str = ""
    day: date | None = None
    time: time | None = None
    repeat: str = ""
    shape: Shape | None = None


@dataclass(frozen=True)
class _Found:
    day: date | None
    #: The phrase says a time or a part of the day, which a due day can't hold.
    timed: bool = False
    at: time | None = None
    repeat: str = ""
    shape: Shape | None = None


def _bare(word: str) -> str:
    return word.strip("\"'“”‘’()[].,;:!?").lower()


class _Reader:
    def __init__(self, store: Any, cfg: Any) -> None:
        self.store, self.cfg = store, cfg
        #: The rules read days in this language at all.
        self.reads = (cfg.workspace.language or "en-US").lower().startswith("en")
        self.today = repeats.local_today(store, cfg)
        self.clock_12 = is_clock_12(cfg)
        words = lambda name: {" ".join(w.lower().split()) for w in language_words(cfg.language, name)}  # noqa: E731
        self.stops = words("title_day_stop_words")
        self.keeps = words("title_day_keep_words")
        self.before = words("due_before_words")
        self.spans = words("due_span_words")
        self.leads = words("due_lead_words") | self.before | self.spans
        hints = language_words(cfg.language, "title_day_hint_words")
        self.hints = {kind: {w.lower() for w in hints.get(kind) or ()} for kind in ("time", "which", "small")}
        self.counts = {w.lower() for w in language_words(cfg.language, "due_number_words")}
        self.one = {
            w.lower() for w in {**DEFAULT_PHRASE_WORDS, **language_words(cfg.language, "due_phrase_words")}["one"]
        }

    def _day(self, phrase: str) -> date | None:
        """The day the words mean, with no time in them."""
        found = resolve_day(self.store, self.cfg, phrase)
        if found is not None and found.start is not None:
            return found.end or found.start
        first, _, rest = phrase.partition(" ")
        if first.lower() in self.before and rest:
            # "Before Friday" is the day before it, as "before November 5" is.
            found = resolve_day(self.store, self.cfg, rest)
            if found is not None and found.start is not None:
                return date.fromordinal(found.start.toordinal() - 1)
        return None

    def _clock(self, match: re.Match[str]) -> time | None:
        """The time of day a phrase says: one with "at", a colon or am or pm, never a number alone."""
        said = match["clock"].lower()
        if said in ("noon", "midday", "midnight"):
            return time(0 if said == "midnight" else 12)
        if not match["lead"] and said.isdigit():
            return None
        return clock_time(said, self.clock_12)

    def _split(self, phrase: str) -> tuple[str, bool, time | None]:
        """The phrase without the time or the part of the day said beside its day."""
        for form in (_TIME_LAST, _TIME_FIRST):
            match = form.fullmatch(phrase)
            if (
                match
                and form is _TIME_FIRST
                and match["clock"].isdigit()
                and _bare(match["rest"].split()[0]) in MONTH_NUMBERS
            ):
                continue  # "by 5 Jan" is the fifth of January
            if match and (at := self._clock(match)) is not None:
                return match["rest"].strip(), True, at
        if match := _PART_LAST.fullmatch(phrase):
            return match["rest"].strip(), True, None
        return phrase, False, None

    def _repeat(self, phrase: str) -> _Found | None:
        rest, timed, at = self._split(phrase)
        # "Every morning" is every day, said with its part.
        for words in dict.fromkeys((phrase, rest, "every day" if _EACH.fullmatch(rest) else rest)):
            found = repeats.read_phrase(words, None, self.today)
            if found.status == "ok":
                return _Found(found.start, timed and words != phrase, at, words, found.shape)
        return None

    def read(self, phrase: str) -> _Found | None:
        """What the whole phrase means, or None when it is no day and no repeat."""
        if _EACH.search(phrase):
            return self._repeat(phrase)
        rest, timed, at = self._split(phrase)
        if at is not None or timed:
            # A time or a part of the day alone ("at 5pm") names no day.
            if rest.lower() in self.leads | _TO_A_TIME:
                return None
            day = self._day(rest) or self._day(phrase)
            return _Found(day, True, at) if day is not None else None
        if re.fullmatch(rf"(?:(?:at|by|on|around|before)\s+)*(?:{_CLOCK})", phrase, re.IGNORECASE):
            return None
        day = self._day(phrase)
        return _Found(day, bool(_PART.search(phrase))) if day is not None else None

    def means_a_day(self, phrase: str) -> bool:
        """Whether words that name no day that can be read still clearly mean one: a word that leads to a day, then
        nothing but the words days are said with, and enough of them to tell one ("by mid-June", "in two months",
        never "by the week")."""
        said = " ".join(phrase.lower().replace("-", " ").split())
        lead = max((w for w in self.leads if said.startswith(w + " ")), key=len, default=None)
        if lead is None:
            return False
        rest = [_bare(w) for w in said[len(lead) :].split()]
        day = lambda w: w in MONTH_NUMBERS or _WEEKDAY.fullmatch(w) or _NUMBERS_DAY.fullmatch(w)  # noqa: E731
        number = lambda w: w in self.counts or _NUMBER.fullmatch(w)  # noqa: E731
        if not all(day(w) or number(w) or any(w in kind for kind in self.hints.values()) for w in rest):
            return False
        if any(day(w) for w in rest):
            return True
        told = any(number(w) or w in self.hints["which"] or (lead in self.spans and w in self.one) for w in rest)
        return told and any(w in self.hints["time"] for w in rest)


def read_title(store: Any, cfg: Any, text: str) -> TitleReading:
    """The title with the day or the repeat it ends with read from it, or the words at its end that clearly mean a day
    and name none that can be read."""
    reader = _Reader(store, cfg)
    found = _read(reader, text)
    if found.status == "ok" or not reader.reads:
        return found
    body = found.title.rstrip(_ENDS)
    words = [(m.start(), m.group()) for m in re.finditer(r"\S+", body)]
    for count in range(min(LONGEST, len(words) - 1), 1, -1):
        phrase = body[words[-count][0] :].lstrip("(")
        if reader.means_a_day(phrase):
            return replace(found, status="unread", phrase=phrase)
    return found


def _may_be_a_name(before: list[str], phrase: str) -> bool:
    """Whether "Today" with its capital follows a word in all capitals in a title that isn't written in them: the end
    of a name ("Read USA Today") or the day ("Pay ACME Today"). It is read as the day, which the person can drop, and
    the title keeps it."""
    capitals = lambda word: sum(c.isalpha() for c in word) > 1 and word.isupper()  # noqa: E731
    return phrase == _NAMED_DAY and capitals(before[-1]) and not all(w.isupper() for w in before)


def _read(reader: _Reader, text: str) -> TitleReading:
    typed = " ".join(text.split())
    whole = TitleReading("none", typed)
    body = typed.rstrip(_ENDS)
    words = [(m.start(), m.group()) for m in re.finditer(r"\S+", body)]
    if len(words) < 2:
        return whole
    for count in range(min(LONGEST, len(words) - 1), 0, -1):
        start = words[-count][0]
        phrase = body[start:].lstrip(_JOINS)
        if not phrase or phrase != body[start:].lstrip("("):
            continue
        before = [w for _, w in words[:-count] if w.strip(_JOINS)]
        found = reader.read(phrase)
        if found is None or not before:
            continue
        if all(_bare(w) in reader.leads for w in before):
            return whole  # a day alone, with nothing to do on it
        last = _bare(before[-1])
        if found.repeat and last == "on" and len(before) > 1:
            # "On the first Friday of every month": the word that leads to the repeat goes with it.
            start, before = words[-count - 1][0], before[:-1]
            phrase, last = body[start:].lstrip(_JOINS), _bare(before[-1])
        if last in reader.stops or _EACH.fullmatch(last):
            return whole
        if last not in reader.keeps and _NEEDS_LEAD.fullmatch(phrase):
            return whole
        kept = body[:start].rstrip(_JOINS)
        # A list or a range of days ("Monday, Thursday") has no one day.
        tail = kept.split()
        if not found.repeat and any(reader.read(" ".join(tail[-n:])) for n in range(1, min(3, len(tail)) + 1)):
            return whole
        # One word before a day by name may be said of the day itself ("Plan Friday").
        first = phrase.split()[0].lower()
        alone = len(before) == 1 and not found.repeat and first not in reader.leads and not _RELATIVE.fullmatch(phrase)
        stays = found.timed or last in reader.keeps or last in reader.leads or alone or _may_be_a_name(before, phrase)
        return TitleReading(
            "ok",
            typed if stays else kept,
            phrase,
            found.day,
            found.at,
            found.repeat,
            found.shape,
        )
    return whole
