"""The companies the person deals with by mail, each one organization on their list (design 5.1, 6.11).

What a company owes or is asked for is on an entry of its own among the people (`Person.unlisted`), because whoever owes
something is a person's entry everywhere. The person never meets that entry: it stands for an organization
(`Person.stands_for`), and the organization is what they see, with the address, what is open and when they last wrote.
`place` gives such an entry its organization: the one that has the address's own site, else the one of its name, else a
new one. A name alone joins two only when nothing says they are two: an organization known at other sites is another
company of that name, and a name that only says what a desk does ("Support") is no company's. Every id stays what it
was, so nothing that names the entry is lost.

Only a company the person has written to gets here: one that only writes to them, a newsletter and an automatic sender
never do. One they took off their list stays off: its entry goes on standing for the removed organization, and nothing
puts it back but the person.

Who writes for a company is put under it by rule, with Undo (`settle`, `signed_steps`): someone on file whose address
is at the company's own site, or whose message is signed with its name. An address of a mail service anybody can have
says nothing. When only the people there have that site, or the two give different ones, the person is asked (`unsure`).
What somebody was given once, or was asked about, is never given or asked again."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from engine import contact_tally, organizations, person_memberships, role_address
from engine.contacts import all_values, waits_for_a_name
from engine.storage import StoreError, WriteContext

_MOVE = WriteContext(actor="engine", trust="trusted", op="companies.move")
#: What a change this makes by itself is recorded as (`Changeset.by_rule`).
RULE = "writes-for-company"
#: Why a step that would put somebody under a company waits.
UNSURE = "Waiting for you to say whether they write for it"
#: How many people one look puts under a company; the next look goes on, so a long list never holds other work up.
AT_ONCE = 5
#: What a signature line puts between a role and a company's name.
_PARTS = re.compile(r"\s*(?:[,|/•·–—]|\s-\s|\bat\b)\s*")


def is_business(
    view: Any, cfg: Any, contact: contact_tally.Contact | None, name: str, *, somebodys: bool = False
) -> bool:
    """Whether an address is a business's and not a person's, by the marks the address and its name show. One that says
    a role is no business's when its mail shows it is `somebodys` (`role_address.is_somebodys`)."""
    marks = {contact_tally.AUTOMATED, contact_tally.COMPANY, contact_tally.BULK}
    marks |= set() if somebodys else {contact_tally.ROLE}
    if contact is not None and marks & set(contact.hints):
        return True
    words = {w.strip().lower() for w in cfg.ui.walkthrough.not_people_names if w.strip()}
    return contact_tally.is_a_business(name, contact.address if contact is not None else "", words) or (
        bool(name) and organizations.find(view, name) is not None
    )


def own_site(address: str, cfg: Any) -> str:
    """The domain of an address when it is a site of its own; empty for a mail service anybody can have one at."""
    from engine.set_aside import is_public_domain
    from engine.sides import _domain_of

    domain = _domain_of(address)
    return domain if domain and not is_public_domain(domain, cfg) else ""


def _sites(data: Any, cfg: Any) -> set[str]:
    return {site for value in all_values(data.get("how_to_reach")) if (site := own_site(value, cfg))}


def entries(view: Any) -> dict[str, list[Any]]:
    """The entries kept for mail that stand for each organization, by its id."""
    found: dict[str, list[Any]] = defaultdict(list)
    for person in view.list("person"):
        if person.data.get("stands_for") and not person.data.get("forgotten_on"):
            found[person.data["stands_for"]].append(person)
    return found


def of(view: Any, person: Any) -> str | None:
    """The organization on the list that an entry stands for; None for a person, and for one taken off the list."""
    org = person.data.get("stands_for") if person is not None else None
    return org if org and view.get("organization", org) is not None else None


def _own(view: Any, cfg: Any) -> set[str]:
    """The organizations that are the person's own jobs and businesses, and any other they work for."""
    from engine import sides

    you = view.get("person", cfg.workspace.user.person) if cfg.workspace.user.person else None
    theirs = organizations.works_for(you.data) if you is not None else set()
    return theirs | {s.organization for s in sides.side_list(view, cfg) if s.organization}


def _meets(theirs: Any, ours: Any) -> bool:
    """Whether two things are on a side together, or one of them is on none that can be told."""
    return not theirs or not ours or bool(set(theirs) & set(ours))


# ---- a company's entry gets its organization -------------------------------------------------------------------------


