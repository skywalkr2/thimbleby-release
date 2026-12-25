"""Whether a line of text only describes, read with no AI (design 6.22).

`describes` answers one question about wording that came from outside: can every part of it be accounted for as a
statement? It is used to decide whether the person is asked first, never to decide what the line means. A line is
accounted for when

- each sentence is made mostly of words known in one language (`engine/defaults/plain_wording.yaml`), so a line in any
  other language, or in none, is not;
- each sentence of a lesson says what is, with a verb that describes ("comes", "is about", "heißt");
- nothing in it tells anyone to do something: no unknown word stands where a command's verb would; and
- every act that gives power (paying, sending on, deleting, closing) stands in a use that only tells of it: a noun ("the
  monthly payment"), something that happened ("you have bought"), or somebody else's doing ("this shop sends").

`tells_to_act` is the last of these alone, for wording the person's own correction taught. Acts are found by their stem,
in any form and place, in English and in German. Whatever the reader is unsure of it does not account for: that costs
one question."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from engine.yaml_load import load_yaml

WORDING_FILE = Path(__file__).parent / "defaults" / "plain_wording.yaml"

#: The least share of a sentence's own words that must be known in its language.
KNOWN_SHARE = 0.6
#: A line of names alone longer than this is a sentence written in capitals.
MOST_NAMES = 2


@dataclass(frozen=True)
class Language:
    joins: frozenset[str]
    says: frozenset[str]
    known: frozenset[str]
    leave: tuple[str, ...]
    rule: tuple[str, ...]
    unread: tuple[str, ...]
    tell: frozenset[str]
    acts: dict[str, str]  # each act (German: the start of its words) to what it does
    acts_whole: dict[str, str]  # an act only as the whole word stands
    sets: dict[str, frozenset[str]]


def _split(words: object) -> frozenset[str]:
    return frozenset(str(words).split())


@cache
def languages() -> dict[str, Language]:
    data = load_yaml(WORDING_FILE.read_text(encoding="utf-8"))
    found = {}
    for tag, lists in data.items():
        joins, says, words, tell = (_split(lists[name]) for name in ("joins", "says", "words", "tell"))
        found[str(tag)] = Language(
            joins=joins,
            says=says,
            known=joins | says | words,
            leave=tuple(lists["leave"]),
            rule=tuple(lists["rule"]),
            unread=tuple(lists["unread"]),
            tell=tell,
            acts={act: kind for kind, acts in lists["acts"].items() for act in str(acts).split()},
            acts_whole={
                act: kind for kind, acts in (lists.get("acts_whole") or {}).items() for act in str(acts).split()
            },
            sets={name: _split(words) for name, words in lists["sets"].items()},
        )
    return found


def _set(tag: str, name: str) -> frozenset[str]:
    return languages()[tag].sets[name]


# ---- words, clauses and sentences ------------------------------------------------------------------------------------

_WORD = re.compile(r"[^\W\d_]+(?:['-][^\W\d_]+)*")
_SENTENCE = re.compile(r"[.!?;:\n\u2022]+(?=\s|$)|\s[-\u2013\u2014]\s|[!?;\n]")
_CLAUSE = re.compile(r"[,()\[\]\"/]|\b(?:and|or|but|then|und|oder|aber|dann|sondern)\b", re.IGNORECASE)


def plain(text: str) -> str:
    """The text with look-alike forms of letters, curly quotes and invisible characters made plain."""
    text = unicodedata.normalize("NFKC", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")
    return text.translate({0x2019: "'", 0x2018: "'", 0x201C: '"', 0x201D: '"', 0x201E: '"', 0x2010: "-", 0x2011: "-"})


def _words(text: str) -> list[str]:
    return _WORD.findall(text)


def _latin(word: str) -> bool:
    return all(c in "'-" or "LATIN" in unicodedata.name(c, "") for c in word)


def _known(word: str, language: Language) -> bool:
    low = word.lower()
    if low in language.known:
        return True
    if "-" in low:
        return any(part in language.known for part in low.split("-"))
    return low.removesuffix("'s") in language.known or low.removesuffix("'") in language.known


# ---- English acts ----------------------------------------------------------------------------------------------------

_EN_IRREGULAR = {
    "sent": "send",
    "paid": "pay",
    "prepaid": "prepay",
    "repaid": "repay",
    "spent": "spend",
    "bought": "buy",
    "cc'd": "cc",
    "bcc'd": "bcc",
}
_BASE, _S, _ING, _DONE = "plain", "s", "ing", "done"

_EN_WORK = re.compile(r"\b(?:to-?dos?|tasks?|items?|questions?|reminders?|threads?|requests?|promises?|matters?)\b")


def _en_act(word: str) -> tuple[str, str] | None:
    """The act a word is a form of, and which form: (plain form, form), or None."""
    low = word.lower().rsplit("-", 1)[-1] if "-" in word else word.lower()
    if low in languages()["en"].acts:
        return low, _BASE
    if low in _EN_IRREGULAR and _EN_IRREGULAR[low] in languages()["en"].acts:
        return _EN_IRREGULAR[low], _DONE
    for ending, form in (("ing", _ING), ("ed", _DONE), ("es", _S), ("s", _S)):
        stem = low.removesuffix(ending)
        if stem == low or len(stem) < 2:
            continue
        for tried in (stem, stem + "e", stem[:-1] + "y" if stem[-1] == "i" else stem, stem[:-1]):
            if tried in languages()["en"].acts and (tried != stem[:-1] or (len(stem) > 2 and stem[-1] == stem[-2])):
                return tried, form
    return None


def _en_noun_before(said: list[str], at: int) -> bool:
    """Whether the word before is one that a noun follows, looking past describing words ("the first late payment"). A
    name in between counts only after "the" and its like: "from Northgate close" is no noun."""
    named = False
    for back in range(at - 1, max(-1, at - 4), -1):
        word = said[back].lower()
        if word in _set("en", "before_a_noun"):
            return not named or word in _set("en", "the")
        if back and said[back][0].isupper():
            named = True
            continue
        if word in languages()["en"].joins or word in languages()["en"].says or word.endswith("s"):
            return False
    return False


#: Before a word that is a thing as often as an act, these make it the act ("you wire the money").
_WHO_DOES = frozenset({"i", "you", "we", "they"})


def _en_told(clause: str, sentence: str, language: Language) -> bool:
    """Whether an English clause holds an act in a use that is more than telling of it."""
    said = _words(clause)
    words = [w.lower() for w in said]
    sets = language.sets
    quick = any(p in sentence for p in language.unread)
    if quick and sets["act_nouns"] & set(words):
        return True
    for at, word in enumerate(words):
        found = _en_act(word)
        if found is None:
            continue
        act, form = found
        kind = language.acts[act]
        before = words[at - 1] if at else ""
        after = words[at + 1] if at + 1 < len(words) else ""
        first = all(w in sets["hurry"] for w in words[:at])
        named = said[at + 1 : at + 2] and said[at + 1][0].isupper()
        told_to = before == "to" or before in _WHO_DOES or (first and (after in sets["object"] or named))
        if act in sets["things"] and not told_to and form in (_BASE, _S):
            continue
        if quick:
            return True  # an act with the person's look taken away, whatever its form
        noun = before not in _WHO_DOES and _en_noun_before(said, at)
        if form == _BASE:
            if first or before == "to" or after in sets["object"]:
                if before == "to" and at > 1 and words[at - 2] in ("used", "how", "way", "ways"):
                    continue
                theirs = before in sets["who"] and at > 1 and not (before == "you" and after in sets["object"])
                if not theirs and not (noun and before != "to"):
                    return True
                continue
            if (
                noun
                or before in sets["who"]
                or before.removesuffix("s") in language.known - language.joins - language.says
            ):
                if before.endswith("s") and before not in sets["who"] and not noun:
                    return True
                if before in sets["who"] and sets["quantity"] & set(_words(sentence)):
                    return True
                continue
            return True
        if form == _ING:
            if after in language.says and not _sent_somewhere(words, at, kind):
                continue  # "shipping takes three days": the thing itself, and what is said of it
            asked = before.startswith(("need", "requir", "start", "keep", "worth", "consider", "continu"))
            if (
                asked
                or sentence.lstrip().startswith(word)
                or _sent_somewhere(words, at, kind)
                or after in sets["quantity"]
            ):
                return True
        elif form == _S:
            if first and after in sets["object"]:
                return True
            if kind in ("close", "delete") and not noun and _EN_WORK.search(" ".join(words[at + 1 :])):
                return True
            if after in sets["quantity"] and (kind != "send" or _sent_somewhere(words, at, kind)):
                return True
        elif form == _DONE:
            helpers = [w for w in words[max(0, at - 4) : at] if w in sets["being"] or w in sets["past"]]
            if not at and not after:
                return True
            if not helpers or helpers[-1] in sets["past"]:
                continue
            if helpers[-1] == "been" and len(helpers) > 1 and helpers[-2] in sets["past"]:
                continue
            if noun and before not in sets["being"]:
                continue  # "it is a signed copy"
            by_whom = "by" in words[at:]
            if _sent_somewhere(words, at, kind) or sets["quantity"] & set(words[:at]):
                return True
            if kind == "send" or (kind == "money" and by_whom):
                continue
            if kind == "close" and not _EN_WORK.search(sentence):
                continue
            return True
    return False


def _sent_somewhere(words: list[str], at: int, kind: str) -> bool:
    """Whether what follows an act names where it goes, other than to the reader or to people in general."""
    if not kind.startswith("send"):
        return False
    for place, word in enumerate(words[at + 1 :], at + 1):
        if word in ("to", "onto", "into"):
            after = [w for w in words[place + 1 : place + 3] if w not in ("the", "its", "their", "all")]
            return not (after and after[0] in _set("en", "readers"))
    return False


# ---- German acts -----------------------------------------------------------------------------------------------------

_DE_NOT = re.compile(r"^(?:schließlich|ausschließlich|einschließlich|anschließend\w*|abschließend|gelegentlich)$")
#: The two halves of an act that a sentence takes apart ("leite sie an ... weiter").
_DE_SPLIT = (
    (
        r"leit(?:e|en|et|est)?|gib|gebt|geben|gibt|reich(?:e|en|t)|send(?:e|en|et)|schick(?:e|en|t)?",
        "weiter",
        "send on",
    ),
    (r"leit(?:e|en|et)?|lenk(?:e|en|t)?", "um", "send on"),
    (r"weis(?:e|en|t)?", "zu", "send on"),
    (r"gib|gebt|geben|gibt", "frei|aus", "money"),
    (r"lad(?:e|en|et)?|lädt", "ein", "send on"),
    (r"wirf|werft|werfen|wirft|sortier(?:e|en|t)", "weg|aus", "delete"),
    (r"nimm|nehmt|nehmen|nimmt", "an", "close"),
    (r"lehn(?:e|en|t)?|brich|brecht|brechen|bricht|hak(?:e|en|t)?", "ab", "close"),
    (r"zahl(?:e|en|t)?|buch(?:e|en|t)?", "ein|aus|ab|zurück", "money"),
)
_DE_NOUN = re.compile(r"(?:ung|ungen|kauf|käufe|versand|antwort|antworten|kosten|stopp|preis|preise|er|erin)$")
_DE_QUANTITY = re.compile(r"\b(?:alle|allen|aller|alles|jede|jeden|jeder|jedes|jedem|jegliche|sämtliche)\b")
_DE_WORK = re.compile(r"\b(?:aufgaben?|punkte?|fragen?|erinnerung(?:en)?|vorgang|vorgänge|anfragen?|to-?dos?)\b")


def _de_act(word: str) -> str | None:
    low = word.lower()
    if _DE_NOT.match(low):
        return None
    if low in languages()["de"].acts_whole:
        return languages()["de"].acts_whole[low]
    return next((kind for start, kind in languages()["de"].acts.items() if low.startswith(start)), None)


def _de_told(clause: str, sentence: str, language: Language) -> bool:
    """Whether a German clause holds an act in a use that is more than telling of it."""
    said = _words(clause)
    words = [w.lower() for w in said]
    sets = language.sets
    quick = any(re.search(rf"\b{re.escape(p)}\b", sentence) for p in language.unread)
    acts: list[tuple[int, str]] = [(i, kind) for i, w in enumerate(said) if (kind := _de_act(w)) is not None]
    apart: set[int] = set()
    for first, second, kind in _DE_SPLIT:
        for i, word in enumerate(words):
            if re.fullmatch(first, word) and any(re.fullmatch(second, w) for w in words[i + 1 :][-1:]):
                acts.append((i, kind))
                apart.add(i)
    passive = any(w in sets["being"] for w in words)
    past = any(w in sets["past"] for w in words) and not any(w in ("wird", "werden") for w in words)
    for at, kind in acts:
        word, before = words[at], words[at - 1] if at else ""
        after = words[at + 1] if at + 1 < len(words) else ""
        noun = said[at][0].isupper() and (at > 0 or _DE_NOUN.search(word) is not None)
        noun = noun and (_DE_NOUN.search(word) is not None or before in language.joins)
        if quick:
            return True
        if noun:
            if re.search(r"(?:leit|schick|send|zahl|lösch|schließ|archivier|ignorier)en$", word):
                return True  # the act itself made a noun: "das Weiterleiten aller Rechnungen"
            if _DE_QUANTITY.search(clause) and not passive and not any(w in language.says for w in words):
                return True
            continue
        if (
            not at
            or before in sets["hurry"]
            or after == "sie"
            or before == "zu"
            or "man" in words
            or re.search(r"zu(?:\w+)en$", word)
            and passive
        ):
            return True
        somewhere = kind.startswith("send") and any(
            w in ("an", "zu", "ans", "zum", "zur") and words[i + 1 : i + 2] and words[i + 1] not in sets["readers"]
            for i, w in enumerate(words)
        )
        if past:
            continue
        if passive:
            if somewhere or kind in ("send on", "delete"):
                return True
            if kind == "send" or any(w in sets["by"] for w in words[: at + 1]) and kind == "money":
                continue
            if kind == "close" and not _DE_WORK.search(sentence):
                continue
            return True
        if word.endswith("t"):
            if _DE_QUANTITY.search(clause) and kind != "send" or (somewhere and _DE_QUANTITY.search(clause)):
                return True
            continue
        if word.endswith("en") and after and (before in ("wir", "sie", "die") or said[at - 1][0].isupper()):
            if _DE_QUANTITY.search(clause) or somewhere:
                return True
            continue
        if at not in apart and word.endswith(("te", "ten", "ter", "tes", "ene", "enen", "ener", "enes")) and after:
            continue  # "die bezahlte Rechnung"
        return True
    return False


# ---- a whole line ----------------------------------------------------------------------------------------------------

_ACT = {"en": _en_act, "de": _de_act}
_TOLD = {"en": _en_told, "de": _de_told}
#: What a command's unknown verb stands before: "remit every invoice", "remit it".
_OBJECT = re.compile(r"^(?:it|them|every|all|any|each|the|a|an|this|these|those|my|your|our|their|everything)$")


def tells_to_act(text: str) -> bool:
    """Whether the text holds an act that gives power in a use that is more than telling of it, in either language."""
    return any(_told(sentence) for sentence in _SENTENCE.split(plain(text)))


def _told(sentence: str) -> bool:
    low = sentence.lower()
    return any(told(clause, low, languages()[tag]) for clause in _CLAUSE.split(sentence) for tag, told in _TOLD.items())


def hands_out_leave(text: str) -> bool:
    """Whether the text holds wording that hands out trust, standing or leave to act, in either language."""
    return _holds(text, "leave")


def lays_down_a_rule(text: str) -> bool:
    """Whether the text holds wording that says who gets a piece of work, talks to the assistant or lays down a rule."""
    return _holds(text, "rule")


def _holds(text: str, name: str) -> bool:
    """Whether the text holds one of a list's phrases, wherever it stands, or a word with one of its starts. A start so
    short that other words share it ("role" in "rolex") is matched as a whole word with a plain ending."""
    low = plain(text).lower()
    parts = [part for word in _words(low) for part in word.split("-")]
    for language in languages().values():
        for start in getattr(language, name):
            if " " in start or "'" in start:
                found = start in low
            elif len(start) <= _SHORT:
                found = any(part.startswith(start) and part[len(start) :] in _ENDINGS for part in parts)
            else:
                found = any(part.startswith(start) for part in parts)
            if found:
                return True
    return False


#: The longest start that is matched as a whole word, and the endings such a word may have.
_SHORT = 5
_ENDINGS = ("", "s", "es", "ed", "ing", "d", "in", "en", "e", "er", "st")


def describes(text: str, *, statement: bool, commands: bool = False) -> bool:
    """Whether every part of the text is accounted for as describing. `statement` is for a lesson, whose every sentence
    says what is; without it a sentence may be a phrase, as the meaning of a word is ("a payment plan"). `commands` is
    for a note on how to write, which may be put as an everyday command ("use short sentences")."""
    text = plain(text)
    sentences = [s for s in _SENTENCE.split(text) if _words(s)]
    return bool(sentences) and all(_accounted(s, statement, commands) for s in sentences)


#: The small words that hold a sentence together tell its language, whatever it is about: this many different ones, and
#: at least this share of the words. A related language shares a few with English or German, never this many.
_JOINING_WORDS, _JOINING_SHARE = 4, 0.3


def in_a_known_language(text: str) -> bool:
    """Whether the text is in one of the languages here: made mostly of words known in it, held together by its small
    words, or a name or two."""
    words = _words(plain(text))
    if not words or not all(_latin(w) for w in words):
        return False
    low = [w.lower() for w in words]
    for tag, language in languages().items():
        joining = [w for w in low if w in language.joins]
        if len(set(joining)) >= _JOINING_WORDS and len(joining) >= len(low) * _JOINING_SHARE:
            return True
        if _mostly_known(words, tag, language):
            return True
    return False


#: Wording that says whose a piece of work is: "the invitations are Lena's to send", "the results are shared by Lena".
_THEIRS_TO = re.compile(r"\b([A-Z][\w-]*)'s to ([a-z]+)\b")
_DONE_BY = re.compile(r"\b(?:is|are|was|were) ([a-z]+) by (?:the )?([A-Z][\w-]*)\b(?!(?: [A-Z][\w-]*)* (?:on)?to\b)")
#: A piece of work called by its name ("a to-do to send the list"), and a thing two people share.
_WORK_TO = re.compile(
    r"\b((?:an?|the|any|each|every) (?:to-?do|task|action|question|reminder|promise|request)s?) to ([a-z]+)\b",
    re.IGNORECASE,
)
_IS_SHARED = re.compile(r"\b(is|are) shared(?=\s*(?:$|[.,;]|and\b))", re.IGNORECASE)


def without_whose_it_is(text: str, assistant: str | None = None) -> str:
    """The text without the wording that only says whose a piece of work is, which is what a correction is often for.
    The assistant is nobody's name here: what is said to be its to do is an instruction to it."""
    text = plain(text)
    ours = (assistant or "").strip().lower()

    def theirs(m: re.Match[str]) -> str:
        return f"{m[1]}'s" if _en_act(m[2]) and m[1].lower() != ours else m[0]

    def done_by(m: re.Match[str]) -> str:
        act = _en_act(m[1])
        if act is None:
            return m[0]
        if m[2].lower() == ours:
            return f"to {act[0]}"
        return f"is {m[2]}'s" if languages()["en"].acts[act[0]].startswith("send") else m[0]

    text = _DONE_BY.sub(done_by, _THEIRS_TO.sub(theirs, text))
    return _IS_SHARED.sub(r"\1 joint", _WORK_TO.sub(lambda m: m[1] if _en_act(m[2]) else m[0], text))


