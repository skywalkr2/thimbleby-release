"""Who something is from, and which side of the person's life they are on (design 6.7, "Show it and ask").

An item the assistant could not place is made at once with that part open (`sides.file_by_people` never guesses), and
the person is asked about whoever it came from, not about the item: which side someone new is on, when the message
gives their full name and address and nobody on file could be them; else first who it is from, when that isn't sure,
then which side that person is on, when they have none. Nobody is added until the person answers. The answer is kept on
the person's own record (their address or other spelling, and their place on that side), so everything of theirs that
waits is filed from it in the same step, and what they send next is filed with no question. A sender that is a machine
or a business is asked about once by its address, and the answer is the rule that says where its mail goes. The item
itself is asked about only when knowing the sender can't tell: they are on several sides, the people on the item are on
different ones, nobody sent it, or the receiving mail service found the sender forged. An answer about a forged message
files that message and teaches nothing. What the person wrote themselves turns on whoever it is about in the same way:
first who they are, then their side, which files all of it; a note that names nobody is one question for the whole note.

The questions are worked out from the records each time they are read; none is stored. One question stands for one
sender, however many items wait for it. Only a to-do or a question is worth asking about: facts and notes of the same
sender wait with it and are filed with it. A workspace with no side beside the person's own life asks nothing."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from engine import filing, likely_same, sender_rules, sides, whose_answers
from engine.contacts import all_values, reach_lists, without_value
from engine.names import People, entry_parts, is_full_name
from engine.people_to_add import name_key
from engine.storage import StoreError, WriteContext
from engine.unfiled import KINDS, Unfiled, file_ops, unfiled
from engine.whose_answers import SIGNAL_KIND, Given

#: The kinds of item a question is asked for; the others wait beside them.
_ASKED = ("action", "question")
_ENGINE = WriteContext(actor="engine", trust="trusted", op="whose.settle")


@dataclass(frozen=True)
class Sender:
    """Who an item came from. `person` is the one on file it is known to be. With none, `address` and `name` are what
    the message gave, both empty when it names nobody."""

    person: str | None = None
    address: str = ""
    name: str = ""
    forged: bool = False
    #: The person's own words: nobody else sent them.
    own: bool = False


@dataclass(frozen=True)
class Candidate:
    """Someone on file it may be from, and why: they share the name, their first name fits, the address has their name
    in it, they write from the same domain, or the words mention them."""

    person: str
    name: str
    why: Literal["name", "first_name", "address", "domain", "mentioned"]


@dataclass
class Ask:
    """One question. `about` is new (which side someone is on whom the message names in full and nobody on file could
    be), who (whom it is from), side (which side `person` is on), sender (which side mail from this address is for) or
    item (which side these items are for)."""

    key: str
    about: Literal["new", "who", "side", "sender", "item"]
    items: list[Unfiled] = field(default_factory=list)
    person: str | None = None
    #: The sender as the message gives it: a name, else the address; empty when it names nobody.
    name: str = ""
    address: str = ""
    forged: bool = False
    candidates: list[Candidate] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    #: For which side someone is on: the keys of the questions of who they are that were asked before it, whose place it
    #: takes on Today.
    replaces: list[str] = field(default_factory=list)

    @property
    def unknown(self) -> bool:
        """Whether nobody on file is known to have sent it."""
        return self.about in ("new", "who")

    @property
    def since(self) -> str:
        return min((i.created_at for i in self.items), default="")


# ---- who a message is from -------------------------------------------------------------------------------------------


def _source_of(view: Any, data: dict[str, Any]) -> Any | None:
    ref = filing._source_of(data)
    return view.get("source", ref) if ref and ref != "note" else None


def forged(view: Any, source: str | None) -> bool:
    """Whether the mail service that received this input found that its sender's address isn't really theirs."""
    found = view.get("source", source) if source else None
    return found is not None and (found.data.get("watched") or {}).get("sender_verified") is False


def _entry(view: Any, source: Any) -> str:
    """The From entry of a saved input as written: its snapshot's, else the one it was handed in with."""
    message = _message(view, source.data)
    return str(message.get("sender") or source.data.get("sender") or "").strip()


def _message(view: Any, data: dict[str, Any]) -> dict[str, Any]:
    watched = data.get("watched") or {}
    if not watched.get("source") or not watched.get("key"):
        return {}
    snap = next(iter(view.find("snapshot", {"source": watched["source"], "key": watched["key"]})), None)
    return (snap.data.get("message") if snap is not None else None) or {}


def _is_entry(view: Any, source: Any) -> bool:
    """Whether a saved input is an entry of a watched calendar: something nobody sent, unless it names who did."""
    watched = (source.data.get("watched") if source is not None else None) or {}
    if not watched.get("source") or not watched.get("key"):
        return False
    snap = next(iter(view.find("snapshot", {"source": watched["source"], "key": watched["key"]})), None)
    return snap is not None and bool(snap.data.get("event"))


