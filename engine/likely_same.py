"""Asks whether two entries, or a sender and an entry, are one person (design 6.11, "One entry for each person").

Two people on file are asked about when one has the other's full name, when they share a way to reach them, or when an
address of one holds the first name and the surname of the other. A sender is asked about when the weekly look at mail
met someone the person writes with whose name may be of someone on file (`engine/person_look.py`): it is kept as an
offer that names who it may be, never added and never dropped. All of it is worked out from the records each time, by
rule and with no AI, and nothing is joined on it: the person says yes or no.

Yes makes one entry (`engine/person_same.py`), or puts the sender's address on the entry there is. No is kept on the
person's own entry (`not_same_as`), or adds the sender as someone else, and that pair is never asked about again.

Nobody is asked about the person themselves or about someone forgotten. A way to reach someone that more than two
entries hold, or two that the person said are two people, is one they share: it says nothing about who they are, and is
never asked about again.

`compare` is the one rule that says whether two mentions are the same person, two people or can't be told, from a name
and the ways to reach someone. The forms that add someone, a pasted list, the check on a new contact detail and the
copies of a held step (`engine/people_to_add.py`) all ask it."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from itertools import combinations
from typing import Any, Literal

from engine import person_facts, person_same, sides
from engine.contacts import all_values, reach_lists
from engine.names import is_full_name
from engine.person_memberships import part_side
from engine.storage import StoreError

Why = Literal["name", "address", "fits"]
Verdict = Literal["same", "different", "unsure"]
#: The order the reasons are asked in, the surest first.
_ORDER = {"address": 0, "name": 1, "fits": 2}


@dataclass(frozen=True)
class Ask:
    """One question. `person` is the entry that would stay. For two entries `other` is the second; for a sender it is
    None, and `offer` is the look's record of them, with the `name` and `address` their mail shows."""

    key: str
    person: str
    why: Why
    #: What the two share: the name or the address, as written.
    shared: str
    other: str | None = None
    offer: str | None = None
    name: str = ""
    address: str = ""
    #: When the look met the sender; empty for two entries.
    since: str = ""
    #: The keys of the questions whose place it takes on Today: none.
    replaces: list[str] = field(default_factory=list)


def squash(text: Any) -> str:
    return " ".join(str(text or "").split()).casefold()


def compare(
    names: Iterable[str],
    ways: Iterable[str],
    other_names: Iterable[str],
    other_ways: Iterable[str],
    shared: Iterable[str] = (),
) -> Verdict:
    """Whether two mentions of someone, each with the names and the ways to reach them it gives, are one person.

    Same: one name, and nothing says otherwise, as when both give one address or one of them gives none. Unsure: one
    name with an address (or a number) each and none in common, or one address with two names. Different: nothing in
    common but a way that several people are known to share (`shared`). Same is still only what the words say: someone
    on file is never written to without the person's yes."""
    mine, theirs = {squash(w) for w in ways} - {""}, {squash(w) for w in other_ways} - {""}
    if not ({squash(n) for n in names} - {""}) & {squash(n) for n in other_names}:
        return "unsure" if (mine & theirs) - {squash(s) for s in shared} else "different"
    if mine & theirs:
        return "same"
    for address in (True, False):
        if any(("@" in w) == address for w in mine) and any(("@" in w) == address for w in theirs):
            return "unsure"
    return "same"


def _apart(records: Mapping[str, Mapping[str, Any]]) -> set[frozenset[str]]:
    """Each two entries the person said are two people."""
    return {frozenset((p, o)) for p, data in records.items() for o in data.get("not_same_as") or []}


def shared_ways(records: Mapping[str, Mapping[str, Any]]) -> set[str]:
    """The ways to reach someone that are known to be several people's: more than two entries hold one, or two that the
    person said are two people."""
    held: dict[str, list[str]] = defaultdict(list)
    for person, data in records.items():
        for value in {squash(v) for v in all_values(data.get("how_to_reach"))}:
            held[value].append(person)
    apart = _apart(records)
    return {
        value
        for value, people in held.items()
        if len(people) > 2 or any(frozenset(pair) in apart for pair in combinations(people, 2))
    }


def _names(data: Mapping[str, Any]) -> set[str]:
    """The full names of an entry. A first name or a nickname alone is no sign: many people share one."""
    return {squash(n) for n in [data["full_name"], *(data.get("aliases") or [])] if n and is_full_name(str(n))}


def _first_and_last(name: str) -> tuple[str, str] | None:
    words = [w for w in ("".join(c for c in word if c.isalpha()) for word in name.casefold().split()) if w]
    return (words[0], words[-1]) if len(words) > 1 else None


