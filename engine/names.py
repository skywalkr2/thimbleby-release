"""Name resolution at the boundary (design 6.11): names become person ids once, where they come in.

An id passes. A full name or alias that matches one person becomes that id. The PM's aliases become the PM. A first
name resolves only for a person in the input's context: the PM, the people on the message (its sender and the others
on it), and the people of the project the input is about. A first name with a different initial or surname fragment
resolves only to a person that fragment fits. Anything else is ambiguous or unknown, and the op waits for the PM.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from email.utils import parseaddr
from functools import lru_cache
from typing import Any, Literal

from engine.config import Config
from engine.contacts import all_values
from engine.language_words import language_words, shipped
from engine.origin import marked_words, name_from_outside
from engine.storage import Store, frozen


@dataclass(frozen=True)
class Resolved:
    """`ambiguous`: one or more people might be meant and the name and the context don't settle which; `candidates`
    are the people to choose from. `unknown`: nobody fits."""

    status: Literal["ok", "ambiguous", "unknown"]
    person: str | None = None
    candidates: tuple[str, ...] = ()


_ID_WORDS = re.compile(r"[A-Z]+-\d+")
_ADDRESS = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_HEADER = re.compile(r"^([A-Za-z][A-Za-z-]*):[ \t]*(.*)$")
_PEOPLE_HEADERS = ("from", "to", "cc")


def header_entries(text: str) -> list[str]:
    """The people named in a message's leading header block (From, To and Cc lines, with their folded continuation
    lines), each as written: a name, an address, or `Name <address>`. The block ends at the first blank line, so
    quoted headers further down are not read."""
    values: dict[str, list[str]] = {}
    current: str | None = None
    for line in text.lstrip("\n").splitlines():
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
            for piece in re.split(r",(?![^<]*>)", value):
                written = " ".join(piece.split())
                if written and written not in entries:
                    entries.append(written)
    return entries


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


def entry_parts(entry: str) -> tuple[str, str]:
    """A header entry as (name, address): `Name <address>`, an address alone, or a name alone."""
    return _parts(entry)


@lru_cache(maxsize=1 << 16)
def _parts(entry: str) -> tuple[str, str]:
    """A header entry as (name, address): `Name <address>`, an address alone, or a name alone (a pure function of the
    text, so each entry is read once, whatever asks)."""
    label, address = parseaddr(entry) if "<" in entry or "@" in entry else ("", "")
    if not label and not address:
        return " ".join(entry.split()), ""
    return label, address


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
        self.addresses, self.other_addresses, self.exact = _address_maps(records)
        self.single_names: dict[str, tuple[str, ...]] | None = None
        if frozen.FREEZE_SHARED:
            self.named, self.firsts, self.index = (frozen.freeze(m) for m in (self.named, self.firsts, self.index))
            self.addresses = frozen.freeze(self.addresses)
            self.exact = frozen.freeze(self.exact)

    def own_names(self, pid: str) -> tuple[str, ...]:
        """The names (lower case) that are this person's alone: a full name or alias no one else has."""
        if self.single_names is None:
            owned: dict[str, list[str]] = {}
            for name, pids in self.named.items():
                if len(pids) == 1:
                    owned.setdefault(next(iter(pids)), []).append(name)
            self.single_names = {k: tuple(v) for k, v in owned.items()}
        return self.single_names.get(pid, ())


def _address_maps(records: Mapping[str, Any]) -> tuple[dict[str, str], frozenset[str], dict[str, list[str]]]:
    """The person each address reaches (a later person wins a shared one), the people who have an address, and the
    people by their full name in lower case."""
    addresses: dict[str, str] = {}
    other: set[str] = set()
    exact: dict[str, list[str]] = {}
    for pid, data in records.items():
        for value in all_values(data.get("how_to_reach")):
            if "@" in value:
                addresses[value.strip().lower()] = pid
                other.add(pid)
        exact.setdefault(data["full_name"].lower(), []).append(pid)
    return addresses, frozenset(other), exact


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
        self._sides: dict[str, frozenset[str]] | None = None
        self._sides_args = (store, cfg)

    def sides_of_person(self) -> dict[str, frozenset[str]]:
        """Every person's sides, worked out the first time they are asked for."""
        if self._sides is None:
            from engine import sides

            store, cfg = self._sides_args
            with store.read_scope():
                view = store.read()
                self._sides = {
                    pid: frozenset(sides.person_sides(view, cfg, d)) for pid, d in self.index.records.items()
                }
        return self._sides