def _at_own_work(tx: Any, cfg: Any, site: str) -> bool:
    """Whether a site is where the person works themselves: a desk there is no company they deal with."""
    if not site:
        return False
    if site in organizations.domains_of_person(tx, cfg, cfg.workspace.user.person):
        return True
    own = _own(tx, cfg)
    there = (p for p in tx.list("person") if p.data.get("stands_for") in own or organizations.works_for(p.data) & own)
    return any(site in _sites(p.data, cfg) for p in there)


def entry_at(tx: Any, cfg: Any, address: str, on: Any = ()) -> Any | None:
    """The entry that already stands for the company whose own site this address is at, on the list or taken off it. One
    kept on another side than the item's (`on`) is never the one: each side has its own."""
    site = own_site(address, cfg)
    if not site:
        return None
    found = (p for held in entries(tx).values() for p in held if site in _sites(p.data, cfg))
    return next((p for p in found if _meets(_sides_of_entry(tx, cfg, p), on)), None)


def _sides_of_entry(tx: Any, cfg: Any, entry: Any) -> Any:
    """The sides a company's entry is kept on: its own, else those of the organization it stands for."""
    from engine import sides

    org = tx.get("organization", entry.data["stands_for"], include_deleted=True)
    return sides.person_sides(tx, cfg, entry.data) or (organizations.sides_of(tx, cfg, org) if org is not None else ())


def says_only_a_role(name: str, cfg: Any, site: str = "") -> bool:
    """Whether a shown name says what a desk does and not whose it is ("Support", "Customer Service"): every word of it
    is a role's or a company form's, and together they aren't the name of the address's own site."""
    from engine.handled import registrable_domain
    from engine.language_words import language_words

    shown = cfg.ui.walkthrough
    listed = (*shown.not_people_names, *shown.not_people_addresses)
    roles = {str(w).strip().lower() for w in (*listed, *language_words(cfg.language, "name_title_words"))}
    small = {str(w).strip().lower() for w in language_words(cfg.language, "name_skip_words")}
    words = re.findall(r"[^\W_]+", name.lower())
    if site and "".join(words) == re.sub(r"[^a-z0-9]", "", registrable_domain(site).partition(".")[0]):
        return False
    return bool(words) and all(w in roles or w in small for w in words)


def _fits(tx: Any, cfg: Any, org: str, site: str) -> bool:
    """Whether an address at `site` (empty: at a mail service anybody can have) may be the organization's as far as its
    own addresses say: it has none at a site of its own, or this is one of its sites."""
    from engine.handled import registrable_domain

    known = {registrable_domain(d) for d in organizations.known_domains(tx, cfg, org)}
    return not known or registrable_domain(site) in known


def _same(tx: Any, cfg: Any, name: str, site: str, held: list[str]) -> str | None:
    """The organization on the list that a company is: the one of its name on its side that its address fits, or, when
    nothing gives its name, the one whose people are at its site."""
    if site and name == site:
        theirs, staff = _sites_of_companies(tx, cfg)
        there = theirs.get(site, set()) | staff.get(site, set())
        there = {o for o in there if _meets(organizations.sides_of(tx, cfg, tx.get("organization", o)), held)}
        if len(there) == 1:
            return next(iter(there))
    named = _of_that_name(tx, cfg, name, held)
    return next((o for o in named if _fits(tx, cfg, o, site)), None)


def _of_that_name(tx: Any, cfg: Any, name: str, held: list[str]) -> list[str]:
    own = _own(tx, cfg)
    found = organizations.candidates_on(tx, cfg, name, held[0] if len(held) == 1 else None)
    return [o.id for o in found if o.id not in own]


def called(name: str, address: str, cfg: Any) -> str:
    """What a company is called: the name its address shows, or, when that gives none, its own site, else its
    address."""
    site = own_site(address, cfg)
    return name if name and "@" not in name and not says_only_a_role(name, cfg, site) else site or address


