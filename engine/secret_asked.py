"""What the person's own words of a request say about a password, a code or an account number (design 6.7).

A value may be written into words for someone else when the person's own words, in a request they started, name it or
give it. Two things keep it out: words that are not the person's own, such as a message pasted into the note, a quote or
what somebody said, and the person's last word on it, when that plainly takes it out ("without the alarm code"). In
doubt it goes in: this decides only what may be written at first. Whether it goes to anyone, and to whom, is the
person's to see and tick at their yes (`engine/act_codes.py`), so whom the words name and why doesn't matter here. Of
two values under the very same name the newest is the one meant. The words of the requests live in the language file.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from engine.intake import repeats_someone, saved_names
from engine.reply_split import opens_history
from engine.secret_words import Finder, Secret, bare

_WORD = re.compile(r"[^\W_](?:[\w'’&-]*[^\W_])?")
_SENTENCE = re.compile(r"(?<=[.!?;])\s+|\n")
#: Where one line goes on to something else.
_PARTS = re.compile(r"\s[-–—]\s|[.!?;]\s")
_QUOTES = re.compile(r"[\"“][^\"”\n]{0,2000}(?:[\"”]|$)")
#: A colon that opens what somebody else is to read or wrote, never one inside a time.
_COLON = re.compile(r":(?=\s|$)")
#: What a thing is for, after "for" or "to": up to the end of the clause.
_WORDS = re.compile(r"[^,.;:!?\n]{0,80}")
#: The lists that name a secret, and the ones for a value found by its shape alone.
_LABELS = ("labels", "phrase_labels", "account_labels", "code_labels", "short_labels")
_SHAPES = {"card": "card_names", "iban": "iban_names", "key": "key_names", "link": "key_names"}
#: How the note says what the person wrote when they sent a draft back.
_SENT_BACK = "Sent back by the user:"
#: The most words after "for" that say what a thing opens.
_MOST = 5
_AT_MOST = 4000


def _named(label: str) -> tuple[str, frozenset[str]]:
    """A name of a secret as the thing it is and the words that say which ("alarm", "code")."""
    words = [_one(w) for w in re.split(r"[\s-]+", label.casefold()) if w]
    if len(words) > 1 and words[-1] in ("code", "number") and words[-2] in ("pin", "pas"):
        words.pop()  # "pin code" and "pin number" are a pin
    return words[-1], frozenset(words[:-1])


def _one(word: str) -> str:
    return word.rstrip("s") if len(word) > 3 else word


@dataclass(frozen=True)
class Ask:
    """One name of a secret in the person's words: the thing it is, the words that say which, what it is for, and
    whether it means every one of that name ("the alarm codes")."""

    head: str
    which: frozenset[str]
    opens: frozenset[str] = frozenset()
    several: bool = False
    #: Words before a full name that may be part of it or of the sentence: one counts when a value kept is known by it.
    maybe: frozenset[str] = frozenset()
    #: Whether it is said to be another than the one kept now ("the old alarm code").
    another: bool = False

    @property
    def bare(self) -> bool:
        return not self.which and not self.opens


@dataclass(frozen=True)
class _Said:
    """One thing the words said, in their order: the names in it and the words around them, whether it keeps them out,
    and whether it asks for something to be written or given. `everything`: it takes back whatever was asked. `points`:
    it names nothing and points at what was named ("send it to her"). `mention`: somebody else's words, which ask for
    nothing and say what a later "it" is."""

    names: tuple[Ask, ...]
    words: str
    out: bool = False
    asks: bool = False
    everything: bool = False
    points: bool = False
    mention: bool = False
    #: It is what the person wrote when they sent the draft back.
    back: bool = False


@dataclass
class Asked:
    """What the person's own words of one request ask to be written."""

    find: Finder
    said: list[_Said] = field(default_factory=list)
    #: The names of the people on file, each word on its own: "of Gideon" says whose a thing is.
    people: frozenset[str] = frozenset()

    def gives(self, value: str, known: Mapping[str, Iterable[Secret]]) -> bool:
        """Whether this value may be written into words for someone else. `known` holds every value with the names it
        goes by, the oldest first."""
        plain, state = bare(value), None
        every = {v: list(held) for v, held in known.items()}
        names = every.get(plain) or []
        used = {w for held in every.values() for s in held for w in (*s.about, *_named(s.label or "?")[1])}
        newest = self._newest(plain, every)
        topic = False  # whether what an "it" points at is this value
        named_any = False
        for one in self.said:
            asks = [replace(a, which=a.which | (a.maybe & used)) for a in one.names]
            told = any(True for _ in self.find.alone(one.words, [Secret(0, 0, value)], said=True)) or (
                newest and (one.asks or one.out) and self._by_its_name(one.words, names)
            )
            if one.everything:
                state = None if state is None else False
            elif one.out:
                if told or any(a.bare or self._touches(a, s) for a in asks for s in names):
                    state = False
                    topic = named_any = True
            elif one.points:
                # "Send it to her" is what was named before. "Put it in", for a draft that lost one nobody named, may
                # be any: the assistant writes one, and the yes shows which.
                if (topic and (state is not False or one.asks)) or (one.back and one.asks and not named_any):
                    state = True
            else:
                if asks or told:
                    topic = told or (newest and any(self._means(a, names, every, topic) for a in asks))
                    named_any = True
                if topic and (asks or told) and not one.mention and (state is not False or one.asks):
                    state = True  # what was kept out comes back only when it is asked for
        return bool(state)

    @staticmethod
    def _by_its_name(words: str, names: list[Secret]) -> bool:
        """Whether words call a value just what the person called it when they marked it, for a name with no word for a
        password in it ("the studio door"). One word alone may be anything else ("Netflix is dear")."""
        called = {" ".join(s.called.split()) for s in names if s.marked and not s.past and s.called}
        said = " ".join(words.split())
        return any(
            " " in name and re.search(rf"(?<![\w'’-]){re.escape(name)}(?![\w'’-])", said, re.IGNORECASE)
            for name in called
        )

    def _newest(self, plain: str, known: Mapping[str, list[Secret]]) -> bool:
        """Whether no newer value goes by the very same names as this one. A value that is only called the old one is
        never the newest."""

        def names(value: str) -> set[tuple[str, frozenset[str]]]:
            return {self._called(s) for s in known.get(value) or () if not self.find.is_earlier(s)}

        mine, later = names(plain), False
        if not mine and known.get(plain):
            return False
        # "The alarm code 4471" in passing is the studio's too, when that is what it was first called.
        mine = {n for n in mine if not any(n[0] == m[0] and n[1] < m[1] for m in mine)}
        for value in known:
            if value == plain:
                later = True
            elif later and mine and mine <= names(value):
                return False
        return True

    @staticmethod
    def _called(secret: Secret) -> tuple[str, frozenset[str]]:
        if secret.label is None:
            return secret.shape or "", frozenset()
        head, own = _named(secret.label)
        return head, own | {_one(w) for w in secret.about}

    def _means(self, ask: Ask, names: list[Secret], known: Mapping[str, list[Secret]], topic: bool) -> bool:
        """Whether a name is this value's: said just so, or, when no value goes by just that, the nearest there is. A
        bare "the code" is the one named before, or the only one there is."""
        if ask.another:
            return False
        if any(self._is(ask, s) for s in names):
            return True
        others = [s for held in known.values() for s in held]
        if any(self._is(ask, s) for s in others):
            return False
        if ask.bare:
            heads = {v for v, held in known.items() if any(s.label and _named(s.label)[0] == ask.head for s in held)}
            mine = any(s.label and _named(s.label)[0] == ask.head for s in names)
            return mine and (topic or len(heads) == 1)
        return any(self._near(ask, s) for s in names)

    def _near(self, ask: Ask, secret: Secret) -> bool:
        """Whether a name may be this value's though it says more than is known of it ("the current alarm code", "the
        alarm code for the weekend"). What it is for says nothing against it: the yes shows which one goes. One that
        names another thing, or somebody whose it is, is not."""
        said = ask.which | ask.opens
        if secret.label is None:
            called = {head for head, _ in map(_named, self.find.words[_SHAPES[secret.shape or "key"]])}
            shared, about = ask.head in called and self._is(replace(ask, opens=frozenset()), secret), frozenset[str]()
        else:
            head, own = _named(secret.label)
            about = frozenset(_one(w) for w in secret.about)
            account = secret.label.casefold() in {w.casefold() for w in self.find.words["account_labels"]}
            shared = ask.head == head and (bool(said & (own | about)) or (account and not own and not ask.which))
        return shared and not (said - about) & self.people

    def _touches(self, ask: Ask, secret: Secret) -> bool:
        """Whether words that keep something out reach this value: looser than asking for it."""
        if secret.label is None:
            return self._is(ask, secret)
        head, own = _named(secret.label)
        return ask.head == head and bool((ask.which | ask.opens) & (own | {_one(w) for w in secret.about}))

    def _is(self, ask: Ask, secret: Secret) -> bool:
        if secret.label is None:
            called = sorted((*ask.which, ask.head))
            names = self.find.words[_SHAPES[secret.shape or "key"]]
            return not ask.opens and any(sorted((*own, head)) == called for head, own in map(_named, names))
        head, own = _named(secret.label)
        mine = own | {_one(w) for w in secret.about}
        if ask.head != head or not ask.which <= mine or not own <= (ask.which | ask.opens):
            return False
        if not own and secret.about and not (ask.which or ask.opens & mine):
            return False
        # What it is said to be for has to be known of this one: "the alarm code for the cabin" may be another.
        return not ask.opens - mine


