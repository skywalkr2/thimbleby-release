"""What the words a person typed say (design 6.7): whether a text is worded from them, whether they name an item, and
whether they give a person, a day or a time. Used where outside words sat beside a note, so that only what the note
itself says counts as the person's.

Words are compared by their forms ("renewal" for "renew", "filed" for "file"), with the plainest words left out, never
by a shared run of letters. An address, an amount or a code has no forms: it is there or it isn't. A "no", an "unless"
or an "only" the note's sentence holds is never left out of a text worded from it."""

from __future__ import annotations

import calendar
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher
from functools import cached_property, lru_cache
from typing import Any

from engine.cleaning import normalize
from engine.dates import MonthDay, with_year
from engine.document_dates import yearless_days
from engine.due_phrases import MONTH_NUMBERS, date_phrases
from engine.language_words import language_words
from engine.learn import kind_of_id
from engine.local_day import maybe_day


def _words(text: str) -> frozenset[str]:
    """These words, each as it is and as `stems` writes it ("this" is "thi")."""
    return frozenset(form for w in text.split() for form in (w, w.rstrip("s") or w))


#: Words that join a sentence and can name no address, amount, person or place, so a text worded around the person's
#: note may use them though the person didn't type them.
PLAIN_WORDS = _words(
    "a an and are as at be because but by do every for from had has have in into is it its of on or so that the their "
    "them then they this to was were will with all also any been being become since each get go goes got here "
    "make made only same than there these those what when where which while who"
)

#: Words that name no item on their own, beside the plain ones: people and places in a sentence, a plain yes, what is
#: done with any item, the item kinds themselves, and the words of a date.
_NAMES_NOTHING = _words(
    "i me my mine myself you your our him his her she he we i'm no not can could should would may might must shall let "
    "now just yes yeah ok okay fine good great nice right happy perfect sure agreed thank please look see seem sound "
    "handle take took taken keep kept know think thought want need say said tell told come came went gone work thing "
    "stuff item one two three new next last first back out off up down over after before until about done finish close "
    "open end start begin push pull move drop pause set put give gave bring add change update draft plan discuss "
    "follow share talk read find decide use try help create today tomorrow yesterday tonight day week month year time "
    "date morning afternoon evening noon monday tuesday wednesday thursday friday saturday sunday everything nothing "
    "something anything someone everyone anyone soon later again still already too very more most much many some both "
    "other another own well how why if meeting call entry event appointment task todo question project note rule "
    "agenda minute calendar"
) | frozenset(MONTH_NUMBERS)

#: What a note may call an item of each kind, which tells a to-do from a question about the same thing.
_KIND_WORDS = {
    "action": {"task", "todo"},
    "question": {"question"},
    "event": {"meeting", "entry", "event", "appointment"},
    "project": {"project"},
}
_TITLE = {"action": "text", "question": "title", "event": "title", "project": "name", "series": "title", "fact": "text"}

_WORD = re.compile(r"[^\W_]+(?:[@.][^\W_]+)*")
#: Endings a three-letter word may take and still be the same word ("pay", "payment"); a longer one may take any short
#: ending.
_SHORT_ENDINGS = frozenset({"e", "ed", "er", "ing", "ment", "able"})
_PEOPLE_FIELDS = frozenset({"owners", "people", "to", "person", "owner"})
#: What a change says in its own words beside the change itself: why an item is dropped, what a pause waits for.
_ASIDE_FIELDS = {"action.drop": {"reason"}, "question.drop": {"reason"}, "action.hold": {"waiting_for"}}
#: The fields that tie an item to a calendar entry or to a repeating one.
TIE_FIELDS = ("event", "due_event", "series")
#: The fields that say what an op is and which record it is on, not what it changes there.
_OP_FIELDS = frozenset({"op", "group", "evidence", "past", "filed_by", "kind", "field"})
#: The core's yes-or-no fields that carry nothing the person must have asked for: how a day with no year is read, what
#: sort of thing a new item is, how the app worked out a new time, and what the program reads the message itself to
#: check. Any other one, an add-on's included, may let more be seen, sent or read, or turn something on or off, so the
#: note must ask for it.
HARMLESS_FLAGS = frozenset(
    {
        *(f"{op}.past" for op in ("fact", "event.add", "event.set", "action.add", "action.unhold", "action.move")),
        *("person.away.past", "fact.key", "event.add.window", "action.add.due_at_event", "action.add.reply_owed"),
        "action.add.asked",
        *("action.news.reply", "project.add.area", "routing.add.negative", "event.set.moves_earlier"),
    }
)
#: The core ops that take a value away when they leave a field out, with that field; every other core op leaves alone
#: what it doesn't give.
_CLEARS_WHEN_LEFT_OUT = {"series.link": "series", "action.repeat": "repeat"}
#: The parts of a new item that say how it is kept (a choice from a list, a rule worked out from words beside it, the
#: words it quotes), never what it says.
_HOW_KEPT = _OP_FIELDS | {"asks_about", "basis", "on_kind", "on_asks", "role", "rule", "quote", "cant_wait"}
#: The fields of a new item that hold only who, whose every word is a name.
_WHO = _PEOPLE_FIELDS | {"promised_to", "said_by", "asker"}
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}|--\d{2}-\d{2}")
_CLOCK = re.compile(
    r"(?P<lead>\b(?:at|to|from|until|till)\s+)?(?<![\d:.-])(?P<h>\d{1,2})(?::(?P<m>\d{2}))?(?![\d:.-]*\d)"
    r"\s*(?:(?P<half>[ap])\.?m\b|(?P<clock>o'clock))?",
    re.IGNORECASE,
)


