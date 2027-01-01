"""Searching the workspace's own knowledge (design 6.22): plain, deterministic functions over the store and the saved
texts of past inputs.

A run asks for a search with a request (words, ids, a project, the kinds to look in); the engine answers it with
`search` and puts the rendered results in front of the run again. The same functions back the check that a question or
a report is not about something the workspace already answers (`known_answer`).

Ranking is by overlap with the words and the ids. Words are letters and digits of any script, compared through
`engine/fold.py`; the language's plainest words ("the", "what") are left out, and a word shared by many entries counts
for less than a rare one. Only active knowledge is searched. A fact that a later fact replaced is included and marked
with what replaced it, and every to-do, question and calendar entry says its state.

Every caller says which sides it may look on (`sides`): the ones its work is about, or None for every side on purpose.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from typing import Any

from engine import document_author, fold, proposals, provenance, question_sent, side_words
from engine.ai.router import LEVELS
from engine.knowledge import KINDS as KNOWLEDGE_KINDS
from engine.language_words import language_words, shipped
from engine.local_day import day_of, zone_of
from engine.origin import from_outside, name_from_outside
from engine.storage import Store
from engine.untrusted import neutralize
from engine.workspace import Workspace

#: The kinds of place a search can look in, in the order results are listed.
KINDS: tuple[str, ...] = ("facts", "inputs", "records", "knowledge")

#: The ops that ask a person or a maintainer for something, and so are checked against what the workspace already
#: knows, with the subject of each. An op that looks something up outside the workspace is added here when it exists.
ASKING_OPS: dict[str, Callable[[Any], str]] = {
    "question.add": lambda op: op.title,
    "report.draft": lambda op: op.title,
}

#: The record kinds the "records" place covers.
RECORD_KINDS: tuple[str, ...] = ("action", "question", "event", "note", "project")

#: The fewest characters a word of a search has.
SHORTEST = 2
#: The fewest a word has when a question is checked against what is already known (`known_answer`), which can refuse
#: the question: short words agree by chance. A script written without spaces is compared in pairs of letters.
MIN_WORD = 4
#: The most past inputs read for one search, newest first.
MAX_INPUTS = 500
#: The longest passage of a past input shown in a result, in characters.
PASSAGE_CHARS = 400
#: The longest text of any other result shown, in characters.
TEXT_CHARS = 300
#: The most separate pieces of one text a result shows, when the words that matched stand far apart.
PIECES = 3
#: How much of a text's beginning is shown before a piece from further on, in characters: it says what the item is.
HEAD_CHARS = 90

_ID = re.compile(r"[A-Za-z]+-[0-9]+")


@dataclass(frozen=True)
class Query:
    """What a run asked to find."""

    words: str = ""
    ids: tuple[str, ...] = ()
    project: str | None = None
    kinds: tuple[str, ...] = KINDS
    projects: tuple[str, ...] = ()  # more than one project: material of any of them, and of none


@dataclass(frozen=True)
class Hit:
    """One result: what it is, its text, and how well it matched."""

    kind: str  # the place it was found: facts, inputs, records or knowledge
    record_kind: str
    id: str
    text: str
    score: float
    coverage: float  # the share of the query's weight the text holds, 0 to 1
    matched: int  # how many distinct words of the query it holds
    project: str | None = None
    untrusted: bool = False  # it came from an outside input
    replaced_by: str | None = None  # for a fact a later one replaced, the newest fact that replaced it
    replaced_text: str | None = None
    discarded: str | None = None  # for an input whose proposal the person discarded: what was discarded, and the day
    state: str | None = None  # for a to-do, a question or a calendar entry, how it stands, with its owner and its day


@dataclass(frozen=True)
class FoundWords:
    """What a search showed a run beside its request: the words, the saved input they are from when they are one's, and
    whether they came from outside."""

    words: str
    source: str | None
    outside: bool


def shown_words(hits: Iterable[Hit]) -> tuple[FoundWords, ...]:
    return tuple(FoundWords(h.text, h.id if h.record_kind == "source" else None, h.untrusted) for h in hits)


class Found(list[Hit]):
    """The results of a search, best first, with what the reader must know to trust that there is nothing else."""

    def __init__(self, hits: Iterable[Hit] = (), *, unsearched: int = 0, no_words: bool = False):
        super().__init__(hits)
        #: How many older past inputs, among those the search may look in, were not looked through.
        self.unsearched = unsearched
        #: Whether the request held no word to search by, only the language's plainest ones, and no id.
        self.no_words = no_words

    def caveats(self, shown: bool | None = None) -> list[str]:
        """What to say with the results, or instead of "nothing matches": each a sentence. `shown` is whether any result
        is given with them, when that differs from whether the search found any."""
        said = []
        if self.no_words:
            said.append("Nothing was searched: the words asked for are only everyday ones. Use a name or a topic.")
        if self.unsearched:
            older = f"{self.unsearched} older message{'s were' if self.unsearched != 1 else ' was'} not"
            # What was found may settle the question by itself; whether it does is for the reader to judge.
            answered = (
                "When what was found answers the question, don't mention this. When it doesn't, say"
                if (bool(self) if shown is None else shown)
                else "Say"
            )
            said.append(
                f"Not everything was searched: the newest {MAX_INPUTS} messages and notes were looked through, and "
                f"{older}. {answered} in plain words that older messages weren't looked through, never that there is "
                "nothing."
            )
        return said


@dataclass
class _Doc:
    kind: str
    record_kind: str
    id: str
    text: str  # what is matched
    shown: str  # what a result shows, whole: it is cut around what matched when it is shown
    project: str | None
    untrusted: bool
    level: str
    replaced_by: str | None = None
    replaced_text: str | None = None
    discarded: str | None = None
    words: set[str] = field(default_factory=set)
    stored: Any = None


def query_from(value: Any) -> Query | None:
    """A search request from an answer's `search` value: an object with words, ids, a project and kinds, or just the
    words as text. Unknown kinds are dropped and none given means every kind. None when the value is no request."""
    if isinstance(value, str):
        return Query(words=value)
    if not isinstance(value, dict):
        return None
    words = value.get("words", "")
    if isinstance(words, list):
        words = " ".join(str(w) for w in words)
    ids = value.get("ids") or []
    ids = [ids] if isinstance(ids, str) else ids
    kinds = value.get("kinds") or []
    kinds = [kinds] if isinstance(kinds, str) else kinds
    project = value.get("project")
    chosen = tuple(k for k in KINDS if k in [str(x).lower() for x in kinds]) or KINDS
    return Query(
        words=str(words).strip(),
        ids=tuple(str(i).strip() for i in ids if str(i).strip()),
        project=str(project).strip() if project else None,
        kinds=chosen,
    )


def terms_of(text: str, cfg: Any = None) -> dict[str, frozenset[str]]:
    """The words of a text that are searched for, each with the forms that match it: those of two characters or more,
    in any script, without the language's plainest words. Two forms of one word count once."""
    language = getattr(cfg, "language", None)

    def listed(name: str) -> Any:
        return language_words(language, name) if language is not None else shipped(name)

    plain = [*listed("quote_skip_words"), *listed("asking_words"), *(listed("limiting_words").get("no") or [])]
    skip = fold.words(" ".join(str(w) for w in plain), SHORTEST)
    return {word: forms for word, forms in fold.terms(text, SHORTEST).items() if not forms & skip}


