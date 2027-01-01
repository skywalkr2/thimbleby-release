"""Sides in the data (design 6.32): the person's own life (Personal) and any number of other sides, each a job or a
business of their own.

`project.personal` names the top project of Personal and `project.sides` lists the others (the older single
`project.business` is read as the first). A side is identified by the id of its top project. A project is on a side by
the top of its parent chain; a person is on the sides their record names (`sides`, or the older `side` read as
Personal, the first side or both); an item is on the side of the project it is filed under. Filing by people
(`file_by_people`) gives an item that names no project the side's top project when the people it names, and the one it
came from, are on one side; people on several sides, and people not known, don't decide. When the people don't place an
item and there is another side, the signals after them may, each a rank read in order, the first that decides deciding
and a rank pointing to two or more sides deciding nothing: the sides the watched source serves (one decides, several
narrow every later rank to them), the sender's mail domain when the sender is nobody known, a project's aliases, the
names of projects that count by themselves (two or more words, or one that is no everyday word), then the configured
`project.side_words` (the personal words, and the business words while there is exactly one other side); the item's text
and quote are matched as whole words whatever their case; last, the conversation the message goes on with. Whatever
files an item is kept on it (`filed_by`) so the item can say why, and the assistant is asked once (the
`project-unfiled` lint) before it stands. A project the assistant gave is never changed. An item no rank decides is
filed nowhere: it is made with that part open and asked about, first who it is from and which side they are on
(`engine.whose`). Items an earlier version put under a side on a guess stay there, still offered (`engine.filing`).
Reads only, except `make_personal` and `set_business`, which write the project each side needs.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from engine.contacts import all_values
from engine.language_words import language_words
from engine.mail_kinds import is_tracked, kind_of_input
from engine.ops import ActionAddOp, FactOp, NoteOp, ProjectAddOp, QuestionAddOp
from engine.records import FiledBy, referrers, referrers_among
from engine.storage import StoreError, WriteContext
from engine.yaml_load import load_yaml

#: A side is the id of its top project.
Side = str
#: What a side is: a job (the person works for someone) or a business of their own.
SIDE_KINDS = ("job", "business")

WORDS_FILE = Path(__file__).parent / "defaults" / "words.yaml"
PERSONAL_NAME_KEY = "project.personal_name"
SETTING_PERSONAL = "workspace.project.personal"
SETTING_BUSINESS = "workspace.project.business"
SETTING_SIDES = "workspace.project.sides"
SETTING_PERSONAL_HOURS = "workspace.project.personal_hours"
#: The hours a side may keep for what the assistant adds to Today on its own.
HOURS = ("working", "any")


@lru_cache(maxsize=1)
def _shipped_words() -> dict[str, Any]:
    """The shipped sheet, read and parsed once: it is a file of the program, and reading it for every word made a
    screen's reads cost more than the rest of their work."""
    return load_yaml(WORDS_FILE.read_text(encoding="utf-8")) or {}


def words_sheet() -> dict[str, Any]:
    """The words the engine writes into the person's own records itself, by wording-sheet key, as shipped (a copy, so a
    caller that changes it changes nothing for the next)."""
    return dict(_shipped_words())


def word(cfg: Any | None, key: str) -> str:
    """A word the engine writes into a record: the workspace's wording override, else the shipped default."""
    override = (cfg.ui.wording.get(key) or "").strip() if cfg is not None else ""
    if override:
        return override
    return str(_shipped_words()[key])


def _live(view: Any, project_id: str | None) -> str | None:
    """The configured project's id when a project by that id still exists (an undone or removed one counts as unset)."""
    return project_id if project_id and view.get("project", project_id) is not None else None


def _only_top(view: Any, project_id: str) -> bool:
    """Whether the project is the only top-level project in the workspace."""
    return all(p.id == project_id or p.data.get("parent") for p in view.list("project"))


def personal_project(view: Any, cfg: Any) -> str | None:
    """The project of the personal side, when one is set and still there."""
    return _live(view, cfg.workspace.project.personal)


def has_no_end(view: Any, cfg: Any, project_id: str | None) -> bool:
    """Whether a project has no end: the personal project itself, or an area. Either is ongoing, so it has no target
    day (design 6.32); a project with an end inside one is not covered."""
    record = view.get("project", project_id) if project_id else None
    return record is not None and (bool(record.data.get("area")) or project_id == personal_project(view, cfg))


def no_target_problem(view: Any, cfg: Any, project_id: str | None, fields: dict[str, Any]) -> str | None:
    """Why a change can't give a project with no end a target day, or None."""
    if fields.get("target") and has_no_end(view, cfg, project_id):
        return "the personal project and its areas have no target day: they are ongoing"
    return None


#: The fields a side keeps: it is a group with a name, other names, a description, pages, labels and the data level of
#: its material, and nothing else a project has (design 6.32, "A side is a group, never a project").
SIDE_FIELDS = frozenset({"name", "aliases", "summary", "links", "tags", "content_levels", "data_level", "holidays"})
#: Why a side can't be ended, given a part, or removed the way a project is.
SIDE_IS_SETTINGS = "That's one of your sides: change it in Settings."
#: Why a side can't be taken out as empty during setup.
FILED_UNDER_SIDE = "Something is already filed under it, so it can't be removed here."
#: What a refused side field is called in the refusal.
_SIDE_FIELD_WORDS = {
    "target": "target day",
    "status": "status",
    "phase": "phase",
    "priority": "priority",
    "owner": "owner",
    "group": "group",
    "parent": "place inside another project",
    "area": "area setting",
    "language": "language",
    "budget_usd": "budget",
}


def is_side(view: Any, cfg: Any, project_id: str | None) -> bool:
    """Whether a project id is a side's anchor (Personal or another side that still stands)."""
    return bool(project_id) and project_id in side_ids(view, cfg)


def project_names(view: Any, cfg: Any) -> dict[str, str]:
    """The name of every real project by id: the projects a person works in, never a side (a side is a group, design
    6.32). The one place a name lookup for items is made."""
    groups = set(side_ids(view, cfg))
    return {p.id: str(p.data.get("name") or "") for p in view.list("project") if p.id not in groups}


def side_names(view: Any, cfg: Any) -> dict[str, str]:
    """The name of every side by id, Personal first."""
    return {
        i: str(record.data.get("name") or "")
        for i in side_ids(view, cfg)
        if (record := view.get("project", i)) is not None
    }


def side_name_of(view: Any, cfg: Any, project_id: str | None) -> str | None:
    """The side's name when the id is a side's anchor, else none."""
    if not project_id or project_id not in side_ids(view, cfg):
        return None
    record = view.get("project", project_id)
    return str(record.data.get("name") or "") if record is not None else None


def _text(value: Any) -> str:
    """A field's value as text, so a date held as a date and the same day sent as text count as equal."""
    return "" if value is None else str(value)


def _empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value is False


def side_field_problem(view: Any, cfg: Any, project_id: str | None, fields: dict[str, Any]) -> str | None:
    """Why a change can't be made to a side's anchor, or None. A side keeps only `SIDE_FIELDS`; any other field given a
    value it doesn't already have is refused, so a change that leaves what is stored as it is, or clears it, passes (an
    anchor stored before a side was a group keeps what it holds, and no screen shows it)."""
    if not is_side(view, cfg, project_id):
        return None
    record = view.get("project", project_id)
    held = record.data if record is not None else {}
    refused = [
        _SIDE_FIELD_WORDS.get(name, name.replace("_", " "))
        for name, value in fields.items()
        if name not in SIDE_FIELDS and not _empty(value) and _text(value) != _text(held.get(name))
    ]
    if not refused:
        return None
    return f"A side is a group, not a project, so it has no {', '.join(refused)}."


@dataclass(frozen=True)
class SideInfo:
    """A side besides Personal: the id of its top `project`, what it is (`kind`: job or business), its `name` and the id
    of its `organization` (the same name, kept in step; design 6.32)."""

    project: str
    kind: str
    name: str
    organization: str | None = None


