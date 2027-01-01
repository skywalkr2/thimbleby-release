"""Organizations people work for, kept as records (design 5.1): one name in one place, referred to by id.

`link_sides` gives each side (a business or job, design 6.32) its organization, once; `keep_names_together` keeps the
two on one name; `own_organization` says the person works for it.

A name never settles who an organization is (design 5.1). `match` reads the evidence the records hold, the mail
domains of the people who work for each organization of that name, and answers one organization, none, or ambiguous
(the caller asks the person). `same_name_problem` is the person's own path: another organization of the name on the
same side is asked about, never refused.

`resolve` turns a name the assistant or an older workspace used into the organization's id, matching names and
aliases without regard to case, and creating the organization when none matches. `move_names` is the one-time move
of a workspace whose people still hold organization names.
"""

from __future__ import annotations

from typing import Any

from engine.storage import StoreError, WriteContext
from engine.text_shape import text_problem

_ENGINE = WriteContext(actor="engine", trust="trusted", op="organizations.move")
LINK_OP = "organizations.link"
_LINK = WriteContext(actor="engine", trust="trusted", op=LINK_OP)


def _named(tx: Any, name: str) -> list[Any]:
    wanted = " ".join(name.split()).casefold()
    return [
        org
        for org in tx.list("organization")
        if any(" ".join(n.split()).casefold() == wanted for n in [org.data["name"], *org.data.get("aliases", [])])
    ]


def sides_of(tx: Any, cfg: Any, org: Any) -> frozenset[str]:
    """The sides an organization is on: the one it is placed on, else those of the projects it is linked to. Empty when
    it is on none that can be told."""
    from engine import sides

    if org.data.get("side"):
        return frozenset([org.data["side"]])
    found = {sides.side_of_project(tx, cfg, p.id) for p in tx.find("project", {"organization": org.id})}
    return frozenset(s for s in found if s)


def find(tx: Any, name: str, side: str | None = None, cfg: Any = None) -> str | None:
    """The id of the organization with this name or alias, or None. With the item's `side` (and `cfg`), one on that side
    is found first, one placed on no side next, and one on another side never: the same name on another side is
    another organization."""
    candidates = _named(tx, name)
    if side is None or cfg is None:
        return candidates[0].id if candidates else None
    held = {org.id: sides_of(tx, cfg, org) for org in candidates}
    for org in candidates:
        if side in held[org.id]:
            return org.id
    return next((org.id for org in candidates if not held[org.id]), None)


def elsewhere(tx: Any, name: str, side: str, cfg: Any) -> Any | None:
    """An organization of this name that is on another side than `side` and none on it, or None."""
    found = _named(tx, name)
    return next((o for o in found if sides_of(tx, cfg, o) and side not in sides_of(tx, cfg, o)), None)


def _normal(name: str) -> str:
    return " ".join(name.split()).casefold()


def works_for(person: Any) -> set[str]:
    """The organizations someone's own details name, on any side they are on."""
    from engine import person_facts

    return {o for o in (person.get("org"), *(m.get("org") for m in person_facts.memberships(person))) if o}


def known_domains(tx: Any, cfg: Any, org_id: str) -> set[str]:
    """The mail domains of an organization and of the people who work for it, public mail services left out: what the
    records already say about where it is reached."""
    from engine.contacts import all_values
    from engine.set_aside import is_public_domain
    from engine.sides import _domain_of

    found: set[str] = set()
    for person in tx.list("person"):
        if org_id not in works_for(person.data) and person.data.get("stands_for") != org_id:
            continue
        for value in all_values(person.data.get("how_to_reach")):
            domain = _domain_of(value)
            if domain and not is_public_domain(domain, cfg):
                found.add(domain)
    return found


def domains_of_person(tx: Any, cfg: Any, person_id: str | None) -> set[str]:
    """The domains a person's own addresses give, public mail services left out."""
    from engine.contacts import all_values
    from engine.set_aside import is_public_domain
    from engine.sides import _domain_of

    person = tx.get("person", person_id) if person_id else None
    if person is None:
        return set()
    found = {_domain_of(v) for v in all_values(person.data.get("how_to_reach"))}
    return {d for d in found if d and not is_public_domain(d, cfg)}


def candidates_on(tx: Any, cfg: Any, name: str, side: str | None) -> list[Any]:
    """The organizations a name could mean on a side: those of that name on it, or, when none is, those of that name
    placed on no side."""
    candidates = _named(tx, name)
    if side is not None and cfg is not None:
        held = {org.id: sides_of(tx, cfg, org) for org in candidates}
        on_side = [org for org in candidates if side in held[org.id]]
        candidates = on_side or [org for org in candidates if not held[org.id]]
    return candidates