class People:
    def __init__(self, store: Store, cfg: Config, *, context: Iterable[str] = ()):
        view = store.read()
        shared: _SharedPeople = view.derived(("people", id(cfg)), lambda: _SharedPeople(store, cfg))
        self._shared = shared
        self._adopt(shared.index, cfg.workspace.user.person, context)
        self.own_addresses = shared.own_addresses
        self.owner_format = shared.owner_format
        self.team_names = shared.team_names
        self._view = view
        self.own_life = shared.own_life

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
        people = cls(store, cfg)
        people._sides_of_person = people._shared.sides_of_person()
        request = store.read().get("request", request_id)
        if request is not None:
            from engine import provenance

            placed, unknown = provenance.request_sides(store, cfg, request.data)
            people.input_sides = placed if placed and not unknown else None
        if not learns:
            people._firsts = {}
            return people
        people.in_context = people.in_context | people._input_people(store, request_id, text)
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
        self.in_context: frozenset[str] = frozenset(context) | ({pm} if pm else frozenset())
        # The sides of the input being read, and of each person, when `for_input` knows them: a name alone doesn't match
        # a person who is on another side.
        self.input_sides: frozenset[str] | None = None
        self._sides_of_person: dict[str, frozenset[str]] | None = None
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
        ix.addresses, ix.other_addresses, ix.exact = _address_maps(self.records)
        ix.single_names = None

    def resolve(self, name: str) -> Resolved:
        text = " ".join(name.split())
        if text in self.records:
            return Resolved("ok", text)
        if address := _ADDRESS.search(text):
            # An address says who on its own; one nobody has leaves the name written beside it to decide.
            if self.pm and address.group(0).strip().lower() in self.own_addresses:
                return Resolved("ok", self.pm)
            found = self.match_entries([address.group(0)])
            if len(found) == 1:
                return Resolved("ok", next(iter(found)))
            rest = " ".join(re.sub(r"[<>()]", " ", _ADDRESS.sub(" ", text)).split())
            if not rest:
                return Resolved("unknown")
            named = self.resolve(rest)
            if named.status == "ok" and named.person != self.pm and self._other_addresses(named.person):
                # The name is a person reached at other addresses, and this address is nobody's: who is this?
                return Resolved("ambiguous", candidates=(named.person,))
            return named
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

    def _on_another_side(self, person_id: str) -> bool:
        """Whether a person is on sides, none of them the side of the input being read (known only for an input with
        one side): a name alone never says it is the same person."""
        held = self._sides_of_person.get(person_id) if self._sides_of_person is not None else None
        return bool(self.input_sides and held and not (held & self.input_sides))

    def _other_addresses(self, person_id: str) -> bool:
        """Whether a person has an address that can be told from a new one."""
        return person_id in self._ix.other_addresses

    def saved_by_name_only(self, entry: str) -> str | None:
        """The one person a header entry's name is, when that person is saved with no address and the entry carries an
        address nobody has: the person the sender may be, on the person's word only (`engine/sender_link.py`). None for
        a name two people share, someone reached at an address, someone kept only on another side than the input's, and
        the person themselves."""
        label, address = _parts(entry)
        if not address.strip() or address.strip().lower() in self._known_addresses():
            return None
        pids = self._named.get(" ".join(label.split()).lower(), set())
        if len(pids) != 1:
            return None
        (named,) = pids
        if named == self.pm or self._other_addresses(named) or self._on_another_side(named):
            return None
        return named

    def _known_addresses(self) -> Mapping[str, str]:
        return self._ix.addresses

    def match_entries(self, entries: Iterable[str], lenient: bool = False) -> set[str]:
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
        people on its leading From, To and Cc lines. A bare first name, or a name two people share, matches no one."""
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
