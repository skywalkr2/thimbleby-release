"""The one list of people to add (design 6.22, 7.7): everyone the assistant offers to add to the people on file, one row
for each person, whichever way they came to its notice.

Two things offer a person. The weekly look at who the person deals with makes an offer from the contact tally (a
`person_offer` record, with the address and the counts); a message that names someone not on file makes a held
`person.add`, which waits for the person's yes because it comes from outside content. A correspondent is often both, and
a sender who is named in several messages is a held `person.add` for each. They are one list here: what
offers one person is one row, whatever offered them and however many messages named them, and answering the row settles
every copy of it, and no more. Two are one person when `likely_same.compare` says so: the name is the same and the
addresses don't say otherwise. Two addresses under one name are two rows, each with its address, for they may be two
people; a mention with no address joins the one row of its name, and stands alone when there are several.

A row whose name is an organization on file is a business, never a person: it is flagged, and its answer is "It's a
business, not a person". A row carries the name of the group offer that holds the sender's mail when one does (the
person is offered beside it). Reads only, except the quiet settling of copies, which is the one write here and is a
settling, never an add."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from engine import likely_same, side_needed
from engine.contacts import all_values

#: Why a copy of a person's add leaves the list when the person answered another copy of it.
SETTLED_REASON = "You answered this for the same person once."


def name_key(name: Any) -> str:
    """A name as compared: its words in lower case, so spacing and capitals never make two rows of one person."""
    return " ".join(str(name or "").split()).casefold()


def is_hold(outcome: dict[str, Any]) -> bool:
    """Whether a held step is the add of a new person that waits on the person's yes alone: a person named in outside
    content. A step that waits on a question, an organization or a side has its own line and is not this."""
    op = outcome.get("op") or {}
    return (
        outcome.get("status") == "held"
        and op.get("op") == "person.add"
        and bool(str(op.get("full_name") or "").strip())
        and not outcome.get("question")
        and not outcome.get("asks")
        and not side_needed.is_waiting(outcome)
    )


def message_title(view: Any, request: Any) -> str | None:
    """The title of the message (or page) a request was made from."""
    source = view.get("source", request.data.get("source") or "") if request.data.get("source") else None
    return " ".join(str(source.data.get("title") or "").split()) or None if source is not None else None


@dataclass(frozen=True)
class Hold:
    """One held `person.add`: where it waits (`changeset`, `index`), the name, what the message said of them
    (`role`), the
    request that made it, the title of the message it came from and its sender."""

    changeset: str
    index: int
    name: str
    role: str | None
    title: str | None
    request: str | None
    sender: str | None
    sender_name: str | None
    created_at: str


def holds(view: Any) -> list[Hold]:
    """Every held `person.add` of a person named in outside content, oldest first, whose request still exists."""
    found: list[Hold] = []
    for change in view.shared_mentioning("changeset", '"held"'):
        waiting = [o for o in change.data.get("ops") or [] if is_hold(o)]
        request = view.get("request", change.data.get("request") or "") if waiting else None
        if request is not None:
            found += [_hold(view, change, request, outcome) for outcome in waiting]
    return sorted(found, key=lambda h: (h.created_at, h.changeset, h.index))


def _hold(view: Any, change: Any, request: Any, outcome: dict[str, Any]) -> Hold:
    from engine import filing

    op = outcome["op"]
    source = {"source": request.data.get("source")} if request.data.get("source") else {}
    return Hold(
        changeset=change.id,
        index=outcome["index"],
        name=" ".join(str(op["full_name"]).split()),
        role=" ".join(str(op.get("role") or "").split()) or None,
        title=message_title(view, request),
        request=request.id,
        sender=filing.sender_of(view, source) if source else None,
        sender_name=filing.sender_name_of(view, source) if source else None,
        created_at=str(request.data.get("created_at") or ""),
    )


@dataclass
class _Mention:
    """One thing that offers a person: a held add, an offer of the weekly look, or the answer about one of them. `ways`
    are the addresses it gives for them; `what` is what it stands for."""

    name: str
    ways: list[str]
    what: Any


def _one_each(mentions: list[_Mention], on_file: set[str]) -> list[list[_Mention]]:
    """The mentions, those of one person together: one name, and addresses that don't say otherwise
    (`likely_same.compare`). One that gives no address joins the one person of its name; when there are several, nothing
    says whose it is, and those with none stay together. So it is when someone on file has the name (`on_file`, as
    `name_key` gives them): the mention may be of them."""
    found: list[list[_Mention]] = []
    named: dict[str, list[list[_Mention]]] = {}
    for m in sorted(mentions, key=lambda m: not m.ways):
        theirs = named.setdefault(name_key(m.name), [])
        same = [g for g in theirs if all(_same(m, other) for other in g if other.ways)]
        bare = [g for g in same if not any(other.ways for other in g)]
        if len(same) > 1 or (not m.ways and name_key(m.name) in on_file):
            same = bare
        if same:
            same[0].append(m)
        else:
            theirs.append([m])
            found.append(theirs[-1])
    return found


def _names_on_file(view: Any, but: str | None = None) -> set[str]:
    return {
        name_key(name)
        for p in view.shared_list("person")
        if p.id != but and not p.data.get("forgotten_on")
        for name in [p.data["full_name"], *(p.data.get("aliases") or [])]
    }


def _same(one: _Mention, other: _Mention) -> bool:
    return likely_same.compare([one.name], one.ways, [other.name], other.ways) == "same"


def _of_hold(h: Hold) -> _Mention:
    address = _sender_if_named(h)
    return _Mention(h.name, [address] if address else [], h)


def _of_offer(offer: Any) -> _Mention:
    return _Mention(offer.data["name"], [offer.data["address"]], offer)


@dataclass
class Row:
    """One person offered. `id` is the offer's id when the weekly look offered them, else
    `hold:<changeset>:<index>` of the
    first held add. `holds` is every held add of the same person (the first answers for all); `offer` the offer record's
    id; `messages` the distinct titles of the messages that named them; `group` the name of the group offer that
    holds their mail."""

    id: str
    name: str
    address: str | None
    why: str
    relation: str | None
    count: int
    sides: list[str] = field(default_factory=list)
    offer: str | None = None
    version: int = 0
    holds: list[Hold] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)
    group: str | None = None
    business: bool = False
    since: str = ""


def _business(view: Any, name: str) -> bool:
    from engine import organizations

    return organizations.find(view, name) is not None


def _group_of(view: Any, cfg: Any, address: str | None, name: str) -> str | None:
    """The group offer (an area the assistant offered to start) that holds the mail of this sender: one of its
    items came
    from a message from them. The row names it so the person is offered beside it, never as a second offer."""
    from engine import areas, filing

    if not address:
        return None
    for offer in areas.offers(view, cfg):
        for kind, item_id, _version, _text in offer.items:
            record = view.get(kind, item_id)
            if record is not None and filing.sender_of(view, record.data) == address:
                return offer.name
    return None


def rows(store: Any, cfg: Any, view: Any = None) -> list[Row]:
    """The people to add now, one row each, those with most messages first, then by name."""
    from engine import contact_tally, person_look

    view = view if view is not None else store.read()
    offers = person_look.waiting_offers_in(view)
    held = holds(view)
    if not offers and not held:
        return []
    tally = contact_tally.tally(store, cfg)
    by_name: dict[str, list[Any]] = {}
    for contact in tally:
        by_name.setdefault(name_key(contact.name), []).append(contact)
    by_address = {c.address: c for c in tally}
    out: list[Row] = []
    mentions = [*(_of_offer(o) for o in offers), *(_of_hold(h) for h in held)]
    for one in _one_each(mentions, _names_on_file(view)):
        steps = sorted(
            (m.what for m in one if isinstance(m.what, Hold)), key=lambda h: (h.created_at, h.changeset, h.index)
        )
        offer = next((m.what for m in one if not isinstance(m.what, Hold)), None)
        address = next((w for m in one for w in m.ways), None)
        called = by_name.get(name_key(one[0].name), [])
        # A name alone says which correspondent it is only when one has it.
        contact = by_address.get(address) if address else called[0] if len(called) == 1 else None
        if offer is not None:
            d = offer.data
            row = Row(
                id=offer.id,
                name=d["name"],
                address=d["address"],
                why=d["why"],
                relation=d.get("relation"),
                count=d["from_them"] + d["to_them"],
                offer=offer.id,
                version=offer.version,
                since=str(d.get("offered_at") or ""),
            )
        else:
            first = steps[0]
            row = Row(
                id=f"hold:{first.changeset}:{first.index}",
                name=first.name,
                address=contact.address if contact else address,
                why=_why_of(first),
                relation=None,
                count=contact.total if contact else 0,
                since=first.created_at,
            )
        row.sides = _side_names(view, contact)
        row.holds = steps
        for h in steps:
            if h.title and h.title not in row.messages:
                row.messages.append(h.title)
            if h.created_at and (not row.since or h.created_at < row.since):
                row.since = h.created_at
        row.business = _business(view, row.name)
        row.group = _group_of(view, cfg, row.address, row.name)
        out.append(row)
    return sorted(out, key=lambda r: (-r.count, r.name.lower(), r.id))


def _side_names(view: Any, contact: Any) -> list[str]:
    """The names of the sides a correspondent's mail is on, as the tally shows them."""
    return [str(p.data["name"]) for s in (contact.sides if contact else ()) if (p := view.get("project", s))]


