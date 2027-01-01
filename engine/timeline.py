"""The schedule's timeline (design 7.7, "Timeline"): where each piece of work stands over the coming weeks. One lane per
project that has something in the range, grouped under its side; on a lane, the calendar entries, the to-dos and
promises with a day, the project's target day and the dated facts filed under it, each told apart by kind; and the days
people don't work. What stands on each day is the schedule's own list (`engine.schedule.standing`), so a day holds the
same things here as in Day, Week and Month; nothing here calls AI, reaches a service or changes a record.

A lane belongs to the project an item names; an item filed on a side itself is on the side's own lane, and a calendar
entry that names no project is on the lane of the one side its calendar serves, or on none (the screen's "other" lane).
The days people don't work come in two parts: the workspace's own (its weekly rest days and holidays), once for every
lane, and each lane's own (its owner's team's days off and the owner's own away periods).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Any, Literal

from engine import dated_facts, day_clashes, day_titles, days_off, same_payment
from engine.schedule import Entry, Standing, clashes_between, entry_on, standing, work_days
from engine.sides import (
    personal_project,
    project_names,
    projects_of,
    side_ids,
    side_names,
    side_of_project,
    top_of,
)
from engine.today import zone
from engine.views import views_of_project

#: The ranges a timeline can show, by name, and how many days each is (a whole number of weeks).
RANGES: dict[str, int] = {"two_weeks": 14, "ten_weeks": 70, "quarter": 91}

Kind = Literal["entry", "todo", "promise", "target", "fact"]
State = Literal["open", "overdue", "done"]
OffKind = Literal["weekend", "holiday", "team", "away"]


@dataclass
class Item:
    """One thing on a lane: `start` and `end` are days (the same day for a thing on one day, a bar when they differ).
    `id` is the id of the record it is: the calendar entry's (or the connected event's), the to-do's, the project's for
    its target day, the fact's. `entry` is the schedule's own entry for it, so the screen filters it, names it and opens
    it as the other views do. `short` is its title for a lane, where a saved day's whole sentence has no room
    (`engine.day_titles`); `must` is whether it is a payment or a deadline, which a crowded week names first."""

    kind: Kind
    id: str
    title: str
    start: date
    end: date
    state: State = "open"
    owners: list[dict[str, Any]] = field(default_factory=list)
    entry: Entry | None = None
    detail: str | None = None
    short: str = ""
    must: bool = False


@dataclass
class OffDay:
    day: date
    kind: OffKind
    reason: str = ""


@dataclass
class Lane:
    project: str | None
    name: str
    side: str | None
    in_project: bool
    views: list[str] = field(default_factory=list)
    parent: str | None = None
    parent_name: str | None = None
    depth: int = 0
    owner: str | None = None
    team: str | None = None
    days_off: list[OffDay] = field(default_factory=list)
    works_on: list[date] = field(default_factory=list)
    items: list[Item] = field(default_factory=list)


@dataclass
class Timeline:
    first: date
    last: date
    range: str
    lanes: list[Lane]
    off_days: list[OffDay]
    clashes: list[day_clashes.Found] = field(default_factory=list)


def range_days(name: str | None, default: str) -> tuple[str, int]:
    """The name and the number of days of a range: the one named, or the default when none is named or the name is not
    a range."""
    chosen = name if name in RANGES else default if default in RANGES else "ten_weeks"
    return chosen, RANGES[chosen]


def _parent_of(view: Any, project_id: str) -> str | None:
    record = view.get("project", project_id)
    parent = record.data.get("parent") if record is not None else None
    return parent if parent and view.get("project", parent) is not None else None


def _owner_of(view: Any, project_id: str) -> str | None:
    """The person who owns a project: its own owner, else its nearest parent's."""
    seen: list[str] = []
    current: str | None = project_id
    while current and current not in seen:
        seen.append(current)
        record = view.get("project", current)
        if record is None:
            return None
        if record.data.get("owner"):
            return str(record.data["owner"])
        current = record.data.get("parent")
    return None


def _first_project(view: Any, record: Any) -> str | None:
    """The first project a record names that is there."""
    return next((p for p in projects_of(record.data) if view.get("project", p) is not None), None)


def _short(cfg: Any, thing: Standing) -> str:
    if thing.kind != "fact":
        return thing.title
    line = dated_facts.plain_line(thing.record.data["text"], thing.record.data.get("on_line"))
    return day_titles.short(cfg, thing.title, thing.days[0], line)