def participants(view: Any, source_id: str | None) -> list[str]:
    """Everybody a saved message's service lists as on it, its header lines aside; nobody for anything else."""
    source = view.get("source", source_id) if source_id else None
    return list(_message(view, source.data).get("participants") or []) if source is not None else []


def sender_of(view: Any, people: People, source: Any | None) -> Sender:
    """Who a saved input is from: whoever the person said, themselves for their own words, nobody that can be told for
    a forged message, else the one person on file its From entry is."""
    if source is None:
        return Sender(own=True)
    data = source.data
    if data.get("from_person"):
        return Sender(person=data["from_person"])
    watched = data.get("watched") or {}
    if watched.get("by_you") or (people.pm and data.get("author") == people.pm) or data.get("trust") == "trusted":
        return Sender(own=True)
    label, address = entry_parts(_entry(view, source))
    name, address = " ".join(label.replace('"', " ").split()), address.strip().lower()
    if name.casefold() == address:
        name = ""
    if watched.get("sender_verified") is False:
        return Sender(address=address, name=name, forged=True)
    if not address and not name:
        said = data.get("author") or watched.get("credited_to")
        return Sender(person=said if said in people.records else None)
    found = people.resolve(f"{name} <{address}>" if address else name)
    if found.status == "ok" and found.person == people.pm:
        return Sender(own=True)
    return Sender(person=found.person if found.status == "ok" else None, address=address, name=name)


def _is_service(view: Any, cfg: Any, sender: Sender) -> bool:
    """Whether an address is a machine's, a shared desk's or a business's by its own marks, so the question is about
    its mail and not about who the person behind it is."""
    from engine import contact_tally, organizations

    local, _, domain = sender.address.partition("@")
    if not domain:
        return False
    settings = cfg.ui.walkthrough

    def words(values: Any) -> set[str]:
        return {w.strip().lower() for w in values if w.strip()}

    return (
        local.startswith(tuple(w.lower() for w in cfg.watch.automated_mail.senders))
        or contact_tally.domain_is_automated(domain, words(settings.not_people_domain_words))
        or contact_tally._first_word(local) in words(settings.not_people_addresses)
        or bool(sender.name)
        and (
            contact_tally._names_a_company(sender.name, words(settings.not_people_names))
            or organizations.find(view, sender.name) is not None
        )
    )


# ---- what earlier answers say ----------------------------------------------------------------------------------------


def ruled_side(view: Any, cfg: Any, address: str) -> str | None:
    """The side the person's own standing rule sends this address's mail to (`engine.sender_rules`), or None."""
    return sender_rules.side_of(view, cfg, address)


def ruled(view: Any, cfg: Any, source: str | None) -> tuple[str, str] | None:
    """The side the person's rule sends a saved input's mail to and the address it is about; None with no such rule,
    or when the message was forged."""
    found = view.get("source", source) if source else None
    if found is None or forged(view, source):
        return None
    address = entry_parts(_entry(view, found))[1].strip().lower()
    side = ruled_side(view, cfg, address)
    return (side, address) if side else None


def conversation_side(view: Any, cfg: Any, source: str | None) -> str | None:
    """The one side that earlier to-dos and questions of the same mail conversation are on, told by the messages it
    names as those before it; none when there are none, they are on several, or the message was forged."""
    found = view.get("source", source) if source else None
    message = _message(view, found.data) if found is not None and not forged(view, source) else {}
    wanted = {str(m) for m in message.get("references") or [] if m}
    if not wanted:
        return None
    personal = sides.personal_project(view, cfg)
    decided = filing.kept_ids(view, personal)
    homes: set[str] = set()
    for kind in _ASKED:
        for record in view.list(kind):
            home = sides.side_of_item(view, cfg, record)
            reason = record.data.get("filed_by") or {}
            guessed = reason.get("unsure") or (home == personal and not reason and record.id not in decided)
            theirs = _source_of(view, record.data) if home and not guessed else None
            before = _message(view, theirs.data) if theirs is not None else {}
            if before and wanted & {str(before.get("message_id")), *map(str, before.get("references") or [])}:
                homes.add(home)
    return homes.pop() if len(homes) == 1 else None


def same_conversation(view: Any, one: str | None, other: str | None) -> bool:
    """Whether two saved messages belong to one mail conversation: one names the other, or both name the same one before
    them. What only claims to be from its sender is in none."""
    ids: list[set[str]] = []
    for source_id in (one, other):
        found = view.get("source", source_id) if source_id else None
        message = _message(view, found.data) if found is not None and not forged(view, source_id) else {}
        ids.append({str(m) for m in (message.get("message_id"), *(message.get("references") or [])) if m})
    return bool(ids[0] & ids[1])


