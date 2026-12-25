"""What the walkthrough's people step needs from the mail the sources already read, and its typed and pasted lists
(design 7.8). Who the person writes to is read from the contact tally (`engine.contact_tally`) and who is a person to
them is the assistant's reading (`engine.person_look`, offers the step shows); nothing here decides it. This module
holds what the tally and the step share: the mail sources, the person's own addresses, the people already on file, and
the senders the person set aside, and reads a typed or pasted list of names. Reads only: adding someone is the People
route's own add.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

from engine.connectors import CORE, declared_reads, reads
from engine.contacts import all_values
from engine.mail_addresses import name_and_address
from engine.names import is_full_name
from engine.set_aside import by_person


def _name_of(display: str, address: str) -> str:
    """The name a mail header shows for someone, else one made from the words of the address before the @."""
    shown = re.sub(r"\s+", " ", display.replace('"', "")).strip()
    if shown and "@" not in shown:
        return shown
    return " ".join(w.capitalize() for w in re.split(r"[._+-]+", address.split("@", 1)[0]) if w)


def _mail_sources(store: Any, cfg: Any) -> list[Any]:
    said = declared_reads({**CORE, **store.plugins.connectors()})
    return [s for s in cfg.watch.sources if s.enabled and "mail" in (reads(s.connector, said) or [])]


def _own_addresses(store: Any, cfg: Any, sources: list[Any]) -> set[str]:
    """The addresses that are the person's own: those on their record and the accounts the mail sources read as."""
    own: set[str] = set()
    person = cfg.workspace.user.person
    record = store.read().get("person", person) if person else None
    own.update(v.lower() for v in (all_values(record.data.get("how_to_reach")) if record else []))
    for s in sources:
        for value in (s.account, s.settings.get("user")):
            if value:
                own.add(str(value).lower())
    return own


def _known(store: Any) -> tuple[set[str], set[str]]:
    """The addresses and the names (full names and aliases, lower case) of the people already on file."""
    addresses: set[str] = set()
    names: set[str] = set()
    for p in store.read().list("person"):
        addresses.update(v.lower() for v in all_values(p.data.get("how_to_reach")))
        names.update(n.lower() for n in [p.data["full_name"], *p.data.get("aliases", [])] if n)
    return addresses, names


_PERSON_WORD = re.compile(r"^[^\W\d_][^\W\d_'\u2019.-]*(?:['\u2019.-][^\W\d_]+)*\.?$")


def _parsed(entry: str) -> tuple[str, str]:
    """The shown name and the lower-case address of one header entry; the address is empty when it holds none."""
    display, address = name_and_address(entry)
    address = address.strip().lower()
    return display, address if "@" in address else ""


def _set_aside(store: Any, cfg: Any, sources: list[Any]) -> tuple[set[str], set[str]]:
    """The addresses and domains the person set aside: the senders and domains of their own set-aside rules, and the
    senders of mail they set aside by hand or deleted. Mail the assistant's sorting set aside never counts: a sender it
    set one message aside for is still someone the person deals with."""
    addresses: set[str] = set()
    domains: set[str] = set()
    for rule in cfg.watch.triage:
        if rule.kind == "sender-rule" and rule.set_aside in ("sales", "notices"):
            addresses.update(str(a).strip().lower() for a in rule.params.get("senders") or [])
            domains.update(str(d).strip().lower().removeprefix("@") for d in rule.params.get("domains") or [])
    view = store.read()
    for s in sources:
        for snap in view.find("snapshot", {"source": s.id}):
            message = snap.data.get("message") or {}
            _, sender = _parsed(str(message.get("sender") or ""))
            mark = snap.data.get("set_aside")
            if sender and ((mark and by_person(mark)) or snap.data.get("deleted")):
                addresses.add(sender)
    return addresses, domains