def _must(cfg: Any, thing: Standing) -> bool:
    """Whether a thing is a payment or a deadline: a bill's or a deadline's day, a payment told in several places, or
    an entry or a to-do whose own words say so. A parcel is neither, whatever it cost."""
    if thing.kind == "fact":
        return thing.day_kind in ("bill", "deadline")
    if thing.kind == "target" or thing.item.delivery is not None:
        return False
    return bool(thing.joined) or same_payment.asks_money_or_a_day(cfg, thing.title)


def _items(store: Any, cfg: Any, now: datetime, first: date, last: date) -> list[tuple[str | None, Item]]:
    """Every item that falls in the range, with the project it is filed under (None for none)."""
    view = store.read()
    found: list[tuple[str | None, Item]] = []
    for thing in standing(store, cfg, now, first, last):
        if thing.kind == "target":
            project: str | None = thing.id
        else:
            records = [t.record for t in [thing, *thing.joined] if t.record is not None]
            project = next((p for r in records if (p := _first_project(view, r)) is not None), None)
            if project is None and thing.kind == "entry":
                project = thing.side
        # What is past due stands at today and says in its details the day it was due.
        detail = thing.due.isoformat() if thing.state == "overdue" and thing.due else thing.day_kind
        found.append(
            (
                project,
                Item(
                    thing.kind,
                    thing.id,
                    thing.title,
                    thing.days[0],
                    thing.days[-1],
                    "open" if thing.state in ("on_hold", "to_check") else thing.state,
                    thing.owners,
                    entry_on(cfg, thing, thing.days[0]),
                    detail,
                    _short(cfg, thing),
                    _must(cfg, thing),
                ),
            )
        )
    return _folded(found)


def _folded(found: list[tuple[str | None, Item]]) -> list[tuple[str | None, Item]]:
    """Runs of the same thing on consecutive days become one band over those days: a daily repeat (one calendar entry
    on each day) or identical to-dos with a day (a due date repeated each day). What differs in title, project, kind,
    owner or state (a date called off among them) stays apart; a thing already over several days is left as it is."""
    foldable = ("entry", "todo", "promise")

    def folds(p: tuple[str | None, Item]) -> bool:
        return p[1].kind in foldable and p[1].state != "overdue"

    def key(pair: tuple[str | None, Item]) -> tuple[Any, ...]:
        project, i = pair
        said = (i.entry.item.cancelled, i.entry.state, str(i.entry.whose)) if i.entry is not None else ()
        return (project, i.kind, i.id if i.kind == "entry" else "", i.title, i.state, said)

    kept: list[tuple[str | None, Item]] = [p for p in found if not folds(p) or p[1].start != p[1].end]
    singles = sorted((p for p in found if folds(p) and p[1].start == p[1].end), key=lambda p: (str(key(p)), p[1].start))
    band: tuple[str | None, Item] | None = None
    for pair in singles:
        project, i = pair
        if band is not None and key(band) == key(pair) and i.start <= band[1].end + timedelta(days=1):
            if i.start > band[1].end:
                band[1].end = i.start
            continue
        if band is not None:
            kept.append(band)
        band = (project, replace(i))
    if band is not None:
        kept.append(band)
    return kept


def _workspace_off(cfg: Any, first: date, last: date) -> list[OffDay]:
    week = set(work_days(cfg))
    found = [
        OffDay(first + timedelta(days=n), "weekend")
        for n in range((last - first).days + 1)
        if (first + timedelta(days=n)).weekday() not in week
    ]
    found += [OffDay(day, "holiday", reason) for day, reason in days_off.holidays_off(cfg, None, first, last)]
    return sorted(found, key=lambda o: (o.day, o.kind))


def _side_choice(
    view: Any, cfg: Any, project: str, shared: list[OffDay], first: date, last: date
) -> tuple[list[OffDay], list[date]]:
    """How a work side's own holiday choices (`Project.holidays`) change a lane on it: the holidays it takes off that
    the workspace doesn't, and the workspace's holidays it works. Nothing for a lane on Personal or on no side."""
    top = top_of(view, project)
    record = view.get("project", top) if top else None
    if record is None or top == personal_project(view, cfg) or top not in side_ids(view, cfg):
        return [], []
    if not record.data.get("holidays"):
        return [], []
    kept = set(days_off.holidays_off(cfg, None, first, last, side=record.data))
    workspace = {(o.day, o.reason) for o in shared if o.kind == "holiday"}
    off = [OffDay(day, "holiday", reason) for day, reason in sorted(kept - workspace)]
    return off, sorted({day for day, reason in workspace - kept})