def own_words(text: str, cfg: Any, find: Finder, names: Mapping[str, str]) -> tuple[list[tuple[str, bool]], str]:
    """The sentences of a note that are the person's own, each with whether it says what somebody else said, and the
    words left after them. The person's go up to the first sign of somebody else's: a mail's or a chat's lines, a
    greeting after other words, an empty line, a colon after words that ask for a message, a line that is only a name
    or an address, or a line that hands over what follows ("reply to this", "translate")."""
    language = cfg.language
    chat = [re.compile(p) for p in language.reported_speech.chat_line_patterns or ()]
    greeting = re.compile(rf"(?:^|[-–—.!?,;]\s{{0,4}})(?:{_words(find.words['greeting_words'])})(?!\w)", re.IGNORECASE)
    writes = _words([*find.words["draft_words"], *find.words["give_words"], *find.words["message_words"]])
    handed = re.compile(
        rf"(?<!\w)(?:{writes})(?!\w)[^\n]{{0,40}}(?<!\w)(?:{_words(find.words['pointing_words'])})(?!\w)",
        re.IGNORECASE,
    )
    below = re.compile(rf"(?<![\w'’-])(?:{_words(find.words['below_words'])})(?![\w-])", re.IGNORECASE)
    signed = re.compile(rf"(?:^|[-–—.!?,;]\s{{0,4}})(?:{_words(find.words['follow_words'])})[,!.]?\s{{1,4}}", re.I)
    opening = rf"(?:(?:{_words(find.words['opening_words'])})\s{{1,4}}){{0,3}}"
    verbs = _words([*find.words["give_words"], *find.words["draft_words"]])
    labels = _words(n for name in _LABELS for n in find.words[name])
    asks = re.compile(
        rf"(?:(?:^|[.!?;,]\s{{0,4}}|(?<!\w)(?:{_words(find.words['and_words'])})\s{{1,4}}){opening}(?:{verbs})"
        rf"|(?<![\w'’-])(?:{labels}))(?![\w-])",
        re.IGNORECASE,
    )
    gives = re.compile(rf"\s*(?:{verbs})(?![\w'’-])", re.IGNORECASE)
    thing = re.compile(rf"\s*(?:{_words(find.words['lead_words'])})(?![\w'’-])", re.IGNORECASE)
    verb = re.compile(rf"(?<![\w'’-])(?:{verbs})(?![\w'’-])", re.IGNORECASE)
    whom = "|".join(re.escape(n).replace(r"\ ", r"\s{1,20}") for n in sorted(names, key=len, reverse=True) if n)
    persons = _words(find.words["person_words"])
    # A later line that gives something to somebody else is the person's; one that says "me" or "us" may be the message.
    to_another = re.compile(
        rf"(?<!\w)(?:{verbs})\s{{1,4}}(?:(?:{persons}|{whom or '(?!)'})(?!\w)|(?-i:[A-Z]))"
        rf"|(?<!\w)(?:{_words(find.words['to_words'])})\s{{1,4}}(?:(?:{persons}|{whom or '(?!)'})(?!\w)|(?-i:[A-Z]))",
        re.IGNORECASE,
    )
    to_reader = re.compile(rf"(?<![\w'’-])(?:{_words(find.words['reader_words'])})(?![\w'’-])", re.IGNORECASE)
    handing = _words([*find.words["message_words"], *find.words["pointing_words"], *find.words["below_words"]])
    named = re.compile(rf"(?<![\w'’-])(?:{labels})(?![\w-])", re.IGNORECASE)
    hands = re.compile(rf"(?<![\w'’-])(?:{handing})(?:['’]s)?(?![\w'’-])", re.IGNORECASE)
    wants = re.compile(
        rf"(?<!\w)(?:{_words([*find.words['draft_words'], *find.words['below_words']])})(?!\w)", re.IGNORECASE
    )
    listed = re.compile(rf"(?:^|\W)(?:{_words(find.words['use_words'])}|{_words(find.words['give_words'])})\s*$", re.I)

    def names_it(line: str, at: int) -> bool:
        """Whether what follows a colon is the thing to give, and no message: "Text Ana: the alarm code"."""
        return bool(gives.match(line) and thing.match(line, at)) and not (
            verb.search(line, at) or to_reader.search(line, at)
        )

    kept: list[str] = []
    text = _after_hello(text[:_AT_MOST], find, cfg, to_reader, to_another)
    read = at = 0
    for line in text.split("\n"):
        begun, at = at, at + len(line) + 1
        if not line.strip():
            if kept:
                break
            continue
        if opens_history(line) or any(p.search(line) for p in chat) or _is_a_name(line, names):
            break
        if line.startswith(_SENT_BACK):
            break  # the app takes its own such lines out first (`turns`): one still here was pasted
        if any(_is_a_name(line[m.end() :].strip(" .!"), names) for m in signed.finditer(line)):
            line = _SENTENCE.split(line)[0]  # a mail put on one line: only what leads it can be the person's own
            kept.append(line)
            read = begun + len(line)
            break
        # Nothing in the first line asks for something with the code, so what follows may be a message.
        if (
            len(kept) == 1
            and not asks.search(kept[0])
            and (len(kept[0].split()) < 3 or hands.search(kept[0]) or not to_another.search(line))
        ):
            break
        if kept and to_reader.search(line) and named.search(line):
            break  # "Could you share the alarm code with us?"
        if below.search(line):  # "Reply to Ana - could you share the alarm code with us?"
            parts = [m.start() for m in _PARTS.finditer(line)]
            line = line[: next((i for i in parts if to_reader.search(line[i:]) and named.search(line[i:])), len(line))]
        greets = greeting.search(line)
        colon = next(
            (
                m
                for m in _COLON.finditer(line)
                if not names_it(line, m.end())
                and (
                    _is_a_name(line[: m.start()], names)
                    or (wants.search(line[: m.start()]) and not listed.search(line[: m.start()]))
                )
            ),
            None,
        )
        ends = [m for m in (colon.end() if colon else None, greets.start() if greets else None) if m is not None]
        kept.append(line[: min(ends)] if ends else line)
        read = begun + len(kept[-1])
        if ends or handed.search(line) or below.search(line):
            break
    said = _QUOTES.sub(" … ", "\n".join(kept))
    # Reported words are nobody's request. A sentence about whoever it goes to ("she would like to come early") is read
    # like any other next sentence.
    follows = re.compile(rf"(?:{_words(find.words['follow_words'])})(?![\w'’-])", re.IGNORECASE)
    sentences = [
        (s.strip(), repeats_someone(s, language.reported_speech, names) and not follows.match(s.strip()))
        for s in _SENTENCE.split(said)
        if s.strip()
    ]
    return sentences, text[read:]