def fits(address: str, name: str) -> bool:
    """Whether an address holds the first name and the surname of a name, apart or run together."""
    both = _first_and_last(name) if is_full_name(name) else None
    if both is None or "@" not in address:
        return False
    local = address.casefold().partition("@")[0]
    parts = {p for p in "".join(c if c.isalpha() else " " for c in local).split() if p}
    return set(both) <= parts or "".join(both) in parts or "".join(reversed(both)) in parts


def _pairs(records: Mapping[str, Mapping[str, Any]]) -> dict[tuple[str, str], tuple[Why, str]]:
    """Each two entries that are likely one person, with the surest reason and what they share."""
    found: dict[tuple[str, str], tuple[Why, str]] = {}

    def add(a: str, b: str, why: Why, shared: str) -> None:
        pair = (a, b) if _number(a) < _number(b) else (b, a)
        if a != b and (pair not in found or _ORDER[why] < _ORDER[found[pair][0]]):
            found[pair] = (why, shared)

    by_name: dict[str, list[str]] = defaultdict(list)
    by_value: dict[str, dict[str, str]] = defaultdict(dict)
    by_both: dict[tuple[str, str], list[str]] = defaultdict(list)
    for person, data in records.items():
        for name in _names(data):
            by_name[name].append(person)
            if both := _first_and_last(name):
                by_both[both].append(person)
        for value in all_values(data.get("how_to_reach")):
            by_value[squash(value)][person] = value
    for people in by_name.values():
        for a, b in combinations(people, 2):
            add(a, b, "name", str(records[a]["full_name"]))
    for held in by_value.values():
        if len(held) == 2:
            a, b = held
            add(a, b, "address", held[a])
        if len(held) > 2:
            continue
        for person, value in held.items():
            for both in _in_address(value):
                for other in by_both.get(both, ()):
                    if any(fits(value, str(n)) for n in _names(records[other])):
                        add(person, other, "fits", value)
    return found


def _in_address(value: str) -> Iterable[tuple[str, str]]:
    """The first name and surname an address may hold: each two of its words, or one word cut in two."""
    if "@" not in value:
        return
    local = value.casefold().partition("@")[0]
    parts = [p for p in "".join(c if c.isalpha() else " " for c in local).split() if p][:4]
    for a, b in combinations(parts, 2):
        yield a, b
        yield b, a
    for part in parts:
        for cut in range(2, len(part) - 1):
            yield part[:cut], part[cut:]
            yield part[cut:], part[:cut]


def _number(person: str) -> int:
    return int(person.rpartition("-")[2])


def _stays(records: Mapping[str, Mapping[str, Any]], a: str, b: str) -> tuple[str, str]:
    """Which of two entries is offered as the one that stays: the one with a full name, then the one with more ways to
    reach them, then the older. The person can turn it round."""

    def worth(person: str) -> tuple[bool, int, int]:
        data = records[person]
        return is_full_name(str(data["full_name"])), len(all_values(data.get("how_to_reach"))), -_number(person)

    return (a, b) if worth(a) > worth(b) else (b, a)


def asks(store: Any, cfg: Any, view: Any = None) -> list[Ask]:
    """The questions that stand, the surest first. `view` may be one side's: only what it holds is asked about."""
    from engine import person_look, sender_link

    view = view if view is not None else store.read()
    you = cfg.workspace.user.person
    records = {
        p.id: p.data
        for p in view.shared_list("person")
        if p.id != you and not p.data.get("forgotten_on") and not p.data.get("unlisted")
    }
    apart = _apart(records)
    offers = view.list("person_offer")
    # Someone the person said is not who they may be was added as someone else: that pair is answered.
    apart |= {frozenset((o.data["may_be"], o.data["person"])) for o in offers if _answered_no(o.data)}
    found: list[Ask] = []
    for (a, b), (why, shared) in _pairs(records).items():
        if frozenset((a, b)) in apart:
            continue
        stays, other = _stays(records, a, b)
        found.append(Ask(f"{a}:{b}", stays, why, shared, other=other))
    for offer in person_look.maybe_on_file(view):
        data = offer.data
        person = person_same.follow(view, data["may_be"])
        if person not in records or sender_link.answered_no(view, person, data["address"]) is not None:
            continue
        found.append(
            Ask(
                offer.id,
                person,
                "name" if not fits(data["address"], str(records[person]["full_name"])) else "fits",
                data["name"],
                offer=offer.id,
                name=data["name"],
                address=data["address"],
                since=str(data["offered_at"]),
            )
        )
    return sorted(found, key=lambda q: (_ORDER[q.why], q.key))


def _answered_no(data: Mapping[str, Any]) -> bool:
    return bool(data.get("may_be") and data.get("person") and data["person"] != data["may_be"])