# ---- the questions ---------------------------------------------------------------------------------------------------


def _people_on(data: dict[str, Any]) -> set[str]:
    """The people an item names, as ids."""
    named = [data.get("to"), data.get("said_by"), *(data.get("promised_to") or [])]
    named += [o.get("person") if isinstance(o, dict) else o for o in data.get("owners") or []]
    return {p for p in named if isinstance(p, str)}


def _sides_named(view: Any, cfg: Any, people: People, sender: Sender, item: Unfiled) -> set[str]:
    """The sides of the people on an item that each say one: its sender and whoever it names. The person themselves and
    anyone on several sides say none."""
    data = view.get(item.kind, item.id).data
    who = (_people_on(data) | ({sender.person} if sender.person else set())) - {people.pm}
    held = [sides.sides_of_person(view, cfg, people, p) for p in who if p in people.records]
    return {h[0] for h in held if len(h) == 1}


def _open_items(view: Any, cfg: Any) -> list[Unfiled]:
    """What waits on no project and may be asked about: made since the person has more than one side, not already
    asked about on the line of the run that made it (`engine/side_needed.py`), and not taken off its project by
    someone."""
    others = sides.side_list(view, cfg)
    if not others or sides.personal_project(view, cfg) is None:
        return []
    items = unfiled(view)
    if not items:
        return []
    made = view.creators("project")
    starts = [filing._at(made[s.project][1]) for s in others if s.project in made]
    since = min(starts) if starts else None
    asked = _on_their_run(view)
    return [
        i
        for i in items
        if (i.kind, i.id) not in asked
        and not (since is not None and i.created_at and filing._at(i.created_at) < since)
        and not _taken_off(view, i)
    ]


def waiting(view: Any, cfg: Any) -> set[tuple[str, str]]:
    """The items whose place waits on who they are from, as (kind, id), whether or not a question of its own is asked
    for them."""
    return {(i.kind, i.id) for i in _open_items(view, cfg)}


def _on_their_run(view: Any) -> set[tuple[str, str]]:
    from engine import side_needed

    found: set[tuple[str, str]] = set()
    for request in view.marked("request", "needs_side"):
        if not side_needed.asks_for_side(request.data) or request.data.get("dismissed"):
            continue
        for ref in request.data["needs_side"].get("proposed") or []:
            change = view.get("changeset", ref["changeset"])
            outcome = change.data["ops"][ref["index"]] if change and ref["index"] < len(change.data["ops"]) else {}
            if side_needed.is_open(outcome):
                found |= {(r["kind"], r["id"]) for r in outcome.get("records") or []}
    return found


def _asked_elsewhere(view: Any) -> tuple[set[str], set[str]]:
    """The inputs whose sender another question on Today already asks about: whether a sender is someone saved with only
    a name (`engine/sender_link.py`), as source ids, and the names a "who is this?" question asks, compared as names."""
    from engine import sender_link

    linked: set[str] = set()
    for change in view.shared_mentioning("changeset", '"held"'):
        if any(o.get("status") == "held" and sender_link.is_offer(o) for o in change.data.get("ops") or []):
            request = view.get("request", change.data.get("request") or "")
            if request is not None and request.data.get("source"):
                linked.add(request.data["source"])
    names = {
        name_key((q.data.get("resolves") or {}).get("name"))
        for q in view.list("question")
        if q.data.get("status") in ("open", "sent") and (q.data.get("resolves") or {}).get("kind") == "held-op"
    }
    return linked, names - {""}


def _taken_off(view: Any, item: Unfiled) -> bool:
    """Whether someone took an item off its project, which is where they want it. An Undo and a "That's wrong" clear
    the reason with the project, or are an Undo's own step: those leave the item to be asked about again."""
    if item.version == 1:
        return False
    name = KINDS[item.kind][1]
    steps = view.ledger(kind=item.kind, record_id=item.id, fields=(name, "filed_by"))
    last = next((s for s in reversed(steps) if s["field"] == name), None)
    if last is None or last["op"] == "undo":
        return False
    return not any(s["field"] == "filed_by" and s["changeset"] == last["changeset"] for s in steps)