def _after_hello(text: str, find: Finder, cfg: Any, to_reader: re.Pattern[str], to_another: re.Pattern[str]) -> str:
    """A note without the greeting that opens it, when that is said to the assistant: "Hi there, send Ana the alarm
    code". One that greets somebody by name or asks for something for "me" or "us" is a message, and so is one whose
    greeting stands on a line of its own, unless the next line gives something to somebody else."""
    hello = re.match(rf"\s*(?:{_words(find.words['greeting_words'])})(?![\w'’-])", text, re.IGNORECASE)
    if hello is None:
        return text
    assistant = re.escape(str(getattr(getattr(cfg, "workspace", None), "assistant_name", "") or "")) or "(?!)"
    nobody = _words(find.words["greeted_words"])
    rest = re.sub(
        rf"^(?:[ \t]*(?:{assistant}|{nobody})(?!\w)|[ \t,!.–—-]*(?:{nobody})(?=[ \t]*[,!.–—\n-]))?[ \t,!.–—-]*",
        "",
        text[hello.end() :],
        count=1,
        flags=re.IGNORECASE,
    )
    if rest.startswith("\n") and to_another.search(rest.lstrip("\n").split("\n", 1)[0]):
        rest = rest.lstrip("\n")
    opening = re.compile(rf"(?:{_words(find.words['opening_words'])})(?![\w'’-])", re.IGNORECASE)
    first = opening.sub("", _SENTENCE.split(rest, maxsplit=1)[0])  # "can you help me send her ..." is the assistant's
    if (
        not first.strip()
        or re.match(r"[^\W\d_][\w'’-]*(?:\s+[^\W\d_][\w'’-]*)?\s*[,!]", rest)
        or to_reader.search(first)
    ):
        return text
    return rest