def _lane_off(view: Any, cfg: Any, owner: str | None, shared: list[OffDay], first: date, last: date) -> list[OffDay]:
    """The days off a lane has beyond the workspace's: its owner's teams' and the owner's own away periods."""
    if not owner:
        return []
    already = {(o.day, o.reason) for o in shared if o.kind == "holiday"}
    found: list[OffDay] = []
    for day, whose, reason in days_off.kinds(view, cfg, owner, first, last):
        if (day, reason) not in already:
            found.append(OffDay(day, "team" if whose == "team" else "away", reason))
    return sorted(found, key=lambda o: (o.day, o.kind))


def timeline(store: Any, cfg: Any, now: datetime, start: date | None = None, range_name: str | None = None) -> Timeline:
    """The timeline from `start` (the first day of the week the person is in when none) for a named range (the
    configured one when none). Lanes are in order: each side's, Personal first, then lanes on no side; inside a side a
    project's lane comes before the lanes of the projects inside it, which are indented."""
    view = store.read()
    here = zone(cfg)
    name, count = range_days(range_name, cfg.ui.schedule.timeline_range)
    today = now.astimezone(here).date()
    if start is None:
        from engine.config.schema import WEEKDAYS

        begin = WEEKDAYS.index(cfg.ui.schedule.week_starts_on)
        start = today - timedelta(days=(today.weekday() - begin) % 7)
    last = start + timedelta(days=count - 1)

    by_project: dict[str | None, list[Item]] = {}
    for project, item in _items(store, cfg, now, start, last):
        by_project.setdefault(project, []).append(item)

    names = {**side_names(view, cfg), **project_names(view, cfg)}
    sides = set(side_ids(view, cfg))
    shared = _workspace_off(cfg, start, last)
    lanes: dict[str | None, Lane] = {}
    for project, items in by_project.items():
        items.sort(key=lambda i: (i.start, i.end, i.kind, i.title.casefold()))
        if project is None:
            lanes[None] = Lane(None, "", None, False, [], items=items)
            continue
        parent = _parent_of(view, project)
        owner = _owner_of(view, project)
        teams = days_off.teams_of(view, owner) if owner else []
        side_off, works_on = _side_choice(view, cfg, project, shared, start, last)
        lanes[project] = Lane(
            project=project,
            name=names.get(project, ""),
            side=side_of_project(view, cfg, project),
            in_project=project not in sides,
            views=views_of_project(view, project),
            parent=parent,
            owner=owner,
            team=teams[0] if teams else None,
            days_off=sorted(side_off + _lane_off(view, cfg, owner, shared, start, last), key=lambda o: (o.day, o.kind)),
            works_on=works_on,
            items=items,
        )

    # Depth and place: a lane sits under the nearest lane above it in its parent chain.
    def lane_above(project: str) -> str | None:
        seen = [project]
        current = _parent_of(view, project)
        while current and current not in seen:
            if current in lanes:
                return current
            seen.append(current)
            current = _parent_of(view, current)
        return None

    above = {p: lane_above(p) for p in lanes if p is not None}
    for p, lane in lanes.items():
        if p is None:
            continue
        up, depth = above[p], 0
        while up:
            depth += 1
            up = above.get(up)
        lane.depth = depth
        if lane.parent and lane.parent not in lanes and lane.parent not in sides:
            lane.parent_name = names.get(lane.parent)

    def order(side: str | None) -> list[Lane]:
        mine = [p for p, lane in lanes.items() if p is not None and lane.side == side]
        out: list[Lane] = []

        def walk(under: str | None) -> None:
            kids = sorted(
                (p for p in mine if above[p] == under), key=lambda p: (p != side, names.get(p, "").casefold(), p)
            )
            for p in kids:
                out.append(lanes[p])
                walk(p)

        walk(None)
        return out

    ordered: list[Lane] = []
    for side in [*side_ids(view, cfg), None]:
        ordered += order(side)
    if None in lanes:
        ordered.append(lanes[None])
    return Timeline(start, last, name, ordered, shared, clashes_between(store, cfg, now, start, last))