def _stands_as_a_side(view: Any, record: Any) -> bool:
    """Whether a side's project still stands as one: it is at the top (a side moved inside another project, Personal
    say, is no longer a side) and it has not ended (an ended side is gone from the sides)."""
    from engine.endings import project_ended

    return not record.data.get("parent") and not project_ended(view, record.id)


def side_list(view: Any, cfg: Any) -> list[SideInfo]:
    """The sides besides Personal, in the order the person listed them (the older single business first): only those
    whose project still exists and stands as a side (`_stands_as_a_side`), each once. The one place the list is read,
    worked out once for a read scope."""
    return list(view.derived(("side list", id(cfg)), lambda: _side_list(view, cfg)))


def _side_list(view: Any, cfg: Any) -> list[SideInfo]:
    found: list[SideInfo] = []
    personal = cfg.workspace.project.personal
    for entry in cfg.workspace.project.sides:
        record = view.get("project", entry.project)
        if (
            record is None
            or entry.project == personal
            or any(f.project == entry.project for f in found)
            or not _stands_as_a_side(view, record)
        ):
            continue
        found.append(
            SideInfo(entry.project, entry.kind, str(record.data.get("name") or ""), record.data.get("organization"))
        )
    return found


def alone_with_personal(cfg: Any) -> str | None:
    """The personal project's id when the person has no side beside their own life, else none. A connection made then
    serves it, so it takes that side's data level and keeps it when a side is added later."""
    project = cfg.workspace.project
    return project.personal if project.personal and not project.sides else None


def only_side(view: Any, cfg: Any) -> str | None:
    """The side everything of the person's belongs to when they have just one: Personal, while no other side stands.
    None once there is another side (what is typed then is filed where its form says) or when there is no Personal."""
    return personal_project(view, cfg) if not side_list(view, cfg) else None


def business_project(view: Any, cfg: Any) -> str | None:
    """The top project of the first side besides Personal, when there is one and it is still there."""
    listed = side_list(view, cfg)
    return listed[0].project if listed else None


def side_ids(view: Any, cfg: Any) -> list[str]:
    """The id of every side that exists: Personal first, then the others in their order."""

    def build() -> tuple[str, ...]:
        personal = personal_project(view, cfg)
        return (*([personal] if personal else []), *(s.project for s in side_list(view, cfg)))

    return list(view.derived(("side ids", id(cfg)), build))


def top_of(view: Any, project_id: str) -> str | None:
    """The project at the top of a project's parent chain (itself when it has no parent); none for a project that isn't
    there. A chain that loops, or leads to a parent that isn't there, stops at the last project it reached, so a bad
    parent never hangs a read."""
    seen: list[str] = []
    current: str | None = project_id
    while current and current not in seen:
        record = view.get("project", current)
        if record is None:
            break
        seen.append(current)
        current = record.data.get("parent")
    return seen[-1] if seen else None


def side_of_project(view: Any, cfg: Any, project_id: str | None) -> Side | None:
    """Which side a project is on: the id of the side whose top project the project's parent chain ends in; none when
    it ends in no side's (or the project isn't there)."""
    if not project_id:
        return None
    top = top_of(view, project_id)
    return top if top is not None and top in side_ids(view, cfg) else None


def side_word(view: Any, cfg: Any, side: str | None) -> Literal["personal", "business"] | None:
    """The older word for a side: personal for Personal, business for any other side."""
    if side is None:
        return None
    if side == personal_project(view, cfg):
        return "personal"
    return "business" if any(s.project == side for s in side_list(view, cfg)) else None


#: What an item's side is when it came from a source that serves no side while the person has more than one: it is not
#: assigned, and counts once as that, never under every side.
UNASSIGNED = "unassigned"


def source_unassigned(view: Any, cfg: Any, source: Any) -> bool:
    """Whether a watched source serves no side that exists while the person has more than one side (so the side filter
    is offered and an answer is needed)."""
    return len(side_ids(view, cfg)) > 1 and not any(i in set(source.sides) for i in side_ids(view, cfg))


def watch_source_side(view: Any, cfg: Any, source_id: str | None) -> Side | None:
    """The one side a watched source serves (the sides that exist, in the sides' order); `UNASSIGNED` when it serves
    none and the person has more than one side; none when it serves several, so what came from it shows under every
    choice of the side filter, or when the source or the sides aren't there. Worked out once for a source in a read
    scope, whatever the number of rows that came from it."""
    derived = getattr(view, "derived", None)
    if derived is None:
        return _watch_source_side(view, cfg, source_id)
    known: dict[str | None, Side | None] = derived(("watch source side", id(cfg)), dict)
    if source_id not in known:
        known[source_id] = _watch_source_side(view, cfg, source_id)
    return known[source_id]


def _watch_source_side(view: Any, cfg: Any, source_id: str | None) -> Side | None:
    source = next((s for s in cfg.watch.sources if s.id == source_id), None)
    if source is None:
        return None
    served = [i for i in side_ids(view, cfg) if i in set(source.sides)]
    if not served:
        return UNASSIGNED if source_unassigned(view, cfg, source) else None
    return served[0] if len(served) == 1 else None


def watch_source_sides(view: Any, cfg: Any, source_id: str | None) -> list[Side]:
    """Every side a watched source serves (the sides that exist, in the sides' order); empty when it serves none."""
    source = next((s for s in cfg.watch.sources if s.id == source_id), None)
    if source is None:
        return []
    named = set(source.sides)
    return [i for i in side_ids(view, cfg) if i in named]


def watch_source_in_side(view: Any, cfg: Any, source_id: str | None, side: str) -> bool:
    """Whether what came from a watched source belongs under the side filter's choice `side`: the source serves that
    side (one of several is enough), or the choice is `UNASSIGNED` and it serves none while the person has more than one
    side. A side that doesn't exist, or a source that isn't there, holds nothing. With one side or none there is no
    filter to answer, so a source that serves no side is shown whatever is asked."""
    source = next((s for s in cfg.watch.sources if s.id == source_id), None)
    if source is None:
        return False
    if side == UNASSIGNED:
        return source_unassigned(view, cfg, source)
    if side not in side_ids(view, cfg):
        return False
    if side in watch_source_sides(view, cfg, source_id):
        return True
    return len(side_ids(view, cfg)) <= 1 and not source.sides


def resolve_side(view: Any, cfg: Any, choice: str | None) -> Side | None:
    """A side id from what a caller names: the id itself, or the older words (`personal`: the personal project,
    `business`: the first other side); none for anything else."""
    if not choice:
        return None
    if choice == "personal":
        return personal_project(view, cfg)
    if choice == "business":
        return business_project(view, cfg)
    return choice if choice in side_ids(view, cfg) else None


def projects_of(data: dict[str, Any]) -> list[str]:
    """The project ids a record names, from its `project` or `projects` field."""
    found: list[str] = []
    for field in ("project", "projects"):
        value = data.get(field)
        if isinstance(value, str) and value:
            found.append(value)
        elif isinstance(value, list):
            found += [v for v in value if isinstance(v, str) and v]
    return found


def side_of_item(view: Any, cfg: Any, record: Any) -> Side | None:
    """Which side an item (a record with a project) is on: that of the first project it names that has one."""
    for project_id in projects_of(record.data):
        if side := side_of_project(view, cfg, project_id):
            return side
    return None


def side_of_agenda_item(view: Any, cfg: Any, item: Any) -> Side | None:
    """The side an entry of the agenda is on: that of the project of the entry the app keeps for it, else, for an event
    of a connected calendar, the one side its watched source serves. None when it is on no side (shown under every
    choice)."""
    kept = item.snapshot if item.own else item.entry
    record = view.get("event", kept) if kept else None
    if record is not None and (side := side_of_item(view, cfg, record)):
        return side
    return watch_source_side(view, cfg, item.source) if item.source else None


def side_of_entries(view: Any, cfg: Any, items: Any) -> Side | None:
    """The one side the entries of a line are on (a clash is between two): the side the ones that are on a side share.
    Entries on no side don't decide, and entries on different sides leave the line on none, so it shows under every
    choice of the side filter."""
    found = {side for item in items if (side := side_of_agenda_item(view, cfg, item))}
    return next(iter(found)) if len(found) == 1 else None


