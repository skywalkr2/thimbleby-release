"""Projects inside projects (a book in its series): the language work on a record is written in, and what AI work on a
project and everything in it has cost against the budget the person set."""

from __future__ import annotations

from typing import Any

from engine.draft_checks import KnownLinks, link_key
from engine.money import usd


def chain(view: Any, project_id: str | None) -> list[Any]:
    """The project and the projects above it, nearest first; stops at a loop or a missing parent."""
    found, seen = [], set()
    current = view.get("project", project_id) if project_id else None
    while current is not None and current.id not in seen:
        found.append(current)
        seen.add(current.id)
        up = current.data.get("parent")
        current = view.get("project", up) if isinstance(up, str) else None
    return found


def source_for_link(cfg: Any, link: str) -> str | None:
    """The id of a running source that reads addresses on the link's host, else None: nothing set up can open it."""
    host = link_key(link)[0]
    for source in cfg.watch.sources:
        if not source.enabled:
            continue
        known = KnownLinks()
        known.add_values(source.settings)
        if host and host in known.hosts:
            return source.id
    return None


def project_of(record: Any) -> str | None:
    """The project a record is in: itself for a project, else its `project` field."""
    if record is None:
        return None
    if record.kind == "project":
        return record.id
    value = record.data.get("project")
    return value if isinstance(value, str) else None


def language_for(view: Any, default: str, record: Any) -> str:
    """The language tag work on a record is written in: its project's, else the nearest parent's, else the
    workspace's."""
    for project in chain(view, project_of(record)):
        if project.data.get("language"):
            return project.data["language"]
    return default


def spent_by_project(store: Any) -> dict[str, float]:
    """USD spent on AI work, for every project that has any: work about the project, records in it and projects inside
    it. Only runs that name a cost are read, so the answer grows with the paid work, not with the history."""
    from engine.packet import target_of

    view = store.read()
    totals: dict[str, float] = {}
    above: dict[str | None, list[str]] = {}
    for run in view.runs_with_cost():
        cost = run.data.get("cost_usd") or 0.0
        request_id = run.data.get("request")
        if request_id not in above:
            request = view.get("request", request_id) if request_id else None
            about = target_of(store, request.data) if request else None
            record = view.get(*about) if about else None
            above[request_id] = list(dict.fromkeys(p.id for p in chain(view, project_of(record))))
        for project_id in above[request_id]:
            totals[project_id] = totals.get(project_id, 0.0) + cost
    return totals


def spent_on(store: Any, project_id: str) -> float:
    """USD spent on AI work about this project, records in it and projects inside it."""
    return spent_by_project(store).get(project_id, 0.0)


def budget_problem(store: Any, request: dict, estimate: float | None) -> str | None:
    """Why a run would go over the budget of the project it is about (or one above it), or None."""
    from engine.packet import target_of

    view = store.read()
    about = target_of(store, request)
    record = view.get(*about) if about else None
    for project in chain(view, project_of(record)):
        budget = project.data.get("budget_usd")
        if budget is None:
            continue
        spent = spent_on(store, project.id)
        cost = estimate or 0.0
        if spent + cost > budget:
            name = project.data["name"]
            about_cost = f" and this would cost about {usd(cost)}" if cost else ""
            return (
                f"{name} has a budget of {usd(budget)}; {usd(spent)} is spent{about_cost}. "
                "Raise the budget on the project, or set this aside."
            )
    return None