def _sender_if_named(h: Hold) -> str | None:
    """The sender's address when the message came from the person it names: the name the message was sent under is the
    same name. A name only mentioned in the message says nothing about who sent it."""
    return h.sender if h.sender and h.sender_name and name_key(h.sender_name) == name_key(h.name) else None


def sender_if_named(view: Any, source: str | None, name: str) -> str | None:
    """The address a saved message came from, when it was sent under this very name; None for any other."""
    from engine import filing

    if not source:
        return None
    sent = {"source": source}
    under = filing.sender_name_of(view, sent)
    return filing.sender_of(view, sent) if under and name_key(under) == name_key(name) else None


def _why_of(h: Hold) -> str:
    return h.role or ""


def settle_copies(
    store: Any,
    cfg: Any,
    keep: tuple[str, int],
    name: str,
    *,
    made: dict[str, str] | None,
    ways: list[str] | None = None,
    now: datetime | None = None,
    ws: Any = None,
) -> int:
    """The person answered one held add of someone (or their offer): every other held add of the same person is settled
    with that answer and none is added a second time (`engine.applier.settle_copy`). `ways` are the addresses the
    answered one gave: an add of the name from another address may be someone else and stays, for its own answer. With
    `made` None the answer was no. No signal is recorded: a copy is not a second answer. Returns how many."""
    from engine import person_look
    from engine.applier import settle_copy
    from engine.storage import StoreError

    view = store.read()
    answered = _Mention(name, list(ways or []), None)
    others = [_of_hold(h) for h in holds(view) if (h.changeset, h.index) != keep]
    waiting = [answered, *others, *(_of_offer(o) for o in person_look.waiting_offers_in(view))]
    known = _names_on_file(view, but=(made or {}).get("person"))
    theirs = next(one for one in _one_each(waiting, known) if any(m is answered for m in one))
    count = 0
    for h in (m.what for m in theirs if isinstance(m.what, Hold)):
        try:
            settle_copy(store, cfg, h.changeset, h.index, made=made, now=now, ws=ws)
        except StoreError:
            continue
        count += 1
    return count


