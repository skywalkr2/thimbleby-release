"""Name resolution at the boundary (design 6.11): names become person ids once, where they come in.

An id passes. A full name or alias that matches one person becomes that id. The PM's aliases become the PM. A first
name resolves only for a person in the input's context: the PM, the people on the message (its sender and the others
on it), and the people of the project the input is about. A first name with a different initial or surname fragment
resolves only to a person that fragment fits. Anything else is ambiguous or unknown, and the op waits for the PM.
"""

from __future__ import annotations

import copy
import re
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Literal

from engine.config import Config
from engine.contacts import all_values
from engine.language_words import language_words, shipped
from engine.mail_addresses import one, split
from engine.origin import marked_words, name_from_outside
from engine.replies_owed import Address
from engine.reply_split import handed_in
from engine.scan_limits import SCAN_MAX_CHARS, scanned
from engine.storage import Store, frozen


@dataclass(frozen=True)
class Resolved:
    """`ambiguous`: one or more people might be meant and the name and the context don't settle which; `candidates`
    are the people to choose from. `unknown`: nobody fits."""

    status: Literal["ok", "ambiguous", "unknown"]
    person: str | None = None
    candidates: tuple[str, ...] = ()


#: A record id written in a text ("PER-3"). It starts only where a run of capitals starts, which is where the run's id
#: would start anyway, so a long run of capitals is read once, not once for each letter in it.
_ID_WORDS = re.compile(r"(?<![A-Z])[A-Z]+-\d+")
_ADDRESS = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
#: The characters an address is written in; an address never spans anything else.
_ADDRESS_RUN = re.compile(r"[\w.+@-]+")
_LABEL = re.compile(r"[\w-]+")


def _addresses(text: str) -> list[tuple[int, int]]:
    """Where `_ADDRESS` matches in a text, the same matches it finds, in one pass: the part after each "@" is read
    once, and the part before it is the rest of the stretch up to it, so a long run of letters before an "@" that
    starts no address costs no more than reading it."""
    found = []
    for run in _ADDRESS_RUN.finditer(text):
        start, end = run.span()
        at = text.find("@", start, end)
        while at != -1:
            stop = _domain_end(text, at + 1, end)
            if start < at and stop is not None:
                found.append((start, stop))
                start = stop
                at = text.find("@", start, end)
            else:
                start = at + 1
                at = text.find("@", start, end)
    return found


def _domain_end(text: str, at: int, end: int) -> int | None:
    """Where the address's domain starting at `at` ends (labels joined by single dots, at least two), or None."""
    label = _LABEL.match(text, at, end)
    if label is None:
        return None
    stop, dots = label.end(), 0
    while stop + 1 < end and text[stop] == "." and (label := _LABEL.match(text, stop + 1, end)) is not None:
        stop, dots = label.end(), dots + 1
    return stop if dots else None


def _first_address(text: str) -> str | None:
    found = _addresses(text)
    return text[found[0][0] : found[0][1]] if found else None


def _without_addresses(text: str) -> str:
    parts, last = [], 0
    for start, stop in _addresses(text):
        parts.extend((text[last:start], " "))
        last = stop
    parts.append(text[last:])
    return "".join(parts)


_HEADER = re.compile(r"^([A-Za-z][A-Za-z-]*):[ \t]*(.*)$")
_PEOPLE_HEADERS = ("from", "to", "cc")


def header_entries(text: str) -> list[str]:
    """The people named in a message's leading header block (From, To and Cc lines, with their folded continuation
    lines), each as written: a name, an address, or `Name <address>`. The line a watcher puts in front of a message is
    not part of it. The block ends at the first blank line, so quoted headers further down are not read."""
    values: dict[str, list[str]] = {}
    current: str | None = None
    for line in handed_in(text).lstrip("\n").splitlines():
        if not line.strip():
            break
        if line[0] in " \t":
            if current in values:
                values[current][-1] += " " + line.strip()
            continue
        found = _HEADER.match(line)
        current = found.group(1).lower() if found else None
        if found and current in _PEOPLE_HEADERS:
            values.setdefault(current, []).append(found.group(2).strip())
        elif found is None:
            break
    entries: list[str] = []
    for name in _PEOPLE_HEADERS:
        for value in values.get(name, []):
            for piece in split(value):
                written = " ".join(piece.split())
                if written and written not in entries:
                    entries.append(written)
    return entries


def without_sent_line(text: str) -> str:
    """A message's text without the line of its leading header block that says when it was sent, which is no date the
    message speaks of. The block ends at the first blank line, as `header_entries` reads it."""
    lines = handed_in(text).lstrip("\n").splitlines()
    kept: list[str] = []
    for at, line in enumerate(lines):
        found = _HEADER.match(line)
        if not line.strip() or (found is None and line[0] not in " \t"):
            return "\n".join([*kept, *lines[at:]])
        if found is None or found.group(1).lower() != "date":
            kept.append(line)
    return "\n".join(kept)