def unasked(found: list[Ask], addresses: set[str]) -> list[Ask]:
    """The questions left once those about an address another question already asks about are out: one question for
    each sender."""
    return [q for q in found if not q.address or q.address.casefold() not in addresses]


def find(store: Any, cfg: Any, key: str) -> Ask:
    found = next((q for q in asks(store, cfg) if q.key == key), None)
    if found is None:
        raise StoreError(sides.word(cfg, "same.answered"))
    return found


# ---- someone added by hand -------------------------------------------------------------------------------------------


def on_file(
    store: Any, cfg: Any, name: str, reach: Mapping[str, Any] | None = None, but: Iterable[str] = ()
) -> list[tuple[str, Why]]:
    """The people on file with this name, or one of these ways to reach them, the same address first: whom a person
    being added by hand may be. Nobody forgotten, nobody in `but`, and nobody for a way several people are known to
    share."""
    ways, skip = all_values(reach), set(but)
    records = {p.id: p.data for p in store.read().shared_list("person") if not p.data.get("forgotten_on")}
    shared = shared_ways(records) if ways else set()
    found: list[tuple[str, Why]] = []
    for person, data in records.items():
        names, theirs = [data["full_name"], *(data.get("aliases") or [])], all_values(data.get("how_to_reach"))
        if person in skip or compare([name], ways, names, theirs, shared) == "different":
            continue
        common = {squash(v) for v in ways} & {squash(v) for v in theirs}
        found.append((person, "address" if common else "name"))
    return sorted(found, key=lambda f: (_ORDER[f[1]], _number(f[0])))


def apart_from(store: Any, person: str) -> set[str]:
    """Whom the person said this entry is not, whichever of the two entries it is kept on."""
    view = store.read()
    held = view.get("person", person)
    said = set((held.data.get("not_same_as") if held is not None else None) or [])
    return said | {p.id for p in view.shared_list("person") if person in (p.data.get("not_same_as") or [])}


class OnFile(StoreError):
    """Someone being added by hand has the name, or a way to be reached, of someone on file: the person says whether
    that's them or someone else."""

    needs = "on-file"


def someone_else(
    store: Any,
    cfg: Any,
    name: str,
    reach: Mapping[str, Any] | None = None,
    *,
    distinct: bool = False,
    but: Iterable[str] = (),
) -> list[str]:
    """The people on file with this name or one of these ways to reach them whom the person said someone is not, to
    keep on their entry. Refuses (`OnFile`) while they haven't said."""
    found = on_file(store, cfg, name, reach, but)
    if not found or distinct:
        return [person for person, _why in found]
    held = store.read().get("person", found[0][0])
    raise OnFile(sides.word(cfg, f"same.on_file.{found[0][1]}").format(name=held.data["full_name"]))


@dataclass(frozen=True)
class Details:
    """What typed details would do to the entry of someone on file: the `ops` that put on it what it hasn't got, and in
    `stays` each detail the entry holds with other words, which it keeps (`relation` or `role`: the entry's own)."""

    ops: list[dict[str, Any]]
    stays: dict[str, str]


def details_for(view: Any, cfg: Any, person: str, given: Mapping[str, Any]) -> Details:
    """What `add_to` would do with the same details, so a preview says what the save does."""
    held = view.get("person", person)
    if held is None or held.data.get("forgotten_on"):
        raise StoreError(sides.word(cfg, "same.gone"))
    known = {squash(v) for v in all_values(held.data.get("how_to_reach"))}
    ops: list[dict[str, Any]] = [
        {"op": "person.contact", "person": person, "kind": kind, "value": value}
        for kind, values in reach_lists(given.get("how_to_reach")).items()
        for value in values
        if squash(value) not in known
    ]
    on = sides.person_sides(view, cfg, held.data)
    joins = [s for s in given.get("sides") or [] if s not in on]
    fields = {k: given[k] for k in ("relation",) if given.get(k) and not held.data.get(k)}
    asked = {k: given[k] for k in ("role", "org") if given.get(k)}
    # What they do goes on the side of work it was typed for; when more than one fits it isn't said here, and is left.
    theirs = given.get("part_side") or part_side([*on, *joins], sides.personal_project(view, cfg)) if asked else None
    # What they are on another side says nothing about a side they join: there the typed part is the first one.
    on_theirs = len(on) > 1 and theirs in (held.data.get("sides") or [])
    now: dict[str, Any] = {}
    if on_theirs:
        now = person_facts.on_side(held.data, theirs)
    elif theirs not in joins:
        now = {k: person_facts.shown(held.data, k) for k in asked}
    part = {k: v for k, v in asked.items() if not now.get(k)}
    joined = {"roles": [{"name": part["role"]}]} if part.get("role") else {}
    joined |= {"org": part["org"]} if part.get("org") else {}
    ops += [
        {"op": "person.join", "id": person, "side": s, **({"fields": joined} if s == theirs and joined else {})}
        for s in joins
    ]
    if joined and on_theirs:
        ops.append({"op": "person.membership", "id": person, "side": theirs, "fields": joined})
    if len(on) < 2 and theirs not in joins and (theirs is not None or not on):
        fields |= part
    if fields:
        # First, so it states the version that was read.
        record = {"kind": "person", "id": person}
        ops.insert(0, {"op": "record.edit", "record": record, "fields": fields, "read_version": held.version})
    kept = {"relation": held.data.get("relation"), "role": now.get("role")}
    said = {k: str(v) for k, v in kept.items() if v and given.get(k) and squash(given[k]) != squash(v)}
    return Details(ops, said)


