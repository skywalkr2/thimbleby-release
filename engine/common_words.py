"""The words everybody knows, which no message teaches (design 6.22). A plain function with no AI: it says only what a
list or a plain reading of the meaning proves, and when it isn't sure the word is kept.

- **A name everybody knows** (a big shop, a public service, a parcel carrier) teaches nothing, unless what is said of it
  is the person's own: it names somebody, a side or a project on file, or says "your".
- **An everyday abbreviation, or a name that is an everyday word too,** teaches nothing when its meaning is the ordinary
  one or nobody said what it is. With any other meaning it is the person's own word and stays.
- **A word said back as its own meaning,** once what happened one time is cut off it, teaches nothing either.

`without` leaves such a step out of an answer before the checks, the way the questions about words are held to what was
asked (`new_terms.limit_questions`): it costs no second call and leaves no line, and a question about the same word goes
with it. The person's own words, a correction and a weekly slot are never judged here. The lists are in
`engine/defaults/known_terms.yaml`; `language.known_terms_shipped` off turns them off, and leaves only the last rule.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from functools import cache
from typing import Any, NamedTuple

from engine import knowledge, learning_effects, plain_wording, sides
from engine.new_terms import KNOWN_TERMS_FILE, ordinary_words
from engine.yaml_load import load_yaml

_TOKEN = re.compile(r"[^\W_]+")
#: The groups of names that are unmistakable, whatever is said of them.
_NAMES = ("everyone_knows", "services", "carriers")
_PLACES = ("places", "countries")
_THE_PERSON = re.compile(r"\bthe\s+(?:user|person)(?:'s)?\b", re.IGNORECASE)
_ADDRESS = re.compile(r"\w\.com\b", re.IGNORECASE)
_NEW = re.compile(r'"\$new:(\d+)"')


class _Known(NamedTuple):
    names: frozenset[str]
    usual: Mapping[str, tuple[tuple[str, ...], ...]]
    around: frozenset[str]
    joins: frozenset[str]
    places: frozenset[str]
    place_kinds: tuple[tuple[str, ...], ...]


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall(plain_wording.plain(text).lower().replace("'", ""))


@cache
def _lists() -> dict[str, Any]:
    return load_yaml(KNOWN_TERMS_FILE.read_text(encoding="utf-8")) or {}


def key(term: str) -> str:
    """A name as the lists hold it: lowercased, without marks, and without what a company's name may open or end
    with."""
    words = _tokens(term)
    beside = _lists()["around_a_name"]
    while len(words) > 1 and words[0] == "the":
        words.pop(0)
    while len(words) > 1 and words[-1] in beside:
        words.pop()
    if len(words) > 1 and all(len(w) == 1 for w in words) and "&" not in term:
        words = ["".join(words)]  # "N.Y." is "NY"
    return " ".join(words)


def _written(term: str) -> set[str]:
    """A name by its key, and with the end of its address where it is written with one: an everyday word with ".com"
    behind it is a name."""
    name = key(term)
    return {name, f"{name} com"} if _ADDRESS.search(term) else {name}


@cache
def _known() -> _Known:
    data = _lists()
    usual = {
        str(term).lower(): tuple(tuple(w for w in _tokens(str(m)) if w != "and") for m in meanings)
        for term, meanings in (data.get("usual_meanings") or {}).items()
    }
    names = {n for group in _NAMES for written in data.get(group) or () for n in _written(str(written))}
    return _Known(
        # A name that is an everyday word too is only what its meaning says.
        frozenset(names - set(usual) - ordinary_words()),
        usual,
        frozenset(str(w).lower() for w in data.get("around_a_meaning") or ()),
        frozenset(str(w).lower() for w in data.get("joins_a_meaning") or ()),
        frozenset(str(w).lower() for group in _PLACES for w in data.get(group) or ()),
        tuple(tuple(_tokens(str(w))) for w in data.get("place_kinds") or ()),
    )


def _only_says(meaning: str, phrases: Iterable[tuple[str, ...]]) -> bool:
    """Whether a meaning opens with one of the phrases and goes on only behind a mark or a joining word: "the state of
    New York" and "New York, in the north" say New York; "New York Deli" doesn't."""
    around, joins = _known().around, _known().joins
    said = plain_wording.plain(meaning).lower().replace("'", "")
    found = [(m.group(0), m.start(), m.end()) for m in _TOKEN.finditer(said) if m.group(0) != "and"]
    words = [w for w, _, _ in found]

    def ends(at: int) -> bool:
        while at < len(words):
            between = said[found[at - 1][2] : found[at][1]]
            if words[at] in joins or re.search(r"[^\s\w&/-]|\band\b", between):
                return True
            if words[at] not in around:
                return False
            at += 1
        return True

    for start in range(len(words)):
        if any(tuple(words[start : start + len(p)]) == p and ends(start + len(p)) for p in phrases if p):
            return True
        if words[start] not in around and words[start] not in joins:
            return False
    return False


