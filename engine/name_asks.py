"""Which "Who is this?" questions one answer settles (design 6.7, 7.7).

A name the assistant couldn't place is asked about once for each message that has it. Two such questions are one, on
Today and in what the answer does, only when they are sure to mean the same one:

- the name is written in full, a first and a last name (`NameWords.in_full`), and at most one person on file has it, or
- both messages are of one side and of one conversation.

A first name alone says nothing about another message: the Sam of a work mail is not the Sam of the family's. A last
name behind a title says no more, and nor does a family word: every side has its own "Mr Smith" and its own "Aunt May".

A business is known by its name alone. Once the person said that a name is one, a new message with it asks nothing, so
the answer also settles every waiting question about that name, except where someone may be meant by it: someone on
file, or whoever a title or a family word before it stands for.

Someone added to the people on file answers the questions about their full name, and those about a shorter one or an
address in a message that was with an address of theirs (`settled_by_adding`).

Today's line, the question's own words about what it settles and the answer itself (`engine.applier.release`) all read
the rule here, so what the person is told is what happens."""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from engine import reply_lines, sides
from engine.language_words import language_words
from engine.names import People, is_full_name
from engine.people_to_add import message_title
from engine.storage import StoreError, WriteContext

_UNDO = WriteContext(actor="pm", trust="trusted", op="question.answer_undo")

#: The most letters initials in place of a first name have ("JP Harrow").
_INITIALS = 3


@dataclass(frozen=True)
class NameAsk:
    """One open question about who a name is: the change and the step that wait on it, and what is known of the message
    it came from (`side`, and in `thread` the input and the messages of its conversation)."""

    question: str
    name: str
    changeset: str
    op: int
    request: str | None
    side: str | None
    thread: frozenset[str]


def name_key(name: Any) -> str:
    return " ".join(str(name or "").split()).casefold()


def _thread(view: Any, source: str | None) -> frozenset[str]:
    """What tells the conversation an input is of: the input itself, and for a mail its own id and those it answers."""
    found = view.get("source", source) if source else None
    if found is None:
        return frozenset()
    watched = found.data.get("watched") or {}
    message: dict[str, Any] = {}
    if watched.get("source") and watched.get("key"):
        kept = view.find("snapshot", {"source": watched["source"], "key": watched["key"]})
        message = (kept[0].data.get("message") if kept else None) or {}
    said = [message.get("message_id"), *(message.get("references") or [])]
    return frozenset([found.id, *(str(m) for m in said if m)])


def _side(view: Any, cfg: Any, resolves: dict[str, Any], op: dict[str, Any], request: Any) -> str | None:
    """The side a question's message is on: that of the to-do made with the name open, else of the project the step
    names, else of the one its message was filed under."""
    for action in resolves.get("actions") or []:
        record = view.get("action", action)
        if record is not None and (side := sides.side_of_item(view, cfg, record)):
            return side
    named = [op.get("project"), request.data.get("project") if request is not None else None]
    return next((side for p in named if p and (side := sides.side_of_project(view, cfg, p))), None)


def _of(view: Any, cfg: Any, question: Any) -> NameAsk | None:
    resolves = question.data.get("resolves") or {}
    if resolves.get("kind") != "held-op" or not name_key(resolves.get("name")):
        return None
    changeset = view.get("changeset", resolves.get("changeset"))
    if changeset is None:
        return None
    outcomes = changeset.data.get("ops") or []
    index = resolves.get("op")
    op = (outcomes[index].get("op") if isinstance(index, int) and 0 <= index < len(outcomes) else None) or {}
    request = view.get("request", changeset.data["request"]) if changeset.data.get("request") else None
    return NameAsk(
        question.id,
        resolves["name"],
        changeset.id,
        index if isinstance(index, int) else 0,
        request.id if request is not None else None,
        _side(view, cfg, resolves, op, request),
        _thread(view, request.data.get("source") if request is not None else None),
    )


def side_of(view: Any, cfg: Any, question: str) -> str | None:
    """The side the message a question is about is on (`_side`), else the one its input is on when it is only one."""
    from engine import provenance

    asked = view.get("question", question)
    ask = _of(view, cfg, asked) if asked is not None else None
    if ask is None or ask.side or ask.request is None:
        return ask.side if ask is not None else None
    request = view.get("request", ask.request)
    placed, unknown = provenance.request_sides(provenance._Reader(view), cfg, request.data)
    return next(iter(placed)) if len(placed) == 1 and not unknown else None