def sides_of_entries(view: Any, cfg: Any, items: Any) -> list[Side]:
    """Every side the entries of a line are on, in the sides' order, when they are on more than one (a clash between
    two calendars that serve different sides is on both, so each side's filter shows it); empty when they are on one
    side or none, which `side_of_entries` says. An entry is on the side of the entry the app keeps for it, else on every
    side its watched source serves."""
    found: set[Side] = set()
    for item in items:
        kept = item.snapshot if item.own else item.entry
        record = view.get("event", kept) if kept else None
        if record is not None and (side := side_of_item(view, cfg, record)):
            found.add(side)
        elif item.source:
            found.update(watch_source_sides(view, cfg, item.source))
    ordered = [i for i in side_ids(view, cfg) if i in found]
    return ordered if len(ordered) > 1 else []


def side_of_record(view: Any, cfg: Any, kind: str, record_id: str | None) -> Side | None:
    """Which side a record is on, by its kind and id: that of the first project it names that has one. None for a record
    that isn't there or names none."""
    record = view.get(kind, record_id) if record_id else None
    return side_of_item(view, cfg, record) if record is not None else None


def _sides_named_by(view: Any, cfg: Any, line: Any) -> set[Side]:
    """The sides of every record a line names: the question, the entry, the actions and the questions it covers, and
    the record a held question is about."""
    found: set[Side] = set()
    refs = [("question", getattr(line, "question", None)), ("event", getattr(line, "event", None))]
    refs += [("action", i) for i in getattr(line, "actions", None) or []]
    refs += [("question", i) for i in getattr(line, "questions", None) or []]
    held = getattr(line, "held", None)
    if isinstance(held, dict) and held.get("record"):
        refs += [("action", held["record"]), ("fact", held["record"])]
    for kind, record_id in refs:
        record = view.get(kind, record_id) if record_id else None
        if record is None:
            continue
        side = side_of_item(view, cfg, record)
        if side is None and kind == "event" and record.data.get("source"):
            # An entry kept for a connected calendar's meeting is on the side that calendar serves.
            side = watch_source_side(view, cfg, record.data["source"])
        if side:
            found.add(side)
    return found


def _own_side(view: Any, cfg: Any, line: Any) -> Side | None:
    """The side a line states itself: that of its project, else the one it names, else that of the watched source."""
    if side := side_of_project(view, cfg, getattr(line, "project", None)):
        return side
    if (own := getattr(line, "side", None)) in side_ids(view, cfg):
        return own
    return watch_source_side(view, cfg, getattr(line, "source", None))


def asked_with(line: Any) -> list[Any]:
    """The other questions a line also asks: those of the messages one "Who is this?" answer settles, and each ending of
    the one line that asks for all a message makes. The line is as much about each of them as about its own."""
    return list(getattr(line, "parts", None) or []) if getattr(line, "kind", None) in ("who_is", "endings") else []


def side_of_line(view: Any, cfg: Any, line: Any) -> Side | None:
    """Which side a line of Today's queue is on: that of its project, else the side the line itself names (a clash's
    meetings), else the one side the watched source it is about serves, else the one side every record it names (the
    question, the entry, the actions and the questions it covers, the record a held question is about) is on. A line
    about records on several sides is on none of them alone (see `sides_of_line`), and so is one that asks for messages
    on several sides at once; one about no record is on no side, so a side filter shows it under every choice."""
    if asked_with(line):
        each = _sides_of_each(view, cfg, line)
        found = set().union(*each)
        return next(iter(found)) if len(found) == 1 and all(each) else None
    return side_alone(view, cfg, line)


def side_alone(view: Any, cfg: Any, line: Any) -> Side | None:
    """The side of a line by what it names itself, without the questions it also asks (`asked_with`)."""
    if side := _own_side(view, cfg, line):
        return side
    found = _sides_named_by(view, cfg, line)
    return next(iter(found)) if len(found) == 1 else None


def _sides_of_each(view: Any, cfg: Any, line: Any) -> list[set[Side]]:
    """The sides of each question a line asks at once, its own first: none for one on no side."""
    return [
        {own} if (own := _own_side(view, cfg, one)) else _sides_named_by(view, cfg, one)
        for one in (line, *asked_with(line))
    ]


def sides_of_line(view: Any, cfg: Any, line: Any) -> list[Side]:
    """The sides a line is on when the records it names are on more than one and it states none itself, in the order of
    the sides: a side filter shows it under each of them, never under another. Empty for a line on one side or none. A
    line that asks for several messages at once is on the sides of all of them; when one of them is on no side, so is
    the line, which shows under every choice as that message's own question would."""
    if asked_with(line):
        each = _sides_of_each(view, cfg, line)
        found = set().union(*each) if all(each) else set()
    elif _own_side(view, cfg, line):
        return []
    else:
        found = _sides_named_by(view, cfg, line)
    ordered = [i for i in side_ids(view, cfg) if i in found]
    return ordered if len(ordered) > 1 else []


def held_to(view: Any, cfg: Any, line: Any) -> tuple[Side, ...]:
    """Every side a line is on, in the order of the sides: one, several, or none."""
    return (own,) if (own := side_of_line(view, cfg, line)) else tuple(sides_of_line(view, cfg, line))


# ---- the sides a person is on --------------------------------------------------------------------------------------


def _legacy_sides(view: Any, cfg: Any, word: str | None) -> list[str]:
    """The sides the older `side` word means: personal is Personal, business the first other side and both are those
    two."""
    if not word:
        return []
    personal, first = personal_project(view, cfg), business_project(view, cfg)
    mapped = {"personal": [personal], "business": [first], "both": [personal, first]}.get(word, [])
    return [m for m in mapped if m]


def person_sides(view: Any, cfg: Any, data: dict[str, Any]) -> list[str]:
    """The sides a person's record puts them on, as side ids in the order of the sides' list: what `sides` names that
    still exists, else what the older `side` word means. Empty when not known."""
    ids = side_ids(view, cfg)
    named = {s for s in data.get("sides") or [] if isinstance(s, str)}
    found = [i for i in ids if i in named]
    return found or _legacy_sides(view, cfg, data.get("side"))


def side_word_of(view: Any, cfg: Any, held: list[str]) -> Literal["personal", "business", "both"] | None:
    """The older `side` word for a person on these sides: only Personal is personal, no Personal but some other side
    is business, Personal and another is both, and none is none."""
    personal = personal_project(view, cfg)
    has_personal = personal is not None and personal in held
    has_other = any(h != personal for h in held)
    if has_personal and has_other:
        return "both"
    if has_personal:
        return "personal"
    return "business" if has_other else None


def sides_of_person(view: Any, cfg: Any, people: Any, person_id: str | None) -> list[str]:
    """The sides a known person is on; empty when unset or when no such person is known."""
    data = people.records.get(person_id or "") if person_id else None
    return person_sides(view, cfg, data) if data else []


def side_of_person(
    view: Any, cfg: Any, people: Any, person_id: str | None
) -> Literal["personal", "business", "both"] | None:
    """The older word for the side a person's record gives them, none when unset or when no such person is known."""
    return side_word_of(view, cfg, sides_of_person(view, cfg, people, person_id))