def _mail_marks(store: Any, cfg: Any, sources: list[Any]) -> tuple[set[str], set[str]]:
    """The addresses whose mail the service marks bulk and those whose mail is of a kind the app tracks (a bill, an
    order, a delivery): hints for the assistant's reading, never reasons to leave anyone out. Read from the messages
    taken in and from the headers kept of the year before them, so a sender only the headers show carries its marks."""
    from engine.mail_kinds import kind_of

    bulk: set[str] = set()
    tracked: set[str] = set()
    view = store.read()
    for s in sources:
        for snap in [*view.find("snapshot", {"source": s.id}), *view.find("mail_header", {"source": s.id})]:
            message = snap.data.get("message") or {}
            _, sender = _parsed(str(message.get("sender") or ""))
            if not sender:
                continue
            if message.get("bulk"):
                bulk.add(sender)
            if kind_of(cfg.watch.mail_kinds, sender, str(snap.data.get("title") or ""), ""):
                tracked.add(sender)
    return bulk, tracked


#: The longest relation or part a pasted line may give after the name.
_RELATION_LIMIT = 60
#: A name followed by an address in angle brackets, then optionally how they relate (after a comma, semicolon or dash).
_ANGLE_FORM = re.compile(
    r"^(?P<name>[^<>]*?)\s*<(?P<address>[^<>@\s]+@[^<>@\s]+)>\s*(?:[,;]|\s[-\u2013\u2014]\s)?\s*(?P<relation>.*)$"
)
#: The mark between a name and how they relate: a comma, a semicolon, or a spaced dash.
_RELATION_MARK = re.compile(r"\s*(?:[,;]|\s[-\u2013\u2014]\s)\s*")
_BARE_ADDRESS = re.compile(r"^[^\s@<>,;]+@[^\s@<>,;]+$")


#: The most words a person's name is read as: a long real name is a name, not a line to drop.
_NAME_WORDS_MOST = 8


#: One-word names for a relative, which are a person's name as people use them ("Mom") though they are one word.
_RELATIVE_NAMES = frozenset(
    {
        "mom", "mum", "mommy", "mummy", "mama", "mother", "dad", "daddy", "papa", "father", "grandma", "grandpa",
        "granny", "grandmother", "grandfather", "nana", "nan", "gran", "grandad", "aunt", "auntie", "uncle",
    }
)  # fmt: skip


def reads_as_a_person(name: str, company_words: frozenset[str] = frozenset(), *, full: bool = True) -> bool:
    """Whether typed words read as a person's name: a first and a last name (two to eight words, or one when `full` is
    false or the word names a relative, such as Mom) made of letters (a hyphen, apostrophe or full stop inside is
    fine). Numbers, marks, web addresses, a line in capitals only and a line holding a word that names a company
    (`company_words`, lower case) don't. The one rule for a name typed or pasted into a list."""
    parts = name.split()
    # A relative's one word ("Mom") is a name; any other single word is not, unless the line gave an address.
    relative = len(parts) == 1 and parts[0].lower().strip(".") in _RELATIVE_NAMES
    if not (1 <= len(parts) <= _NAME_WORDS_MOST) or (full and len(parts) < 2 and not relative):
        return False
    if not all(_PERSON_WORD.match(w) for w in parts):
        return False
    if any(w.lower().strip(".") in company_words for w in parts):
        return False
    return not (len(parts) > 1 and all(w.isupper() and len(w) > 1 for w in parts))


@dataclass(frozen=True)
class Pasted:
    """One line of a pasted list: the `name`, the `address` when the line gave one, and how they relate (or their part)
    when it said."""

    name: str
    address: str | None = None
    relation: str | None = None

    def written(self) -> str:
        """The line as a list holds it, read back as the same person."""
        who = f"{self.name} <{self.address}>" if self.address else self.name
        return f"{who}, {self.relation}" if self.relation else who


@dataclass(frozen=True)
class PastedList:
    """What a pasted list holds: the people it reads as, and the lines left out because they don't read as a person."""

    people: list[Pasted]
    left_out: list[str]