def input_entries(store: Store, request_id: str, text: str) -> list[str]:
    """The people an input says it is from and to, each as written: the header lines of its text, then the saved sender
    and participants of a watched message."""
    view = store.read()
    request = view.get("request", request_id)
    if request is None:
        return []
    source = view.get("source", request.data["source"]) if request.data.get("source") else None
    entries = header_entries(text)
    watched = source.data.get("watched") if source is not None else None
    if watched:
        snapshot = next(iter(view.find("snapshot", {"source": watched["source"], "key": watched["key"]})), None)
        message = (snapshot.data.get("message") if snapshot is not None else None) or {}
        entries += [e for e in [message.get("sender"), *message.get("participants", [])] if e]
    return entries


def _watched_sender(view: Any, request: Mapping[str, Any]) -> str:
    """The sender a watched message was saved with, as written, or an empty string."""
    source = view.get("source", request["source"]) if request.get("source") else None
    watched = source.data.get("watched") if source is not None else None
    if not watched:
        return ""
    snapshot = next(iter(view.find("snapshot", {"source": watched["source"], "key": watched["key"]})), None)
    return str(((snapshot.data.get("message") if snapshot is not None else None) or {}).get("sender") or "")


def entry_parts(entry: Address | str) -> tuple[str, str]:
    """A header entry as (name, address): one already read, `Name <address>`, an address alone, or a name alone."""
    return _parts(entry)


@lru_cache(maxsize=1 << 16)
def _parts(entry: Address | str) -> tuple[str, str]:
    """A header entry as (name, address): one already read, `Name <address>`, an address alone, or a name alone (a pure
    function of the entry, so each is read once, whatever asks)."""
    found = one(entry)
    return found.name or "", found.email


def is_full_name(name: str) -> bool:
    """Whether a name is written out in full: two to five words made of letters (with a hyphen, an apostrophe or a
    stop), the first and the last each more than an initial. One turned round with a comma is not."""

    def letters(word: str) -> int:
        bare = [c for c in word if c not in "-.'\u2019"]
        return len(bare) if all(unicodedata.category(c)[0] in "LM" for c in bare) else 0

    words = [letters(w) for w in name.split()]
    return 2 <= len(words) <= 5 and all(words) and words[0] > 1 and words[-1] > 1


def render_owner(owner_format: str, full_name: str, team_name: str | None) -> str:
    """An action owner as the workspace writes one. An owner with no team is the full name alone."""
    if not team_name:
        return full_name
    return owner_format.format(full_name=full_name, team=team_name)


class _PeopleIndex:
    """What the people's records say about names and addresses, worked out once: who a full name or alias is, who a
    first name is, who an address reaches. Built from the records alone, so every `People` of one read scope (and every
    message it reads) shares one; it is never changed, and a `People` that adds someone copies what it changes."""

    def __init__(self, records: Mapping[str, Any], pm: str | None, self_words: Iterable[str]):
        self.records: dict[str, Any] = records  # type: ignore[assignment]
        named: dict[str, set[str]] = {}
        firsts: dict[str, set[str]] = {}
        for pid, data in records.items():
            for name in [data["full_name"], *data.get("aliases", [])]:
                if name:
                    named.setdefault(name.lower(), set()).add(pid)
            words = data["full_name"].split()
            if words:
                firsts.setdefault(words[0].lower(), set()).add(pid)
            # A first name set on the record (a person who goes by another name) is a first name too.
            if set_first := (data.get("first_name") or "").strip():
                firsts.setdefault(set_first.lower(), set()).add(pid)
        index = dict(named)
        if pm:
            for alias in self_words:
                index[alias.lower()] = {pm}
        # Whoever holds the index changes none of it: the sets are frozen sets (copied by `People._own_copy`).
        self.named, self.firsts, self.index = (
            {name: frozenset(pids) for name, pids in table.items()} for table in (named, firsts, index)
        )
        self.addresses, self.other_addresses, self.exact, self.shared = _address_maps(records, pm)
        self.pm = pm
        self.single_names: dict[str, tuple[str, ...]] | None = None
        if frozen.FREEZE_SHARED:
            self.named, self.firsts, self.index = (frozen.freeze(m) for m in (self.named, self.firsts, self.index))
            self.addresses = frozen.freeze(self.addresses)
            self.exact = frozen.freeze(self.exact)
            self.shared = frozen.freeze(self.shared)

    def own_names(self, pid: str) -> tuple[str, ...]:
        """The names (lower case) that are this person's alone: a full name or alias no one else has."""
        if self.single_names is None:
            owned: dict[str, list[str]] = {}
            for name, pids in self.named.items():
                if len(pids) == 1:
                    owned.setdefault(next(iter(pids)), []).append(name)
            self.single_names = {k: tuple(v) for k, v in owned.items()}
        return self.single_names.get(pid, ())