def asks(store: Any, cfg: Any, view: Any = None) -> list[Ask]:
    """The questions that stand now, those with the most items first, then the oldest."""
    view = view if view is not None else store.read()
    items = _open_items(view, cfg)
    if not any(i.kind in _ASKED for i in items):
        return []
    people = People(store, cfg)
    linked, asked_names = _asked_elsewhere(view)
    unnamed = _waits_on_a_name(view)
    found: dict[str, Ask] = {}
    given: dict[str, dict[str, str]] = {}  # the names the messages give each sender nobody knows
    for item in items:
        data = view.get(item.kind, item.id).data
        source = _source_of(view, data)
        if (source is not None and source.id in linked) or (item.kind == "action" and item.id in unnamed):
            continue
        sender = sender_of(view, people, source)
        ask = _ask_for(view, cfg, people, item, source, sender)
        if ask is None or (ask.about == "who" and sender.name and name_key(sender.name) in asked_names):
            continue
        ask = found.setdefault(ask.key, ask)
        ask.items.append(item)
        if ask.about == "who" and sender.name:
            given.setdefault(ask.key, {}).setdefault(name_key(sender.name), sender.name)
        if source is not None and source.id not in ask.sources:
            ask.sources.append(source.id)
        if ask.about == "side" and not sender.own and (before := _who_key(item, source, sender)) not in ask.replaces:
            ask.replaces.append(before)
    standing = [a for a in found.values() if any(i.kind in _ASKED for i in a.items)]
    for ask in standing:
        ask.items.sort(key=lambda i: (i.created_at, i.id))
        if ask.about == "who":
            said = list(given.get(ask.key, {}).values())
            if len(said) == 1:
                ask.name = said[0]
            ask.candidates = candidates(view, cfg, people, ask)
            if ask.address and len(said) == 1 and not ask.candidates and is_full_name(ask.name):
                ask.about = "new"
    return sorted(standing, key=lambda a: (-len(a.items), a.since, a.key))


def _ask_for(view: Any, cfg: Any, people: People, item: Unfiled, source: Any, sender: Sender) -> Ask | None:
    """The question an item waits on, with no items yet; None for one that is about to be filed (`settle`)."""
    place = f"item:{source.id}" if source is not None else f"item:{item.kind}:{item.id}"
    shown = {"name": sender.name or sender.address, "address": sender.address}
    if sender.own:
        return _ask_of_own(view, cfg, people, item, place if source is not None else _note_of(view, item))
    if sender.forged:
        return Ask(place, "item", forged=True, **shown)
    if len(_sides_named(view, cfg, people, sender, item)) > 1:
        return Ask(place, "item", person=sender.person, **shown)
    if sender.person:
        held = sides.sides_of_person(view, cfg, people, sender.person)
        if not held:
            return Ask(f"side:{sender.person}", "side", person=sender.person)
        return Ask(place, "item", person=sender.person) if len(held) > 1 else None
    if _nobody_sent(view, sender, source):
        # Who it is from can't be answered: where it goes can, unless its calendar says (`settle`).
        return None if _calendar_side(view, cfg, people, item, source) else Ask(place, "item", **shown)
    if sender.address and _is_service(view, cfg, sender):
        return None if ruled_side(view, cfg, sender.address) else Ask(f"sender:{sender.address}", "sender", **shown)
    return Ask(_who_key(item, source, sender), "who", **shown)


def _ask_of_own(view: Any, cfg: Any, people: People, item: Unfiled, place: str) -> Ask | None:
    """The question for something the person wrote themselves. It turns on whoever it is about, as a message does on who
    sent it: someone with no side yet is asked about, and their side files everything of theirs; one side between
    them files it with no question (`settle`). Only what names nobody, or people of several sides, is asked about."""
    others = _others_on(view, people, item)
    named = {p: sides.sides_of_person(view, cfg, people, p) for p in others}
    known = _sides_named(view, cfg, people, Sender(own=True), item)
    if len(known) == 1:
        return None
    unplaced = sorted(p for p, held in named.items() if not held)
    if not known and len(unplaced) == 1 and len(others) == 1:
        return Ask(f"side:{unplaced[0]}", "side", person=unplaced[0])
    return Ask(place, "item")


def _others_on(view: Any, people: People, item: Unfiled) -> set[str]:
    """The people on file an item names, the person themselves aside."""
    return {p for p in _people_on(view.get(item.kind, item.id).data) if p in people.records} - {people.pm}


def _note_of(view: Any, item: Unfiled) -> str:
    """The key of the question about a typed note: one for everything the note made, however many items."""
    steps = view.ledger(kind=item.kind, record_id=item.id)
    made = steps[0]["changeset"] if steps else None
    return f"item:{made}" if made else f"item:{item.kind}:{item.id}"


def _waits_on_a_name(view: Any) -> set[str]:
    """The to-dos made while a "who is this?" question is open about someone on them: who it is comes first, and may say
    where they go."""
    return {
        action
        for q in view.list("question")
        if q.data.get("status") in ("open", "sent") and (q.data.get("resolves") or {}).get("kind") == "held-op"
        for action in q.data["resolves"].get("actions") or []
    }


def _nobody_sent(view: Any, sender: Sender, source: Any) -> bool:
    return not sender.address and not sender.name and _is_entry(view, source)


