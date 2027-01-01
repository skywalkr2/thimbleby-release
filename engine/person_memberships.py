"""Moving a person's per-side values onto their side memberships (design 6.34, S-0913).

A person's role, organization, team, stance, reason they matter and watched mark used to be one set of values on the
person record, with `facts_side` saying which side they held for. They now live on one membership per side. At start,
every person on at least one side with no memberships yet is moved, once:

- on one side: that side's membership takes the values;
- on several, with `facts_side` naming one of them: that side's membership takes the values and the others start empty;
- on several, with `facts_side` saying every side: each side's membership takes the same values;
- on several, with values and no side said: each side gets an empty membership and the values stay on the person,
  undecided, for the person to place (Today asks, as before);
- on one or several, with `facts_side` naming a side they are no longer on: the same, and the side named stays until the
  person places the values, so no side reads them meanwhile;
- on several with no values: each side gets an empty membership.

A person on no side keeps their values where they are; a forgotten person is left alone. Later starts find nobody to
move, so this runs once per person.
"""

from __future__ import annotations

from typing import Any

from engine import person_facts
from engine.storage import WriteContext

_WRITE = WriteContext(actor="engine", trust="trusted", op="migrate.memberships")
#: The flat fields a membership takes, with their empty values.
_CLEARED: dict[str, Any] = {"role": None, "org": None, "team": None, "stance": None, "why_they_matter": None}