def _address_maps(
    records: Mapping[str, Any], pm: str | None
) -> tuple[dict[str, str], frozenset[str], dict[str, list[str]], dict[str, tuple[str, ...]]]:
    """The person each address reaches, the people who have an address, the people by their full name in lower case,
    and the people who share an address: one several entries hold says only that it is one of them. An address of the
    person themselves is theirs."""
    addresses: dict[str, str] = {}
    held: dict[str, list[str]] = {}
    other: set[str] = set()
    exact: dict[str, list[str]] = {}
    for pid, data in records.items():
        for value in all_values(data.get("how_to_reach")):
            if "@" in value:
                key = value.strip().lower()
                addresses[key] = pid
                if pid not in held.setdefault(key, []):
                    held[key].append(pid)
                other.add(pid)
        exact.setdefault(data["full_name"].lower(), []).append(pid)
    shared = {address: tuple(people) for address, people in held.items() if len(people) > 1}
    for address in [a for a, people in shared.items() if pm in people]:
        addresses[address] = str(pm)
        del shared[address]
    return addresses, frozenset(other), exact, shared


#: The patterns that find a name as a whole phrase in a text, by the name: compiled once, whatever the number of names
#: (the regular expression module keeps only a few hundred, and a large address book has more).
_NAME_PATTERNS: dict[str, re.Pattern[str]] = {}


def _name_pattern(name: str) -> re.Pattern[str]:
    found = _NAME_PATTERNS.get(name)
    if found is None:
        found = _NAME_PATTERNS[name] = re.compile(rf"(?<!\w){re.escape(name)}(?!\w)", re.IGNORECASE)
    return found


class _SharedPeople:
    """The parts of `People` that depend only on the workspace's records and settings: built once per read scope."""

    def __init__(self, store: Store, cfg: Config):
        with store.read_scope():  # each person's sides read from sides worked out once, not for each person
            self._read(store, cfg)

    def _read(self, store: Store, cfg: Config) -> None:
        view = store.read()
        records = {p.id: p.data for p in view.shared_list("person")}
        if frozen.FREEZE_SHARED:
            records = frozen.freeze(records)
        pm = cfg.workspace.user.person
        self.index = _PeopleIndex(records, pm, language_words(cfg.language, "self_words"))
        # The addresses of the accounts the person connected are the person's own.
        self.own_addresses = frozenset(
            str(v).strip().lower()
            for source in cfg.watch.sources
            for v in (source.account, source.settings.get("user"))
            if v and "@" in str(v)
        )
        self.owner_format = cfg.workspace.owner_format
        self.team_names = {t.id: t.data["name"] for t in view.list("team")}
        # The people whose only side is the person's own life: a message to one of them doesn't open like a colleague's.
        from engine import sides

        personal = sides.personal_project(view, cfg)
        self.own_life = (
            frozenset(pid for pid, data in records.items() if sides.person_sides(view, cfg, data) == [personal])
            if personal
            else frozenset()
        )
        self._sides: dict[str, frozenset[str]] = {}
        self._sides_args = (store, cfg)
        self._joined: Mapping[str, str] | None = None

    def joined(self) -> Mapping[str, str]:
        """The entries that were joined into another person's, by id, with that person's id: read the first time an id
        that is nobody's comes up."""
        if self._joined is None:
            from engine.person_same import joined

            store, _cfg = self._sides_args
            with store.read_scope():
                self._joined = joined(store.read())
        return self._joined

    def sides_of(self, person_id: str) -> frozenset[str]:
        """The sides a person is on, by themselves or by the business or team they are known by
        (`provenance.sides_about`): worked out the first time this person is asked about, never for everyone."""
        if person_id not in self._sides:
            from engine import provenance

            store, cfg = self._sides_args
            with store.read_scope():
                view = store.read()
                stored = view.get("person", person_id)
                self._sides[person_id] = provenance.sides_about(view, cfg, stored)[0] if stored else frozenset()
        return self._sides[person_id]