def place(tx: Any, cfg: Any, person_id: str, w: WriteContext) -> str | None:
    """Give an entry kept for a company's address its organization, and the two one name. Returns the organization, or
    None when it is a desk of the person's own workplace. An entry that stands for one the person took off their list
    is left as it is, unless they put a company of its name on the list again themselves."""
    from engine import sides

    entry = tx.get("person", person_id)
    address = next((v for v in all_values(entry.data.get("how_to_reach")) if "@" in v), "")
    name = called(str(entry.data["full_name"]), address, cfg)
    held = sides.person_sides(tx, cfg, entry.data)
    site = own_site(address, cfg)
    if entry.data.get("stands_for"):
        if of(tx, entry) is not None:
            return entry.data["stands_for"]
        again = next((o for o in _of_that_name(tx, cfg, name, held) if _fits(tx, cfg, o, site)), None)
        if again is None:
            return None
        org = again
    elif not address or _at_own_work(tx, cfg, site):
        return None
    else:
        org = _same(tx, cfg, name, site, held)
        if org is None:
            if _of_that_name(tx, cfg, name, held):  # another company of that name is there: this one says which it is
                name = f"{name} ({site or address})"
            org = organizations.create(tx, name, w, held[0] if len(held) == 1 else None)
    called_now = tx.get("organization", org).data["name"]
    fields = {"stands_for": org, "unlisted": True, "full_name": called_now}
    if called_now.casefold() != name.casefold():
        fields["aliases"] = list(dict.fromkeys([*(entry.data.get("aliases") or []), name]))
    tx.update("person", entry.id, fields, w, read_version=entry.version)
    return org


def join_address(tx: Any, person_id: str, kind: str, address: str, w: WriteContext) -> None:
    """Another address of a company goes on the entry that stands for it: one entry, however many desks it has."""
    from engine.contacts import with_value

    entry = tx.get("person", person_id)
    reach = with_value(entry.data.get("how_to_reach"), kind, address)
    if reach != entry.data.get("how_to_reach"):
        tx.update("person", entry.id, {"how_to_reach": reach}, w, read_version=entry.version)


def move_stored(store: Any, cfg: Any) -> int:
    """Give every company an earlier version kept among the people its organization, once: a later start finds none.
    Returns how many."""
    from engine.person_look import taken_back

    view = store.read()
    waiting = [p for p in view.list("person") if p.data.get("unlisted") and not p.data.get("stands_for")]
    if not waiting:
        return 0
    known = {c.address: c for c in contact_tally.tally(store, cfg)}
    out = taken_back(view)
    moved = 0
    for entry in sorted(waiting, key=lambda p: p.id):
        ways = [v.casefold() for v in all_values(entry.data.get("how_to_reach")) if "@" in v]
        contact = next((known[v] for v in ways if v in known), None)
        name = "" if waits_for_a_name(entry.data) else str(entry.data["full_name"])
        wrote = bool(entry.data.get("added_after")) or (contact is not None and contact.wrote_to)
        if not ways or entry.data.get("forgotten_on") or set(ways) & out or not wrote:
            continue
        about = (_message_behind(store, view, a) for a in view.find("action", {"status": "open"}) if _owes(a, entry.id))
        somebodys = role_address.is_somebodys(store, cfg, contact, name, (m for m in about if m is not None))
        if not is_company(view, cfg, contact, name, somebodys=somebodys):
            continue
        with store.transaction() as tx:
            moved += place(tx, cfg, entry.id, _MOVE) is not None
    return moved


def _owes(action: Any, person: str) -> bool:
    return any(o.get("person") == person for o in action.data.get("owners") or [])


def _message_behind(store: Any, view: Any, action: Any) -> Any | None:
    """The saved message a to-do was made from, or None."""
    source = view.get("source", action.data["source"]) if action.data.get("source") else None
    return role_address.message_of(store, source) if source is not None else None


def is_company(
    view: Any, cfg: Any, contact: contact_tally.Contact | None, name: str, *, somebodys: bool = False
) -> bool:
    """Whether an address the person wrote to is a company's they deal with: a business, and not a machine that only
    sends."""
    automatic = contact is not None and contact_tally.AUTOMATED in contact.hints
    return not automatic and is_business(view, cfg, contact, name, somebodys=somebodys)


# ---- who writes for a company ----------------------------------------------------------------------------------------


def _on_file(view: Any, cfg: Any) -> list[Any]:
    """The people who could be put under a company: on file by name, working nowhere yet, on one side at most."""
    from engine import sides

    you = cfg.workspace.user.person
    return [
        p
        for p in view.list("person")
        if p.id != you
        and not p.data.get("unlisted")
        and not p.data.get("forgotten_on")
        and not organizations.works_for(p.data)
        and len(sides.person_sides(view, cfg, p.data)) < 2
    ]