def add_to(store: Any, cfg: Any, person: str, given: Mapping[str, Any], does: Details | None = None) -> str | None:
    """Put what was typed about someone who turned out to be on file on their own entry, as one change of the
    person's: ways to reach them and sides are added, and a detail is filled only where the entry has none. Returns
    the change's id, or None when the entry has it all. `does` is what `details_for` said, when the caller has it."""
    from engine.applier import apply_as_person

    view = store.read()
    ops = (does or details_for(view, cfg, person, given)).ops
    if not ops:
        return None
    said = sides.word(cfg, "same.added_to").format(name=view.get("person", person).data["full_name"])
    return apply_as_person(store, cfg, ops, said, all_or_nothing=True, edit_signals="none")


# ---- the answers -----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Answered:
    """What an answer did: the change Undo takes back, the entry that stands, and whether they were one person."""

    changeset: str
    person: str
    same: bool


def answer(
    ws: Any, store: Any, cfg: Any, key: str, same: bool, *, keep: str | None = None, now: datetime | None = None
) -> Answered:
    """The person's answer to one question, as one change of theirs with Undo. `keep` is the entry that stays when it
    isn't the one offered."""
    ask = find(store, cfg, key)
    if ask.offer is not None:
        return _about_sender(store, cfg, ask, same)
    assert ask.other is not None
    if not same:
        return Answered(keep_apart(store, cfg, ask.person, ask.other), ask.person, False)
    if keep not in (None, ask.person, ask.other):
        raise StoreError(sides.word(cfg, "same.answered"))
    stays = keep or ask.person
    other = ask.other if stays == ask.person else ask.person
    return Answered(person_same.join(ws, store, cfg, stays, other), stays, True)


def keep_apart(store: Any, cfg: Any, person: str, other: str) -> str:
    """Keep the person's word that two entries are two people: they are never asked about again."""
    from engine.applier import apply_as_person

    view = store.read()
    held, them = view.get("person", person), view.get("person", other)
    if held is None or them is None or person == other:
        raise StoreError(sides.word(cfg, "same.gone"))
    op = {
        "op": "record.edit",
        "record": {"kind": "person", "id": person},
        "fields": {"not_same_as": list(dict.fromkeys([*(held.data.get("not_same_as") or []), other]))},
        "read_version": held.version,
    }
    said = sides.word(cfg, "same.apart").format(name=held.data["full_name"], other=them.data["full_name"])
    return apply_as_person(store, cfg, [op], said, all_or_nothing=True, edit_signals="none")


def _about_sender(store: Any, cfg: Any, ask: Ask, same: bool) -> Answered:
    """Yes puts the address on the entry there is; no adds the sender as someone else, which only the name held back."""
    from engine import person_look
    from engine.applier import apply_as_person, contact_kind

    view = store.read()
    if not same:
        change = person_look.keep(store, cfg, str(ask.offer))
        made = store.read().get("person_offer", ask.offer)
        return Answered(change, made.data["person"], False)
    email = contact_kind(cfg, "email")
    if email is None:
        raise StoreError(sides.word(cfg, "same.no_email"))
    offer, person = view.get("person_offer", ask.offer), view.get("person", ask.person)
    ops = [
        {"op": "person.contact", "person": ask.person, "kind": email, "value": ask.address},
        {
            "op": "record.edit",
            "record": {"kind": "person_offer", "id": offer.id},
            "fields": {"status": "kept", "person": ask.person},
            "read_version": offer.version,
        },
    ]
    said = sides.word(cfg, "same.address").format(address=ask.address, name=person.data["full_name"])
    return Answered(apply_as_person(store, cfg, ops, said, all_or_nothing=True, edit_signals="none"), ask.person, True)