def match(
    tx: Any, cfg: Any, name: str, side: str | None, domains: set[str] | frozenset[str] = frozenset()
) -> tuple[str, str | None]:
    """Which organization a name means on a side, from the evidence beside it: ("one", id), ("candidate", id),
    ("none", None) or ("ambiguous", None). The organizations of that name on the side are the candidates (those placed
    on no side when none is on it). Only independent evidence links: a known domain picks its organization ("one"). A
    lone match with nothing to confirm it (no domain beside the name, or one the organization shows nothing to check
    against) is a "candidate", for the person to confirm. A domain that none of them has, when one of them has others,
    is a conflict, and two of the name with nothing to tell them apart are "ambiguous"."""
    candidates = candidates_on(tx, cfg, name, side)
    if not candidates:
        return "none", None
    if domains:
        known = {org.id: known_domains(tx, cfg, org.id) for org in candidates}
        hits = [org for org in candidates if known[org.id] & set(domains)]
        if len(hits) == 1:
            return "one", hits[0].id
        if hits:
            return "ambiguous", None
        if any(known.values()):
            return "ambiguous", None
    if len(candidates) == 1:
        return "candidate", candidates[0].id
    return "ambiguous", None


def same_name_problem(tx: Any, cfg: Any, name: str, side: str | None, except_id: str | None = None) -> str | None:
    """The person's own path: the words that ask whether this is another organization, or None. Another organization
    of the name on the same side (or one placed on no side, which every side finds) is asked about; one on another side
    never is."""
    wanted = _normal(name)
    for org in tx.list("organization"):
        if org.id == except_id or _normal(org.data["name"]) != wanted:
            continue
        theirs = sides_of(tx, cfg, org)
        if not side or not theirs or side in theirs:
            return f"Another organization is called {org.data['name']}. Is this a different one?"
    return None


def create(tx: Any, name: str, w: WriteContext, side: str | None = None) -> str:
    """Add an organization of this name, on `side` when one is given: the answer that it is another one."""
    data: dict[str, Any] = {"name": _normal_text(name)}
    if side is not None:
        data["side"] = side
    return tx.create("organization", data, w).id


def _normal_text(name: str) -> str:
    return " ".join(name.split())