def words_of(text: str) -> set[str]:
    """The words a question is compared with what is known by: `MIN_WORD` characters or more, in any script."""
    return {w for w in fold.words(text, joined=False) if len(w) >= MIN_WORD or (len(w) > 1 and fold.unspaced(w))}


def _fold(word: str) -> str:
    """A word with its plural folded ("proofs" to "proof", "copies" to "copy") and, on a word of at least six letters,
    a trailing "ing" or "ed" taken off with a doubled final consonant undone ("shipping" and "shipped" to "ship")."""
    if len(word) >= 6:
        for ending in ("ing", "ed"):
            if word.endswith(ending) and len(word) - len(ending) >= MIN_WORD:
                stem = word[: -len(ending)]
                if stem[-1] == stem[-2] and stem[-1] not in "aeiouslz" and len(stem) - 1 >= MIN_WORD:
                    stem = stem[:-1]
                return stem
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("s") and not word.endswith(("ss", "us", "is")) and len(word) > 4:
        return word[:-1]
    return word


def folded_words_of(text: str, leave_out: Iterable[str] = ()) -> set[str]:
    """The words of a text with each folded to its plain form, leaving out the given words (compared before folding)."""
    skip = {w.lower() for phrase in leave_out for w in phrase.split()}
    return {_fold(w) for w in words_of(text) if w not in skip}