def waiting(view: Any, cfg: Any, name: str | None = None) -> list[NameAsk]:
    """The open questions about who a name is, oldest first; with `name`, those about that name alone."""
    wanted = name_key(name) if name is not None else None
    found = []
    for q in view.find("question", {"kind": "routing", "status": "open"}):
        if wanted is not None and name_key((q.data.get("resolves") or {}).get("name")) != wanted:
            continue
        if (ask := _of(view, cfg, q)) is not None:
            found.append(ask)
    return found


def _known_as(people: People, name: str) -> int:
    """How many people on file a name may be."""
    found = people.resolve(name)
    return 1 if found.status == "ok" else len(found.candidates)


def _bare_words(name: str) -> list[str]:
    """The words of a name in lower case, without the marks around them ("Mrs." is mrs)."""
    return [w for word in unicodedata.normalize("NFKC", name).split() if (w := name_key(word).strip(".,'’-"))]


class NameWords:
    """What the language's word lists say about a name (`language.name_title_words`, `name_lead_words`,
    `name_end_words` and `name_skip_words`)."""

    def __init__(self, cfg: Any):
        self.titles, self.lead, self.end, self.plain = (
            frozenset(name_key(w) for w in language_words(cfg.language, f"name_{which}_words"))
            for which in ("title", "lead", "end", "skip")
        )

    def titled(self, name: str) -> bool:
        """Whether a name starts with a title, a job or a family word: it stands for a person."""
        return bool(words := _bare_words(name)) and words[0] in self.titles

    def untitled(self, name: str) -> str:
        """A name without the titles, jobs and family words it starts with ("Dr. Anna Patel" is Anna Patel)."""
        words = name.split()
        while words and self.titled(words[0]):
            words.pop(0)
        return " ".join(words)

    def in_full(self, name: str) -> bool:
        """Whether a name says who somebody is wherever it stands: a first and a last name, written out. What may be a
        last name alone, a first name alone or a description is not: one with a title or a family word, one with an
        ordinary word in it ("Dan from work"), somebody's ("Dan's friend"), one that starts with initials, and one that
        leaves no first and last name once the words before and after a name are off it. When in doubt it is not, and
        each message is asked about."""
        if not is_full_name(name) or self.titled(name):
            return False
        if any(w.endswith(("'s", "’s", "s'", "s’")) for w in name.split()):
            return False
        first, words = name.split()[0], _bare_words(name)
        if self.plain & set(words[:-1]) or words[-1] in self.titles - self.end:
            return False
        # Two plain letters are as often initials as a first name, however they are written.
        letters = first.strip(".")
        if (
            "." in letters
            or (letters.isupper() and len(letters) <= _INITIALS)
            or (letters.isascii() and len(letters) < 3)
        ):
            return False
        while words and words[0] in self.lead:
            words.pop(0)
        while words and words[-1] in self.end:
            words.pop()
        return len(words) > 1


def one_each(cfg: Any, people: People, asks: Iterable[NameAsk]) -> list[list[NameAsk]]:
    """The questions as they are put to the person: each list is one line, in the order its first one came, and one
    answer about who it is settles every question of it."""
    groups: list[list[NameAsk]] = []
    words = NameWords(cfg)
    for ask in asks:
        anywhere = words.in_full(ask.name) and _known_as(people, ask.name) < 2
        mine = [
            g
            for g in groups
            if name_key(g[0].name) == name_key(ask.name)
            and (
                (anywhere and words.in_full(g[0].name)) or any(o.side == ask.side and o.thread & ask.thread for o in g)
            )
        ]
        if not mine:
            groups.append([ask])
            continue
        # A message that goes on with two others of one conversation joins them.
        for more in mine[1:]:
            mine[0].extend(more)
            groups.remove(more)
        mine[0].append(ask)
    return groups


def settled_with(view: Any, cfg: Any, people: People, question: str, *, business: bool = False) -> list[NameAsk]:
    """The other questions an answer to this one settles, oldest first: the ones that are one with it, and for a
    `business` every one about the name, unless the name may be someone's."""
    q = view.get("question", question)
    mine = _of(view, cfg, q) if q is not None else None
    if mine is None:
        return []
    asks = [a for a in waiting(view, cfg, mine.name) if a.question != question]
    if business and not _known_as(people, mine.name) and not NameWords(cfg).titled(mine.name):
        return asks
    group = next(g for g in one_each(cfg, people, [mine, *asks]) if any(a.question == question for a in g))
    return [a for a in asks if a in group]