def _relation_of(words: str) -> str | None:
    said = re.sub(r"\s+", " ", words).strip().strip(",;").strip()
    return said[:_RELATION_LIMIT].strip() if re.search(r"[^\W\d_]", said) else None


def _pasted_line(line: str, company_words: frozenset[str] = frozenset()) -> Pasted | None:
    """The person one cleaned line reads as, or None when it doesn't read as one."""
    angled = _ANGLE_FORM.match(line)
    if angled:
        display, address, rest = angled["name"], angled["address"].strip().lower(), angled["relation"]
    else:
        head, rest = (_RELATION_MARK.split(line, maxsplit=1) + [""])[:2]
        head = head.strip()
        display, address = ("", head.lower()) if _BARE_ADDRESS.match(head) else (head, "")
    name = _name_of(display.replace('"', ""), address) if address else display
    name = re.sub(r"\s+", " ", name).strip()
    # A line that gives an address is known by it, so its name may be one word; a typed name is a first and a last.
    if not reads_as_a_person(name, company_words, full=not address):
        return None
    return Pasted(name, address or None, _relation_of(rest))


def parse_list(text: str, company_words: frozenset[str] = frozenset()) -> PastedList:
    """The people in a pasted list, one per line: a name, `Name <address>` or a bare address (the name its words make),
    each optionally followed by how they relate (`Name, my sister`, `Name - my sister`, `Name; my sister`). Any list
    mark (a dash, bullet or number) is dropped. A line that doesn't read as a person (numbers, marks, a web address) is
    left out and listed. Blank lines and repeats of a name or an address (ignoring capitals) are merged, but two full
    names with one address are two people. Everyone in the list is read, however long it is."""
    found: list[Pasted] = []
    left_out: list[str] = []
    seen: dict[str, int] = {}  # a name or address (lower case) -> where its person is in `found`
    for raw in text.splitlines():
        line = re.sub(r"^\s*(?:[-*\u2022]|\d+[.)])\s*", "", raw).strip().rstrip(",;").strip()
        if not line:
            continue
        person = _pasted_line(line, company_words)
        if person is None:
            left_out.append(re.sub(r"\s+", " ", line))
            continue
        # A line with an address is known by its address, and repeats of it merge; a line with only a name is known by
        # the name, and merges only with another name-only line of that name. A name never joins a name-only row to a
        # contact with an address, nor two contacts with different addresses: who a name means is asked (`classify`).
        # Two full names with one address are two people who share it.
        key, called = f"@{person.address}" if person.address else "", f"name:{person.name.lower()}"
        at = seen.get(key or called)
        if key and at is not None and is_full_name(person.name) and is_full_name(found[at].name):
            at = seen.get(key + called)
        if at is not None:
            # A repeat is the same person: what it adds (how they relate) is kept on the first.
            first = found[at]
            found[at] = Pasted(first.name, first.address, first.relation or person.relation)
            continue
        seen.setdefault(key or called, len(found))
        seen[key + called] = len(found)
        found.append(person)
    return PastedList(found, left_out)


@dataclass(frozen=True)
class Match:
    """Someone a pasted line might be: what an answer names them by (their id, or the place in the list of a contact in
    the same paste), their id (None for a contact in the same paste, not on file yet), name, address (when they have
    one) and side names."""

    key: str
    id: str | None
    name: str
    address: str | None
    sides: list[str]


@dataclass(frozen=True)
class Classified:
    """One pasted line and what is done with it: `on_file` (its address is a person's, whose id is `holder`: nobody is
    added), `new` (added) or `ask` (a name someone on file already has: nothing is saved until the person says), with
    who it might be."""

    line: Pasted
    kind: Literal["on_file", "new", "ask"]
    matches: list[Match]
    holder: str | None = None

    def answered(self, answer: str | None) -> Match | None:
        """Who the person said the line is: the one it might be, for `same`, or the one the answer names among several.
        None when they said someone else, said nothing, or said `same` of several (which one isn't said)."""
        if answer == "same":
            return self.matches[0] if len(self.matches) == 1 else None
        return next((m for m in self.matches if m.key == answer), None)