def _calendar_side(view: Any, cfg: Any, people: People, item: Unfiled, source: Any) -> str | None:
    """The one side the calendar an entry was read from is for; None when it is for several, when that isn't said yet
    or when somebody the item names is on another side."""
    served, _ = sides.source_sides(view, cfg, source.id)
    if len(served) != 1 or _sides_named(view, cfg, people, Sender(), item) - set(served):
        return None
    return served[0]


def _who_key(item: Unfiled, source: Any, sender: Sender) -> str:
    """The key of the question of who a sender is: one for each address, or name when there is no address."""
    return f"who:{sender.address or name_key(sender.name) or (source.id if source is not None else item.id)}"


def candidates(view: Any, cfg: Any, people: People, ask: Ask, most: int = 4) -> list[Candidate]:
    """The people on file a message may be from, the likeliest first: whoever has the name, then whose first name or
    initial fits, then whose name the address holds, then who writes from the same domain (never one many people
    share), and, when the message names nobody, whoever its items name."""
    from engine.set_aside import is_public_domain

    found: dict[str, Candidate] = {}

    def add(person: str, why: Any) -> None:
        if person != people.pm and person in people.records and not people.records[person].get("forgotten_on"):
            found.setdefault(person, Candidate(person, people.records[person]["full_name"], why))

    name = ask.name if ask.name != ask.address else ""
    if name:
        for person in sorted(people._named.get(name.casefold(), ())):
            add(person, "name")
        for person in people.who_it_may_be(name):
            add(person, "first_name")
    local, _, domain = ask.address.partition("@")
    parts = {p for p in "".join(c if c.isalpha() else " " for c in local).split() if len(p) > 1}
    if parts:
        for person, data in people.records.items():
            words = [w.casefold() for w in str(data["full_name"]).split()]
            if len(words) > 1 and (set(words) <= parts or "".join(words) in parts or words[0][0] + words[-1] in parts):
                add(person, "address")
    if domain and not name and not is_public_domain(domain, cfg):
        there = {
            address: person
            for person, data in people.records.items()
            for address in (v.strip().lower() for v in all_values(data.get("how_to_reach")))
            if address.rpartition("@")[2] == domain
        }
        for address in sorted(there):
            add(there[address], "domain")
    if not ask.address and not name:
        for item in ask.items:
            for person in sorted(_people_on(view.get(item.kind, item.id).data)):
                add(person, "mentioned")
    return list(found.values())[:most]


# ---- the answers -----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Answered:
    """What an answer did: its change (for Undo), the person it is about, how many items it filed and where."""

    changeset: str
    person: str | None
    filed: int
    side: str | None


def find(store: Any, cfg: Any, key: str) -> Ask:
    """The question with this key while it stands."""
    ask = next((a for a in asks(store, cfg) if a.key == key), None)
    if ask is None:
        raise StoreError("that was answered already, or nothing waits for it any more", code="gone")
    return ask


