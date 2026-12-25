"""What a person is on each side of the person's life (design 6.11, 6.34).

A person on two or more sides has one record, with one role, organization, team, stance (and the older mark that they
are only watched) and reason they matter. Those are facts about one side: a person the user reports to at their job is a
client at a business, and "don't chase them" taught on one side says nothing about the other. `Person.facts_side` says
which side those values hold for (a side's id) or `all`:

- bound work on a side reads the values only when `facts_side` is that side or `all`, and otherwise treats them as
  unset;
- a value with no `facts_side`, on a person on two or more sides, applies to no side's work until the person answers
  which side it is for (`undecided`, asked on Today, answered with `person.facts_side`);
- the assistant's change to those fields for such a person waits for the person, naming the sides.

A person on one side, or on none, is unchanged: their values hold wherever they are read. Work that is not on a side
(the person's own oversight across sides) reads a value once it was said to hold for a side.

Memberships (design 6.34, S-0913): a person has one membership per side they are on, holding that side's roles,
organization, team, stance, reason they matter and the watched mark. Work on a side reads that side's membership, and
nothing of another side's: `on_side` is the one door, and `value` reads through it. The flat fields are what is not on
a side yet: a person on no side, or a value on a person with several sides that the person hasn't placed
(`undecided`, asked on Today)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from engine import sides

#: Every side.
ALL = "all"
#: The fields a side's own view of a person is in.
FIELDS = ("role", "org", "team", "stance", "why_they_matter")
#: What counts as having a value of the person's own on a side: those fields and the older mark that they are watched.
_HOLDING = (*FIELDS, "track_only")


def on_many(data: Mapping[str, Any]) -> bool:
    """Whether a person's record puts them on two or more sides."""
    return len({s for s in data.get("sides") or [] if isinstance(s, str) and s}) >= 2


def side_of(view: Any, data: Mapping[str, Any]) -> str | None:
    """The side an item (a to-do, a question, a fact) is on, as the id of the top project of the first project it names
    that has one; None when it names none."""
    for project in sides.projects_of(dict(data)):
        top = sides.top_of(view, project)
        if top:
            return top
    return None


def memberships(data: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """A person's memberships, as stored."""
    return [m for m in data.get("memberships") or [] if isinstance(m, Mapping) and m.get("side")]


def membership_of(data: Mapping[str, Any], side: str | None) -> Mapping[str, Any] | None:
    """The person's membership on `side`, or None."""
    if not side:
        return None
    return next((m for m in memberships(data) if m.get("side") == side), None)


def role_text(member: Mapping[str, Any]) -> str | None:
    """A membership's roles as one line of plain words, or None when it has none."""
    names = [str(r.get("name")) for r in member.get("roles") or [] if isinstance(r, Mapping) and r.get("name")]
    return ", ".join(names) or None


def _member_values(member: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "role": role_text(member),
        "org": member.get("org"),
        "team": member.get("team"),
        "stance": member.get("stance"),
        "why_they_matter": member.get("why_they_matter"),
        "track_only": bool(member.get("track_only")),
        "dates": [dict(d) for d in member.get("dates") or []],
    }


def shown(data: Mapping[str, Any], field: str) -> Any:
    """A person's role or organization as the list of people and their form show it: their only membership's when it
    holds one, else the flat value. On several sides it is each side's own, shown there."""
    held = memberships(data)
    if len(held) == 1 and (own := _member_values(held[0]).get(field)):
        return own
    return data.get(field)


_EMPTY: dict[str, Any] = {**{f: None for f in FIELDS}, "track_only": False}


def on_side(data: Mapping[str, Any], side: str | None) -> dict[str, Any]:
    """The person as work on `side` sees them: everything that is the same on every side, with that side's membership in
    the flat role, organization, team, stance, reason they matter and watched mark, and no other side's. With no
    membership on that side, those are the flat values when they hold for it (`holds_for`), else empty. A membership's
    values never show to work on no side (`side` None). The `memberships` list itself never leaves this door."""
    out = {k: v for k, v in data.items() if k != "memberships"}
    out["dates"] = []  # a side's named dates come only from its own membership
    member = membership_of(data, side)
    on = {x for x in data.get("sides") or [] if isinstance(x, str)}
    if member is not None:
        out.update(_member_values(member))
    elif not holds_for(data, side) or (side is not None and on and side not in on):
        # Work on a side the person isn't on never reads their values: they belong to the sides they are on.
        out.update(_EMPTY)
    return out


def holds_for(data: Mapping[str, Any], side: str | None) -> bool:
    """Whether a person's role, organization, team, stance and reason they matter hold for work on `side`. Always, for a
    person on fewer than two sides. Otherwise when they were said to hold for every side or for that side; for work on
    no side (`side` None) when they were said to hold for any."""
    if stale(data):
        return False
    if not on_many(data):
        return True
    said = data.get("facts_side")
    if not said:
        return False
    return side is None or said in (ALL, side)


def value(data: Mapping[str, Any], field: str, side: str | None) -> Any:
    """A person's value of one of those fields as work on `side` reads it: that side's membership's, else the flat value
    when it holds for the side, else None."""
    return on_side(data, side).get(field)


def has_values(data: Mapping[str, Any]) -> bool:
    """Whether the person has any of those values set."""
    return any(data.get(f) for f in _HOLDING)


def stale(data: Mapping[str, Any]) -> bool:
    """Whether a person's values were said to hold for one side they are no longer on."""
    said = data.get("facts_side")
    on = {s for s in data.get("sides") or [] if isinstance(s, str) and s}
    return bool(said) and said != ALL and said not in on


def undecided(data: Mapping[str, Any]) -> bool:
    """A person with values that hold for no side's work, and Today asks: on two or more sides with no word on which
    side they hold for, or said to hold for a side they are no longer on."""
    if data.get("forgotten_on") or not has_values(data):
        return False
    return (on_many(data) and not data.get("facts_side")) or stale(data)


def choices(view: Any, cfg: Any, data: Mapping[str, Any]) -> list[str]:
    """The sides a person's values may be said to hold for: the sides they are on, then `all`."""
    return [*sides.person_sides(view, cfg, dict(data)), ALL]


def problem(view: Any, cfg: Any, data: Mapping[str, Any], said: str | None) -> str | None:
    """Why a `facts_side` can't be set for a person, or None: it is one of the sides they are on, or `all`."""
    if said is None or said == ALL:
        return None
    if said not in sides.person_sides(view, cfg, dict(data)):
        return "that is not one of the sides this person is on"
    return None