class People:
    #: How many characters of a text `mentioned_in` and `mentions` read (`dispatch.scan_max_chars`).
    scan_chars = SCAN_MAX_CHARS

    def __init__(self, store: Store, cfg: Config, *, context: Iterable[str] = ()):
        self.scan_chars = cfg.dispatch.scan_max_chars
        view = store.read()
        shared: _SharedPeople = view.derived(("people", id(cfg)), lambda: _SharedPeople(store, cfg))
        self._shared = shared
        self._adopt(shared.index, cfg.workspace.user.person, context)
        self.own_addresses = shared.own_addresses
        self.owner_format = shared.owner_format
        self.team_names = shared.team_names
        self._view = view
        self.own_life = shared.own_life
        self._joined = shared.joined

    @classmethod
    def from_records(
        cls,
        records: Mapping[str, Mapping[str, Any]],
        pm: str | None,
        *,
        context: Iterable[str] = (),
        self_words: Iterable[str] | None = None,
        owner_format: str = "{full_name}",
        team_names: Mapping[str, str] | None = None,
        own_addresses: Iterable[str] = (),
    ) -> People:
        """The people from their records alone, for work that has no store."""
        self = object.__new__(cls)
        self._shared = None
        self._build(dict(records), pm, context, shipped("self_words") if self_words is None else self_words)
        self.own_addresses = frozenset(a.strip().lower() for a in own_addresses)
        self.owner_format = owner_format
        self.team_names = dict(team_names or {})
        self.own_life = frozenset()
        self._view = None  # with no store there is no side to read; an owner's team is their own on no side
        return self

    @classmethod
    def for_input(cls, store: Store, cfg: Config, request_id: str, text: str = "", *, learns: bool = True) -> People:
        """The people, with the context of one request's input: who it is from and to (the saved details of a watched
        message, then the header lines of `text`), and the people of the project it is about. For work the core's
        learning steps don't run on (`learns` False), first names are never resolved: a name resolves only as an id, a
        full name or an alias."""
        from engine import sender_link

        people = cls(store, cfg)
        people._sides_of = people._shared.sides_of
        view = store.read()
        request = view.get("request", request_id)
        if request is not None:
            from engine import provenance, sides
            from engine.name_asks import NameWords

            placed, unknown = provenance.request_sides(store, cfg, request.data)
            people.input_sides = placed if placed and not unknown else None
            people._words = NameWords(cfg)
            source = view.get("source", request.data["source"]) if request.data.get("source") else None
            outside = source is not None and source.data.get("trust") != "trusted"
            people.others_words = outside
            people.unplaced_outside = outside and not people.input_sides and len(sides.side_ids(view, cfg)) > 1
            sender = sender_link.from_line(text) or _watched_sender(view, request.data)
            people.unsure_sender, people.other_sender = sender_link.doubts(view, people, sender)
            people._sender = people._known_by_address(sender)
        if not learns:
            people._firsts = {}
            return people
        people.in_context = people.in_context | people._input_people(store, request_id, text)
        if people.other_sender is not None:
            people.in_context = people.in_context - {people.other_sender}
        return people

    def _build(
        self, records: dict[str, Any], pm: str | None, context: Iterable[str], self_words: Iterable[str]
    ) -> None:
        self._adopt(_PeopleIndex(records, pm, self_words), pm, context)
        self._own_copy()  # built here, so nobody else holds it, and it may be added to

    def _adopt(self, index: _PeopleIndex, pm: str | None, context: Iterable[str]) -> None:
        """Take the index's records and names. The index may be shared with other `People`, so what it holds is copied
        before anything here changes it (`add`)."""
        self._ix = index
        self._private = False
        self.records = index.records
        self.pm = pm
        self.owner_format = "{full_name}"
        self.team_names: dict[str, str] = {}
        #: Reads the entries that were joined into another person's, by id, with that person's id.
        self._joined: Callable[[], Mapping[str, str]] = dict
        self.in_context: frozenset[str] = frozenset(context) | ({pm} if pm else frozenset())
        # The sides of the input being read, and what reads those of a person, when `for_input` knows them: a name alone
        # doesn't match a person who is on another side.
        self.input_sides: frozenset[str] | None = None
        self._sides_of: Callable[[str], frozenset[str]] = lambda _person: frozenset()
        # For `for_input`: what the language's words say about a name, whether the input is somebody else's words, and
        # whether no side is known for those in a workspace with several; and its sender, when their address says who
        # they are.
        self._words: Any = None
        self.others_words = False
        self.unplaced_outside = False
        self._sender: str | None = None
        # What says which side the step being looked at is filed on (None when it is on none), or None while several
        # steps are looked at together (`on_step`).
        self.step_side: Callable[[], str | None] | None = None
        # The person whose name the sender of the input being read has, when the sender's address doesn't show that it
        # is them: `unsure_sender` until the person says, `other_sender` once they said it is someone else.
        self.unsure_sender: str | None = None
        self.other_sender: str | None = None
        # Full names and aliases, which a person or the PM set as a way to name someone.
        self._named = index.named
        # First names, taken from the full names; they say who only together with the context.
        self._firsts = index.firsts
        self._index = index.index

    def _own_copy(self) -> None:
        """Give this `People` copies of what it shares, so a change made here reaches no one else."""
        if self._private:
            return
        ix = self._ix
        self._named = {name: set(pids) for name, pids in self._named.items()}
        self._firsts = {name: set(pids) for name, pids in self._firsts.items()}
        self._index = {name: set(pids) for name, pids in self._index.items()}
        self.records = dict(self.records)
        copy = object.__new__(_PeopleIndex)
        copy.__dict__.update(ix.__dict__)
        self._ix = copy
        self._private = True

    def for_trial(self) -> People:
        """The same people for a trial run: who it adds is known to it alone."""
        trial = copy.copy(self)
        trial._private = False
        return trial

    def add(self, person_id: str, data: Mapping[str, Any]) -> None:
        """A person added during the work at hand, so the steps after the one that added them find them by name."""
        self._own_copy()
        self.records = {**self.records, person_id: data}
        for name in [data.get("full_name") or "", *data.get("aliases", [])]:
            if name:
                self._named.setdefault(name.lower(), set()).add(person_id)
                self._index.setdefault(name.lower(), set()).add(person_id)
        words = (data.get("full_name") or "").split()
        if words:
            self._firsts.setdefault(words[0].lower(), set()).add(person_id)
        self.in_context = self.in_context | {person_id}
        ix = self._ix
        ix.records, ix.named, ix.firsts, ix.index = self.records, self._named, self._firsts, self._index
        ix.addresses, ix.other_addresses, ix.exact, ix.shared = _address_maps(self.records, ix.pm)
        ix.single_names = None

    def resolve(self, name: Address | str) -> Resolved:
        """Who a name, an id or a header entry (as written, or already read) is. In an input whose sender only has the
        name of someone on file (`unsure_sender`, `other_sender`), that name is not that person: it may be them until
        the person says, and never is once they said it is someone else. An id always is the person it names."""
        found = self._resolve(name)
        if not isinstance(name, Address):
            if " ".join(name.split()) in self.records:
                return found
            found = self._of_its_side(name, found)
        if self.unsure_sender is not None and found.person == self.unsure_sender:
            return Resolved("ambiguous", candidates=(self.unsure_sender,))
        if self.other_sender is not None:
            if found.person == self.other_sender:
                return Resolved("unknown")
            if self.other_sender in found.candidates:
                rest = tuple(c for c in found.candidates if c != self.other_sender)
                return Resolved("ambiguous", candidates=rest) if rest else Resolved("unknown")
        return found

    @contextmanager
    def on_step(self, side: Callable[[], str | None]) -> Iterator[None]:
        """While one step of a change is looked at, names are read on the side `side` says the step is filed on: one
        mailbox may serve several sides, and each has its own "Mr Smith"."""
        before, self.step_side = self.step_side, side
        try:
            yield
        finally:
            self.step_side = before

    def _side_read(self) -> tuple[frozenset[str], bool]:
        """The sides a name is read on now, and whether which one it is can't be told: the side of the step looked at,
        with none the input's when it is on exactly one. With no step, all of the input's."""
        placed = self.input_sides or frozenset()
        if self.step_side is not None:
            if side := self.step_side():
                return frozenset([side]), False
            if len(placed) > 1:
                return frozenset(), True
        return placed, self.unplaced_outside

    def _sides_known_as(self, person_id: str, key: str) -> frozenset[str]:
        """The sides a name (`key`, in lower case) of a person is theirs on: those they are on, and those the person
        this app is for said it on."""
        said = (self.records.get(person_id) or {}).get("alias_sides") or []
        return self._sides_of(person_id) | {n["side"] for n in said if n["name"].lower() == key}

    def tells_side(self, name: str) -> bool:
        """Whether a name in the input being read may say which side a thing is on. A short name ("Mr Smith", "Aunt
        May") may not: every side has its own, so the side is what says who it is, never the other way round. Neither
        may one word ("Smith", "Sam") in somebody else's words. An id, a first and a last name, and one person's saved
        name whole do."""
        text = " ".join(name.split())
        if self._words is None or text in self.records or self._words.in_full(text):
            return True
        return not self.others_words if len(text.split()) < 2 else self._saved_whole(text)

    def _saved_whole(self, name: str) -> bool:
        """Whether a name is one person's saved name whole, and says who they are: one with a title does when a first
        and a last name are left without it ("Dr. Anna Patel", never "Mr Smith")."""
        if len(self._ix.exact.get(name.lower(), [])) != 1:
            return False
        return not self._words.titled(name) or self._words.in_full(self._words.untitled(name))

    def only_short_in(self, text: str, person: str) -> bool:
        """Whether a text names this person by a short name alone ("Mr Smith"), whatever the assistant's answer calls
        them: who that is comes from the side the text is on, so it says nothing about the side. In somebody else's
        words that is so of everyone they name neither in full nor by an id or an address, on file under that short
        name or not."""
        text = scanned(text, self.scan_chars)
        named = [n for n, pids in self._named.items() if person in pids and _name_pattern(n).search(text)]
        if any(self.tells_side(n) for n in named) or self.mentions_as_reached(text, person):
            return False
        return bool(named) or (self.others_words and not self._first_and_last_in(text, person))

    def _first_and_last_in(self, text: str, person: str) -> bool:
        """Whether a text holds the first and the last name of someone side by side, with at most two words between
        ("Tobias J. Smith") or the last one first ("Smith, Tobias")."""
        name = (self.records.get(person) or {}).get("full_name") or ""
        words = [re.escape(w) for w in (self._words.untitled(name) if self._words else name).split()]
        if len(words) < 2:
            return False
        first, last = words[0], words[-1]
        beside = rf"(?<!\w)(?:{first}\W{{1,9}}(?:\w+\W{{1,9}}){{0,2}}{last}|{last},\s{{1,9}}{first})(?!\w)"
        return re.search(beside, text, re.IGNORECASE) is not None

    def mentions_as_reached(self, text: str, person: str) -> bool:
        """Whether a text holds the person's id, or an address of theirs on its leading lines."""
        reached = [entry for entry in header_entries(text) if _parts(entry)[1].strip()]
        return person in _ID_WORDS.findall(text) or person in self.match_entries(reached)

    def _of_its_side(self, name: str, found: Resolved) -> Resolved:
        """What a short name for someone on file ("Mr Smith", "Aunt May") says in the input being read. Every side has
        its own, so one that is kept for somebody says who only on a side of theirs: of several who have it, the one of
        this side. On another side, or where no side can be told, it is asked about, with them to pick. The sender's
        own name is theirs on any side, and so is a name that is one person's saved name whole; one that starts with a
        title or a family word is not that person's on a side known to be another than theirs."""
        key = " ".join(name.split()).lower()
        kept = self._named.get(key)
        if self._words is None or not kept or len(name.split()) < 2 or self.pm in kept or self._words.in_full(name):
            return found
        if self._sender in kept:
            return Resolved("ok", self._sender)
        exact = self._ix.exact.get(key, [])
        whole = found if len(exact) == 1 else None
        if whole is not None and self._saved_whole(name):
            return whole
        here, unknown = self._side_read()
        held = {pid: self._sides_known_as(pid, key) for pid in kept}
        if mine := [pid for pid in held if held[pid] & here]:
            return Resolved("ok", mine[0]) if len(mine) == 1 else found
        if whole is not None and not (here and held[exact[0]]):
            return whole
        placed = found.person is None or bool(held.get(found.person))
        if found.status == "ok" and placed and (here or unknown):
            return Resolved("ambiguous", candidates=tuple(sorted(kept)))
        return found

    def _resolve(self, name: Address | str) -> Resolved:
        if isinstance(name, Address):
            if name.email:
                return self._resolve_address(name.email, " ".join((name.name or "").split()))
            name = name.name or ""
        text = " ".join(name.split())
        if text in self.records:
            return Resolved("ok", text)
        if _ID_WORDS.fullmatch(text) and (stands := self._joined().get(text)) in self.records:
            return Resolved("ok", stands)  # an entry that was joined into another is the one that stayed
        if address := _first_address(text):
            return self._resolve_address(address, " ".join(re.sub(r"[<>()]", " ", _without_addresses(text)).split()))
        exact = self._ix.exact.get(text.lower(), [])
        if len(exact) == 1:
            return Resolved("ok", exact[0])
        key = text.lower()
        named = self._index.get(key, set())
        shares_first_name = self._firsts.get(key, set())
        if named or shares_first_name:
            if len(named) == 1 and not shares_first_name - named:
                return Resolved("ok", next(iter(named)))
            return self._by_context(named | shares_first_name)
        return self._by_fragment(text)

    def _resolve_address(self, address: str, name: str) -> Resolved:
        """Who an address with the name beside it is. An address says who on its own; one nobody has says that the
        person of the name beside it may be meant, never that it is them, whether they are reached at another address or
        saved with none."""
        if self.pm and address.strip().lower() in self.own_addresses:
            return Resolved("ok", self.pm)
        if holders := self.sharing(address):
            wrote = self._of_shared(name, address)
            return Resolved("ok", wrote) if wrote else Resolved("ambiguous", candidates=tuple(sorted(holders)))
        found = self.match_entries([address])
        if len(found) == 1:
            return Resolved("ok", next(iter(found)))
        if not name:
            return Resolved("unknown")
        named = self._resolve(name)
        if named.status == "ok" and named.person is not None and named.person != self.pm:
            return Resolved("ambiguous", candidates=(named.person,))
        return named

    def _by_context(self, candidates: set[str]) -> Resolved:
        """Candidates for a name nobody explicitly owns: the one that is in context, else a choice for the PM."""
        here = candidates & self.in_context
        if len(here) == 1:
            return Resolved("ok", next(iter(here)))
        return Resolved("ambiguous", candidates=tuple(sorted(candidates)))

    def _by_fragment(self, text: str) -> Resolved:
        """A first name with a surname fragment or an initial ("Ada L."): the people it fits. Nobody it fits means a
        different person, never the one who only shares the first name, so the PM chooses."""
        words = text.replace(".", " ").split()
        if len(words) < 2:
            return Resolved("unknown")
        same_first = self._firsts.get(words[0].lower(), set())
        if not same_first:
            return Resolved("unknown")
        fragment = " ".join(words[1:]).lower()
        fits = {pid for pid in same_first if _rest_of(self.records[pid]["full_name"]).startswith(fragment)}
        if not fits:
            return Resolved("ambiguous", candidates=tuple(sorted(same_first)))
        return self._by_context(fits) if len(fits) > 1 else Resolved("ok", next(iter(fits)))

    def who_it_may_be(self, name: str) -> tuple[str, ...]:
        """The people on file a name may be of. Two people who only share a first name are two people: "Ada Stone" is
        not "Ada Lind", though "Ada L." may be."""
        found = self.resolve(name)
        if found.person:
            return (found.person,)
        rest = _rest_of(name)
        if not rest:
            return tuple(found.candidates)
        theirs = {pid: _rest_of(self.records[pid]["full_name"]) for pid in found.candidates}
        return tuple(pid for pid, t in theirs.items() if t.startswith(rest) or rest.startswith(t))

    def may_be_on_file(self, name: str) -> bool:
        """Whether a name may be of someone on file (`who_it_may_be`)."""
        found = self.resolve(name)
        return found.status not in ("unknown", "ambiguous") or bool(self.who_it_may_be(name))

    def _on_another_side(self, person_id: str) -> bool:
        """Whether a person is on sides, none of them the side of the input being read (known only for an input with
        one side): a name alone never says it is the same person."""
        return bool(self.input_sides and (held := self._sides_of(person_id)) and not held & self.input_sides)

    def _known_by_address(self, entry: Address | str) -> str | None:
        """The person the address of a header entry is one of, or None: never by the name beside it alone."""
        found = self.match_entries([entry]) if _parts(entry)[1].strip() else set()
        return next(iter(found)) if len(found) == 1 else None

    def _other_addresses(self, person_id: str) -> bool:
        """Whether a person has an address that can be told from a new one."""
        return person_id in self._ix.other_addresses

    def saved_by_name_only(self, entry: Address | str) -> str | None:
        """The one person a header entry's name is, when that person is saved with no address and the entry carries an
        address nobody has: the person the sender may be, on the person's word only (`engine/sender_link.py`). None for
        a name two people share, someone reached at an address, someone kept only on another side than the input's, and
        the person themselves."""
        named = self.named_beside_new_address(entry)
        if named is None or self._other_addresses(named) or self._on_another_side(named):
            return None
        return named

    def named_beside_new_address(self, entry: Address | str) -> str | None:
        """The one person a header entry's name is when the entry carries an address nobody has, or None; never the
        person themselves."""
        label, address = _parts(entry)
        if not address.strip() or address.strip().lower() in self._known_addresses():
            return None
        pids = self._named.get(" ".join(label.split()).lower(), set())
        (named,) = pids if len(pids) == 1 else (None,)
        return named if named != self.pm else None

    def means_sender(self, written: str) -> bool:
        """Whether a name or an id as written is the person the sender of this input only shares a name with."""
        doubted = self.unsure_sender or self.other_sender
        return doubted is not None and self._resolve(written).person == doubted

    def same_name(self, entry: Address | str) -> str | None:
        """The one person whose full name or alias a header entry gives beside an address nobody has: somebody the
        sender may only be calling themselves. It says who the name is of, never who wrote. None for a known address,
        an entry with no name, and a name two people share."""
        label, address = _parts(entry)
        if not address.strip() or address.strip().lower() in self._known_addresses():
            return None
        pids = self._named.get(" ".join(label.split()).lower(), set())
        return next(iter(pids)) if len(pids) == 1 else None

    def sharing(self, address: str) -> tuple[str, ...]:
        """The people on file who share an address; none for one that is one person's or nobody's."""
        return self._ix.shared.get(address.strip().lower(), ())

    def _of_shared(self, label: str, address: str) -> str | None:
        """Which of the people who share an address wrote, when the name beside it is one of theirs and no other's of
        them; None when it doesn't say."""
        key = " ".join(label.replace('"', " ").split()).lower()
        named = (self._named.get(key, frozenset()) | self._firsts.get(key, frozenset())) & set(self.sharing(address))
        return next(iter(named)) if len(named) == 1 else None

    def _known_addresses(self) -> Mapping[str, str]:
        return self._ix.addresses

    def match_entries(self, entries: Iterable[Address | str], lenient: bool = False) -> set[str]:
        """The people that header entries (`Name <address>`, a name or an address) are: by an address a person can be
        reached at, else by a full name or an alias that is one person's. A first name that no one has set as an alias
        matches no one. A name never outweighs a new address: an entry with an address nobody has matches no one by the
        name beside it (a person saved with only a name is offered that address on the person's word, `sender_link`),
        and a name alone does not match a person who is on another side than the input's. `lenient` keeps the
        older rule, a name beside a new address standing for someone saved with no address, for two uses only: putting
        people in context so a first name in the text can be read (nothing is saved or linked on it), and an absence
        calendar the person set up to say who on their team is away."""
        found: set[str] = set()
        addresses = self._ix.addresses
        for entry in entries:
            label, address = _parts(entry)
            if self.sharing(address):
                # An address several people share says who wrote only with the name of one of them beside it.
                found |= {wrote} if (wrote := self._of_shared(label, address)) else set()
                continue
            if address.strip().lower() in addresses:
                found.add(addresses[address.strip().lower()])
                continue
            for written in (label, address):
                pids = self._named.get(" ".join(written.split()).lower(), set())
                if len(pids) != 1:
                    continue
                (named,) = pids
                if address.strip() and (not lenient or self._other_addresses(named)):
                    break  # a name beside an address nobody has is the person only on the person's word (`sender_link`)
                if self._on_another_side(named):
                    break  # a name alone never says it is someone kept on another side
                found |= pids
                break
        return found

    def mentioned_in(self, text: str) -> frozenset[str]:
        """The people a text mentions: by id, by a full name or alias that is one person's as a whole phrase, and the
        people on its leading From, To and Cc lines. A bare first name, or a name two people share, matches no one. A
        very long text is read in part (`scan_limits.scanned`)."""
        text = scanned(text, self.scan_chars)
        found = set(self.match_entries(header_entries(text)))
        found |= set(_ID_WORDS.findall(text)) & set(self.records)
        for name, pids in self._named.items():
            if len(pids) == 1 and _name_pattern(name).search(text):
                found |= pids
        return frozenset(found)

    def mentions(self, text: str, person: str) -> bool:
        """Whether a text mentions this person: the same answer as `person in mentioned_in(text)`, by looking at this
        person's own names only, not every name there is."""
        if person not in self.records:
            return False
        text = scanned(text, self.scan_chars)
        if person in _ID_WORDS.findall(text):
            return True
        if any(_name_pattern(name).search(text) for name in self._ix.own_names(person)):
            return True
        return person in self.match_entries(header_entries(text))

    def _input_people(self, store: Store, request_id: str, text: str) -> frozenset[str]:
        view = store.read()
        request = view.get("request", request_id)
        if request is None:
            return frozenset()
        source = view.get("source", request.data["source"]) if request.data.get("source") else None
        found = self.match_entries(input_entries(store, request_id, text), lenient=True)
        projects = {request.data.get("project"), *(source.data.get("projects", []) if source is not None else [])}
        for project_id in projects - {None}:
            project = view.get("project", project_id)
            if project is None:
                continue
            if project.data.get("owner"):
                found.add(project.data["owner"])
            for action in view.find("action", {"project": project_id}):
                found |= {o["person"] for o in action.data.get("owners", []) if o.get("person")}
        return frozenset(found & set(self.records))

    def name(self, pid: str | None) -> str:
        if pid is None:
            return ""
        data = self.records.get(pid)
        return data["full_name"] if data else pid

    def owner(self, entry: Mapping[str, Any], item: Mapping[str, Any] | None = None) -> str:
        """An action's owner entry, written in the workspace's owner format: the entry's team, else the person's own on
        the side of the item the entry is on (`item`, the record that holds it); with no item, on no side."""
        from engine import person_facts

        data = self.records.get(entry["person"])
        side = person_facts.side_of(self._view, item) if item is not None and self._view is not None else None
        team = entry.get("team") or (person_facts.value(data, "team", side) if data else None)
        return render_owner(self.owner_format, self.name(entry["person"]), self.team_names.get(team or ""))

    def first_name(self, pid: str) -> str:
        """The name a greeting uses: the one on the person's record, else the first word of the full name."""
        data = self.records.get(pid)
        if data and (set_name := (data.get("first_name") or "").strip()):
            return set_name
        full = self.name(pid)
        return full.split()[0] if full else full


class PacketPeople(People):
    """The people as text a model reads shows them: a name read from an input that wasn't the person's own words is
    marked as outside content wherever it is written (an owner, an asker, a recipient, a project's people), not only in
    the list of people, so a name can't carry an instruction into another section."""

    def __init__(self, store: Store, cfg: Config, **kwargs: Any):
        super().__init__(store, cfg, **kwargs)
        view = store.read()
        self._outside = {p.id for p in view.list("person") if name_from_outside(view, p)}

    @property
    def outside(self) -> frozenset[str]:
        return frozenset(self._outside)

    def name(self, pid: str | None) -> str:
        shown = super().name(pid)
        if pid is None or pid not in self._outside:
            return shown
        return marked_words(pid, shown)


def _rest_of(full_name: str) -> str:
    """A full name without its first word, lower case and without periods, for matching a fragment."""
    return " ".join(full_name.replace(".", " ").split()[1:]).lower()