def _told_before(view: Any, person: str) -> bool:
    """Whether somebody was put under an organization before, or the person was asked: what became of that stands."""
    for row in view.ledger(kind="person", record_id=person, fields=("org", "memberships")):
        now = row["after"] or []
        if now and (row["field"] == "org" or any(m.get("org") for m in now)):
            return True
    return any(
        (o.get("op") or {}).get("op") == "record.set" and o["op"].get("id") == person and o["op"].get("field") == "org"
        for change in view.shared_mentioning("changeset", f'"{person}"')
        for o in change.data.get("ops") or []
    )


def _sites_of_companies(view: Any, cfg: Any) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Each site and the companies on the list that have it: by an address of their own, and by who works there."""
    theirs: dict[str, set[str]] = defaultdict(set)
    staff: dict[str, set[str]] = defaultdict(set)
    own = _own(view, cfg)
    for org, held in entries(view).items():
        if org not in own and view.get("organization", org) is not None:
            for entry in held:
                for site in _sites(entry.data, cfg):
                    theirs[site].add(org)
    for person in view.list("person"):
        for org in organizations.works_for(person.data) - own:
            if view.get("organization", org) is not None:
                for site in _sites(person.data, cfg):
                    staff[site].add(org)
    return theirs, staff


def settle(store: Any, cfg: Any) -> int:
    """Put everyone on file who writes from a company's own site under it, each as a change of its own with Undo, and
    ask about whoever writes from where only its people do. Returns how many were put there or are asked about."""
    from engine import sides

    view = store.read()
    if not view.list("organization"):
        return 0
    theirs, staff = _sites_of_companies(view, cfg)
    if not theirs and not staff:
        return 0
    done = 0
    for person in _on_file(view, cfg):
        sites = _sites(person.data, cfg)
        found = {o for site in sites for o in theirs.get(site, ())} or {o for s in sites for o in staff.get(s, ())}
        held = sides.person_sides(view, cfg, person.data)
        found = {o for o in found if _meets(organizations.sides_of(view, cfg, view.get("organization", o)), held)}
        if len(found) != 1 or _told_before(view, person.id):
            continue
        done += _put(store, cfg, person, found.pop())
        if done >= AT_ONCE:
            break
    return done


def _put(store: Any, cfg: Any, person: Any, org: str) -> int:
    from engine import sides
    from engine.applier import Context, Inputs, apply_changeset
    from engine.names import People
    from engine.ops import CHANGESET

    named = store.read().get("organization", org).data["name"]
    said = sides.word(cfg, "companies.put_under").format(name=person.data["full_name"], company=named)
    op = {"op": "record.set", "kind": "person", "id": person.id, "field": "org", "value": org}
    changeset = CHANGESET.validate_python({"summary": said, "ops": [op]}, context={"op_models": store.plugins.ops})
    w = WriteContext("engine", "trusted", "companies.settle")
    with store.transaction() as tx:
        at = {"task": "notes", "origin": "input", "state": "done", "note": said, "created_at": store.clock()}
        request = tx.create("request", at, w)
    ctx = Context(store, cfg, People(store, cfg), ("record.set",), Inputs(request.id, None, "", "", "trusted"))
    change = apply_changeset(changeset, [], ctx, run=None, extra={"by_rule": RULE})
    with store.transaction() as tx:
        now = tx.get("request", request.id)
        tx.update("request", now.id, {"changeset": change}, w, read_version=now.version)
    return 1


def signed_steps(raw_input: str, view: Any, cfg: Any, people: Any, ops: list[Any]) -> list[Any]:
    """The step that puts the known sender of a message under the company their signature names, as a list of none or
    one. None when the sender isn't one person on file who works nowhere yet, or it names no company on the list, or
    two. A company's name anywhere else in the message is the assistant's to read."""
    from engine import reply_lines, sides
    from engine.ops import EvidenceIn, RecordSetOp
    from engine.signature_contact import signature_lines

    head = reply_lines.leading_headers(raw_input)
    sender = (head[0].get("from") if head else None) or ""
    if not sender or reply_lines.sent_by_me(view, cfg, sender):
        return []
    who = people.match_entries([sender])
    person = view.get("person", next(iter(who))) if len(who) == 1 else None
    if person is None or person.id not in {p.id for p in _on_file(view, cfg)}:
        return []
    if any(isinstance(o, RecordSetOp) and (o.kind, o.id, o.field) == ("person", person.id, "org") for o in ops):
        return []
    held, own, found = sides.person_sides(view, cfg, person.data), _own(view, cfg), {}
    for org in view.list("organization"):
        called_by = (org.data["name"], *(org.data.get("aliases") or []))
        names = {organizations._normal(n) for n in called_by if not says_only_a_role(n, cfg)}
        for line in signature_lines(head[1]):
            said = {organizations._normal(part) for part in (line, *_PARTS.split(line))}
            if names & said and org.id not in own and _meets(organizations.sides_of(view, cfg, org), held):
                found.setdefault(org.id, line.strip())
    if len(found) != 1 or _told_before(view, person.id):
        return []
    ((org_id, line),) = found.items()
    return [
        RecordSetOp(
            op="record.set", kind="person", id=person.id, field="org", value=org_id, evidence=EvidenceIn(quote=line)
        )
    ]


def puts_under(op: Any) -> bool:
    """Whether a step puts somebody under an organization."""
    return (getattr(op, "op", None), getattr(op, "kind", None), getattr(op, "field", None)) == (
        "record.set",
        "person",
        "org",
    ) and bool(op.value)


def unsure(view: Any, cfg: Any, op: Any) -> bool:
    """Whether a step that puts somebody under an organization is one to ask about: they are under another already, they
    write from another site than the ones it has, or nothing but the people there has theirs and no words say it."""
    from engine import sides

    if (getattr(op, "kind", None), getattr(op, "field", None)) != ("person", "org") or not isinstance(op.value, str):
        return False
    person = view.get("person", op.id)
    if person is None:
        return False
    now, wanted = organizations.works_for(person.data), organizations._normal(op.value)
    named = {organizations._normal(o.data["name"]) for i in now if (o := view.get("organization", i)) is not None}
    if now and op.value not in now and wanted not in named:
        return True
    if view.get("organization", op.value) is None:
        # One of that name on their side is settled, or asked about, by the name itself (`organizations.match`).
        held = sides.person_sides(view, cfg, person.data)
        by_name = len(held) == 1 and organizations.candidates_on(view, cfg, op.value, held[0])
        return op.evidence is None and not by_name
    theirs = _sites(person.data, cfg)
    if any(theirs & _sites(entry.data, cfg) for entry in entries(view).get(op.value, [])):
        return False
    known = organizations.known_domains(view, cfg, op.value)
    return op.evidence is None or bool(theirs and known and not theirs & known)


# ---- taking one off the list -----------------------------------------------------------------------------------------


def _staff(view: Any, org_id: str) -> list[Any]:
    return [p for p in view.list("person") if org_id in organizations.works_for(p.data)]


def _put_there(view: Any, org_id: str) -> list[Any]:
    """The people the assistant put under an organization, whom the person hasn't said anything about since."""
    return [p for p in _staff(view, org_id) if _by_assistant(view, p)]