def _names_on_file(view: Any, cfg: Any) -> set[str]:
    """What the people, the sides and the projects on file are called, and the person's organizations of their own."""
    found = set(knowledge.names_of_people(view))
    found |= {str(p.data.get("name") or "") for p in view.shared_list("project")}
    found |= {str(a) for p in view.shared_list("project") for a in p.data.get("aliases") or []}
    return {" ".join(name.split()) for name in found if name.strip()}


def says_their_own(view: Any, cfg: Any, term: str, meaning: str) -> bool:
    """Whether what is said of a word is the person's own: it says "your", or names somebody, a side or a project on
    file. A name of one word counts only as it is written, and never when it is an everyday word. A "your" that is
    part of the word's usual meaning says nothing of them."""
    usual = {w for phrase in _known().usual.get(key(term), ()) for w in phrase}
    if plain_wording.says_own([w for w in _tokens(meaning) if w not in usual]) or (
        "user" not in usual and _THE_PERSON.search(meaning)
    ):
        return True
    said, low = plain_wording.plain(meaning), plain_wording.plain(meaning).lower()
    for name in _names_on_file(view, cfg):
        if key(name) == key(term):
            continue
        one = " " not in name
        if one and (name.lower() in ordinary_words() or not name[:1].isupper()):
            continue
        if re.search(rf"(?<!\w){re.escape(name if one else name.lower())}(?!\w)", said if one else low):
            return True
    return False


def everyone_knows(view: Any, cfg: Any, term: str, meaning: str, unknown: bool = False) -> bool:
    """Whether what a message says of this word is what everybody knows already, so there is nothing to learn from it.
    `unknown` says that nobody has said what it means."""
    if not cfg.language.known_terms_shipped:
        return False
    known, name = _known(), key(term)
    says_nothing = unknown or _tokens(meaning) == _tokens(term)
    if (phrases := known.usual.get(name) or known.usual.get(name.replace(" ", ""))) is not None:
        ordinary = says_nothing or _only_says(meaning, phrases)
    elif _written(term) & known.names:
        ordinary = True
    elif name and set(name.split()) <= known.places:
        ordinary = says_nothing or _only_says(meaning, known.place_kinds)
    else:
        return False
    return ordinary and not says_their_own(view, cfg, term, meaning)


def teaches_nothing(view: Any, cfg: Any, data: Mapping[str, Any]) -> bool:
    """Whether a glossary entry from a message says nothing worth keeping: what everybody knows, or only what happened
    once. Judged on the meaning as it would be kept."""
    if data.get("routine"):
        return False
    term, meaning = str(data.get("term") or ""), str(data.get("meaning") or "")
    reads = {"assistant": cfg.workspace.assistant_name, "postal": knowledge.postal_patterns(cfg)}
    unknown = data.get("confidence") == "unknown"
    if not unknown:
        if learning_effects.only_what_happened(data):
            return True
        meaning = learning_effects.what_it_is(data, **reads) or meaning
    return everyone_knows(view, cfg, term, meaning, unknown)


def without(changeset: Any, view: Any, cfg: Any, standing: Any) -> Any:
    """The changeset without each step that adds a word from a message that teaches nothing, and without a question
    about that word. `standing` gives who a step comes from. A step another one names is kept. When nothing is left,
    the summary says so."""
    adds = [i for i, op in enumerate(changeset.ops) if getattr(op, "op", "") == "glossary.add"]
    if not adds:
        return changeset
    gone: dict[int, str] = {}
    for i in adds:
        op = changeset.ops[i]
        who = standing(op)
        if who.origin != "input" or who.person or who.corrected:
            continue
        if teaches_nothing(view, cfg, op.model_dump(mode="json")):
            gone[i] = key(op.term)
    words = set(gone.values())
    asks = {
        i
        for i, op in enumerate(changeset.ops)
        if getattr(op, "op", "") == "question.add" and op.term and key(op.term) in words
    }
    out, dumped = gone.keys() | asks, [op.model_dump_json() for op in changeset.ops]
    while named := {i for i in out for n, text in enumerate(dumped) if n not in out and f'"$new:{i}"' in text}:
        out -= named
    if not out:
        return changeset
    place = {old: new for new, old in enumerate(i for i in range(len(changeset.ops)) if i not in out)}
    ops = [
        type(op).model_validate_json(_NEW.sub(lambda m: f'"$new:{place.get(int(m[1]), m[1])}"', dumped[i]))
        if "$new:" in dumped[i]
        else op
        for i, op in enumerate(changeset.ops)
        if i not in out
    ]
    left: dict[str, Any] = {
        "ops": ops,
        "by_kind": [s.model_copy(update={"op": place[s.op]}) for s in changeset.by_kind if s.op in place],
    }
    if not ops:
        left["summary"] = sides.word(cfg, "read.only_known_words")
    return changeset.model_copy(update=left)