def _cut(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def around(text: str, terms: Iterable[frozenset[str]], limit: int) -> str:
    """A text cut to about `limit` characters around the words that matched (each the forms of one word): the shortest
    set of pieces, at most `PIECES`, that shows as many of those words as can be shown, after the beginning of the
    text, which says what it is. A text that fits is whole; one with no matching word in it is cut at its end."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    of_form = {form: n for n, forms in enumerate(terms) for form in forms}
    spans = [(start, end, of_form[form]) for start, end, form in fold.places(text, frozenset(of_form))]
    spans.sort()
    if not spans or {n for _, end, n in spans if end < limit} == {n for _, _, n in spans}:
        return _cut(text, limit)
    head = _cut(text, HEAD_CHARS)
    room = limit - len(head)
    best: list[tuple[int, int]] = []
    shown = 0
    everything = len({n for _, _, n in spans})
    for pieces in range(1, PIECES + 1):
        chosen, seen = _pieces(spans, pieces, room // pieces)
        if len(seen) > shown:
            best, shown = chosen, len(seen)
        if shown == everything:
            break
    size = room // len(best)
    out = head.removesuffix("…")
    reached = len(out)
    for first, last in sorted(best):
        spare = max(size - (last - first), 0)
        start = max(first - spare // 3, 0)
        end = min(start + max(size, last - first), len(text))
        if start > 0 and start > reached:
            start = min(text.find(" ", start) + 1 or start, first)
        if end < len(text):
            end = max(text.rfind(" ", start, end), last)
        if start <= reached:
            out += text[reached:end] if end > reached else ""
        else:
            out = out.rstrip() + " … " + text[start:end]
        reached = max(reached, end)
    return out.rstrip() + ("…" if reached < len(text) else "")


def _pieces(spans: list[tuple[int, int, int]], count: int, size: int) -> tuple[list[tuple[int, int]], set[int]]:
    """Up to `count` stretches of at most `size` characters, each the one that holds the most words not shown yet."""
    seen: set[int] = set()
    chosen: list[tuple[int, int]] = []
    for _ in range(count):
        held: dict[int, int] = {}
        left = most = 0
        found: tuple[int, int] | None = None
        for right, (_start, end, word) in enumerate(spans):
            held[word] = held.get(word, 0) + 1
            while left < right and end - spans[left][0] > size:
                gone = spans[left][2]
                held[gone] -= 1
                if not held[gone]:
                    del held[gone]
                left += 1
            fresh = len(held.keys() - seen)
            if fresh > most:
                most, found = fresh, (left, right)
        if found is None:
            break
        first, last = found
        seen |= {word for _, _, word in spans[first : last + 1]}
        chosen.append((spans[first][0], spans[last][1]))
    return chosen, seen


def _allowed(level: str, ceiling: str) -> bool:
    return level not in LEVELS or ceiling not in LEVELS or LEVELS.index(level) <= LEVELS.index(ceiling)


def _kind_level(store: Store, kind: str) -> str:
    return getattr(store.plugins.records.get(kind), "data_level", "internal")


def _highest(*levels: str) -> str:
    known = [lv for lv in levels if lv in LEVELS]
    return max(known, key=LEVELS.index) if known else "internal"


def _fact_docs(store: Store, view: Any) -> list[_Doc]:
    facts = view.list("fact")
    newer = {f.data["supersedes"]: f for f in facts if f.data.get("supersedes")}
    docs = []
    for fact in facts:
        source = view.get("source", fact.data["source"]) if fact.data.get("source") else None
        level = _highest(_kind_level(store, "fact"), source.data.get("sensitivity", "") if source else "")
        replacement, seen = newer.get(fact.id), {fact.id}
        while replacement is not None and replacement.id in newer and replacement.id not in seen:
            seen.add(replacement.id)
            replacement = newer[replacement.id]
        docs.append(
            _Doc(
                "facts",
                "fact",
                fact.id,
                fact.data["text"],
                fact.data["text"],
                fact.data.get("project"),
                from_outside(view, fact),
                level,
                replacement.id if replacement is not None else None,
                _cut(replacement.data["text"], TEXT_CHARS) if replacement is not None else None,
                stored=fact,
            )
        )
    return docs


def _knowledge_text(kind: str, data: dict[str, Any]) -> str:
    if kind == "rule":
        return f"{data['name']}: {data.get('text', '')}"
    if kind == "glossary_entry":
        return f"{data['term']}: {data['meaning']}"
    if kind == "routing_entry":
        return f"{data['topic']}: {data['text']}"
    if kind == "style_note":
        return f"{data['audience']}: {data['observation']}"
    return f"{data['text']} {data.get('guard') or ''}".strip()


def _knowledge_docs(store: Store, view: Any) -> list[_Doc]:
    docs = []
    for kind in ("rule", *KNOWLEDGE_KINDS):
        for entry in view.list(kind):
            if entry.data.get("status") != "active":
                continue
            text = _knowledge_text(kind, entry.data)
            scope = entry.data.get("applies_to") or {}
            project = scope["projects"][0] if scope.get("scope") == "projects" and scope.get("projects") else None
            docs.append(
                _Doc(
                    "knowledge",
                    kind,
                    entry.id,
                    text,
                    text,
                    project,
                    entry.data.get("trust") == "untrusted",
                    _kind_level(store, kind),
                    stored=entry,
                )
            )
    return docs


def _record_text(kind: str, data: dict[str, Any]) -> str:
    if kind == "action":
        return f"{data['text']} {data.get('notes') or ''}".strip()
    if kind == "question":
        return " ".join(part for part in (data["title"], data.get("text"), data.get("answer")) if part)
    if kind == "event":
        return f"{data['title']} {data['start']}"
    if kind == "project":
        return f"{data['name']} {data.get('summary') or ''}".strip()
    return data["text"]


def _record_docs(store: Store, view: Any) -> list[_Doc]:
    docs = []
    for kind in RECORD_KINDS:
        level = _kind_level(store, kind)
        for record in view.list(kind):
            data = record.data
            text = _record_text(kind, data)
            project = record.id if kind == "project" else data.get("project")
            if project is None and data.get("projects"):
                project = data["projects"][0]
            # A project's name read from outside mail is outside content, so a result that shows it says so.
            # So does a question about whose words a document holds: it quotes the document's own fields.
            outside = (
                from_outside(view, record)
                or (kind == "project" and name_from_outside(view, record))
                or (kind == "question" and document_author.is_about_author(data))
            )
            docs.append(_Doc("records", kind, record.id, text, text, project, outside, level, stored=record))
    return docs


def _passages(text: str) -> list[str]:
    parts = [" ".join(p.split()) for p in re.split(r"\n\s*\n", text)]
    return [p for p in parts if p]


def _input_docs(
    ws: Workspace,
    store: Store,
    view: Any,
    exclude: Iterable[str],
    may: Callable[[_Doc], bool],
) -> tuple[list[_Doc], int]:
    """The passages of the newest past inputs the search may look in, and how many older ones were left unread. Which
    inputs those are is settled first (`may`), so one side's mail never uses up another's share."""
    skip = set(exclude)
    kept: list[_Doc] = []
    for source in sorted((s for s in view.list("source") if s.id not in skip), key=lambda s: s.data["received_at"]):
        projects = source.data.get("projects") or []
        level = _highest(source.data.get("sensitivity", "internal"))
        outside = source.data["trust"] != "trusted"
        project = projects[0] if projects else None
        doc = _Doc("inputs", "source", source.id, "", "", project, outside, level, stored=source)
        if may(doc):
            kept.append(doc)
    discards = proposals.discarded_inputs(view)
    docs = []
    for doc in kept[-MAX_INPUTS:]:
        path = ws.sources_dir / f"{doc.stored.data['content_hash']}.txt"
        if not path.exists():
            continue
        if doc.id in discards:
            kind, day = discards[doc.id]
            on = day_of(day, zone_of(_cfg_of(store))).isoformat()
            doc.discarded = f"{proposals.DISCARDED_WORDS[kind]} turned down on {on}"
        for passage in _passages(path.read_text(encoding="utf-8")):
            docs.append(replace(doc, text=f"{doc.stored.data['title']} {passage}", shown=passage))
    return docs, max(len(kept) - MAX_INPUTS, 0)


def _cfg_of(store: Store) -> Any:
    return getattr(getattr(store, "plugins", None), "cfg", None)


def _weights(docs: list[_Doc], wanted: dict[str, frozenset[str]]) -> dict[str, float]:
    """How much each wanted word counts: less the more of the entries hold it."""
    held = {word: sum(1 for doc in docs if not forms.isdisjoint(doc.words)) for word, forms in wanted.items()}
    return {word: math.log(1 + (len(docs) + 1) / (count + 1)) for word, count in held.items()}


def _rank(
    docs: list[_Doc],
    ids: Iterable[str],
    wanted: dict[str, frozenset[str]],
    words: Callable[[str], set[str]],
) -> list[tuple[Hit, _Doc]]:
    """The docs that hold some of the wanted words (each with the forms that match it) or ids, best first, each with
    its whole text. `words` reads the words of a doc."""
    ids = {i.lower() for i in ids}
    for doc in docs:
        doc.words = words(doc.text)
    weight = _weights(docs, wanted)
    total = sum(weight.values())
    hits = []
    for doc in docs:
        common = [word for word, forms in wanted.items() if not forms.isdisjoint(doc.words)]
        found = sum(weight[w] for w in common)
        bonus = 0.0
        if ids:
            lowered = doc.text.lower()
            if doc.id.lower() in ids:
                bonus += 1000.0
            bonus += sum(
                100.0
                for i in ids
                if i != doc.id.lower() and re.search(rf"(?<![a-z0-9-]){re.escape(i)}(?![a-z0-9])", lowered)
            )
        if not found and not bonus:
            continue
        hit = Hit(
            doc.kind,
            doc.record_kind,
            doc.id,
            doc.shown,
            found + bonus,
            found / total if total else 0.0,
            len(common),
            doc.project,
            doc.untrusted,
            doc.replaced_by,
            doc.replaced_text,
            doc.discarded,
        )
        hits.append((hit, doc))
    order = {kind: n for n, kind in enumerate(KINDS)}
    hits.sort(key=lambda h: (-h[0].score, order[h[0].kind], h[0].id))
    return hits


def _may_show(store: Store, sides: frozenset[str] | None, ceiling: str) -> Callable[[_Doc], bool]:
    """A test for the docs a search may return: on the sides it may look on, and at or under its data level. One test
    is made for one search and remembers each project's side, so a long list costs one look at each project.

    A search on named sides keeps the records, facts and inputs on those sides, and general knowledge (written for no
    project, or made to reach every side); a record whose side isn't established yet is left out, since sitting on no
    side never makes it available to a side. An empty set (work whose side could not be told) keeps only what sits on
    no side, and general knowledge. None is every side: private oversight, and a workspace with one side.

    A level is counted the way a packet counts it: an item's own, its source's and its sides', and for a lesson its
    evidence. An input counts with the level of the side it is on too, so mail of a private side is never taken for
    less than that because the message itself was given no level."""
    cfg = _cfg_of(store)
    view = store.read()
    apart = sides is not None and cfg is not None and provenance.has_sides(view, cfg)
    scope = provenance.Scope(store, cfg, sides or frozenset(), unplaced=not sides) if apart else None
    capped = cfg is not None and ceiling in LEVELS and LEVELS.index(ceiling) < len(LEVELS) - 1
    sides_of = provenance.sides_reader(view, cfg) if apart or capped else None
    seen: dict[tuple[str, str], bool] = {}

    def look(doc: _Doc) -> bool:
        if not _allowed(doc.level, ceiling):
            return False
        if sides_of is None:
            return True
        if doc.kind == "knowledge":
            if scope is not None and scope.hides_knowledge(doc.stored):
                return False
            return not capped or _allowed(provenance.level_of_knowledge(store, cfg, doc.stored), ceiling)
        theirs = sides_of(doc.record_kind, doc.stored)
        if apart and not ((bool(sides) and theirs <= sides) if theirs else not sides):
            return False
        if not capped:
            return True
        if doc.kind == "inputs":
            return _allowed(_highest(doc.level, *(provenance.side_level(cfg, s) for s in theirs or ())), ceiling)
        return _allowed(provenance.level_of_record(store, cfg, doc.record_kind, doc.stored, theirs), ceiling)

    def may(doc: _Doc) -> bool:
        key = (doc.record_kind, doc.id)
        if key not in seen:
            seen[key] = look(doc)
        return seen[key]

    return may


#: What a fact says when a later one replaced it that this search may not show.
OUT_OF_DATE = "no longer current: something newer replaced it, which this work may not see"


def _docs(
    ws: Workspace | None,
    store: Store,
    kinds: Iterable[str],
    level: str,
    exclude: Iterable[str],
    sides: frozenset[str] | None,
    projects: frozenset[str] = frozenset(),
) -> tuple[list[_Doc], int]:
    """Everything the search may look at, and how many past inputs it left unread. With `projects`, only material of
    one of them, or of none."""
    view = store.read()
    shows = _may_show(store, sides, level)

    def may(doc: _Doc) -> bool:
        return (not projects or doc.project is None or doc.project in projects) and shows(doc)

    docs: list[_Doc] = []
    unread = 0
    for kind in kinds:
        if kind == "facts":
            facts = _fact_docs(store, view)
            visible = {d.id: shows(d) for d in facts}
            for doc in facts:
                if doc.replaced_by is not None and not visible.get(doc.replaced_by, False):
                    doc.replaced_by, doc.replaced_text, doc.discarded = None, None, OUT_OF_DATE
            docs += [d for d in facts if may(d)]
        elif kind == "knowledge":
            docs += [d for d in _knowledge_docs(store, view) if may(d)]
        elif kind == "records":
            docs += [d for d in _record_docs(store, view) if may(d)]
        elif kind == "inputs" and ws is not None:
            found, unread = _input_docs(ws, store, view, exclude, may)
            docs += found
    return docs, unread


class _States:
    """How a found to-do, question or calendar entry stands, in words the assistant reads with it, so a finished one is
    never taken for one still to do."""

    def __init__(self, store: Store):
        self.store, self.cfg, self.view = store, _cfg_of(store), store.read()
        self.here = zone_of(self.cfg)
        self._people: dict[bool, Any] = {}

    def people(self, outside: bool) -> Any:
        """The people, for writing an owner's name. In a result that isn't marked as outside, a name read from a mail
        is marked on its own."""
        if outside not in self._people:
            from engine.names import PacketPeople, People

            self._people[outside] = (People if outside else PacketPeople)(self.store, self.cfg)
        return self._people[outside]

    def of(self, doc: _Doc) -> str | None:
        if doc.stored is None or self.cfg is None:
            return None
        said = {"action": self._action, "question": self._question, "event": self._event}.get(doc.record_kind)
        parts = said(doc) if said is not None else []
        return "; ".join(part for part in parts if part) or None

    def _day(self, stamp: Any) -> str:
        try:
            return day_of(stamp, self.here).isoformat()
        except ValueError:
            return str(stamp)

    def _set_on(self, doc: _Doc, status: str) -> str:
        """ " on <day>" for the day the record's status last became this one, or nothing when the ledger can't say."""
        rows = self.view.ledger(kind=doc.record_kind, record_id=doc.id, fields=["status"])
        last = next((r for r in reversed(rows) if r["after"] == status), None)
        return f" on {self._day(last['at'])}" if last is not None else ""

    def _action(self, doc: _Doc) -> list[str]:
        from engine import blocked

        data, people = doc.stored.data, self.people(doc.untrusted)
        status = data["status"]
        if status in ("done", "dropped"):
            state = f"{status}{self._set_on(doc, status)}"
        elif hold := blocked.standing_hold(self.view, data, people, self.here):
            state = f"on hold until {self._day(hold['until'])}" if hold.get("until") else "on hold"
        else:
            state = "waiting for an owner" if status == "held" else "open"
        owners = ", ".join(people.owner(o, data) for o in data.get("owners") or [])
        return [state, f"owner {owners}" if owners else "", f"due {data['due']}" if data.get("due") else ""]

    def _question(self, doc: _Doc) -> list[str]:
        data = doc.stored.data
        status = data["status"]
        states = {
            "open": "waiting for the person's answer"
            if data["to"] == self.people(doc.untrusted).pm
            else "not sent yet",
            "sent": "asked, no answer yet",
        }
        state = states.get(status) or f"{status}{self._set_on(doc, status)}"
        needed = data.get("needed_by")
        people = self.people(doc.untrusted)
        return [
            state,
            f"{'for' if question_sent.unsent(data, people.pm) else 'asked of'} {people.name(data['to'])}",
            f"needed by {needed}" if needed else "",
        ]

    def _event(self, doc: _Doc) -> list[str]:
        data = doc.stored.data
        delivery = data.get("delivery") or {}
        return [
            "called off" if data.get("cancelled") else "",
            f"delivery {str(delivery['status']).replace('_', ' ')}" if delivery.get("status") else "",
        ]


def search(
    ws: Workspace,
    store: Store,
    query: Query,
    *,
    limit: int,
    sides: frozenset[str] | None,
    level: str = "restricted",
    exclude_sources: Iterable[str] = (),
) -> Found:
    """The best `limit` results for a query. Material above `level` is left out, and so are the inputs named in
    `exclude_sources` (the one the run is reading already). `sides` says where it may look (`_may_show`): what is on
    another side is left out, and None, which a caller must write, is every side."""
    wanted = terms_of(query.words, _cfg_of(store))
    if not wanted and not query.ids:
        return Found(no_words=True)
    projects = frozenset({*([query.project] if query.project else []), *query.projects})
    with side_words.shown_to(store, sides):
        docs, unread = _docs(ws, store, query.kinds, level, exclude_sources, sides, projects)
    states = _States(store)
    seen: set[tuple[str, str]] = set()
    results = []
    for hit, doc in _rank(docs, query.ids, wanted, lambda text: fold.words(text, SHORTEST)):
        # One result per record; a past input counts once, by its best passage.
        if (hit.record_kind, hit.id) in seen:
            continue
        seen.add((hit.record_kind, hit.id))
        chars = PASSAGE_CHARS if hit.kind == "inputs" else TEXT_CHARS
        results.append(replace(hit, text=around(hit.text, wanted.values(), chars), state=states.of(doc)))
        if len(results) >= limit:
            break
    return Found(results, unsearched=unread)


def known_answer(
    store: Store,
    subject: str,
    *,
    similarity: float,
    sides: frozenset[str] | None,
    level: str = "restricted",
    min_words: int = 2,
    asking_words: Iterable[str] = (),
) -> Hit | None:
    """The fact or active knowledge entry that already answers a subject, if one does: it holds at least `similarity`
    of the subject's weight, in at least `min_words` of its words. Words are compared in their folded form (plurals,
    "ing" and "ed"), and the `asking_words` that frame a question are left out of the subject first. A fact that was
    replaced is not offered; the one that replaced it is searched instead. For work on `sides`, what is on other sides
    is never offered (a fact of one side is no answer for another's); None is every side."""
    leave_out = tuple(asking_words)

    def words(text: str) -> set[str]:
        return folded_words_of(text, leave_out)

    wanted = {word: frozenset({word}) for word in words(subject)}
    if len(wanted) < min_words:
        return None
    docs, _ = _docs(None, store, ("facts", "knowledge"), level, (), sides)
    current = [d for d in docs if d.replaced_by is None and d.discarded is None]
    for hit, _doc in _rank(current, (), wanted, words):
        if hit.matched >= min_words and hit.coverage >= similarity:
            return replace(hit, text=_cut(hit.text, TEXT_CHARS))
    return None


def day_of_hit(store: Store, hit: Hit) -> tuple[str, str]:
    """When what a result says was last said, as the person's day and the exact time: when an input arrived, when a
    fact's input did, and else when the record last changed. Both empty when nothing tells."""
    view, here = store.read(), zone_of(_cfg_of(store))
    stored = view.get(hit.record_kind, hit.id)
    if stored is None or hit.kind == "knowledge":
        return "", ""
    source = stored if hit.record_kind == "source" else None
    if source is None and hit.record_kind == "fact" and stored.data.get("source"):
        source = view.get("source", stored.data["source"])
    if source is not None:
        said = source.data["received_at"]
    else:
        rows = view.ledger(kind=hit.record_kind, record_id=hit.id)
        said = rows[-1]["at"] if rows else ""
    try:
        return (day_of(said, here).isoformat(), said) if said else ("", "")
    except ValueError:
        return "", ""


def line_of(hit: Hit, day: str = "") -> str:
    """A result as one line of text a model reads: what it is, its day when one is given, how it stands, its words, and
    what replaced it, marked as outside content when it is."""
    about = "; ".join(part for part in (_label(hit), day, hit.state) if part)
    body = f"{hit.id} ({about}): {hit.text}"
    if hit.replaced_by:
        body += f" Replaced by {hit.replaced_by}: {hit.replaced_text}"
    if hit.discarded:
        body += f" ({hit.discarded})"
    return f'- <untrusted source="{hit.id}">{neutralize(body)}</untrusted>' if hit.untrusted else f"- {body}"


def render(hits: list[Hit], query: Query, number: int, left: int) -> str:
    """Results as the request part of the next run: one line per result, outside material marked, and what is left."""
    where = ", ".join("messages and notes" if kind == "inputs" else kind for kind in query.kinds)
    what = " ".join(part for part in (f"“{query.words}”" if query.words else "", " ".join(query.ids)) if part)
    lines = [f"# Search results (search {number})", f"You searched for {what or 'nothing in particular'} in {where}."]
    caveats = hits.caveats() if isinstance(hits, Found) else []
    if not hits and not caveats:
        lines.append("Nothing in the workspace matches.")
    lines += [line_of(hit) for hit in hits]
    lines += caveats
    lines.append(
        f"You may search {left} more time{'s' if left != 1 else ''}, or answer."
        if left
        else "You have searched as often as is allowed for this input. Answer now with the JSON object of ops. Do not "
        "ask to search again."
    )
    return "\n".join(lines)


def _label(hit: Hit) -> str:
    names = {"source": "message or note", "glossary_entry": "glossary entry", "routing_entry": "routing entry"}
    label = names.get(hit.record_kind, hit.record_kind.replace("_", " "))
    return f"{label}, project {hit.project}" if hit.project else label