def person_made(view: Any, changeset: str) -> dict[str, str]:
    """The person a change added, as `{"person": id}` (empty when it added none)."""
    cs = view.get("changeset", changeset)
    for outcome in (cs.data["ops"] if cs is not None else []) or []:
        for r in outcome.get("records") or []:
            if r.get("kind") == "person" and r.get("id"):
                return {"person": str(r["id"])}
    return {}


def settle_named(
    store: Any, cfg: Any, name: str, *, made: dict[str, str] | None, address: str | None = None, ws: Any = None
) -> int:
    """The person answered through the weekly look's offer, or said who a sender is: every held add of that person is
    settled with it. They are known by `address`, else by the ways to reach whoever the answer made or named."""
    ways = [address] if address else []
    person = store.read().get("person", (made or {}).get("person") or "") if not ways else None
    if person is not None:
        ways = [v for v in all_values(person.data.get("how_to_reach")) if "@" in v]
    return settle_copies(store, cfg, ("", -1), name, made=made, ways=ways, ws=ws)


def settled_with(store: Any, cfg: Any, changeset: str, index: int, *, ws: Any = None) -> int:
    """After the person answered a held step: when it was the add of a person, every other held add of the same person
    is settled with it (none when the step was anything else)."""
    from engine.held_copies import made_by

    view = store.read()
    cs = view.get("changeset", changeset)
    outcomes = (cs.data["ops"] if cs is not None else []) or []
    if not 0 <= index < len(outcomes):
        return 0
    op = outcomes[index].get("op") or {}
    if op.get("op") != "person.add" or not str(op.get("full_name") or "").strip():
        return 0
    request = view.get("request", cs.data.get("request") or "")
    ways = _of_hold(_hold(view, cs, request, outcomes[index])).ways if request is not None else []
    made = made_by(view, changeset, index)
    return settle_copies(store, cfg, (changeset, index), op["full_name"], made=made, ways=ways, ws=ws)