#: The noun, however it is written. "To do" as two words is the noun in the plural and after "a", "the" or "my";
#: anywhere else it is something to do.
_TO_DO = re.compile(r"\bto-do|\bto do(?=s\b)|(?:(?<=\ba )|(?<=\bthe )|(?<=\bmy ))to do\b")


def stems(text: str) -> set[str]:
    """The words of a text, folded, each without a final s; "to-do" is one word, written "to dos" or "a to do" too, and
    "n't" and "cannot" say "not"."""
    plain = _TO_DO.sub("todo", normalize(text).replace("n't", " not").replace("cannot", "can not"))
    return {w.rstrip("s") or w for w in _WORD.findall(plain)}


def _counts(word: str) -> bool:
    """Whether a word must be in the note for a text to be worded from it: not one of the plainest, nor a scrap of one
    or two letters, but always a number and a "no"."""
    return word in ("no", "not") or any(c.isdigit() for c in word) or (len(word) > 2 and word not in PLAIN_WORDS)


def same_word(a: str, b: str) -> bool:
    """Whether two words are the same one, or forms of it. Only words of letters alone have forms."""
    if a == b:
        return True
    if {a, b} == {"no", "not"}:
        return True
    if not (a.isalpha() and b.isalpha()):
        return False
    short, long = sorted((a, b), key=len)
    if len(short) < 3:
        return False
    rest = long.removeprefix(short)
    if rest != long:
        return len(rest) <= 5 if len(short) > 3 else rest in _SHORT_ENDINGS
    # "filing" of "file", "arrival" of "arrive", "policies" of "policy".
    rest = long.removeprefix(short[:-1])
    return rest != long and (
        (short[-1] == "e" and rest in ("ing", "al")) or (short[-1] == "y" and rest in ("ie", "ied"))
    )


def _typed_stems(typed: str) -> set[str]:
    """The words of the note, those run together over a missing space ("done.Next") counted one by one as well."""
    return stems(typed) | stems(typed.replace(".", " ").replace("@", " "))


class _Said:
    """The words of a note, to look up which of them a word is a form of. Forms share their first two letters, so only
    those that do are compared, however long the note."""

    def __init__(self, words: Iterable[str]) -> None:
        self._by_start: dict[str, set[str]] = {}
        for w in words:
            self._by_start.setdefault(w[:2], set()).add(w)

    def forms(self, word: str) -> frozenset[str]:
        return frozenset(t for t in self._by_start.get(word[:2], ()) if same_word(word, t))


_SENTENCE_END = re.compile(r"(?<=[.!?])(?<![ap]\.m\.)(?<!e\.g\.)(?<!i\.e\.)\s+|\n+", re.IGNORECASE)
_CLAUSE_END = re.compile(r"[,;:]\s|\s+(?:and|or|but)\s+")


def sentences(text: str) -> list[str]:
    """The sentences and lines of what somebody typed."""
    return [part for part in _SENTENCE_END.split(text) if part and part.strip()]


@lru_cache(maxsize=256)
def _phrases(phrases: tuple[str, ...], between: int = 0) -> re.Pattern[str]:
    """A pattern for any of these phrases as whole words, with up to `between` other words inside one of several."""
    gap = rf"(?:\W+\w+){{0,{between}}}?\W+" if between else r"\s+"
    found = [gap.join(re.escape(w) for w in normalize(p).split()) for p in sorted(phrases, key=len, reverse=True)]
    return re.compile(r"(?<!\w)(?:" + ("|".join(f for f in found if f) or "(?!)") + r")(?!\w)")


class _Limits:
    """The words of a language that turn a sentence round or narrow it ("not", "without", "unless", "except",
    "only"), by their meaning, and the phrases that hold one and do neither ("don't forget")."""

    def __init__(self, words: Iterable[tuple[str, tuple[str, ...]]], exceptions: tuple[str, ...]) -> None:
        self._words = {meaning: _phrases(found) for meaning, found in words}
        self._harmless = _phrases(exceptions)

    def counts(self, text: str) -> Counter[str]:
        """How often each meaning is in a text. A "no" that only answers ("No, book the van") isn't counted."""
        plain = self._harmless.sub(" ", normalize(text)).strip()
        plain = plain.replace("n't", " not").replace("cannot", "can not")
        if (no := self._words.get("no")) is not None and (first := no.match(plain)) and plain[first.end() :][:1] == ",":
            plain = plain[first.end() + 1 :]
        return Counter({meaning: n for meaning, rx in self._words.items() if (n := len(rx.findall(plain)))})

    def sentences(self, typed: str) -> list[str]:
        """The sentences of a note; one that starts with an exception ("Except the big ones.") goes with the last."""
        found: list[str] = []
        for part in sentences(typed):
            narrows = any(self._words[m].match(normalize(part)) for m in self._words if m not in ("no", "only"))
            if found and narrows:
                found[-1] += f" {part}"
            else:
                found.append(part)
        return found

    def read(self, typed: str) -> list[_Sentence]:
        """The sentences of a note, each with its words, its limits and those of its clauses."""
        return [
            _Sentence(
                normalize(s),
                _Said(_typed_stems(s)),
                self.counts(s),
                tuple((_Said(_typed_stems(c)), self.counts(c)) for c in _CLAUSE_END.split(s)),
            )
            for s in self.sentences(typed)
        ]


@dataclass(frozen=True)
class _Sentence:
    text: str
    words: _Said
    limits: Counter[str]
    clauses: tuple[tuple[_Said, Counter[str]], ...]


def _limits_of(language: Any) -> _Limits:
    return _limits(
        tuple((m, tuple(w)) for m, w in language_words(language, "limiting_words").items()),
        tuple(language_words(language, "limiting_word_exceptions")),
    )