def resolve(
    tx: Any, value: str | None, w: WriteContext, *, side: str | None = None, cfg: Any = None, same: bool = True
) -> str | None:
    """An organization's id from an id or a name: an id stays; a name finds its organization, or creates one. With the
    item's `side`, the organization of that name on the side is the one found, and one of the same name on another side
    is never reused: unless `same` (the person said it is the same one), a new organization is made on this side."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise StoreError(
            text_problem("An organization's name or id", value) or "An organization's name or id has to be text."
        )
    if not value.strip():
        return None
    value = value.strip()
    if tx.get("organization", value) is not None:
        return value
    found = find(tx, value, side, cfg)
    if found is None and side is not None and cfg is not None and same:
        other = elsewhere(tx, value, side, cfg)
        found = other.id if other is not None else None
    if found is not None:
        return found
    data: dict[str, Any] = {"name": " ".join(value.split())}
    if side is not None:
        data["side"] = side
    return tx.create("organization", data, w).id


def move_names(store: Any) -> int:
    """Give every person who holds an organization's name the organization's id instead. Returns how many moved."""
    moved = 0
    with store.transaction() as tx:
        for person in tx.list("person"):
            held = person.data.get("org")
            if not held or tx.get("organization", held) is not None:
                continue
            tx.update("person", person.id, {"org": resolve(tx, held, _ENGINE)}, _ENGINE, read_version=person.version)
            moved += 1
    return moved


def same_name(tx: Any, value: str, name: str) -> bool:
    """Whether an organization given by id or name is called `name`, by its own name or an alias, so that a project of
    that name is the organization itself (a business or job) and not work done for it."""
    if _normal(value) == _normal(name):
        return True
    org = tx.get("organization", value.strip())
    held = [org] if org is not None else _named(tx, value)
    return any(_normal(n) == _normal(name) for o in held for n in [o.data["name"], *o.data.get("aliases", [])])


def adopt_name(tx: Any, org_id: str, name: str, w: WriteContext) -> None:
    """Give an organization a side's name when it is linked by another form of it (an alias or another spelling): the
    name it had is kept as an alias, so it is still found by it."""
    org = tx.get("organization", org_id)
    if org.data["name"] != name:
        aliases = [a for a in org.data.get("aliases", []) if a != name]
        tx.update(
            "organization", org_id, {"name": name, "aliases": [*aliases, org.data["name"]]}, w, read_version=org.version
        )


def keep_names_together(
    tx: Any, cfg: Any, kind: str, record_id: str, was: str | None, name: str, w: WriteContext
) -> None:
    """The one name of a side and its organization: after a project or an organization is renamed, the project or
    projects it is linked to (`Project.organization`), and the entry its mail is kept on (`Person.stands_for`), take the
    same name in the same write, so no name is held twice
    and Undo takes both back. The rules that send mail to a renamed project say its new name too (`was` is the one it
    had). Does nothing for another kind of record or when the names already agree."""
    from engine import sender_rules

    name = " ".join(str(name).split())
    if kind == "project":
        sender_rules.restate(tx, cfg, record_id, was or "", name, w)
        project = tx.get("project", record_id)
        org = (
            tx.get("organization", project.data["organization"])
            if project and project.data.get("organization")
            else None
        )
        if org is not None and org.data["name"] != name:
            tx.update("organization", org.id, {"name": name}, w, read_version=org.version)
    elif kind == "organization":
        for project in tx.find("project", {"organization": record_id}):
            if project.data["name"] != name:
                tx.update("project", project.id, {"name": name}, w, read_version=project.version)
                sender_rules.restate(tx, cfg, project.id, project.data["name"], name, w)
        for entry in tx.find("person", {"stands_for": record_id}):
            if entry.data["full_name"] != name:
                aliases = list(dict.fromkeys([*(entry.data.get("aliases") or []), entry.data["full_name"]]))
                aliases = [a for a in aliases if a != name and "@" not in a]
                tx.update("person", entry.id, {"full_name": name, "aliases": aliases}, w, read_version=entry.version)


def own_organization(tx: Any, cfg: Any, person_id: str | None) -> bool:
    """Say the person the app is for works for their first side's organization, when their record names none. A person
    who already names an organization keeps it. Returns whether the record changed."""
    from engine.sides import side_list

    person = tx.get("person", person_id) if person_id else None
    if person is None or person.data.get("org"):
        return False
    for side in side_list(tx, cfg):
        org = tx.get("project", side.project).data.get("organization")
        if org and tx.get("organization", org) is not None:
            tx.update("person", person.id, {"org": org}, _LINK, read_version=person.version)
            return True
    return False


def link_sides(store: Any, cfg: Any) -> int:
    """Give every side that has no organization one, once: the organization with the side's name (or alias) is linked,
    else one is made, and the person the app is for is said to work for it when their record names none. A side that
    already has its organization is left alone, so a later start changes nothing. Returns how many sides were linked."""
    from engine.sides import side_list

    linked = 0
    with store.transaction() as tx:
        for side in side_list(tx, cfg):
            project = tx.get("project", side.project)
            held = project.data.get("organization")
            if held and tx.get("organization", held) is not None:
                continue
            org = resolve(tx, side.name, _LINK, side=side.project, cfg=cfg, same=False)
            adopt_name(tx, org, side.name, _LINK)
            tx.update("project", project.id, {"organization": org}, _LINK, read_version=project.version)
            own_organization(tx, cfg, cfg.workspace.user.person)
            linked += 1
    return linked


def release(tx: Any, cfg: Any, org_id: str | None) -> bool:
    """Take an organization back out with the side it was made for: when nothing but the person the app is for refers
    to it, their record stops naming it and it is deleted. An organization other people work for stays. Returns
    whether it was deleted."""
    from engine.records import referrers

    org = tx.get("organization", org_id) if org_id else None
    if org is None:
        return False
    me = cfg.workspace.user.person
    others = [(kind, rid) for kind, rid in referrers(tx, "organization", org.id) if (kind, rid) != ("person", me)]
    if others:
        return False
    person = tx.get("person", me) if me else None
    if person is not None and person.data.get("org") == org.id:
        tx.update("person", person.id, {"org": None}, _LINK, read_version=person.version)
    tx.delete("organization", org.id, _LINK, read_version=org.version)
    return True


def reclaim(tx: Any, cfg: Any, org_id: str | None) -> None:
    """Undo of `release`: bring the organization back, and the person the app is for names it again when their record
    names none."""
    org = tx.get("organization", org_id, include_deleted=True) if org_id else None
    if org is None:
        return
    if org.deleted:
        tx.undelete("organization", org.id, _LINK, read_version=org.version)
    person = tx.get("person", cfg.workspace.user.person) if cfg.workspace.user.person else None
    if person is not None and not person.data.get("org"):
        tx.update("person", person.id, {"org": org.id}, _LINK, read_version=person.version)