def _sides(data: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for s in data.get("sides") or []:
        if isinstance(s, str) and s and s not in out:
            out.append(s)
    return out


def _member(side: str, data: dict[str, Any] | None) -> dict[str, Any]:
    if not data:
        return {"side": side}
    out: dict[str, Any] = {"side": side}
    if data.get("role"):
        out["roles"] = [{"name": str(data["role"])}]
    for field in ("org", "team", "stance", "why_they_matter"):
        if data.get(field):
            out[field] = data[field]
    if data.get("track_only"):
        out["track_only"] = True
    return out


def moved(data: dict[str, Any]) -> dict[str, Any] | None:
    """The changes that move one person's values onto memberships, or None when there is nothing to move."""
    if data.get("forgotten_on") or person_facts.memberships(data):
        return None
    sides = _sides(data)
    if not sides:
        return None
    has = person_facts.has_values(data)
    flat_cleared = {**_CLEARED, "track_only": False, "facts_side": None}
    if person_facts.stale(data):
        # Said to hold for a side they are no longer on: the values stay on the person, undecided, for them to place,
        # and the side named stays so that no side reads them meanwhile.
        return {"memberships": [_member(s, None) for s in sides]}
    if len(sides) == 1:
        return {"memberships": [_member(sides[0], data)], **(flat_cleared if has else {"facts_side": None})}
    said = data.get("facts_side")
    if said == person_facts.ALL:
        return {"memberships": [_member(s, data) for s in sides], **flat_cleared}
    if said in sides:
        return {"memberships": [_member(s, data if s == said else None) for s in sides], **flat_cleared}
    # No side said: the values stay on the person for them to place.
    return {"memberships": [_member(s, None) for s in sides], "facts_side": None}


def move_stored(store: Any) -> int:
    """Move every person who has values to move, once. Returns how many records changed."""
    todo = [(p, changes) for p in store.read().list("person") if (changes := moved(dict(p.data))) is not None]
    if not todo:
        return 0
    with store.transaction() as tx:
        for person, changes in todo:
            tx.update("person", person.id, changes, _WRITE, read_version=person.version)
    return len(todo)


def _filled_in(member: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    """A membership with the values it has none of filled in from `values`; what it already holds stays."""
    out = dict(member)
    add = _member(str(member["side"]), values)
    names = {str(r.get("name")) for r in out.get("roles") or []}
    roles = [*out.get("roles", []), *(r for r in add.get("roles", []) if r["name"] not in names)]
    if roles:
        out["roles"] = roles
    for field in ("org", "team", "stance", "why_they_matter", "track_only"):
        if field in add and not out.get(field):
            out[field] = add[field]
    return out


def placed(data: dict[str, Any], side: str) -> dict[str, Any] | None:
    """The changes that place a person's undecided values on one side's membership (or every side's, for `all`), when
    the person has memberships; None for a person who has none, whose values keep `facts_side` as before."""
    if not person_facts.memberships(data):
        return None
    sides = _sides(data)
    targets = sides if side == person_facts.ALL else [side]
    by_side = {str(m["side"]): dict(m) for m in person_facts.memberships(data)}
    members = []
    for s in sides:
        member = by_side.get(s, {"side": s})
        members.append(_filled_in(member, data) if s in targets else member)
    return {"memberships": members, **_CLEARED, "track_only": False, "facts_side": None}


#: The fields of a membership a person's edit may set, besides `side`.
MEMBER_FIELDS = ("roles", "org", "team", "stance", "why_they_matter", "track_only", "since", "dates")


class MembershipProblem(ValueError):
    """Why a membership change can't be made, in plain words."""


def dates_problem(side: str, fields: dict[str, Any], personal: str | None) -> str | None:
    """Named dates are kept on the personal side only, so no work side holds or reads them."""
    if fields.get("dates") and side != personal:
        return "named dates are kept on your personal side only"
    return None


def _checked(member: dict[str, Any]) -> dict[str, Any]:
    from engine.records import Membership

    return Membership.model_validate(member).model_dump(mode="json", exclude_none=True, exclude_defaults=True) | {
        "side": member["side"]
    }


def joined(data: dict[str, Any], side: str, fields: dict[str, Any], known_sides: list[str]) -> dict[str, Any]:
    """The changes that put a person on a side with a membership holding `fields`."""
    if side not in known_sides:
        raise MembershipProblem("that isn't one of your sides")
    if person_facts.membership_of(data, side) is not None:
        raise MembershipProblem("they are already on that side")
    member = _checked({**{k: v for k, v in fields.items() if k in MEMBER_FIELDS}, "side": side})
    sides = _sides(data)
    held = [s for s in known_sides if s in sides or s == side]
    return {"memberships": [*(dict(m) for m in person_facts.memberships(data)), member], "sides": held}


def changed(data: dict[str, Any], side: str, fields: dict[str, Any]) -> dict[str, Any]:
    """The changes that set `fields` on the person's membership on `side`. A side they are on with no membership yet
    gets one."""
    if side not in _sides(data):
        raise MembershipProblem("they aren't on that side")
    if unknown := sorted(set(fields) - set(MEMBER_FIELDS)):
        raise MembershipProblem(f"{', '.join(unknown)} isn't something a side holds for a person")
    members = [dict(m) for m in person_facts.memberships(data)]
    found = next((m for m in members if m.get("side") == side), None)
    if found is None:
        members.append(_checked({**fields, "side": side}))
    else:
        members[members.index(found)] = _checked({**found, **fields})
    return {"memberships": members}


def clashes(before: Any, now: Any, side: str, fields: dict[str, Any]) -> list[str]:
    """Which of `fields` changed on one side's membership between two states of a person's memberships: what someone
    else set there meanwhile, which a change resting on `before` would write over."""
    then = person_facts.membership_of({"memberships": before or []}, side) or {}
    held = person_facts.membership_of({"memberships": now or []}, side) or {}
    return sorted(f for f in fields if (then.get(f) or None) != (held.get(f) or None))


def left(data: dict[str, Any], side: str) -> dict[str, Any]:
    """The changes that take a person off a side: its membership goes, and the side leaves their sides."""
    if side not in _sides(data):
        raise MembershipProblem("they aren't on that side")
    members = [dict(m) for m in person_facts.memberships(data) if m.get("side") != side]
    return {"memberships": members, "sides": [s for s in _sides(data) if s != side]}


def let_go(data: dict[str, Any], side: str) -> dict[str, Any]:
    """The changes that leave a person naming a side nowhere among their sides, memberships and the sides of their
    names, for a side that is going (`left` is the person's own choice, and needs them on it). A name they were known by
    on that side alone goes with it, or it would stand for them on every other side. `facts_side` stays: naming a side
    they are no longer on keeps that side's flat values from every other side until the person places them
    (`person_facts.stale`)."""
    changes: dict[str, Any] = {}
    if side in (data.get("sides") or []):
        changes["sides"] = [s for s in data["sides"] if s != side]
    if person_facts.membership_of(data, side):
        changes["memberships"] = [dict(m) for m in person_facts.memberships(data) if m.get("side") != side]
    said = [dict(n) for n in data.get("alias_sides") or []]
    if any(n["side"] == side for n in said):
        changes["alias_sides"] = stay = [n for n in said if n["side"] != side]
        only_there = {n["name"].casefold() for n in said} - {n["name"].casefold() for n in stay}
        if only_there and not [s for s in data.get("sides") or [] if s != side]:
            changes["aliases"] = [a for a in data.get("aliases") or [] if a.casefold() not in only_there]
    return changes


def without_organization(data: dict[str, Any], org: str) -> dict[str, Any]:
    """The changes that leave a person working for an organization nowhere, on any side; everything else they have on a
    side stays."""
    held = [dict(m) for m in person_facts.memberships(data)]
    changes: dict[str, Any] = {"org": None} if data.get("org") == org else {}
    if any(m.get("org") == org for m in held):
        changes["memberships"] = [{**m, "org": None} if m.get("org") == org else m for m in held]
    return changes


def stance_target(data: dict[str, Any], side: str | None) -> str | None:
    """The side whose membership a stance goes on: the side named, else a person's only membership. None for a person
    with no memberships, whose stance stays a flat value. Raises when they have several and no side is named."""
    members = person_facts.memberships(data)
    if not members:
        return None
    if side:
        return side
    if len(members) == 1:
        return str(members[0]["side"])
    raise MembershipProblem("they are on several sides: say which side this is for")


#: The flat fields that are a side's to hold once a person has memberships.
_SIDE_FIELDS = ("role", "org", "team", "stance", "why_they_matter", "track_only")


#: What someone does on a side of work, and for whom.
_PART_FIELDS = ("role", "org", "team")


def routed(data: dict[str, Any], fields: dict[str, Any], side: str | None) -> dict[str, Any]:
    """A write of a person's fields as it lands once they have memberships: the side's fields go on the membership of
    `side` (or, when none is named, of their only side), a side taken out of `sides` takes its membership with it, and
    the rest is written as given. A person with no memberships is written as given. Raises when the side's fields name
    no side and the person is on several."""
    members = person_facts.memberships(data)
    if not members:
        return fields
    out = dict(fields)
    if "sides" in out:
        kept = {s for s in out["sides"] or [] if isinstance(s, str)}
        out["memberships"] = [dict(m) for m in members if m.get("side") in kept]
        data = {**data, "sides": out["sides"], "memberships": out["memberships"]}
    own = {f: out.pop(f) for f in _SIDE_FIELDS if f in out}
    if not own:
        return out
    target = side or _only_side(members, _sides(data))
    if target is None:
        raise MembershipProblem("they are on several sides: say which side this is for")
    if "role" in own:
        role = own.pop("role")
        own["roles"] = [{"name": str(role)}] if role else []
    out["memberships"] = changed(data, target, own)["memberships"]
    return out


def _only_side(before: list[Any], after: list[str]) -> str | None:
    """The one side a value with no side said is for: the only one they were on and still are, else the only one the
    write leaves them on."""
    if len(before) == 1 and str(before[0]["side"]) in after:
        return str(before[0]["side"])
    return after[0] if len(after) == 1 else None


def part_side(on: list[str], personal: str | None) -> str | None:
    """The side a role, an organization or a team is for when none is said: the one side of work among those a person is
    on, or their only side. None when more than one fits, which is the person's to say."""
    work = [s for s in on if s != personal]
    return work[0] if len(work) == 1 else on[0] if len(on) == 1 else None


def edited(data: dict[str, Any], fields: dict[str, Any], personal: str | None) -> dict[str, Any]:
    """The person's own edit of someone as it lands (`routed`), with a role, an organization or a team on the side of
    work the same edit adds or keeps, never on `personal` beside it. What someone who gets a second side had before
    stays with the side it was for. Raises when more than one side fits."""
    after = _sides({**data, **{k: v for k, v in fields.items() if k == "sides"}})
    part = {f: v for f, v in fields.items() if f in _PART_FIELDS}
    rest = {f: v for f, v in fields.items() if f not in _PART_FIELDS}
    first: dict[str, Any] = {}
    if not person_facts.memberships(data):
        if not after or not (part or ("sides" in fields and len(after) > 1)):
            return fields  # on no side, or on one with nothing here that is a side's to hold
        first = moved(data) or moved({**data, "sides": after}) or {}
    out = {**first, **routed({**data, **first}, rest, None)}
    if not part:
        return out
    target = part_side(after, personal)
    if target is None:
        raise MembershipProblem("they are on several sides: say which side this is for")
    if "role" in part:
        role = part.pop("role")
        part["roles"] = [{"name": str(role)}] if role else []
    return {**out, "memberships": changed({**data, **out}, target, part)["memberships"]}


def started(data: dict[str, Any], personal: str | None, side: str | None = None) -> dict[str, Any]:
    """A new person's record as it is made: on several sides, their role and organization are on the side of work they
    are for (`side` when said). Raises when more than one fits; written as given on one side or none."""
    on = _sides(data)
    part = {f: data[f] for f in _PART_FIELDS if data.get(f)}
    if len(on) < 2 or not part:
        return data
    target = side or part_side(on, personal)
    if target is None:
        raise MembershipProblem("they are on several sides: say which side this is for")
    bare = {**data, **dict.fromkeys(part), "memberships": [{"side": s} for s in on]}
    return {**bare, **routed(bare, part, target)}