@lru_cache(maxsize=8)
def _limits(words: tuple[tuple[str, tuple[str, ...]], ...], exceptions: tuple[str, ...]) -> _Limits:
    return _Limits(words, exceptions)


@lru_cache(maxsize=8)
def _read(limits: _Limits, typed: str) -> list[_Sentence]:
    """The sentences of a note, read once for every text of one answer."""
    return limits.read(typed)


def _drops_a_limit(text: str, typed: str, limits: _Limits) -> bool:
    """Whether a text leaves out a limit of the sentence it is drawn from: the one that holds all its words, or each
    that holds some when none does. A text drawn whole from a sentence with no such word leaves none out."""
    sentences = _read(limits, typed)
    if not any(s.limits for s in sentences):
        return False
    wanted = {w for w in stems(text) if _counts(w)}
    said, has = normalize(text).strip(" .!?;:,\"'"), limits.counts(text)

    def share(words: _Said) -> set[str]:
        return {w for w in wanted if words.forms(w)}

    whole = [s for s in sentences if (share(s.words) == wanted if wanted else said in s.text)]
    for drawn in [[s] for s in whole] or [[s for s in sentences if share(s.words)]]:
        there = {m for s in drawn for m in s.limits}
        close = sum((n for s in drawn for words, n in s.clauses if not wanted or share(words)), Counter[str]())
        if all(has[m] for m in there) and all(has[m] >= n for m, n in close.items()):
            return False
    return True


def says_no(text: str, language: Any) -> bool:
    """Whether a text says no to something."""
    return bool(_limits_of(language).counts(text)["no"])


def limited(text: str, language: Any) -> bool:
    """Whether a text holds a word that turns it round or narrows it ("not", "unless", "only")."""
    return any(_limits_of(language).counts(text).values())


def drawn_from(text: str, there: str, language: Any) -> bool:
    """Whether every word of a text is in another, in some form, but for the plainest words and the verbs a to-do
    starts with, whatever "not" or "only" stands beside them there."""
    return any(_counts(w) for w in stems(text)) and no_more_than(text, there, language)


def no_more_than(text: str, there: str, language: Any) -> bool:
    """`drawn_from`, also for a text of plain words alone, which says nothing of its own."""
    verbs = frozenset(w for verb in language_words(language, "task_verbs") for w in stems(verb))
    wanted, said = {w for w in stems(text) if _counts(w)}, _Said(_typed_stems(there))
    return all(said.forms(w) or _base_in(w, verbs | _NAMES_NOTHING) for w in wanted)


def worded(text: str, typed: str, language: Any) -> bool:
    """Whether a text is worded from the note a person typed: it stands there, or every word of it (other than the
    plainest) is one they typed or a form of one. Nothing can be added to it, re-spelled or put in other words, and no
    "not", "unless" or "only" of the sentence it is drawn from can be left out."""
    if _drops_a_limit(text, typed, _limits_of(language)):
        return False
    said = normalize(text).strip(" .!?;:,\"'")
    if said and re.search(rf"(?<!\w){re.escape(said)}(?!\w)", normalize(typed)):
        return True
    wanted, there = {w for w in stems(text) if _counts(w)}, _Said(_typed_stems(typed) - PLAIN_WORDS)
    return bool(wanted) and all(there.forms(w) for w in wanted)


#: What may stand around a sentence without being part of its words.
_OUTER = " .!?;:,\"'()*-•"


def _plain(text: str) -> str:
    """A text compared word for word: case, spacing and the kind of quotation mark aside, and nothing around it."""
    return normalize(text).strip(_OUTER)


def whole_message(text: str, typed: str) -> bool:
    """Whether a text is all of what a person typed in one message, word for word but for case, spacing, the
    punctuation around it and how "to-do" is written. A part of the message never is, whatever the rest says; nor is
    the statement of what they asked as a question."""
    wanted, said = (_TO_DO.sub("todo", _plain(words)) for words in (text, typed))
    asked = normalize(typed).rstrip(" \"')").endswith("?")
    return bool(wanted) and wanted == said and (not asked or normalize(text).rstrip(" \"')").endswith("?"))


def around(text: str, typed: str, most: int) -> str:
    """What was typed, on one line; of a message longer than `most` characters, the stretch that holds the words a text
    is nearest to, with "…" where it was cut."""
    words = typed.split()
    if len(whole := " ".join(words)) <= most:
        return whole
    found = SequenceMatcher(None, [_plain(w) for w in words], [_plain(w) for w in text.split()], autojunk=False)
    at = found.find_longest_match().a
    first = last = at
    room = most // 3
    while first > 0 and room > len(words[first - 1]):
        first -= 1
        room -= len(words[first]) + 1
    size = len(" ".join(words[first : last + 1]))
    while last + 1 < len(words) and size + 1 + len(words[last + 1]) <= most:
        last += 1
        size += 1 + len(words[last])
    cut = " ".join(words[first : last + 1])[:most]
    return f"{'…' if first else ''}{cut}{'…' if last + 1 < len(words) else ''}"