def _is_a_name(line: str, names: Mapping[str, str]) -> bool:
    """Whether a line is only who somebody is: a name, or one with an address, as over a message that was pasted."""
    if "@" in line:
        return True
    said = [m.group() for m in _WORD.finditer(line)]
    return " ".join(said).casefold() in names or (len(said) in (2, 3) and all(w[0].isupper() for w in said))


def _words(words: Iterable[str]) -> str:
    parts = sorted({w.strip() for w in words if w.strip()}, key=len, reverse=True)
    return "|".join(re.escape(p).replace(r"\ ", r"\s{1,20}").replace("'", "['’]") for p in parts) or r"(?!)"


class _Reader:
    """Reads sentences for the names of secrets in them, and the words that keep one out."""

    def __init__(self, find: Finder, names: Mapping[str, str]):
        w = find.words
        self.find, self.names = find, names

        def group(*lists: str) -> str:
            return _words(x for name in lists for x in w[name])

        def begins(*lists: str) -> re.Pattern[str]:
            return re.compile(rf"(?:{group(*lists)})(?![\w'’-])", re.IGNORECASE)

        self.label = re.compile(
            rf"(?<![\w'’-])(?P<label>{group(*_LABELS, *_SHAPES.values())})(?P<many>s)?(?![\w'’-])".replace(
                r"\-", r"[\s-]?"
            ),
            re.IGNORECASE,
        )
        asks, ands, opening = group("give_words", "draft_words"), group("and_words"), group("opening_words")
        points, whom = group("pointing_words"), group("person_words")
        self.asks = re.compile(rf"(?<![\w'’-])(?:{asks})(?![\w'’-])", re.IGNORECASE)
        self.opening = re.compile(rf"(?:(?:{opening})[\s,]+)+", re.I)
        # Where a sentence goes on to ask for something else: "leave the plan out and send her the alarm code".
        self.splits = re.compile(
            rf"[;–—]|\s-\s|(?:,\s*(?:(?:{opening})\s+)*|(?<=\s)(?:{ands})\s+(?:(?:{opening})\s+)*)(?=(?:{asks})(?![\w'’-]))"
            rf"|\s+(?=(?:{group('cause_words')})\s)",
            re.IGNORECASE,
        )
        keeps = _words(w["keep_back_words"]).replace(r"\.\.\.", r"(?:[^\s,;]{1,40}\s{1,4}){0,6}?[^\s,;]{1,40}")
        self.keeps = re.compile(rf"(?<![\w'’-])(?:{keeps})(?![\w-])", re.I)
        self.not_keeping = re.compile(rf"(?<![\w'’-])(?:{group('not_keeping_words')})(?![\w-])", re.I)
        self.refuses = re.compile(rf"(?:{group('refusing_words')})", re.I)
        self.reasons = begins("cause_words")
        self.leaving = re.compile(rf"(?:{group('leaving_words')})", re.I)
        self.later = begins("later_words")
        self.pointed = begins("pointing_words")
        self.lacks = begins("lacking_words")
        self.back = re.compile(rf"(?<![\w'’-])(?:{group('put_back_words')})(?![\w'’-])", re.I)
        self.earlier = frozenset(_one(x.casefold()) for x in w["earlier_words"])
        self.own = {"i", "we", "you", *(x.casefold() for x in (*w["pointing_words"], *w["your_words"]))}
        self.theirs = {x.casefold() for x in (*w["follow_words"], *w["lead_words"])}
        # "send it to her", and what puts a thing back whatever was said before: "yes, put it in".
        self.points = re.compile(rf"(?<![\w'’-])(?:{asks})(?:\s+[\w'’-]+){{0,2}}?\s+(?:{points})(?![\w'’-])", re.I)
        self.puts = re.compile(rf"(?<![\w'’-])(?:{group('put_words')})\s+(?:{points})(?![\w'’-])", re.I)
        self.joined = re.compile(rf"(?<![\w'’-])(?:{ands})\s+$", re.IGNORECASE)
        # "never mind", "don't send it", "without that": the whole of what was asked, with nothing else named.
        self.takes_back = re.compile(
            rf"\s*(?:(?:\w+\s+){{0,2}}(?:{group('give_words')})(?:\s+(?:{whom}))?(?=\W*$|\s+(?:{points})(?![\w'’-])(?!\s+(?:{group('to_words')})\s))|(?:{points})?\W*$)",
            re.IGNORECASE,
        )
        self.places, self.to, self.fors = begins("place_words"), begins("to_words"), begins("for_words")
        self.person = begins("person_words")
        self.lead, self.ends = begins("lead_words"), begins("and_words", "place_words", "give_words", "opening_words")
        self.verbs = {x.casefold() for x in w["give_words"]}
        self.openable = frozenset(_one(x) for p in w["place_labels"] for x in re.split(r"[\s-]+", p.casefold()))
        self.plain = frozenset(_one(x.casefold()) for x in w["plain_values"]) - self.openable

    def read(self, sentence: str, told: bool = False, back: bool = False) -> Iterator[_Said]:
        """What one sentence says, in its order. `told`: it says what somebody else said, which asks for nothing; what
        the person goes on to ask in it is theirs ("Ana asked for the alarm code, please send it to her"). `back`: they
        wrote it to send the draft back."""
        at = 0
        for split in (*self.splits.finditer(sentence), None):
            piece = sentence[at : split.start() if split is not None else len(sentence)]
            begins, at = at, split.end() if split is not None else at
            if not piece.strip():
                continue
            later = self.later.match(sentence, at) is not None
            if not told:
                yield from self._piece(piece, back, later)
            elif begins == 0 or not self.label.search(sentence[:begins]) or not self._asks_at(piece):
                yield _Said(tuple(ask for *_, ask in self._names(piece)), piece, mention=True)
            else:
                said = list(self._piece(piece, back))
                yield from said
                if not any(one.names or one.out for one in said):
                    yield _Said((), piece, asks=True, points=True)  # what somebody needs, and then "write to them"

    def _asks_at(self, piece: str) -> bool:
        begun = self.opening.match(piece)
        return self.asks.match(piece, begun.end() if begun is not None else 0) is not None

    def takes(self, sentence: str) -> Iterator[_Said]:
        """What a sentence that may be somebody else's takes back: only one that begins by keeping something out."""
        begun = self.opening.match(sentence)
        if self.keeps.match(sentence, begun.end() if begun is not None else 0) is not None:
            yield from (one for one in self.read(sentence) if one.out)

    def _piece(self, piece: str, back: bool = False, later: bool = False) -> Iterator[_Said]:
        """What one piece of a sentence says. `later`: what follows it says when ("before Friday"), so words that say
        no in it say not yet, and neither take anything back nor ask for it."""
        if later or self._not_yet(piece):
            keep = next((k for k in self.keeps.finditer(piece) if self.refuses.fullmatch(k.group())), None)
            named = keep is not None and any(start >= keep.end() for start, _, _ in self._names(piece))
            if keep is not None and not named:  # "don't include the code yet" keeps it out for now
                piece = piece[: self._begins(piece, keep.start())]
                if not piece.strip(" ,"):
                    return
        found = list(self._names(piece))
        spans = [(start, end) for start, end, _ in found]
        asking = [m.span() for m in self.not_keeping.finditer(piece)]  # "don't forget the alarm code"
        out, everything = len(piece), False
        for keep in self.keeps.finditer(piece):
            if any(start <= keep.start() and keep.end() <= end for start, end in (*spans, *asking)):
                continue  # "the secret key" is the name of one
            if (begun := self._from(piece, keep, spans)) is None:
                continue
            everything = everything or (
                not any(start >= begun for start, _ in spans)
                and self.takes_back.match(piece[keep.end() :].split(",")[0]) is not None
            )
            out = min(out, begun)
        asks = bool(asking) or self.asks.search(piece) is not None
        states = not asks and (piece.rstrip().endswith(":") or any(s.label for s in self.find.find(piece)))
        if out > 0:  # "the alarm code is 4471" says what it is, and asks for nothing
            names = tuple(ask for start, _, ask in found if start < out)
            yield _Said(names, piece[:out], asks=asks, mention=states, back=back)
        if out < len(piece):
            yield _Said(tuple(ask for start, _, ask in found if start >= out), piece[out:], out=True)
        elif not (everything or found):
            puts = self.puts.search(piece) is not None or (back and self.back.search(piece) is not None)
            if puts or self.points.search(piece) is not None:
                yield _Said((), "", asks=puts, points=True, back=back)
        if everything:
            yield _Said((), "", out=True, everything=True)

    def _from(self, piece: str, keep: re.Match[str], spans: list[tuple[int, int]]) -> int | None:
        """Where the words that keep something out begin to do so, or None when they say something else: a plain "not"
        or "can't" counts where the person refuses with it ("don't send it", "the code should not go out") or right
        before the thing ("not the code"), never where it is about somebody else ("she can't get in")."""
        begun = self._begins(piece, keep.start())
        if self.leaving.fullmatch(keep.group()) is not None:
            # "without the code", "without mentioning the code", "without it", and not "without a greeting"
            at = _space(piece, keep.end())
            after = next((start for start, _ in spans if start >= at), None)
            between = piece[at:after] if after is not None else ""
            goes_on = any(self.joined.search(between[: m.end()]) for m in re.finditer(r"\s+", between)) or any(
                m.start() > 0 for m in self.asks.finditer(between)
            )  # "without a greeting and with the code", "instead of a long text send the code"
            named = after is not None and not goes_on
            return begun if named or self.pointed.match(piece, at) is not None else None
        if self.refuses.fullmatch(keep.group()) is None:
            return begun
        if self.lacks.match(piece, _space(piece, keep.end())) is not None:
            return None  # "I can't find the code": what is missing is not what is refused
        after = next((start for start, _ in spans if start >= keep.end()), None)
        if after is not None and not self.find.words_of(piece[keep.end() : after]) - self.earlier:
            return keep.start()
        lead = piece[begun : keep.start()]
        verbs = list(self.asks.finditer(lead))
        if verbs:
            if self.to.match(piece, _space(piece, keep.end())) is not None:
                return None  # "tell her not to share it"
            lead, begun = lead[verbs[-1].end() :], keep.start()
            words = lead.split()
            while words and (self._somebody(words[0]) or words[0][0].isupper() and words[0] != "I"):
                words = words[1:]
        else:
            opened = self.opening.match(lead.lstrip())
            words = lead.lstrip()[opened.end() if opened is not None else 0 :].split()
            while words and self.reasons.fullmatch(words[0]) is not None:
                words = words[1:]
        gives = self.asks.match(piece, _space(piece, keep.end())) is not None
        if not words:
            return begun if gives or not verbs else None
        first = words[0].casefold()
        if first in self.own or self.label.search(lead) is not None:
            return begun
        return begun if gives and first not in self.theirs and not self._somebody(words[0]) else None

    def _not_yet(self, piece: str) -> bool:
        """Whether a piece ends by saying that it is too early ("don't send it yet")."""
        words = piece.rstrip(" .!,").split()
        return bool(words) and self.later.fullmatch(words[-1]) is not None

    def _begins(self, piece: str, at: int) -> int:
        """Where the words that keep something out at `at` may begin: after a comma, or after an "and" or a "but" right
        before them."""
        joined = self.joined.search(piece[:at])
        return joined.end() if joined is not None else piece.rfind(",", 0, at) + 1

    def _names(self, piece: str) -> Iterator[tuple[int, int, Ask]]:
        """Each name of a secret in a piece, with where it stands."""
        for found in self.label.finditer(piece):
            words, led = self.find.before(piece, found.start())
            label = found["label"]
            if not led and label.casefold() in self.verbs:
                continue  # "pass her the plan"
            head, own = _named(label)
            if not led:
                words = self._after_whom(words)
            said = self.find.words_of(" ".join(words))
            before = frozenset(map(_one, said))
            opens = self._opens(piece, found.end(), own, self._told(piece[: found.start()]))
            # With no "the" to say where it begins, a word before a full name may be part of the sentence instead.
            maybe = before if own and not led else frozenset[str]()
            yield (
                found.start(),
                found.end(),
                Ask(
                    head,
                    own | (before - maybe),
                    opens,
                    bool(found["many"]),
                    maybe,
                    bool(self.earlier & {*before, *own}),
                ),
            )

    def _after_whom(self, words: list[str]) -> list[str]:
        """The words before a name with no "the", from after who gets it or a word that joins or keeps out: "Zoe wifi"
        in "text Zoe wifi password" says it is the wifi's."""
        for i in range(len(words), 0, -1):
            word = words[i - 1]
            if any(p.fullmatch(word) for p in (self.keeps, self.ends)) or self._somebody(word):
                return words[i:]
        while len(words) > 1 and words[0][0].isupper() and not words[0].endswith(("'s", "’s")):
            words = words[1:]
        return words

    def _somebody(self, word: str) -> bool:
        """Whether a word says who gets something: "her", or the name of someone on file."""
        return word.casefold() in self.names or self.person.fullmatch(word) is not None

    def _told(self, before: str) -> bool:
        """Whether who gets the thing is already named before it: "send Ana my password to a service"."""
        verbs = list(self.asks.finditer(before))
        after = before[verbs[-1].end() :].split() if verbs else []
        return bool(after) and (after[0][0].isupper() or self._somebody(after[0]))

    def _opens(self, piece: str, at: int, own: frozenset[str], told: bool) -> frozenset[str]:
        """What the words after a name say it is for ("for the side door"), without whom it goes to and when."""
        opens: set[str] = set()
        while (place := self.places.match(piece, _space(piece, at))) is not None:
            begun = at = _space(piece, place.end())
            words: list[str] = []
            for word in _WORD.finditer((_WORDS.match(piece, begun) or place).group()):
                if len(words) == _MOST or (words and self.ends.match(piece, begun + word.start()) is not None):
                    break
                words.append(word.group())
                at = begun + word.end()
            if not words:
                break
            means = {_one(w) for w in self.find.words_of(" ".join(words))} - self.plain
            if not means or self.find.words_of(words[0]) & self.plain:
                continue  # "for Friday", "for Friday's visit"
            to, led = self.to.fullmatch(place.group()) is not None, self.lead.match(piece, begun) is not None
            if means & self.openable:
                opens |= means
            elif self.person.match(piece, begun) is not None or (not told and words[0].casefold() in self.names):
                continue
            elif (to and told) or (
                not to
                and self.fors.fullmatch(place.group()) is not None
                and (led or not own or (told and words[0][0].isupper()))
            ):
                opens |= means
        return frozenset(opens)


