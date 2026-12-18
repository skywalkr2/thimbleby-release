"""The one rule for a project's name (design 5.1): a name is taken only within a side, whoever asks (the project form,
setup, the person's own edit, rename and move, the assistant's `project.add`).

`project_name_problem` is the whole rule. A side is read from the parent chain; a project with no parent (or one whose
chain ends in no side) is compared with the other top-level projects. Names compare without regard to case and
surrounding space. An edit that leaves both the name and the place as they are always passes, so a pair that already
shares a name stays editable.
"""

from __future__ import annotations

from typing import Any

from engine import sides


def _key(name: Any) -> str:
    return " ".join(str(name).split()).casefold()


def _scope(view: Any, cfg: Any, parent: str | None) -> tuple[str | None, set[str]]:
    own = sides.side_of_project(view, cfg, parent) if parent else None
    return own, set(sides.side_ids(view, cfg))


def project_name_problem(
    view: Any, cfg: Any, name: str, parent: str | None, except_id: str | None = None
) -> str | None:
    """Why a project of this name can't go under `parent` (or at the top), in plain words, or None. `except_id` is the
    project being renamed or moved, which never clashes with itself."""
    own, on_sides = _scope(view, cfg, parent)
    wanted = _key(name)
    for p in view.list("project"):
        if p.id == except_id or _key(p.data["name"]) != wanted:
            continue
        there = sides.side_of_project(view, cfg, p.id)
        if there == own or (own is None and p.id in on_sides):
            return f"there is already a project called {name}"
    return None


def changed_problem(view: Any, cfg: Any, project_id: str, fields: dict[str, Any]) -> str | None:
    """Why an edit of an existing project's `name` or `parent` can't be made, or None. Only a name or a place that
    differs from the one it has is checked."""
    current = view.get("project", project_id)
    if current is None or not ({"name", "parent"} & fields.keys()):
        return None
    name = fields.get("name") or current.data["name"]
    parent = fields["parent"] if "parent" in fields else current.data.get("parent")
    if _key(name) == _key(current.data["name"]) and parent == current.data.get("parent"):
        return None
    return project_name_problem(view, cfg, name, parent, except_id=project_id)