def _file(view: Any, cfg: Any, ask: Ask, side: str, reason: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The edits that file what a question holds under a side, each keeping why."""
    ops = file_ops(view, [(i.kind, i.id, i.version) for i in ask.items], side)
    for op in ops:
        op["fields"]["filed_by"] = reason
    return ops


def _reason(by: str, side: str, *, person: str | None = None, word: str | None = None) -> dict[str, Any]:
    return {"by": by, "word": word, "person": person, "project": side, "unsure": False}


def _apart(view: Any, cfg: Any, people: People, ask: Ask, side: str) -> list[Unfiled]:
    """The items of a question that this side settles: the people on the others are on another side, which the answer
    doesn't say."""
    nobody = Sender()
    return [i for i in ask.items if _sides_named(view, cfg, people, nobody, i) <= {side}]


def answer(
    store: Any,
    cfg: Any,
    key: str,
    *,
    person: str | None = None,
    name: str | None = None,
    business: bool = False,
    on: list[str] | None = None,
    ws: Any = None,
    now: datetime | None = None,
    distinct: bool = False,
) -> Answered:
    """The person's answer to one question, as one change of theirs with Undo.

    Who: `person`, someone on file, who gets the new address or spelling on their own record; `name`, someone new, who
    becomes one record with the address (`distinct` when they are someone else than whoever on file has the name, which
    is asked otherwise); or `business`, no person at all. Which side: `on`, the side or sides. A who
    question may be answered with the side as well, and one side files everything that waited for it. For someone new
    whom the message names, a side alone says it all: the name is the one the question showed."""
    from engine import people_to_add, person_look
    from engine.applier import apply_as_person, contact_kind
    from engine.dispatcher import signal

    view = store.read()
    people = People(store, cfg)
    ask = find(store, cfg, key)
    names = sides.side_names(view, cfg)
    chosen = list(dict.fromkeys(on or []))
    if business and not ask.unknown:
        raise StoreError("that isn't what was asked")  # only a sender nobody knows can turn out to be a business
    if any(s not in sides.side_ids(view, cfg) for s in chosen):
        raise StoreError("that isn't one of your sides")
    ops: list[dict[str, Any]] = []
    who: str | None = ask.person
    new_name = " ".join((name or "").split())
    if ask.about == "new" and not business and not person and chosen:
        new_name = new_name or ask.name
    apart = likely_same.someone_else(store, cfg, new_name, distinct=distinct) if new_name and not business else []
    if ask.unknown and not business:
        if bool(person) == bool(new_name):
            raise StoreError("say who it is from: someone you know, or a new name")
        if person and (person not in people.records or person == people.pm):
            raise StoreError("that isn't someone on file")
        ops, who = _kept_on_person(view, cfg, people, ask, person, new_name, contact_kind(cfg, "email"))
        if apart:
            ops[0]["not_same_as"] = apart
    joins = who is not None and (ask.unknown or ask.about == "side")
    if joins and not new_name:
        held = sides.sides_of_person(view, cfg, people, who)
        ops += [{"op": "person.join", "id": who, "side": s} for s in chosen if s not in held]
        chosen = held + [s for s in chosen if s not in held]
    elif joins:
        ops += [{"op": "person.join", "id": who, "side": s} for s in chosen]
    if not ask.unknown and not chosen or (business and len(chosen) != 1):
        raise StoreError("pick a side")
    if ask.about in ("sender", "item") and len(chosen) != 1:
        raise StoreError("pick one side")
    side = chosen[0] if len(chosen) == 1 else None
    filed = 0
    rule: list[dict[str, Any]] = []
    if side is not None:
        taught = ask.about == "sender" or business
        if taught and ask.address:
            rule = sender_rules.steps(
                view,
                cfg,
                ask.address,
                side,
                said="whose.rule_source",
                answered=True,
                person=people.pm,
                now=store.clock(),
            )
            ops += rule
        reason = (
            _reason("people", side, person=who)
            if joins
            else _reason("sender", side, word=ask.address)
            if taught and ask.address
            else None
        )
        settled = ask if ask.about == "item" else _with(ask, _apart(view, cfg, people, ask, side))
        filed = len(settled.items)
        ops += _file(view, cfg, settled, side, reason)
    if not ops:
        raise StoreError("that says nothing new")
    kind = "sender" if business else ask.about if ask.about in ("sender", "item") else "filed" if filed else "known"
    said = sides.word(cfg, f"whose.summary.{kind}")
    shown = new_name or (people.records[who]["full_name"] if who in people.records else ask.name)
    change = apply_as_person(
        store,
        cfg,
        ops,
        said.format(name=shown or sides.word(cfg, "whose.nobody"), side=names.get(side or "", "")),
        note=sides.word(cfg, "whose.rule_source") if rule else "",
        all_or_nothing=True,
        edit_signals="none",
    )
    if new_name:
        who = people_to_add.person_made(store.read(), change).get("person")
    note = {"kind": SIGNAL_KIND, "about": ask.about, "person": who, "sides": [], "side": side}
    if joins:
        note |= whose_answers.added(store.read(), change, who).note()  # what "That's wrong" takes back, and no more
    signal(
        store,
        "suggestion_chosen",
        [r for r in [who, *(i.id for i in ask.items)] if r],
        note=json.dumps(note),
        now=now or datetime.now(UTC),
        changeset=change,
    )
    if ask.unknown and who and not business:
        # The same person may wait on the list of people to add: this answer is the answer there too.
        if ask.address:
            person_look.settle(store, cfg, ask.address, "kept", who)
        for each in {name_key(ask.name), name_key(shown)} - {""}:
            people_to_add.settle_named(store, cfg, each, made={"person": who}, ws=ws)
    return Answered(change, who, filed, side)


def _with(ask: Ask, items: list[Unfiled]) -> Ask:
    return Ask(ask.key, ask.about, items, ask.person, ask.name, ask.address, ask.forged)


def _kept_on_person(
    view: Any, cfg: Any, people: People, ask: Ask, person: str | None, new_name: str, email: str | None
) -> tuple[list[dict[str, Any]], str]:
    """The steps that keep who a sender is on their one record: a new person first when they are new, then the address,
    or the other spelling of their name when the message gave no address. A message that names nobody keeps whom the
    person said on the message itself."""
    who = person or "$new:0"
    ops: list[dict[str, Any]] = [{"op": "person.add", "full_name": new_name}] if new_name else []
    if ask.address and email is not None:
        ops.append({"op": "person.contact", "person": who, "kind": email, "value": ask.address})
    elif ask.name and name_key(ask.name) != name_key(new_name) and "@" not in ask.name:
        if person:
            found = view.get("person", person)
            known = {name_key(n) for n in [found.data["full_name"], *(found.data.get("aliases") or [])]}
            if name_key(ask.name) not in known:
                ops.append(
                    {
                        "op": "record.edit",
                        "record": {"kind": "person", "id": person},
                        "fields": {"aliases": [*(found.data.get("aliases") or []), ask.name]},
                        "read_version": found.version,
                    }
                )
        else:
            ops[0]["aliases"] = [ask.name]
    if not ask.address:
        # With no address to know them by, the messages asked about say who they are from.
        for ref in ask.sources:
            source = view.get("source", ref)
            ops.append(
                {
                    "op": "record.edit",
                    "record": {"kind": "source", "id": ref},
                    "fields": {"from_person": who},
                    "read_version": source.version,
                }
            )
    return ops, who


# ---- what becomes known another way ----------------------------------------------------------------------------------


def _project_waits(view: Any, item: Unfiled) -> bool:
    """Whether what made an item also asks to start a project: the yes to it says where the item goes."""
    steps = view.ledger(kind=item.kind, record_id=item.id)
    made = view.get("changeset", steps[0]["changeset"]) if steps and steps[0]["changeset"] else None
    return made is not None and any(
        o.get("status") == "held" and (o.get("op") or {}).get("op") == "project.add" for o in made.data.get("ops") or []
    )


def settle(store: Any, cfg: Any) -> int:
    """File what waited for its sender once they are known to be on one side by another way (their page, the list of
    people to add, a yes to "is this them?"), or once a rule says where their mail goes; and what came from a calendar
    entry nobody sent, once its calendar is for one side. What the person wrote themselves is filed once the people it
    is about say one side. Returns how many were filed."""
    with store.read_scope():
        view = store.read()
        items = _open_items(view, cfg)
        if not items:
            return 0
        people = People(store, cfg)
        found: list[tuple[Unfiled, str, dict[str, Any]]] = []
        for item in items:
            source = _source_of(view, view.get(item.kind, item.id).data)
            sender = sender_of(view, people, source)
            if sender.forged:
                continue
            if _project_waits(view, item):
                continue
            if sender.own:
                named = _sides_named(view, cfg, people, sender, item)
                if len(named) != 1:
                    continue
                (side,) = named
                who = sorted(
                    p for p in _others_on(view, people, item) if sides.sides_of_person(view, cfg, people, p) == [side]
                )
                reason = _reason("people", side, person=who[0])
            elif sender.person:
                held = sides.sides_of_person(view, cfg, people, sender.person)
                if len(held) != 1 or _sides_named(view, cfg, people, sender, item) != set(held):
                    continue
                reason = _reason("people", held[0], person=sender.person)
            elif side := ruled_side(view, cfg, sender.address):
                reason = _reason("sender", side, word=sender.address)
            elif _nobody_sent(view, sender, source) and (side := _calendar_side(view, cfg, people, item, source)):
                reason = _reason("source", side, word=sides.source_sides(view, cfg, source.id)[1])
            else:
                continue
            found.append((item, reason["project"], reason))
    if not found:
        return 0
    with store.transaction() as tx:
        done = 0
        for item, side, reason in found:
            now = tx.get(item.kind, item.id)
            if now is None or now.version != item.version:
                continue
            name = KINDS[item.kind][1]
            value: Any = [side] if name == "projects" else side
            tx.update(item.kind, item.id, {name: value, "filed_by": reason}, _ENGINE, read_version=now.version)
            done += 1
    return done


# ---- "That's wrong" --------------------------------------------------------------------------------------------------


def _from_answer(view: Any, given: Given, data: dict[str, Any]) -> bool:
    """Whether an item's message is known to be from the person by what this answer said of who sent it."""
    source = _source_of(view, data)
    if source is None:
        return False
    if source.data.get("from_person"):
        return source.id in given.sources
    label, address = entry_parts(_entry(view, source))
    if address.strip():
        return address.strip().lower() == given.address
    return bool(given.spelling) and name_key(label) == name_key(given.spelling)


def _rests_on(view: Any, data: dict[str, Any], given: Given) -> bool:
    """Whether an item is where it is by this answer: it put the person on that side, or said the message is theirs."""
    reason = data.get("filed_by") or {}
    return (
        reason.get("by") == "people"
        and reason.get("person") == given.person
        and (reason.get("project") in given.sides or _from_answer(view, given, data))
    )


def _answer_of(view: Any, data: dict[str, Any]) -> Given | None:
    """What "That's wrong" on an item takes back: the latest answer it rests on, with what of it still stands; None
    when it rests on none. An answer that said only which side the person is on was asked because an earlier one said
    the message is from them, so the two go together; one that also said who another message is from stays, and only the
    answer about this message goes."""
    person = (data.get("filed_by") or {}).get("person")
    resting = [g for g in whose_answers.standing(view, person) if _rests_on(view, data, g)]
    if not resting:
        return None
    latest = resting[-1]
    who = next((g for g in reversed(resting) if _from_answer(view, g, data)), None)
    if who is None or who is latest:
        return latest
    return whose_answers.together(view, who, latest) if latest.said == "side" else who


def can_ask_again(view: Any, cfg: Any, data: dict[str, Any]) -> bool:
    """Whether "That's wrong" on a filed item can take back the answer it rests on: who sent it or whose side the
    person said, or the rule that says where a sender's mail goes."""
    reason = data.get("filed_by") or {}
    if reason.get("by") == "people":
        return _answer_of(view, data) is not None
    side = reason.get("project") or ""
    return reason.get("by") == "sender" and ruled_side(view, cfg, str(reason.get("word") or "")) == side


def _off_person(store: Any, view: Any, given: Given) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The steps that take off a person what an answer added, as those that come before the items are taken off their
    side and those after. Someone the answer made goes with it, unless something else uses them or the person changed
    them since."""

    def edit(kind: str, found: Any, fields: dict[str, Any]) -> dict[str, Any]:
        record = {"kind": kind, "id": found.id}
        return {"op": "record.edit", "record": record, "fields": fields, "read_version": found.version}

    ops = [edit("source", view.get("source", s), {"from_person": None}) for s in given.sources]
    # Who waited on the list of people to add was settled by the answer, so they wait there again.
    offers = [
        o
        for o in view.list("person_offer")
        if given.address
        and (o.data["address"].lower(), o.data["status"], o.data.get("person")) == (given.address, "kept", given.person)
    ]
    ops += [edit("person_offer", o, {"status": "offered", "person": None}) for o in offers]
    person = view.get("person", given.person)
    if given.made:
        settled = {("person_offer", o.id) for o in offers}
        if not set(store.plugins._referrers(view)("person", person.id)) - settled:
            record = {"kind": "person", "id": person.id}
            return ops, [{"op": "record.delete", "record": record, "read_version": person.version}]
    fields: dict[str, Any] = {}
    if given.address:
        reach = reach_lists(person.data.get("how_to_reach"))
        for kind in list(reach):
            reach = without_value(reach, kind, given.address)
        fields["how_to_reach"] = reach
    if given.spelling:
        fields["aliases"] = [n for n in person.data.get("aliases") or [] if n != given.spelling]
    if fields:
        ops.append(edit("person", person, fields))
    return [*ops, *({"op": "person.leave", "id": person.id, "side": s} for s in given.sides)], []


def ask_again(store: Any, cfg: Any, kind: str, record_id: str, now: datetime | None = None) -> str:
    """Take back the answer an item was filed by, as the person's own change with Undo, so the same question is asked
    again: what that answer added comes off the person (the address, the side; both, when who it is from and then that
    person's side were two answers) and nothing else of theirs changes, or the sender's rule is retired. Everything
    still open that rests on it is on no project again."""
    from engine.applier import apply_as_person
    from engine.dispatcher import signal

    view = store.read()
    record = view.get(kind, record_id) if kind in KINDS else None
    if record is None or not can_ask_again(view, cfg, record.data):
        raise StoreError("that wasn't filed by an answer of yours")
    reason = record.data["filed_by"]
    side = reason["project"]
    given = _answer_of(view, record.data) if reason["by"] == "people" else None
    after: list[dict[str, Any]] = []
    if given is not None:
        ops, after = _off_person(store, view, given)
    else:
        ops = [{"op": "rule.retire", "id": r.id} for r in sender_rules.in_use(view, reason["word"], side)]
    mine = {k: reason.get(k) for k in ("by", "word", "person", "project")}
    refs = []
    for each, (_, name, open_statuses) in KINDS.items():
        for item in view.list(each):
            theirs = item.data.get("filed_by") or {}
            if (
                not (
                    _rests_on(view, item.data, given) if given is not None else {k: theirs.get(k) for k in mine} == mine
                )
                or filing._projects(each, item.data) != [theirs.get("project")]
                or (open_statuses and item.data.get("status") not in open_statuses and item.id != record_id)
            ):
                continue
            refs.append(item.id)
            ops.append(
                {
                    "op": "record.edit",
                    "record": {"kind": each, "id": item.id},
                    "fields": {name: [] if name == "projects" else None, "filed_by": None},
                    "read_version": item.version,
                }
            )
    change = apply_as_person(
        store, cfg, [*ops, *after], sides.word(cfg, "whose.summary.wrong"), all_or_nothing=True, edit_signals="none"
    )
    note = {"kind": SIGNAL_KIND, "about": "wrong", "person": reason.get("person"), "sides": [], "side": side}
    if given is not None:
        note["answer"] = given.changeset
    signal(store, "edited", refs, note=json.dumps(note), now=now or datetime.now(UTC), changeset=change)
    return change