def _space(text: str, at: int) -> int:
    while at < len(text) and text[at].isspace():
        at += 1
    return at


def read(text: str, cfg: Any, find: Finder, view: Any, sent_back: Iterable[str] = ()) -> Asked:
    """What a note asks to be written, in the person's own words, and then what they wrote each time they sent the
    draft back."""
    names = saved_names(view, cfg) if view is not None else {}
    asked = Asked(find, people=frozenset(_one(w) for name in names for w in find.words_of(name)))
    reader = _Reader(find, names)
    for i, part in enumerate((text, *sent_back)):
        own, rest = own_words(part, cfg, find, names)
        for sentence, told in own:
            asked.said.extend(reader.read(sentence, told, back=i > 0))
        for line in rest.split("\n"):
            # A line that only looks like what they sent back may be part of a pasted text: it can keep a value out and
            # never puts one in.
            back = line.startswith(_SENT_BACK)
            for sentence in _SENTENCE.split(line.removeprefix(_SENT_BACK).strip()):
                asked.said.extend(o for o in (reader.read(sentence) if back else reader.takes(sentence)) if o.out)
    return asked


def turns(view: Any, request: Any, typed: str) -> tuple[str, list[str]]:
    """The note a request began with, and what the person wrote each time they sent its answer back. The app adds each
    to the note before it, so only what stands after an earlier request's own note counts."""
    note, sent, seen = typed, list[str](), set[str]()
    while request is not None and request.id not in seen and note == str(request.data.get("note") or ""):
        seen.add(request.id)
        earlier = view.get("request", request.data.get("previous") or request.data.get("returned_from") or "")
        if earlier is None:
            break
        first = str(earlier.data.get("note") or "") if earlier.data.get("origin") == "pm" else ""
        if not note.startswith(first):
            break
        added, note = note[len(first) :].strip(), first
        if added.startswith(_SENT_BACK) and request.data.get("previous"):
            sent.insert(0, added.removeprefix(_SENT_BACK).strip())
        request = earlier
    return note, sent


def started_by_person(view: Any, request: Any) -> bool:
    """Whether a request is one the person started in the app: not a schedule, a message, or an add-on's own words,
    and, for one the app made from an earlier one, the earlier one too."""
    seen: set[str] = set()
    while request is not None and request.id not in seen:
        seen.add(request.id)
        if request.data.get("origin") != "pm" or "/" in str(request.data.get("task") or ""):
            return False
        first = request.data.get("drafts_for")
        if not first:
            return True
        request = view.get("request", first)
    return False