def _with_them(view: Any, read: Callable[[Any], str], ask: NameAsk, addresses: set[str]) -> bool:
    """Whether the message a question came from was written by, or went to, one of these addresses. When the name asked
    about is the one its sender goes by, only who wrote it counts: another address showing that name may be anybody."""
    request = view.get("request", ask.request) if ask.request else None
    source = view.get("source", request.data["source"]) if request is not None and request.data.get("source") else None
    if source is None or (source.data.get("watched") or {}).get("sender_verified") is False:
        return False
    message = reply_lines.read_message(read(source), None, source.data.get("watched"))
    if message is None or len(message.senders) > 1:
        return False
    by_it = name_key(message.sender.name or "") == name_key(ask.name)
    with_whom = (message.sender,) if by_it else (message.sender, *message.to)
    return bool(addresses & {a.email.casefold() for a in with_whom if a.email})


def settled_by_adding(
    view: Any, cfg: Any, people: People, person: str, changeset: str, read: Callable[[Any], str]
) -> list[NameAsk]:
    """The open questions that a person now on file answers, oldest first: those about a first and a last name that is
    theirs and nobody else's, on a side of theirs where both are known. One that already has somebody it could be is
    still asked. In the change that added them (`changeset`) the name is the same person's on every side. A shorter
    name, as a company's is, or an address is answered only where the message asked about was with an address of theirs;
    `read` gives a saved message's text."""
    record = view.get("person", person)
    if record is None:
        return []
    names = {name_key(n) for n in [record.data["full_name"], *(record.data.get("aliases") or [])]}
    ways = [w for held in (record.data.get("how_to_reach") or {}).values() for w in (held or [])]
    addresses = {name_key(w) for w in ways if "@" in str(w)}
    on = sides.person_sides(view, cfg, record.data)
    words = NameWords(cfg)
    found = []
    for ask in waiting(view, cfg):
        asked = name_key(ask.name)
        if asked not in names | addresses:
            continue
        theirs = asked in addresses or not words.in_full(ask.name)
        if theirs and not _with_them(view, read, ask, addresses):
            continue
        meant = people.resolve(ask.name)
        others = set(view.get("question", ask.question).data.get("options") or []) - {person}
        if meant.status != "ok" or meant.person != person or others:
            continue
        side = side_of(view, cfg, ask.question)
        if ask.changeset != changeset and not theirs and on and side is not None and side not in on:
            continue
        found.append(ask)
    return found


def titles(view: Any, asks: Iterable[NameAsk]) -> list[str]:
    """What each question's message is called on the screen, one for each: the message's title, or the words of the step
    that waits when it has none."""
    found = []
    for ask in asks:
        request = view.get("request", ask.request) if ask.request else None
        change = view.get("changeset", ask.changeset)
        op = change.data["ops"][ask.op].get("op") or {}
        words = " ".join(str(op.get("text") or op.get("title") or "").split())
        found.append((message_title(view, request) if request is not None else None) or words)
    return found


def take_back(store: Any, question: str) -> None:
    """Undo the person's answer to one question about who a name is: everything that answer did, in every message it
    settled, is as it was, and each question is asked again. All of it or, when something of it changed since, none."""
    from engine import reversal

    before: dict[str, list[dict[str, Any]]] = {}
    with store.transaction() as tx:
        signal = reversal.signal_of(tx, ("routed",), "question", question)
        if signal is None:
            raise StoreError(reversal.NOTHING)
        settled = [q for r in signal.data["refs"] if (q := tx.get("question", r)) is not None]
        for q in settled:
            change = tx.get("changeset", (q.data.get("resolves") or {}).get("changeset"))
            before[change.id] = change.data["ops"]
        after = reversal.take_back_in(store, tx, signal, _UNDO)
        out = {
            change: [
                o["index"]
                for o, now in zip(ops, tx.get("changeset", change).data["ops"], strict=True)
                if o["status"] == "applied" and now["status"] == "held"
            ]
            for change, ops in before.items()
        }
    after()
    for change, ops in out.items():
        if ops:
            store.plugins.publish("changeset.undone", {"id": change, "ops": ops}, follows=change)