#: How an answer names a contact in the same paste: this, then the contact's place in the list (from 0).
_LINE_KEY = "line:"


def line_of(match: Match) -> int | None:
    """The place in the list of a match that is a contact in the same paste; None for someone on file."""
    return int(match.key.removeprefix(_LINE_KEY)) if match.id is None else None


def _plain(name: str) -> str:
    return " ".join(name.split()).lower()


def classify(view: Any, cfg: Any, lines: list[Pasted]) -> list[Classified]:
    """What each pasted line is, the one rule the preview and the save both use (`likely_same.compare`). The name and
    the address of someone on file are that person, so nobody is added for the line and a list pasted twice adds nobody
    twice. A name alone never says who someone is (design 5.1): a line whose name someone on file has, whatever their
    side and whether or not the line gives a new address, is asked about, and so is one with someone's address and
    another name, unless several people are known to share that address, and a line with no address when a contact of
    the same name in this same paste has one (a match with no id yet)."""
    from engine import likely_same
    from engine import sides as side_rules

    people = {p.id: p for p in view.list("person") if not p.data.get("forgotten_on")}
    shared = likely_same.shared_ways({pid: p.data for pid, p in people.items()})
    place = {pid: at for at, pid in enumerate(people)}
    # Only someone who shares a name or an address with a line can be the same, so a long list stays quick.
    by_word: dict[str, list[str]] = {}
    for p in people.values():
        words = [p.data.get("full_name"), *(p.data.get("aliases") or []), *all_values(p.data.get("how_to_reach"))]
        for word in {likely_same.squash(w) for w in words} - {""}:
            by_word.setdefault(word, []).append(p.id)
    pasted: dict[str, list[int]] = {}
    for at, line in enumerate(lines):
        if line.address:
            pasted.setdefault(_plain(line.name), []).append(at)
    names = side_rules.side_names(view, cfg)
    out: list[Classified] = []
    for line in lines:
        given = [line.address] if line.address else []
        found: list[Match] = []
        holder: str | None = None
        near = {pid for w in (line.name, *given) for pid in by_word.get(likely_same.squash(w), [])}
        for p in (people[pid] for pid in sorted(near, key=place.__getitem__)):
            known = [n for n in [p.data.get("full_name"), *(p.data.get("aliases") or [])] if n]
            reach = all_values(p.data.get("how_to_reach"))
            verdict = likely_same.compare([line.name], given, known, reach, shared)
            if verdict == "different":
                continue
            if verdict == "same" and line.address in {v.lower() for v in reach}:
                holder = holder or p.id
            theirs = side_rules.person_sides(view, cfg, p.data)
            found.append(
                Match(
                    p.id,
                    p.id,
                    str(p.data.get("full_name") or ""),
                    reach[0] if reach else None,
                    [names.get(i, i) for i in theirs],
                )
            )
        if holder is not None:
            out.append(Classified(line, "on_file", [], holder))
            continue
        for at in pasted.get(_plain(line.name), []) if not line.address else []:
            found.append(Match(f"{_LINE_KEY}{at}", None, lines[at].name, lines[at].address, []))
        out.append(Classified(line, "ask" if found else "new", found))
    return out


def company_words_of(cfg: Any) -> frozenset[str]:
    """The words that name a company or a service rather than a person, from the settings (lower case)."""
    return frozenset(w.strip().lower() for w in cfg.ui.walkthrough.not_people_names if w.strip())


def parse_pasted(text: str) -> list[Pasted]:
    """The people in a pasted list (see `parse_list`), without the lines left out."""
    return parse_list(text).people