def difference(text: str, typed: str) -> tuple[list[str], list[str]]:
    """The runs of words a text adds to what was typed, and those it leaves out, each as written there."""
    ours, theirs = text.split(), typed.split()
    plain = [[_plain(w) for w in words] for words in (theirs, ours)]
    added, left_out = [], []
    for tag, i, j, a, b in SequenceMatcher(None, plain[0], plain[1], autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        for words, into in ((theirs[i:j], left_out), (ours[a:b], added)):
            if run := " ".join(words).strip(_OUTER):
                into.append(run)
    return added, left_out


def _base_in(word: str, words: frozenset[str]) -> bool:
    """Whether a word, or the word it is a plain form of ("moved" of "move"), is one of these."""
    if word in words:
        return True
    for ending in ("ed", "d", "ing"):
        base = word.removesuffix(ending)
        if base != word and (len(base) > 3 and base in words or len(base) > 2 and f"{base}e" in words):
            return True
    return False


@dataclass(frozen=True)
class _Titled:
    """The words of a record's title: every one that counts, the names of people among them, and those that can name
    the record on their own."""

    kind: str
    words: frozenset[str]
    names: frozenset[str]
    telling: frozenset[str]
    ties: frozenset[str] = frozenset()


@dataclass(frozen=True)
class _Typed:
    """The words of the note that count toward naming an item."""

    words: frozenset[str]
    there: _Said

    @staticmethod
    def of(words: Iterable[str]) -> _Typed:
        found = frozenset(words)
        return _Typed(found, _Said(found))


class TypedNote:
    """The note a person typed on a record, as evidence of what they asked for. `aside` is what that record itself says
    (its title, then its place): someone else may have written it, and a note tends to repeat it, so its words name no
    other item, but for one the person tied to that record (`tied`, by kind and id) and one that is given an owner,
    which the record has none of. `read_day` reads the day some words give, or None; `week` is the days of the week
    worked."""

    def __init__(
        self,
        view: Any,
        cfg: Any,
        people: Any,
        typed: str,
        *,
        records: Mapping[str, Any],
        about: tuple[str, str] | None,
        aside: Iterable[str],
        read_day: Callable[[str], date | None],
        today: date,
        here: Any,
        tied: frozenset[tuple[str, str]] = frozenset(),
        week: Sequence[int] = (),
    ) -> None:
        self.view, self.cfg, self.people, self.typed, self.about = view, cfg, people, typed, about
        self._tied, self._week = tied, week
        self._records, self._read_day, self._today, self._here = records, lru_cache(None)(read_day), today, here
        aside = list(aside)
        self._beside = _Said(w for words in aside for w in stems(words))
        self._own = _Typed.of(w for w in _typed_stems(typed) - PLAIN_WORDS if not self._beside.forms(w))
        self._aside_title = normalize(aside[0]) if aside else ""
        self._its_title = _Said(w for w in stems(aside[0]) if w.isalpha()) if aside else _Said(())
        self._said = lru_cache(None)(self._words_naming)

    # ---- the item a note names ----

    @cached_property
    def _verbs(self) -> frozenset[str]:
        return frozenset(w for verb in language_words(self.cfg.language, "task_verbs") for w in stems(verb))

    @cached_property
    def _name_words(self) -> frozenset[str]:
        return frozenset(w for record in self.people.records.values() for w in _names_of(record))

    def _with_title(self, item: _Titled) -> _Typed:
        """Every word of the note, those of the title it was typed under among them. Where the note writes that title
        out whole it means that record, unless the title says no more than the item itself does."""
        title = self._aside_title
        held = _Said(item.words)
        whole = title and any(_counts(w) and not held.forms(w) for w in stems(title))
        text = normalize(self.typed).replace(title, " ") if whole else self.typed
        return _Typed.of(_typed_stems(text) - PLAIN_WORDS)

    def _titled(self, kind: str, title: str, data: Mapping[str, Any] | None = None) -> _Titled:
        """A to-do's verb, a day, a person's name and the words any note holds don't name it: only what is its own."""
        words = {w for w in stems(title) if _counts(w)}
        names = {w for word in re.findall(r"[^\W\d_]+", title) if word[0].isupper() for w in stems(word)}
        names &= self._name_words
        telling = {
            w
            for w in words
            if w not in names
            and not _base_in(w, _NAMES_NOTHING)
            and not _base_in(w, self._verbs)
            and not (w.isdigit() and (len(w) < 3 or re.fullmatch(r"(?:19|20)\d\d", w)))
        }
        ties = frozenset(str(data[f]) for f in TIE_FIELDS if data.get(f)) if data else frozenset()
        return _Titled(kind, frozenset(words | names), frozenset(names), frozenset(telling), ties)

    @cached_property
    def _open(self) -> dict[tuple[str, str], _Titled]:
        """The open items a note could mean, by kind and id: to-dos, questions and projects that haven't ended, and of
        the calendar entries with one title the soonest ahead."""
        from engine.endings import project_ended

        found: dict[tuple[str, str], _Titled] = {}
        for kind, status in (("action", ("open", "held")), ("question", ("open", "sent"))):
            for r in self.view.list(kind):
                if r.data.get("status") in status:
                    found[kind, r.id] = self._titled(kind, str(r.data.get(_TITLE[kind]) or ""), r.data)
        for r in self.view.list("project"):
            if not project_ended(self.view, r.id):
                found["project", r.id] = self._titled("project", str(r.data.get("name") or ""))
        soonest: dict[str, Any] = {}
        for r in self.view.list("event"):
            if r.data.get("cancelled") or str(r.data.get("start") or "") < self._today.isoformat():
                continue
            title = str(r.data.get("title") or "").casefold()
            if title not in soonest or str(r.data["start"]) < str(soonest[title].data["start"]):
                soonest[title] = r
        for r in soonest.values():
            found["event", r.id] = self._titled("event", str(r.data["title"]), r.data)
        found.pop(self.about, None)
        return found

    def _words_naming(self, item: _Titled, typed: _Typed) -> frozenset[str] | None:
        """The typed words that name an item, or None when none do: one of its own words, or every word of its title
        (a title of a name alone is the person's, not the item's)."""
        held = {w: typed.there.forms(w) for w in item.words}
        whole = item.words > item.names and all(held.values())
        if not whole and not any(not _base_in(t, _NAMES_NOTHING) for w in item.telling for t in held[w]):
            return None
        kind_words = _KIND_WORDS.get(item.kind, set())
        return frozenset(t for found in held.values() for t in found) | (typed.words & kind_words)

    def naming(self, kind: str, record_id: str, *, owned: bool = False) -> frozenset[str] | None:
        """The typed words that name this item, or None when the note doesn't name it, or names another open one as
        well: when another fits its words too, the note must say something of this one that isn't the other's, or all of
        this one's words and not all of the other's. An item and the calendar entry it is tied to are one thing said
        twice, never two to tell apart. `owned` is for a change that gives the item an owner."""
        key = (kind, record_id)
        record = self.view.get(kind, record_id)
        if record is None or kind not in _TITLE:
            return None
        item = self._titled(kind, str(record.data.get(_TITLE[kind]) or ""), record.data)
        wide = self._with_title(item) if owned or key in self._tied else self._own
        said = self._said(item, wide)
        if said is None:
            return None
        for other_key, other in self._open.items():
            if other_key == key or _one_thing(key, item, other_key, other):
                continue
            typed = wide if owned or other_key in self._tied else self._own
            theirs = self._said(other, typed)
            if theirs is not None and said <= theirs and not (said == theirs and self._whole(item, other, typed)):
                return None
        return said

    def names(self, kind: str, record_id: str, *, owned: bool = False) -> bool:
        """Whether the note names this person or item, and no other as well (`naming`)."""
        if kind == "person":
            return self.names_person(record_id)
        return self.naming(kind, record_id, owned=owned) is not None

    def names_another(self, kind: str, record_id: str) -> bool:
        """Whether the note names an open item other than this one."""
        record = self.view.get(kind, record_id)
        item = (
            self._titled(kind, str(record.data.get(_TITLE.get(kind, "")) or ""), record.data)
            if record is not None and kind in _TITLE
            else None
        )
        return any(
            key != (kind, record_id)
            and self._said(other, self._own) is not None
            and not (item is not None and _one_thing((kind, record_id), item, key, other))
            for key, other in self._open.items()
        )

    def about_another(self, kind: str, record_id: str) -> bool | None:
        """Whether these words are about another open item (True) or this one (False); None when they name neither, or
        one that could be either."""
        if self.names(kind, record_id):
            return False
        others = [key for key in self._open if key != (kind, record_id) and self._said(self._open[key], self._own)]
        return True if any(self.names(*key) for key in others) else None

    def _whole(self, item: _Titled, other: _Titled, typed: _Typed) -> bool:
        def all_said(titled: _Titled) -> bool:
            return all(typed.there.forms(w) for w in titled.words)

        return all_said(item) and not all_said(other)

    # ---- the sentences about an item ----

    @cached_property
    def _limits(self) -> _Limits:
        return _limits_of(self.cfg.language)

    def _sentences_on(self, said: Iterable[str]) -> list[str]:
        """The sentences of the note that hold any of these typed words."""
        words = set(said)
        return [s for s in self._limits.sentences(self.typed) if words & _typed_stems(s)]

    # ---- the values a note gives ----

    def names_person(self, person: str) -> bool:
        """Whether the note names a person: the person themselves by "I" or "me", anyone else by a name nobody else's
        fits as well."""
        there = stems(self.typed)
        if person == self.people.pm and there & {
            s for w in language_words(self.cfg.language, "first_person_words") for s in stems(w)
        } - {"m", "ve", "ll", "d"}:
            return True
        if self.people.mentions(self.typed, person):
            return True
        said = {pid: _names_of(r) & there - PLAIN_WORDS for pid, r in self.people.records.items()}
        mine = said.get(person) or set()
        return bool(mine) and not any(pid != person and mine <= names for pid, names in said.items())

    def gives_day(self, day: date | MonthDay, quote: str | None = None) -> bool:
        """Whether a day can be read from the note: written out, with or without its year, or in words ("Friday", "the
        25th", "in two weeks"), as the due words are read. `quote` is the words the change rests on, read first."""
        named = [MonthDay(*found) for found in yearless_days(self.typed)]
        if isinstance(day, MonthDay):
            return day in named
        if any(day in (with_year(md, self._today), with_year(md, self._today, past=True)) for md in named):
            return True
        if day.isoformat() in self.typed or any(self._read_day(p) == day for p in date_phrases(self.typed)[:50]):
            return True
        words = (quote if quote and normalize(quote) in normalize(self.typed) else self.typed).split()[:60]
        words = [w.strip(".,;:!?()\"'") for w in words]
        runs = {" ".join(words[i : i + n]) for n in range(1, 5) for i in range(len(words) - n + 1)}
        return any(self._read_day(run) == day for run in runs)

    def gives_time(self, moment: datetime) -> bool:
        """Whether the note says this time of day ("3 pm", "15:00", "at 3", "noon")."""
        text = normalize(self.typed)
        word = {0: "midnight", 12: "noon"}.get(moment.hour)
        if word is not None and moment.minute == 0 and re.search(rf"\b{word}\b", text):
            return True
        for found in _CLOCK.finditer(text):
            hour, minute = int(found["h"]), int(found["m"] or 0)
            if minute != moment.minute or not (found["m"] or found["half"] or found["clock"] or found["lead"]):
                continue
            if found["half"]:
                if hour % 12 + (12 if found["half"].lower() == "p" else 0) == moment.hour:
                    return True
            elif hour == moment.hour or (hour <= 12 and hour % 12 == moment.hour % 12):
                return True
        return False

    def _span(self, said: Iterable[str]) -> tuple[float, str, int] | None:
        """How far the note moves an item from where it is ("by a week", "two days earlier"): the amount, its unit and
        1 for later or -1 for earlier. None when it says no such move, says it with a "not", gives no direction, two of
        them or one that can be read both ways, or gives more than one distance."""
        words = language_words(self.cfg.language, "move_words")
        phrases = language_words(self.cfg.language, "due_phrase_words")
        numbers = {normalize(w): float(n) for w, n in language_words(self.cfg.language, "due_number_words").items()}
        numbers |= {normalize(w): 1.0 for w in words.get("one", [])} | {
            normalize(w): 0.5 for w in words.get("half", [])
        }
        units = {u: phrases.get(u, []) for u in ("hours", "days", "working_days")}
        units |= {u: words.get(u, []) for u in ("minutes", "weeks", "months")}
        of = {normalize(w): u for u, found in units.items() for w in found}
        if not of:
            return None

        def any_of(found: Iterable[str]) -> str:
            return "|".join(re.escape(w) for w in sorted(found, key=len, reverse=True)) or "(?!)"

        amount = rf"\d+(?:\.\d+)?|{any_of(numbers)}"
        more = any_of(normalize(w) for w in words.get("more", []))
        rx = re.compile(rf"(?<![\w.,-])({amount})(\+half)?\s+(?:(?:{more})\s+)?({any_of(of)})(\+half)?(?!\w)")
        ranged = re.compile(rf"(?<!\w)(?:{amount})\s*(?:-|\w+\s)\s*$")
        half = _phrases(tuple(words.get("and_half", [])))

        def read(part: str) -> tuple[list[tuple[float, str]], int | None]:
            spans = []
            for m in rx.finditer(part):
                if ranged.search(part[max(0, m.start() - 40) : m.start()]):
                    return [], None
                count = float(numbers.get(m[1]) or m[1])
                spans.append((count + (0.5 if m[2] or m[4] else 0.0), of[m[3]]))

            def has(name: str) -> bool:
                return bool(_phrases(tuple(words.get(name, [])), between=5).search(part))

            later, earlier = has("later"), has("earlier")
            if self._limits.counts(part)["no"] or has("either_way") or (later and earlier):
                return spans, None
            return spans, 1 if later or (has("onward") and not earlier) else -1 if earlier else None

        about = set(said)
        points_back = _phrases(tuple(words.get("it", [])))
        sentences = [
            half.sub("+half", normalize(s)).replace(" +half", "+half") for s in self._limits.sentences(self.typed)
        ]
        on = [bool(about & _typed_stems(s.replace("+half", ""))) for s in sentences]
        for i, plain in enumerate(sentences):
            if not on[i]:
                continue
            clauses = _CLAUSE_END.split(plain)
            parts = [c for c in clauses if about & _typed_stems(c.replace("+half", ""))] + [plain]
            if i + 1 < len(sentences) and not on[i + 1]:
                # "The report isn't ready. Push it back a week.": only a sentence that starts by pointing back.
                parts += [c for c in _CLAUSE_END.split(sentences[i + 1])[:1] if points_back.search(c)]
            for part in parts:
                spans, way = read(part)
                if spans:
                    return (*spans[0], way) if len(set(spans)) == 1 and way is not None else None
        return None

    def _moves_to(self, value: str, now: Any, said: Iterable[str]) -> bool:
        """Whether a day or time is where the note moves it to, worked out from the one the item has now."""
        if not now or value.startswith("--") or (span := self._span(said)) is None:
            return False
        amount, unit, way = span
        try:
            was, new = datetime.fromisoformat(str(now)), datetime.fromisoformat(value)
        except ValueError:
            return False
        if unit in ("hours", "minutes"):
            if len(str(now)) <= 10 or len(value) <= 10 or (was.tzinfo is None) != (new.tzinfo is None):
                return False
            return new - was == way * timedelta(**{unit: amount})
        was, new = (m.astimezone(self._here) if m.tzinfo else m for m in (was, new))
        if not amount.is_integer() or (len(value) > 10 and (new.hour, new.minute) != (was.hour, was.minute)):
            return False
        return new.date() == self._days_on(was.date(), way * int(amount), unit)

    def _days_on(self, day: date, count: int, unit: str) -> date | None:
        try:
            if unit == "months":
                month = day.year * 12 + day.month - 1 + count
                year, month = month // 12, month % 12 + 1
                return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))
            if unit != "working_days":
                return day + timedelta(days=count * (7 if unit == "weeks" else 1))
            if not self._week or abs(count) > 1000:
                return None
            while count:
                day += timedelta(days=1 if count > 0 else -1)
                if day.weekday() in self._week:
                    count += -1 if count > 0 else 1
            return day
        except (ValueError, OverflowError):
            return None

    def _gives_moment(self, value: str, now: Any, quote: str | None, said: Iterable[str]) -> bool:
        """Whether the note gives a calendar day or time that differs from what the item has now: as it is, or as a
        move from there."""
        if self._moves_to(value, now, said):
            return True
        if len(value) <= 10:
            day: Any = (
                MonthDay(int(value[2:4]), int(value[5:7])) if value.startswith("--") else date.fromisoformat(value)
            )
            return str(now or "") == value or maybe_day(now, self._here) == day or self.gives_day(day, quote)
        try:
            moment = datetime.fromisoformat(value)
            was = datetime.fromisoformat(str(now)) if now and len(str(now)) > 10 else None
        except ValueError:
            return False
        moment = moment.astimezone(self._here) if moment.tzinfo else moment
        was = was.astimezone(self._here) if was is not None and was.tzinfo else was
        same_day = was is not None and was.date() == moment.date() or str(now or "") == moment.date().isoformat()
        same_time = was is not None and (was.hour, was.minute) == (moment.hour, moment.minute)
        return (same_day or self.gives_day(moment.date(), quote)) and (same_time or self.gives_time(moment))

    def gives(
        self, value: Any, quote: str | None = None, *, person: bool = False, now: Any = None, said: Iterable[str] = ()
    ) -> bool:
        """Whether the note gives a value a change carries: a person's name, a day, a time, an item, a number, or
        words. `now` is what the field holds already, which needs no saying again, and `said` the words that name the
        item. A yes or no and a value taken away are asked for in their own way (`unasked`)."""
        if value is None or isinstance(value, bool):
            return True
        if isinstance(value, dict):
            return all(self.gives(v, quote) for v in value.values())
        if isinstance(value, Sequence) and not isinstance(value, str):
            return all(self.gives(v, quote, person=person) for v in value)
        text = str(value)
        if person:
            found = self.people.resolve(text)
            return found.status == "ok" and self.names_person(found.person)
        if _DAY.match(text) and (len(text) <= 10 or text[10] in "T "):
            return self._gives_moment(text, now, quote, said)
        kind = kind_of_id(self._records, text)
        if text in self.people.records or (kind is not None and self.view.get(kind, text) is not None):
            return self.names("person" if text in self.people.records else kind, text)
        return worded(text, self.typed, self.cfg.language)

    # ---- what a new item brings in ----

    def brings_in(self, op: Any) -> bool:
        """Whether a new item holds something the note doesn't give: a person, an address, a link, a number, a day, or
        words of the record the note was typed on. A few words of its title may say what the item is about ("the physio
        stretches"), while more of the item's words are the note's. Its other words are one way or another of saying
        what the note says. An item that quotes nothing must share a word with the note."""
        held = op.model_dump(mode="json", exclude_none=True, exclude=set(_HOW_KEPT))
        if getattr(op, "evidence", None) is None:
            there, words = _Said(_typed_stems(self.typed)), stems(" ".join(t for _, t in _texts_in(held)))
            if not any(_counts(w) and there.forms(w) for w in words):
                return True
        start = maybe_day(held.get("start"), self._here)

        def ends_that_day(name: str, text: str) -> bool:
            return name == "end" and start is not None and maybe_day(text, self._here) == start

        return any(
            not ends_that_day(name, text) and self._adds_to_the_note(text, only_names=name in _WHO)
            for name, text in _texts_in(held)
        )

    def _adds_to_the_note(self, text: str, *, only_names: bool = False) -> bool:
        """Whether one text of a new item, a day or an id among them, holds something the note doesn't give
        (`brings_in`)."""
        if _DAY.match(text) and (len(text) <= 10 or text[10] in "T "):
            return not self._gives_moment(text, None, None, ())
        me, folk = self.people.pm, self.people.records
        named = set(self.people.mentioned_in(text)) - {me}
        if not all(person in self.people.mentioned_in(self.typed) or self.names_person(person) for person in named):
            return True
        if text in folk or kind_of_id(self._records, text) is not None:
            return False  # a person the note names, or a record of the person's own list
        for phrase in date_phrases(text):
            day = self._read_day(phrase)
            if day is not None:
                if not self.gives_day(day):
                    return True
                text = text.replace(phrase, " ")
        if "://" in text and not all(link in self.typed for link in re.findall(r"\S+://\S+", text)):
            return True
        # Someone the note names is on file under their whole name.
        said = _Said(_typed_stems(self.typed).union(*(_names_of(folk[p]) for p in (*named, me) if p in folk)))
        numbers = self._numbers(self.typed)
        typed: set[str] = set()
        titled: set[str] = set()
        for sentence in _SENTENCE_END.split(text):
            for i, written in enumerate(sentence.split(), start=int(only_names)):
                for w in stems(written):
                    if not _counts(w):
                        continue
                    if said.forms(w):
                        typed.add(w)
                        continue
                    if not only_names and self._its_title.forms(w):
                        titled.add(w)
                        continue
                    if any(c.isdigit() for c in w):
                        if not self._numbers(w) <= numbers:
                            return True
                    elif self._beside.forms(w) or not w.isalpha() or (i and written.strip(_OUTER)[:1].isupper()):
                        return True  # a capital inside a sentence starts a name
        return bool(titled) and len(titled) >= len(typed)

    def _numbers(self, text: str) -> set[str]:
        """The numbers of a text, one written out as a word among them."""
        words = {normalize(w): f"{n:g}" for w, n in language_words(self.cfg.language, "due_number_words").items()}
        plain = normalize(text)
        return set(re.findall(r"\d+", plain)) | {words[w] for w in _WORD.findall(plain) if w in words}

    def _asks(self, field: str, sentences: list[str], *, clear: bool = False, on: bool = True) -> bool:
        """Whether one of these sentences asks for a yes or a no in a field, or for its value to be taken away: it
        holds the field's words, and for a no or a clearing a word that says so."""
        own = language_words(self.cfg.language, "asked_field_words").get(field)
        rx = _phrases(tuple(own or [field.rsplit(".", 1)[-1].replace("_", " ")]))
        clearing = _phrases(tuple(language_words(self.cfg.language, "clearing_words")), between=5)
        for s in map(normalize, sentences):
            rest = rx.sub(" ", s)  # a phrase that says the yes itself may hold a "no" ("no return date")
            off = bool(self._limits.counts(rest)["no"]) or clearing.search(rest) is not None
            if rx.search(s) and off == (clear or not on):
                return True
        return False

    def unasked(self, op: Any, target: tuple[str, str] | None, changed: Iterable[str]) -> bool:
        """Whether a change turns something on or off, or takes a value away, that the note doesn't ask for: naming the
        item is not enough for those, though an item made from the same input as the one the note is on needs no
        naming. `changed` is the fields of the item the change was found to touch."""
        record = self.view.get(*target) if target is not None else None
        held = record.data if record is not None else {}
        plugin = "/" in op.op
        flags: dict[str, bool] = {}
        cleared: set[str] = set()
        for name, info in type(op).model_fields.items():
            value = getattr(op, name)
            if isinstance(value, bool) and f"{op.op}.{name}" not in HARMLESS_FLAGS:
                if value != (held[name] if isinstance(held.get(name), bool) else info.default):
                    flags[name] = value
            elif plugin and value in (None, "", []) and name in op.model_fields_set and held.get(name):
                cleared |= {name} & set(changed)
        if op.op == "record.set":
            if isinstance(op.value, bool) and op.value != held.get(op.field):
                flags[op.field] = op.value
            elif op.value in (None, "", []) and held.get(op.field):
                cleared.add(op.field)
        left_out = _CLEARS_WHEN_LEFT_OUT.get(op.op)
        if left_out and held.get(left_out) and not (op.model_fields_set - _OP_FIELDS - {"id", "event"}):
            cleared.add(left_out)
        if not flags and not cleared:
            return False
        noted = self.view.get(*self.about) if self.about is not None else None
        source = noted.data.get("source") if noted is not None else None
        if record is not None and source and record.data.get("source") == source:
            sentences = self._limits.sentences(self.typed)  # one input made both, so the note is about both
        elif record is not None:
            if target[0] == "person":
                said = _names_of(record.data) & stems(self.typed) if self.names_person(target[1]) else None
            else:
                said = self.naming(*target)
            sentences = self._sentences_on(said or ())
        else:
            quote = normalize(getattr(getattr(op, "evidence", None), "quote", None) or "")
            sentences = [s for s in self._limits.sentences(self.typed) if quote and quote.strip(" .!?") in normalize(s)]
        return not (
            all(self._asks(f"{op.op}.{name}", sentences, on=on) for name, on in flags.items())
            and all(self._asks(name, sentences, clear=True) for name in cleared)
        )

    def names_every_item_in(self, op: Any) -> bool:
        """Whether the note names every item and person a change points at, but the one it was typed on."""

        def ids(value: Any) -> Iterable[tuple[str, str]]:
            if isinstance(value, dict):
                value = list(value.values())
            if isinstance(value, list):
                for part in value:
                    yield from ids(part)
            elif isinstance(value, str):
                kind = kind_of_id(self._records, value)
                if kind is not None and self.view.get(kind, value) is not None:
                    yield kind, value

        found = ids(op.model_dump(mode="json", exclude_none=True, exclude=set(_OP_FIELDS)))
        return all(key == self.about or self.names(*key) for key in found)

    def asks_for(self, op: Any, target: tuple[str, str]) -> bool:
        """Whether the note itself asks for a change: it names the item, and gives every value the change carries.
        A change with no value (finished, dropped, paused) needs only the name."""
        owned = op.op == "action.owners" or (op.op == "record.set" and op.field == "owner" and bool(op.value))
        said = None if target[0] == "person" else self.naming(*target, owned=owned)
        if said is None and not (target[0] == "person" and self.names_person(target[1])):
            return False
        return self.gives_values(op, target, said or ())

    def gives_values(self, op: Any, target: tuple[str, str], said: Iterable[str] = ()) -> bool:
        """Whether the note gives every value a change to an item carries, beside the item itself. `said` is the words
        that name the item, where they are known."""
        record = self.view.get(*target)
        quote = getattr(getattr(op, "evidence", None), "quote", None)
        skipped = _OP_FIELDS | _ASIDE_FIELDS.get(op.op, set())
        carried = {k: v for k, v in op.model_dump(mode="json", exclude_none=True).items() if k not in skipped}
        moved = _moved_with_its_start(record.data, carried) if target[0] == "event" else None
        for name, value in carried.items():
            if value == target[1] or name == moved:
                continue
            field = getattr(op, "field", None) if name == "value" else name
            if not self.gives(value, quote, person=field in _PEOPLE_FIELDS, now=record.data.get(field), said=said):
                return False
        return True