def _by_assistant(view: Any, person: Any) -> bool:
    """Whether where somebody works was last said by the assistant, and not by the person."""
    steps = view.ledger(kind="person", record_id=person.id, fields=("org", "memberships"))
    # The app moving a detail to its side says nothing new, nor do two entries for one company becoming one, and a
    # change taken back leaves what stood before it.
    taken_back = {s["changeset"] for s in steps if s["op"] == "undo"}
    said = [
        s
        for s in steps
        if s["actor"] != "engine"
        and s["changeset"] not in (taken_back - {None})
        and s["op"].partition("#")[0] != "organization.same"
    ]
    return bool(said) and said[-1]["actor"] == "assistant"


def take_off_ops(view: Any, org_id: str) -> list[dict[str, Any]]:
    """The steps that take a company off the list: whoever the assistant put under it is under none, then it goes. Who
    the person put there themselves is left, and the change is refused as it is for any organization with people."""
    org = view.get("organization", org_id)
    if org is None:
        raise StoreError(f"there is no organization {org_id}")
    ops: list[dict[str, Any]] = []
    for person in _put_there(view, org_id):
        fields = person_memberships.without_organization(person.data, org_id)
        record = {"kind": "person", "id": person.id}
        ops.append({"op": "record.edit", "record": record, "fields": fields, "read_version": person.version})
    delete = {"op": "record.delete", "record": {"kind": "organization", "id": org_id}, "read_version": org.version}
    return [*ops, delete]


# ---- undoing the to-do a company came with ----


@dataclass(frozen=True)
class Undoing:
    """What undoing steps that made a company does beside taking back what they wrote."""

    #: What the steps wrote and the undo reverts.
    rows: list[dict[str, Any]]
    #: Whoever the assistant put under a company that goes, each with that company: they are under it no more.
    leave: list[tuple[str, str]]
    #: The companies that stay, since something else uses them or the person changed them.
    stay: list[str]
    #: The facts other messages say too, each with the sources it is left with (`fact_join.said_by_others`).
    said: dict[str, list[dict[str, Any]]] = field(default_factory=dict)