def person_write(view: Any, cfg: Any, fields: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    """A write to a person's `side` or `sides` with the other kept in step, or why it can't be made. Naming `sides`
    works out `side` from it; writing the older `side` works out `sides` while there is at most one side besides
    Personal, and with several it is refused in plain words, since business or both doesn't say which. Anything else
    in the write is left as it is."""
    if "sides" not in fields and "side" not in fields:
        return fields, None
    ids = side_ids(view, cfg)
    personal = personal_project(view, cfg)
    others = [i for i in ids if i != personal]
    out = dict(fields)
    if "sides" in fields:
        given = fields["sides"] if isinstance(fields["sides"], list) else []
        if unknown := [g for g in given if g not in ids]:
            return fields, f"{', '.join(str(u) for u in unknown)} isn't one of your sides"
        held = [i for i in ids if i in given]
        out["sides"], out["side"] = held, side_word_of(view, cfg, held)
        return out, None
    word = fields["side"]
    if word in ("business", "both") and len(others) > 1:
        names = ", ".join(s.name for s in side_list(view, cfg))
        return fields, (
            f"you have more than one side besides your own life ({names}): name the side this person is on "
            f"instead of '{word}'"
        )
    out["sides"] = _legacy_sides(view, cfg, word)
    return out, None


def _named(op: Any) -> list[str]:
    """The names (or ids) of the people an op that makes an item names: owners and who a promise is to, or who a
    question is to."""
    if isinstance(op, ActionAddOp):
        return [*op.owners, *op.promised_to]
    if isinstance(op, QuestionAddOp):
        return [op.to]
    return []


def _phrase(words: str) -> re.Pattern[str] | None:
    """A pattern that finds the words as a whole word or phrase, whatever the case and the spacing between them."""
    parts = words.split()
    if not parts:
        return None
    return re.compile(r"(?<!\w)" + r"\s+".join(re.escape(p) for p in parts) + r"(?!\w)", re.IGNORECASE)


def _words_of(op: Any) -> str:
    """What an item says that its words are read from: its text (or title and detail) and the quote it rests on."""
    if isinstance(op, QuestionAddOp):
        parts = [op.title, op.text]
    else:
        parts = [op.text, getattr(getattr(op, "evidence", None), "quote", "")]
    return "\n".join(p for p in parts if p)


#: The ranks of words, in the order they are read after the people, the source and the sender's domain.
WORD_RANKS: tuple[Literal["alias", "name", "word"], ...] = ("alias", "name", "word")

#: What a rank holds for each side (by its id): the pattern, the project it names (none for a configured word) and the
#: word itself.
Patterns = dict[Side, list[tuple[re.Pattern[str], str | None, str]]]


def _everyday(cfg: Any) -> frozenset[str]:
    """The words a project name made of one of them alone never files by (`language.everyday_words`), case ignored."""
    return frozenset(
        " ".join(w.split()).casefold() for w in language_words(cfg.language, "everyday_words") if w.strip()
    )


def _name_counts(name: str, everyday: frozenset[str]) -> bool:
    """Whether a project's name files an item by itself: two or more words, or one that isn't an everyday word."""
    parts = name.split()
    return len(parts) >= 2 or (len(parts) == 1 and parts[0].casefold() not in everyday)


def _side_words(view: Any, cfg: Any) -> dict[str, Patterns]:
    """For each rank of words, the patterns that place an item on each side, each with the project it names: a
    project's aliases (any alias counts, even one word, since the person gave it), then the names of the projects on
    that side that count by themselves, then the configured side words (the personal words for Personal, the business
    words while there is exactly one other side). Only projects on a side have any. The words of a project that ended
    name its side and no project: nothing new is filed under what is finished."""
    from engine.endings import project_ended

    configured = cfg.workspace.project.side_words
    everyday = _everyday(cfg)
    ids = side_ids(view, cfg)
    found: dict[str, Patterns] = {rank: {i: [] for i in ids} for rank in WORD_RANKS}
    for project in view.list("project"):
        side = side_of_project(view, cfg, project.id)
        if side is None:
            continue
        named = None if project_ended(view, project.id) else project.id
        for alias in project.data.get("aliases") or []:
            if pattern := _phrase(str(alias)):
                found["alias"][side].append((pattern, named, " ".join(str(alias).split())))
        name = " ".join(str(project.data.get("name") or "").split())
        if name and _name_counts(name, everyday) and (pattern := _phrase(name)):
            found["name"][side].append((pattern, named, name))
    personal, others = personal_project(view, cfg), side_list(view, cfg)
    words = [(personal, configured.personal)] if personal else []
    words += [(others[0].project, configured.business)] if len(others) == 1 else []
    for side, listed in words:
        found["word"][side] += [(pattern, None, " ".join(w.split())) for w in listed if (pattern := _phrase(w))]
    return found


#: What stands between the parts of a project's name ("Novel: The Lighthouse"), each of which a person may call it by.
_NAME_PARTS = re.compile(r"[:()\[\]|/]|\s[-\u2013\u2014]\s")


def sides_of_projects_called(view: Any, cfg: Any, text: str) -> set[Side]:
    """The sides of the projects a text calls by name: by an alias, by a name that counts by itself (`_name_counts`), or
    by a part of one, of two words or more. It says which sides the words speak of, and files nothing."""
    words = _side_words(view, cfg)
    found = {
        s for rank in ("alias", "name") for s, listed in words[rank].items() if any(p.search(text) for p, *_ in listed)
    }
    for project in view.list("project"):
        side = side_of_project(view, cfg, project.id)
        parts = _NAME_PARTS.split(str(project.data.get("name") or "")) if side and side not in found else []
        if any(len(part.split()) > 1 and (p := _phrase(part)) and p.search(text) for part in parts):
            found.add(side)
    return found


@dataclass(frozen=True)
class Filing:
    """The project an item is filed under and why: the signal (`FiledBy.by`), the word, domain or source that matched
    (none for people), the person whose side decided, and the project."""

    project: str
    by: Literal["people", "source", "domain", "alias", "name", "word", "sender", "thread", "given"]
    word: str | None = None
    person: str | None = None

    def stamp(self, *, unsure: bool = False) -> FiledBy:
        return FiledBy(by=self.by, word=self.word, person=self.person, project=self.project, unsure=unsure)


def file_by_words(
    op: Any, view: Any, cfg: Any, words: dict[str, Patterns] | None = None, allowed: set[str] | None = None
) -> Filing | None:
    """How an item's words place it, none when they don't. The ranks are read in order (identifiers, project names,
    configured words) and the first that decides, decides: a rank whose words are all of one side gives that side's top
    project, or the one project of that side the words name; a rank with words of several sides decides nothing, so the
    next is read. The words of a project that ended say the side alone, so a rank after them may still name a project of
    that side. With `allowed`, only words of those sides count."""
    text = _words_of(op)
    ranks = words or _side_words(view, cfg)
    ended: Filing | None = None
    for rank in WORD_RANKS:
        matched: dict[Side, list[tuple[str | None, str]]] = {}
        for side, patterns in ranks[rank].items():
            if allowed is not None and side not in allowed:
                continue
            hits = [(project, word) for pattern, project, word in patterns if pattern.search(text)]
            if hits:
                matched[side] = hits
        if len(matched) != 1:
            continue
        side, hits = next(iter(matched.items()))
        named = {project for project, _ in hits if project}
        project = next(iter(named)) if len(named) == 1 else side
        word = next((w for p, w in hits if p == project), hits[0][1])
        if named and (ended is None or side == ended.project):
            return Filing(project, rank, word)
        ended = ended or Filing(side, rank, word)
    return ended


def _domain_of(address: str) -> str:
    return address.rpartition("@")[2].strip().lower().rstrip(".") if "@" in address else ""


def sender_domain(people: Any, raw_input: str | None) -> str | None:
    """The domain of the From address of a message that opens the input, when that sender is nobody known; none for
    anything else."""
    from engine.mail_addresses import name_and_address
    from engine.reply_lines import leading_headers

    head = leading_headers(raw_input or "")
    sender = (head[0].get("from") or "") if head else ""
    if not sender or people.match_entries([sender]):
        return None
    return _domain_of(name_and_address(sender)[1]) or None


def domain_side(view: Any, people: Any, cfg: Any, domain: str) -> Side | None:
    """The side a mail domain votes for: when every known person with an address there works for one organization and
    that organization's people are all on the same one side. A public mail service shared by many unrelated people, an
    address nobody known has, a person with no organization and a person at the domain on no side never vote. The person
    themselves is never counted: their own record says nothing of who else is there."""
    from engine.set_aside import is_public_domain

    if is_public_domain(domain, cfg):
        return None
    others = [data for who, data in people.records.items() if who != people.pm]
    at_domain = [data for data in others if any(_domain_of(v) == domain for v in all_values(data.get("how_to_reach")))]
    from engine import person_facts

    def orgs_of(data: Any) -> set[Any]:
        """The organizations a person has, each on a side they are on: a side's organization is its membership's."""
        return {person_facts.value(data, "org", s) for s in person_sides(view, cfg, data)} or {None}

    def works_for(data: Any, org: Any) -> list[str]:
        """The sides a person is on where their organization is `org`: one side's organization never counts for
        another."""
        return [s for s in person_sides(view, cfg, data) if person_facts.value(data, "org", s) == org]

    orgs = set().union(*(orgs_of(data) for data in at_domain)) if at_domain else set()
    if len(orgs) != 1 or None in orgs:
        return None
    if any(not person_sides(view, cfg, data) for data in at_domain):
        # Someone at the domain is on no side: the organization's other people say nothing about them, so the domain
        # decides nothing (an organization placed by no side is no evidence of its own).
        return None
    org = next(iter(orgs))
    on = {tuple(held) for data in others if (held := works_for(data, org))}
    if len(on) != 1:
        return None
    held = next(iter(on))
    return held[0] if len(held) == 1 else None


def without_filed_by(ops: list[Any]) -> list[Any]:
    """The ops with any reason for filing they carry cleared: only `file_by_people` sets one."""
    return [
        op.model_copy(update={"filed_by": None})
        if isinstance(op, (ActionAddOp, QuestionAddOp, FactOp, NoteOp)) and op.filed_by is not None
        else op
        for op in ops
    ]


def source_sides(view: Any, cfg: Any, source: str | None) -> tuple[list[str], str]:
    """The sides the watched source an input came from serves (those that still exist, in the sides' order) and its
    label; empty when the input wasn't read from a watched source or the source names none."""
    record = view.get("source", source) if source else None
    watched = (record.data.get("watched") if record is not None else None) or {}
    for watch in cfg.watch.sources:
        if watch.id == watched.get("source"):
            named = set(watch.sides)
            return [i for i in side_ids(view, cfg) if i in named], watch.label or watch.id
    return [], ""


def served_sides_text(view: Any, cfg: Any, source: str | None) -> str:
    """For a notes packet: which sides the watched source an input came from serves, so the assistant, which files its
    own items, files them under a project of those sides. The rules only narrow; they place nothing here. Empty when the
    input wasn't read from a watched source or the source names no side that exists."""
    served, label = source_sides(view, cfg, source)
    if not served:
        return ""
    names = side_names(view, cfg)
    listed = ", ".join(names.get(i, i) for i in served)
    return (
        f"This input was read from {label}, which serves: {listed}. What it hands in belongs to one of those sides: "
        "file each action, question, fact and note under a project of the side it is about, and under no side that "
        "isn't listed. Leave the project empty when you can't tell which."
    )


def filed(op: Any, **update: Any) -> Any:
    """The op filed under a project by the engine: marked as the engine's own filing, which the checks that keep the
    assistant from linking across sides (`engine/cross_side.py`) leave to the filing's own guards."""
    filed = op.model_copy(update=update)
    filed._engine_filed = True
    return filed


def file_by_people(
    ops: list[Any],
    view: Any,
    cfg: Any,
    people: Any,
    sender: str | None,
    raw_input: str | None = None,
    settled: str | None = None,
    source: str | None = None,
    mail_kind: str | None = None,
    forged: bool = False,
    ruled: tuple[str, str] | None = None,
    thread: Callable[[], str | None] | None = None,
) -> list[Any]:
    """The ops with every new action, question, fact or note that names no project filed under one when something
    points to a single place, each keeping why it was (`filed_by`), and left on no project when nothing does: what the
    signals can't tell is never guessed, it is asked about (`engine/whose.py`, design 6.7). This is only reached for an
    item the assistant gave no project: a project it gave is never changed here. The signals are read in order and the
    first that decides, decides; one that points to two or more sides decides nothing and the next is read:
    00. the project the person settled for the hand-in (the request's own project), when it has one;
    0. mail the assistant's sorting named a bill, an order or a delivery (`mail_kind`, from `engine/mail_sorting.py`;
       with no sorting run for it, the word lists of `engine/mail_kinds.py` stand in): the personal project, whoever
       sent it, unless the person has another side and the sender's relation is to it (`_sender_relation`: a known
       person on that side, or an organization whose people are all on it), which files it under that side;
    1. the people the op names and the input's sender, when known: the side every deciding person is on (those on
       several sides, those not known and the person themselves don't decide, nor does a short name such as
       "Mr Smith", which every side has its own of: `People.tells_side`), filed under that side's top project;
    2. the sides the watched source the input came from serves (`WatchSource.sides`): one files it there, several
       narrow every rank after this one to them;
    3. the side the person's own rule sends this sender's mail to (`ruled`, the side and the address);
    4. the sender's mail domain, when the sender is nobody known (`domain_side`);
    5. a project's aliases, 6. the names of projects that count by themselves, 7. the configured side words
       (`file_by_words`): under the one project they name, else the side's top project;
    8. the conversation the message goes on with (`thread`): the side its earlier items are on.
    A sender the receiving service found `forged` says nothing: neither they nor their domain is read.
    With no other side an unplaced item goes to the personal project when that is the only top-level project (a
    workspace tracking other work without naming a side keeps its unfiled items for the person to place). A changeset
    that also proposes a new project is left as it is: adding that project files what the same input made with no
    project under it. Whatever the assistant wrote in `filed_by` is cleared: only this function sets it. The same ops
    always give the same result."""
    ops = without_filed_by(ops)
    personal, others = personal_project(view, cfg), side_list(view, cfg)
    if personal is None and not others:
        return ops
    if forged:
        sender = None
    given = [_given(op, personal) if others else op for op in ops]
    if any(isinstance(op, ProjectAddOp) for op in ops):
        return given
    words = _side_words(view, cfg) if others else None
    domain = sender_domain(people, raw_input) if others and not forged else None
    by_domain = domain_side(view, people, cfg, domain) if domain else None
    served, served_name = source_sides(view, cfg, source) if others else ([], "")
    # A bill or an order from a source that serves sides, none of them the person's own life, isn't put on Personal: the
    # other signals are read, narrowed to the sides it serves.
    leaves_personal = bool(served) and personal not in served
    only_personal = not others and personal is not None and _only_top(view, personal)
    # The kind the assistant's sorting gave the mail decides ("none" included). Only when no sorting gave one (sorting
    # is off, or its run could not be made) do the word lists stand in for it.
    kind = (
        (mail_kind if is_tracked(mail_kind) else None) if mail_kind else kind_of_input(cfg.watch.mail_kinds, raw_input)
    )
    out: list[Any] = []
    for op in given:
        if not isinstance(op, _FILED) or op.project:
            out.append(op)
            continue
        if settled and view.get("project", settled) is not None:
            # The person settled which project the hand-in is about (Treat as personal, say): that decides.
            op = filed(op, project=settled)
            out.append(_given(op, personal) if others else op)
            continue
        if kind and personal and not leaves_personal:
            # A bill, an order or a delivery is the person's own life, whoever sent it: the Personal project. Once the
            # person has another side, a sender whose relation is to it (a known person on that side, or an
            # organization whose people are all on it) is read first, so a supplier's invoice goes to work.
            relation = _sender_relation(view, cfg, sender, by_domain, domain, personal, people)
            filing = relation or Filing(personal, "word", kind)
            out.append(filed(op, project=filing.project, filed_by=filing.stamp()))
            continue
        if not others:
            out.append(filed(op, project=personal) if only_personal else op)
            continue
        with people.on_step(lambda: None):  # it is on no project yet, so its names place it only where they are sure
            who = [people.resolve(name) for name in _named(op) if people.tells_side(name)]
        persons = ([sender] if sender else []) + [
            r.person
            for r in who
            if r.status == "ok" and r.person and not people.only_short_in(raw_input or "", r.person)
        ]
        voted: dict[str, str] = {}
        for p in persons:
            if p != people.pm and len(held := sides_of_person(view, cfg, people, p)) == 1:
                voted.setdefault(held[0], p)
        filing: Filing | None = None
        if len(voted) == 1:
            side, person = next(iter(voted.items()))
            filing = Filing(side, "people", person=person)
        elif len(served) == 1:
            filing = Filing(served[0], "source", served_name)
        else:
            allowed = set(served) if len(served) > 1 else None
            if ruled is not None:
                filing = Filing(ruled[0], "sender", ruled[1])
            elif by_domain is not None and domain and (allowed is None or by_domain in allowed):
                filing = Filing(by_domain, "domain", domain)
            else:
                filing = file_by_words(op, view, cfg, words, allowed)
            if filing is None and thread is not None and (home := thread()) and (not allowed or home in allowed):
                filing = Filing(home, "thread")
        if filing is not None:
            # The assistant was asked for the project and left it empty: the `project-unfiled` lint puts it to the
            # assistant once, with this place as the hint, and `unsure` is how the lint tells the op. Its second
            # answer left empty files the item here. The record keeps the reason and no doubt (`applier._filed_by`).
            out.append(filed(op, project=filing.project, filed_by=filing.stamp(unsure=True)))
        else:
            out.append(op)  # nothing points to one place: made with this part open, and asked about
    return out


_FILED = (ActionAddOp, QuestionAddOp, FactOp, NoteOp)


def _given(op: Any, personal: str | None) -> Any:
    """An item given the personal project, by the assistant's own reading or by the person for the whole message, says
    so: under Personal, no reason at all is how an earlier version left what it could not place."""
    if personal is None or not isinstance(op, _FILED) or op.project != personal:
        return op
    return op.model_copy(update={"filed_by": Filing(personal, "given").stamp()})


def _sender_relation(
    view: Any,
    cfg: Any,
    sender: str | None,
    by_domain: Side | None,
    domain: str | None,
    personal: str | None,
    people: Any,
) -> Filing | None:
    """How the sender's own relation files a bill, an order or a delivery under another side than Personal, or none:
    the sender is a known person on exactly that one side, or nobody known at a mail domain whose organization is wholly
    on it. Several sides, no side and an unknown sender leave the Personal default."""
    if sender and len(held := sides_of_person(view, cfg, people, sender)) == 1 and held[0] != personal:
        return Filing(held[0], "people", person=sender)
    if by_domain is not None and by_domain != personal and domain:
        return Filing(by_domain, "domain", domain)
    return None


def placings(view: Any, kind: str, ids: Iterable[str]) -> dict[str, list[dict[str, Any]]]:
    """The ledger entries that said where each of these records is filed, oldest first, by record id, in a few reads
    however many there are: for a list that asks `filed_view` of each of its rows. A record with none has no entries."""
    wanted = set(ids)
    found: dict[str, list[dict[str, Any]]] = {i: [] for i in wanted}
    for field in ("project", "projects"):
        for record_id, rows in view.entries_on(kind, field, wanted).items():
            found[record_id] += rows
    return {i: sorted(rows, key=lambda e: e["seq"]) for i, rows in found.items()}


def filed_view(
    view: Any, cfg: Any, kind: str, record: Any, placed: list[dict[str, Any]] | None = None
) -> dict[str, Any] | None:
    """What an item says about why it was filed, for its line and its page: the signal and the word, domain or source,
    the project it was filed under and its name (`side_name` too when that project is a side's anchor, so a screen says
    "in <side>, not in a project" rather than naming the side as a project), every other side it can move to
    (`move_options`: the top project and name of each, Personal first) and the one it moves to in a single step when
    there is exactly one (`move_to`), with the field that holds its project and the version to read. None when people
    placed it or nobody did, when the project it was filed under is gone, and once the item is anywhere else: the line
    goes when the person moves it, and comes back with Undo. `placed` is the record's entries from `placings`, for a
    caller that read those of many records at once; they are read here when not given."""
    found = record.data.get("filed_by")
    if not found:
        return _judged_view(view, cfg, kind, record, placed)
    if not isinstance(found, dict) or found.get("by") == "people":
        return None
    if found.get("by") in ("given", "message"):
        return _judged_view(view, cfg, kind, record, placed)
    project = view.get("project", found.get("project", ""))
    if project is None or found["project"] not in projects_of(record.data):
        return None
    side = side_of_project(view, cfg, project.id)
    elsewhere = [i for i in side_ids(view, cfg) if i != side and i != project.id] if side is not None else []
    options = [
        {"project": top.id, "name": str(top.data.get("name") or "")}
        for top in (view.get("project", i) for i in elsewhere)
        if top is not None
    ]
    return {
        "by": found["by"],
        "word": found.get("word"),
        "project": project.id,
        "project_name": str(project.data.get("name") or ""),
        "side_name": side_name_of(view, cfg, project.id),
        "move_to": options[0]["project"] if len(options) == 1 else None,
        "move_to_name": options[0]["name"] if len(options) == 1 else None,
        "move_options": options,
        "field": "projects" if kind == "question" else "project",
        "version": record.version,
        **_suggested_view(view, cfg, record, project.id),
    }


def _suggested_view(view: Any, cfg: Any, record: Any, where: str) -> dict[str, Any]:
    """The project an item's message seems to be about, to offer as a move, while the item is still where it was filed
    and the project still there and going on."""
    from engine.endings import project_ended

    reason = record.data.get("filed_by") or {}
    found = view.get("project", reason.get("suggested") or "")
    if found is None or reason.get("project") != where or project_ended(view, found.id):
        return {}
    side = side_of_project(view, cfg, found.id)
    named = {"project": found.id, "name": str(found.data.get("name") or ""), "side": side}
    return {"suggested": named} if side else {}


def person_name(view: Any, person: str | None) -> str | None:
    """A person's name as their record says it now; None for nobody, or someone no longer on file."""
    found = view.get("person", person) if person else None
    return str(found.data["full_name"]) if found is not None else None


def _judged_view(
    view: Any, cfg: Any, kind: str, record: Any, placed: list[dict[str, Any]] | None = None
) -> dict[str, Any] | None:
    """The same view for an item the assistant filed by its own judgment: it made the item and put it on a side, and
    no rule or signal stamped a reason (`by` is `judgment`, `side_name` the side it is on). `move_options` lists every
    other side, and `same_message` how many other open items of its message or thread sit on that side with it (a move
    can take them along). None for an item the person made, one on no side, one still waiting under Personal for the
    grouped question, one the person has since moved themselves, and when there is no other side."""
    from engine import filing
    from engine.side_words import picked
    from engine.unfiled import KINDS, PERSON

    if kind not in KINDS or view.creators(kind).get(record.id, (PERSON, ""))[0] == PERSON:
        return None
    if placed is None:
        placed = view.ledger(kind=kind, record_id=record.id, fields=["project", "projects"])
    if picked(placed):
        return None
    where = projects_of(record.data)
    if len(where) != 1 or (project := view.get("project", where[0])) is None:
        return None
    side = side_of_project(view, cfg, project.id)
    if side is None:
        return None
    reason = record.data.get("filed_by") or {}
    about = reason.get("by") == "message" and reason.get("project") == project.id
    given = reason.get("by") == "given"
    if not given and project.id == personal_project(view, cfg) and record.id not in filing.kept_ids(view, project.id):
        return None  # waiting under Personal on a guess: the grouped question of `engine.filing` asks about it
    options = [
        {"project": top.id, "name": str(top.data.get("name") or "")}
        for top in (view.get("project", i) for i in side_ids(view, cfg) if i != side)
        if top is not None
    ]
    if not options:
        return None
    return {
        "by": "message" if about else "judgment",
        "word": reason.get("word") if about else None,
        "project": project.id,
        "project_name": str(project.data.get("name") or ""),
        "side_name": side_names(view, cfg).get(side),
        "move_to": None,
        "move_to_name": None,
        "move_options": options,
        "field": "projects" if kind == "question" else "project",
        "version": record.version,
        "same_message": len(filing.siblings(view, cfg, kind, record.id)),
        **_suggested_view(view, cfg, record, project.id),
    }


# ---- making the top projects --------------------------------------------------------------------------------------


def make_personal(store: Any, cfg: Any | None = None) -> str:
    """Make the personal project, named from the wording sheet, as the first thing a workspace with no template holds.
    Returns its id; the caller records it in `project.personal`."""
    with store.transaction() as tx:
        return tx.create(
            "project",
            {"name": word(cfg, PERSONAL_NAME_KEY)},
            WriteContext(actor="pm", trust="trusted", op="init"),
        ).id


@dataclass(frozen=True)
class Business:
    """The side after `set_business`: its `project` id, whether this call made it (`created`), and the `changeset` to
    undo (none when nothing changed)."""

    project: str
    created: bool
    changeset: str | None
    kind: str = "business"


def set_business(
    ws: Any,
    store: Any,
    cfg: Any,
    name: str,
    *,
    kind: str = "business",
    summary: str | None = None,
    env: dict[str, str] | None = None,
) -> Business:
    """Add a side: make a top-level project with that name and append it to `project.sides` with its kind (a job or a
    business), as the person's own change with Undo. A name a side already has is that side, and only a new `summary`
    (what the side is, kept as the anchor's description and never made into a project) changes it. A side whose project
    was since undone or removed is made again. Raises `StoreError` in plain words for a name another top-level project
    has,
    a kind that isn't one, or no name."""
    from engine import settings as config_screens
    from engine.applier import apply_as_person
    from engine.organizations import link_sides

    name = " ".join(name.split())
    if not name:
        raise StoreError("Give the business a name.")
    if kind not in SIDE_KINDS:
        raise StoreError(f"A side is a {' or a '.join(SIDE_KINDS)}.")
    view = store.read()
    listed = side_list(view, cfg)
    summary = " ".join((summary or "").split()) or None
    if same := next((s for s in listed if s.name == name), None):
        held = view.get("project", same.project)
        if summary is None or held is None or (held.data.get("summary") or "") == summary:
            link_sides(store, cfg)  # a side from before gets its organization
            return Business(same.project, False, None, same.kind)
        op = {"op": "record.set", "kind": "project", "id": same.project, "field": "summary", "value": summary}
        link_sides(store, cfg)
        return Business(same.project, False, apply_as_person(store, cfg, [op], f"Described {name}"), same.kind)
    # A name is taken within a side, and a new side is a place of its own: another side, or a top-level project that is
    # on none, having the name is what refuses it; a project of the same name inside another side does not.
    if name.lower() in {str(p.data["name"]).strip().lower() for p in view.list("project") if not p.data.get("parent")}:
        raise StoreError(f"You already have something called {name}. Choose a different name.")
    # The side is also an organization of the same name (one with that name is linked, else made), and the person works
    # for it when their record names no organization: all in the one changeset, so Undo takes them together.
    add: dict[str, Any] = {"op": "project.add", "name": name, "organization": name}
    if summary is not None:
        add["summary"] = summary
    ops = [add]
    me = view.get("person", cfg.workspace.user.person) if cfg.workspace.user.person else None
    if me is not None and not me.data.get("org"):
        ops.append({"op": "record.set", "kind": "person", "id": me.id, "field": "org", "value": name})
    changeset = apply_as_person(store, cfg, ops, "Added the business")
    # The project this change made, by its id: another project may have the same name.
    applied = store.read().get("changeset", changeset).data["ops"]
    made = next(r["id"] for o in applied for r in o.get("records") or [] if r["kind"] == "project")
    entries = _entries(cfg, [s.project for s in listed])
    config_screens.save(
        ws,
        cfg,
        store,
        changes={SETTING_SIDES: [*entries, {"project": made, "kind": kind}]},
        reset=[],
        read_fingerprint=config_screens.fingerprint(ws.config_dir),
        env=env,
        allow=(SETTING_SIDES,),
    )
    return Business(made, True, changeset, kind)


def _entries(cfg: Any, projects: list[str]) -> list[dict[str, Any]]:
    """The sides list entries for these projects as they are saved: each keeps the choices the person made for it
    (its hours, its data level), so changing the list never drops them."""
    chosen = {e.project: e for e in cfg.workspace.project.sides}
    return [
        {**(chosen[p].model_dump(exclude_defaults=True) if p in chosen else {}), "project": p, "kind": chosen[p].kind}
        if p in chosen
        else {"project": p, "kind": "business"}
        for p in projects
    ]


def set_hours(ws: Any, store: Any, cfg: Any, side: str, hours: str, *, env: dict[str, str] | None = None) -> Any:
    """Choose the hours one side keeps for what the assistant adds to Today (`working` or `any`): Personal's go in its
    own setting, a work side's in its entry in the sides list. Returns what the settings save returns, for the read-back
    and Undo."""
    from engine import settings as config_screens

    if hours not in HOURS:
        raise StoreError("Choose working hours or any time.")
    if side == personal_project(store.read(), cfg):
        changes: dict[str, Any] = {SETTING_PERSONAL_HOURS: hours}
    elif any(s.project == side for s in cfg.workspace.project.sides):
        entries = _entries(cfg, [e.project for e in cfg.workspace.project.sides])
        for entry in entries:
            if entry["project"] == side:
                entry["hours"] = hours
        changes = {SETTING_SIDES: entries}
    else:
        raise StoreError("That isn't one of your sides.")
    return config_screens.save(
        ws,
        cfg,
        store,
        changes=changes,
        reset=[],
        read_fingerprint=config_screens.fingerprint(ws.config_dir),
        env=env,
        allow=(SETTING_SIDES, SETTING_PERSONAL_HOURS),
    )


def notes_on_removal(view: Any, cfg: Any, people: Any, project_id: str) -> Any:
    """Who gets a note and who has no address on file when a side goes with everything under it
    (`endings.notes_when_ended`): the same people `remove_with_work` drafts to."""
    from engine import endings

    return endings.notes_when_ended(view, cfg, people, [project_id, *_below(view, project_id)])


def _below(view: Any, project_id: str) -> list[str]:
    """The ids of every project inside a project, however deep, each after the one it sits in."""
    projects = view.list("project")
    found: list[str] = []
    waiting = [project_id]
    while waiting:
        here = waiting.pop(0)
        for record in projects:
            if record.data.get("parent") == here and record.id not in found and record.id != project_id:
                found.append(record.id)
                waiting.append(record.id)
    return found


def _filed_under_projects(view: Any, family: set[str]) -> list[list[tuple[str, str]]]:
    """What refers to each project of a family, from one read of every project's referrers shared by the read scope
    (a side's family and the next one's are found in the same pass over the records)."""
    every = view.derived(
        "project referrers", lambda: referrers_among(view, "project", [p.id for p in view.list("project")])
    )
    return [every[pid] if pid in every else referrers_among(view, "project", [pid])[pid] for pid in sorted(family)]


def people_on(view: Any, project_ids: Collection[str]) -> list[str]:
    """The ids of the people who hold any of these projects as a side, among their sides or memberships. These
    references never block removing a project, so a side's removal counts them as filed (`filed_under`) and a project's
    removal takes them off it (`engine.side_holders`)."""
    from engine import person_facts

    return [
        person.id
        for person in view.list("person")
        if any(p in (person.data.get("sides") or []) or person_facts.membership_of(person.data, p) for p in project_ids)
    ]


def removable_side(view: Any, project_id: str) -> bool:
    """Whether a side's project and the projects inside it have nothing filed under them: no item, person, source or
    other record refers to any of them, only the projects inside it to each other, and nobody holds them as a side."""
    return filed_under(view, project_id) == 0


def filed_under(view: Any, project_id: str) -> int:
    """How many records outside the side's own projects are filed under it or the projects inside it: people (those on
    it as a side too), items, sources and the rest. Zero is what `removable_side` calls nothing filed."""
    family = {project_id, *_below(view, project_id)}
    found = [
        (kind, other)
        for refs in _filed_under_projects(view, family)
        for kind, other in refs
        if not (kind == "project" and other in family)
    ]
    return len(found) + len({("person", p) for p in people_on(view, family)} - set(found))


def remove_side(ws: Any, store: Any, cfg: Any, project_id: str, *, env: dict[str, str] | None = None) -> list[str]:
    """Take a side back out before setup is finished: delete its project and the projects inside it, and drop it from
    `project.sides`. Refused in plain words while anything is filed under it, or when it is not a side. Returns the ids
    removed."""
    from engine import settings as config_screens
    from engine.organizations import release

    if not any(s.project == project_id for s in side_list(store.read(), cfg)):
        raise StoreError("That isn't one of your sides.")
    context = WriteContext(actor="pm", trust="trusted", op="project.remove")
    with store.transaction() as tx:
        if not removable_side(tx, project_id):
            raise StoreError(FILED_UNDER_SIDE)
        gone = [*reversed(_below(tx, project_id)), project_id]
        org = tx.get("project", project_id).data.get("organization")
        for pid in gone:
            tx.delete("project", pid, context, read_version=tx.get("project", pid).version)
        release(tx, cfg, org)  # the organization made for the side goes with it, unless other people work for it
    kept = _entries(cfg, [e.project for e in cfg.workspace.project.sides if e.project != project_id])
    config_screens.save(
        ws,
        cfg,
        store,
        changes={SETTING_SIDES: kept},
        reset=[],
        read_fingerprint=config_screens.fingerprint(ws.config_dir),
        env=env,
        allow=(SETTING_SIDES,),
    )
    return gone


#: What happens to a side's projects and to-dos when the side is removed after setup: they move to Personal, or they end
#: with it.
REMOVALS = ("personal", "end")


@dataclass(frozen=True)
class SideRemoval:
    """What removing a side made: the `changeset` that moved or ended it and, when its organization went with it,
    the `companions`, further changesets that Undo takes back first (newest first), then the main one."""

    changeset: str
    companions: tuple[str, ...] = ()


def remove_with_work(
    store: Any, cfg: Any, project_id: str, where: str, *, ws: Any = None, organization: str = "keep"
) -> SideRemoval:
    """Remove a side after setup, as the person's own change in one changeset with Undo (`apply_as_person`, no new op).
    `where` is what happens to what is filed under it: "personal" moves the side's project inside Personal
    (`record.set` of its parent), so its projects and to-dos are Personal's and none is lost; "end" moves the side's
    project and every project inside it to the status that means finished (`record.set` of the status), and the
    ending drops what is open on them, nobody credited. Either way the project no longer stands as a side
    (`side_list`), and Undo of the changeset brings the side back whole. A removal that touches many records makes a
    backup first when the workspace is given (`storage.backups`). Returns the changeset id; raises `StoreError` in plain
    words for a project that isn't a side, a choice that isn't one, or no personal project to move to.

    The side's organization (the same name, kept in step) is kept unless `organization` is "remove": then the person's
    own record and the side's project stop naming it in the same changeset, and a second changeset deletes it (a change
    can't delete what it also unlinks), returned as a companion for the one Undo to take back first. It is refused,
    naming them, while other people work for the organization."""
    from engine.applier import apply_as_person
    from engine.endings import project_ended

    view = store.read()
    side = next((s for s in side_list(view, cfg) if s.project == project_id), None)
    if side is None:
        raise StoreError("That isn't one of your sides.")
    if where not in REMOVALS:
        raise StoreError("Say whether its projects and to-dos move to Personal or end with it.")
    if organization not in ("keep", "remove"):
        raise StoreError("Say whether to keep the organization or remove it.")
    leaving, gone = _organization_ops(view, cfg, project_id) if organization == "remove" else ([], [])
    family = [project_id, *_below(view, project_id)]
    touched = len(family) + sum(1 for pid in family for kind, _ in referrers(view, "project", pid) if kind != "project")
    if ws is not None:
        from engine import backup

        backup.backup_before_many(ws, backup.live(ws, cfg), touched)
    if where == "personal":
        personal = personal_project(view, cfg)
        if personal is None:
            raise StoreError("There is no personal side to move them to.")
        ops = [{"op": "record.set", "kind": "project", "id": project_id, "field": "parent", "value": personal}]
    else:
        status = cfg.workspace.project.completed_status
        ops = [
            {"op": "record.set", "kind": "project", "id": pid, "field": "status", "value": status}
            for pid in family
            if not project_ended(view, pid)
        ]
    # Ending a side is no comment on the assistant's work, so its drops write no correction.
    main = apply_as_person(
        store, cfg, [*leaving, *ops], f"Removed {side.name}", all_or_nothing=True, corrections=False, side_removal=True
    )
    if not gone:
        return SideRemoval(main)
    # Nothing refers to the organization now, so it can go: a change of its own, taken back first by the one Undo.
    org = store.read().get("organization", gone[0]["record"]["id"])
    if org is None:
        return SideRemoval(main)
    delete = [{**gone[0], "read_version": org.version}]
    try:
        taken = apply_as_person(store, cfg, delete, f"Removed {side.name}'s organization")
    except StoreError:
        # The side is gone and its organization is still on file, which harms nothing: the removal is told with its
        # Undo, never as a failure after it was saved.
        return SideRemoval(main)
    return SideRemoval(main, (taken,))


def _organization_ops(view: Any, cfg: Any, project_id: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The ops that take a side's organization out with it: the person's own record stops naming it and the side's
    project stops naming it (the first list), and it is deleted (the second, a change of its own). Nothing for a side
    with none. Refused, naming the people, while others work for it (they keep it in place)."""
    from engine.records import referrers

    project = view.get("project", project_id)
    org = view.get("organization", project.data.get("organization")) if project.data.get("organization") else None
    if org is None:
        return [], []
    me = cfg.workspace.user.person
    others = [
        str(view.get(kind, rid).data.get("full_name") or rid)
        for kind, rid in referrers(view, "organization", org.id)
        if (kind, rid) != ("person", me) and not (kind == "project" and rid == project_id)
    ]
    if others:
        raise StoreError(f"{', '.join(others)} work for {org.data['name']}, so it stays: move them first, or keep it.")
    ops: list[dict[str, Any]] = []
    person = view.get("person", me) if me else None
    if person is not None and person.data.get("org") == org.id:
        ops.append(
            {
                "op": "record.edit",
                "record": {"kind": "person", "id": person.id},
                "fields": {"org": None},
                "read_version": person.version,
            }
        )
    ops.append(
        {
            "op": "record.edit",
            "record": {"kind": "project", "id": project_id},
            "fields": {"organization": None},
            "read_version": project.version,
        }
    )
    return ops, [{"op": "record.delete", "record": {"kind": "organization", "id": org.id}, "read_version": org.version}]


def restore_side(
    ws: Any,
    store: Any,
    cfg: Any,
    project_id: str,
    *,
    kind: str,
    position: int,
    hours: str | None = None,
    env: dict[str, str] | None = None,
) -> list[str]:
    """Bring back a side `remove_side` took out: undelete its project and the projects that were inside it, and list it
    in `project.sides` again with its kind and the hours it had, at `position` among the sides (the end when there are
    fewer). Refused in
    plain words for a project that isn't a removed side. Returns the ids brought back."""
    from engine import settings as config_screens
    from engine.organizations import reclaim

    if kind not in SIDE_KINDS:
        raise StoreError(f"A side is a {' or a '.join(SIDE_KINDS)}.")
    if hours is not None and hours not in HOURS:
        raise StoreError("Choose working hours or any time.")
    context = WriteContext(actor="pm", trust="trusted", op="project.restore")
    with store.transaction() as tx:
        top = tx.get("project", project_id, include_deleted=True)
        if top is None or tx.get("project", project_id) is not None or top.data.get("parent"):
            raise StoreError("That isn't a side that was taken back out.")
        reclaim(tx, cfg, top.data.get("organization"))
        every = tx.list("project", include_deleted=True)
        live = {p.id for p in tx.list("project")}
        back = [project_id]
        for record in every:  # ids rise as projects are made, so a project comes after the one it sits in
            if record.id not in live and record.data.get("parent") in back and record.id not in back:
                back.append(record.id)
        for pid in back:
            tx.undelete("project", pid, context, read_version=tx.get("project", pid, include_deleted=True).version)
    listed = side_list(store.read(), cfg)
    entries = _entries(cfg, [e.project for e in cfg.workspace.project.sides if e.project != project_id])
    anchor = listed[position].project if 0 <= position < len(listed) else None
    at = next((i for i, e in enumerate(entries) if e["project"] == anchor), len(entries))
    entries.insert(at, {"project": project_id, "kind": kind, **({"hours": hours} if hours else {})})
    config_screens.save(
        ws,
        cfg,
        store,
        changes={SETTING_SIDES: entries},
        reset=[],
        read_fingerprint=config_screens.fingerprint(ws.config_dir),
        env=env,
        allow=(SETTING_SIDES,),
    )
    return back