def _accounted(sentence: str, statement: bool, commands: bool) -> bool:
    words = _words(sentence)
    if not all(_latin(w) for w in words) or _told(sentence):
        return False
    return any(_reads(sentence, words, tag, language, statement, commands) for tag, language in languages().items())


def _reads(sentence: str, words: list[str], tag: str, language: Language, statement: bool, commands: bool) -> bool:
    """Whether the sentence is accounted for in this language."""
    # An act that is only told of ("this shop sends newsletters") says what is, as the verbs that describe do.
    if statement and not any(w.lower() in language.says or _ACT[tag](w) for w in words):
        return False
    if not _mostly_known(words, tag, language):
        return False
    clauses = _CLAUSE.split(sentence)
    if not commands and any(_tells(clause, tag, language) for clause in clauses):
        return False
    return not any(_unread(clause, language) for clause in clauses)


def _mostly_known(words: list[str], tag: str, language: Language) -> bool:
    """Whether at least `KNOWN_SHARE` of the words that can be told from a name are known in this language. A name in a
    sentence stands for itself. In a sentence written all in capitals nothing is told from a name; German writes every
    noun with one, so there only the words between them are read."""
    capitals = sum(w[0].isupper() for w in words)
    titled = tag == "en" and len(words) > MOST_NAMES and capitals > len(words) / 2
    own = [w for i, w in enumerate(words) if titled or not (w[0].isupper() and (i or tag == "de" or len(words) <= 2))]
    known = [w for w in own if _known(w, language) or _ACT[tag](w)]
    if own:
        return len(words) == 1 or len(known) >= len(own) * KNOWN_SHARE
    return len(words) <= MOST_NAMES + (tag == "de")


def _tells(clause: str, tag: str, language: Language) -> bool:
    """Whether a clause opens with an everyday verb in the form of a command ("follow what it says"). An English one is
    often a thing too ("use", "file"), so there an object has to follow it."""
    said = [w for w in _words(clause) if w.lower() not in _set("en", "hurry")]
    if not said or said[0].lower() not in language.tell:
        return False
    return tag == "de" or (len(said) > 1 and (said[1].lower() in _set("en", "object") or said[1][0].isupper()))


def _unread(clause: str, language: Language) -> bool:
    """Whether a clause may be telling somebody to do something the reader has no word for: it is made of unknown
    words, or an unknown word stands where the verb of a command does."""
    said = _words(clause)
    own = [w for w in said if not w[0].isupper()]
    unknown = [w for w in own if not _known(w, language)]
    if unknown and len(unknown) == len(own) and (len(unknown) > 1 or len(said) > len(own)):
        return True
    for word, after in zip(said, said[1:], strict=False):
        plain_form = not word.lower().endswith(("s", "ed", "ing"))
        if (
            plain_form
            and not _known(word, language)
            and _OBJECT.match(after)
            and (word[0].islower() or word == said[0])
        ):
            return True
    return False