def undoing(view: Any, rows: list[dict[str, Any]], users_of: Any) -> Undoing:
    """How a company that came with the steps of `rows` (ledger entries) is undone with them. It goes, with whoever the
    assistant put under it back where they were. One that something else names by now (somebody the person put there, a
    later to-do), or that the person changed, stays with its entry, so the rest can still be undone. `users_of` gives
    the records that name one. One that the person joined with another since is part of that one, which stays."""
    from engine.person_same import JOINED_KINDS, follow

    touched, own = {(r["kind"], r["record_id"]) for r in rows}, {r["seq"] for r in rows}
    made = {(r["kind"], r["record_id"]) for r in rows if r["version"] == 1}
    mail: dict[str, list[str]] = defaultdict(list)
    for kind, rid in sorted(made):
        held = view.get(kind, rid) if kind == "person" else None
        if held is not None and held.data.get("stands_for"):
            mail[held.data["stands_for"]].append(rid)
    orgs = {rid for kind, rid in made if kind == "organization" and view.get(kind, rid) is not None}
    leave, stay, kept = [], [], set()
    for org in sorted(orgs | set(mail)):
        put = [p.id for p in _put_there(view, org)] if org in orgs else []
        theirs = [("person", entry) for entry in mail[org]] + ([("organization", org)] if org in orgs else [])
        used = {u for record in theirs for u in users_of(*record)} - touched - {("person", p) for p in put}
        if used or any(_changed_by_person(view, *record, own) for record in theirs):
            stay.append(org)
            kept |= set(theirs)
        else:
            leave += [(person, org) for person in put]
    for kind, rid in sorted(made):
        if kind in JOINED_KINDS and (now := follow(view, rid, kind)) != rid:
            org = now if kind == "organization" else of(view, view.get(kind, now))
            if org is not None:
                kept.add((kind, rid))
                stay += [org] if org not in stay else []
    return Undoing([r for r in rows if (r["kind"], r["record_id"]) not in kept], leave, stay)


def _changed_by_person(view: Any, kind: str, record_id: str, own: set[int]) -> bool:
    """Whether the person changed a record since, other than by the steps being undone (`own`, the numbers of their
    ledger entries), which are theirs too when they said yes to them. Having looked at an entry is no change of it."""
    return any(
        row["actor"] == "pm" and row["op"] != "undo" and row["field"] != "seen_at" and row["seq"] not in own
        for row in view.ledger(kind=kind, record_id=record_id)
    )


def leave(tx: Any, person_id: str, org_id: str, w: WriteContext) -> None:
    """Somebody works for a company no more, on any side; everything else of theirs stays."""
    person = tx.get("person", person_id)
    fields = person_memberships.without_organization(person.data, org_id)
    tx.update("person", person_id, fields, w, read_version=person.version)


# ---- what the list says of each --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Dealings:
    """What the list says of one organization beside its name."""

    addresses: list[str]
    open_items: int
    last_contact: str | None
    #: Whether it can be taken off the list: nobody the person put there themselves works there.
    can_go: bool


def dealings(view: Any, cfg: Any, people: Any, now: Any) -> dict[str, Dealings]:
    """For each organization: the addresses it is written to at, in the order they were kept, how much is open with it,
    as its page counts it, and the day they were last in touch, with it or with somebody there."""
    from engine import people_memory
    from engine.record_page import open_by_organization

    you = cfg.workspace.user.person
    held, works = entries(view), defaultdict(list)
    for person in view.list("person"):
        for org_id in organizations.works_for(person.data):
            works[org_id].append(person)
    everyone = {p.id for group in (*held.values(), *works.values()) for p in group} - {you}
    last, still_open = people_memory.last_days(view, cfg, people, everyone, now), open_by_organization(view, you, cfg)
    found = {}
    for org in view.list("organization"):
        staff, mail = works[org.id], held.get(org.id, [])
        days = [last[p.id].isoformat() for p in (*mail, *staff) if p.id in last]
        actions, questions = still_open.get(org.id, ([], []))
        ways = [v for p in mail for v in all_values(p.data.get("how_to_reach")) if "@" in v]
        found[org.id] = Dealings(
            list(dict.fromkeys(ways)),
            len(actions) + len(questions),
            max(days, default=None),
            all(_by_assistant(view, p) for p in staff),
        )
    return found