def _texts_in(value: Any, name: str = "") -> Iterable[tuple[str, str]]:
    """Every text a step holds, however deep, each with the name of the field it is in."""
    if isinstance(value, dict):
        for key, part in value.items():
            yield from _texts_in(part, key) if key not in _HOW_KEPT else ()
    elif isinstance(value, list):
        for part in value:
            yield from _texts_in(part, name)
    elif isinstance(value, (str, int, float)) and not isinstance(value, bool):
        yield name, str(value)


def _one_thing(key: tuple[str, str], item: _Titled, other_key: tuple[str, str], other: _Titled) -> bool:
    """Whether two items are one thing said twice: one is tied to the other, or to the series the other, a calendar
    entry, is one of. Two items tied to one entry are still two."""
    if key[1] in other.ties or other_key[1] in item.ties:
        return True
    return (key[0] == "event") != (other_key[0] == "event") and bool(item.ties & other.ties)


def _names_of(record: dict[str, Any]) -> set[str]:
    """The words of the names a person goes by."""
    names = [record.get("full_name"), record.get("first_name"), *(record.get("aliases") or [])]
    return {w for name in names if name for w in stems(str(name)) if len(w) > 1}


def _moved_with_its_start(entry: dict[str, Any], carried: dict[str, Any]) -> str | None:
    """`end` when an entry's end moves by exactly as much as its start does, so its new end says nothing of its own."""
    try:
        start, end = (datetime.fromisoformat(str(carried[k])) for k in ("start", "end"))
        was_start, was_end = (datetime.fromisoformat(str(entry[k])) for k in ("start", "end"))
        return "end" if end - start == was_end - was_start else None
    except (KeyError, ValueError, TypeError):
        return None
