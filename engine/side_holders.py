"""What names a project as a side without blocking its removal: the people who hold it among their sides or
memberships, and the views inside it (design 5.1, 6.32). Removing a project takes them off it in the same change, so
nothing is left naming a side that is gone; a side taken out during setup counts them as filed under it. The people
part is `engine.sides.people_on`; views are read here, never in `engine.sides`, whose filing never depends on them."""

from __future__ import annotations

from typing import Any

from engine.person_memberships import let_go
from engine.sides import filed_under, people_on, removable_side


def views_inside(view: Any, project_id: str) -> list[str]:
    """The ids of the views inside a side."""
    return [v.id for v in view.list("view") if v.data.get("side") == project_id]


def let_go_ops(view: Any, project_id: str) -> list[dict[str, Any]]:
    """The ops that leave nothing naming a project as a side once it goes: each person who holds it is taken off it
    (their sides, their membership of it and the names they have there), and each view inside it is removed. Empty when
    nothing names it so."""
    ops: list[dict[str, Any]] = []
    known_there = [
        p.id for p in view.list("person") if any(n["side"] == project_id for n in p.data.get("alias_sides") or [])
    ]
    for person_id in dict.fromkeys([*people_on(view, [project_id]), *known_there]):
        person = view.get("person", person_id)
        fields = let_go(dict(person.data), project_id)
        record = {"kind": "person", "id": person_id}
        ops.append({"op": "record.edit", "record": record, "fields": fields, "read_version": person.version})
    return ops + [{"op": "view.remove", "id": v} for v in views_inside(view, project_id)]


def side_removable(view: Any, project_id: str) -> bool:
    """Whether a side can be taken out as empty during setup: nothing is filed under it, nobody holds it as a side, and
    no view is inside it."""
    return removable_side(view, project_id) and not views_inside(view, project_id)


def side_filed(view: Any, project_id: str) -> int:
    """How many records are filed under a side, the views inside it among them."""
    return filed_under(view, project_id) + len(views_inside(view, project_id))
