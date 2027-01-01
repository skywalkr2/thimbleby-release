"""Where the content of a packet came from, known by the server (design 6.18, Part 12).

A packet carries records, the input and its source, and what was learned. Each has a side (a job, a business or
Personal) and a data level. This module works out, from what the packet actually holds and never from what a model
says, which sides it carries, the highest level that applies and whether any part's side could not be told:

- **Provenance** (`of_packet`): the sides and the level of everything a packet carries, kept on the request it served.
  A part whose side can't be found sets `unknown`, and `unknown` counts as the most private level.
- **Scope**: for work whose output can reach another person, the packet is bound to the sides of the item it is about.
  Open items, projects, people and what was learned that is tied to another side stay out; general guidance stays.
  A record whose side can't be found stays out too: missing provenance never permits disclosure.
- **Tied knowledge** (`knowledge_sides`): a lesson, rule or glossary entry is tied to the sides its evidence or its
  origin input came from, or that it names a project of; it is general when the person wrote it for no project, or it
  came with a pack or a seed with no evidence.

With fewer than two sides there is nothing to keep apart, so nothing is bound.
"""

from __future__ import annotations

import contextvars
import dataclasses
import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from functools import partial
from typing import Any

from engine import sides as sides_module
from engine.ai.router import LEVELS
from engine.ops import TIERS

#: Ops that can make content that reaches another person: every outbound-tier op, a question to someone and a report.
OUTWARD_OPS = frozenset(name for name, tier in TIERS.items() if tier == "outbound") | {"question.add", "report.draft"}

#: Task kinds whose packet is bound to the side of the item they are about. The oversight kinds (week-ahead,
#: monday-goals, the Monday message, which keeps its own side) read the whole workspace for the person alone.
BOUND_KINDS = frozenset(
    {
        "notes",
        "ask",
        "action-work",
        "meeting-prep",
        "follow-on",
        "read-arrival",
        "guess-fit",
        "tidy-facts",
        "learn-correction",
        "side-draft",
        "offer-draft",
    }
)

#: Work whose run on no side may say that outward work was asked (`request.needs_side`), to be drafted once the person
#: picks a side. The op is offered to no other run.
NEEDS_SIDE_OP = "request.needs_side"
ASKS_FOR_SIDE = frozenset({"notes", "ask"})
#: The one op of `OUTWARD_OPS` that such a run is still offered: a question to the person alone reaches nobody else. The
#: applier refuses one to anyone else (`asks_someone_else`).
OWN_QUESTION_OP = "question.add"

#: Record kinds that stand for an item whose side matters.
_ITEM_KINDS = frozenset({"action", "question", "fact", "event", "series", "source", "project", "note", "file"})


def _top(levels: list[str]) -> str:
    known = [lv for lv in levels if lv in LEVELS]
    return max(known, key=LEVELS.index) if known else "open"


@dataclass(frozen=True)
class Provenance:
    """What a packet carries, as the server knows it. `sides`: the sides of everything it holds, in the sides' order.
    `level`: the highest data level that applies (the most private when `unknown`). `unknown`: some part's side could
    not be told. `bound`: the packet was limited to the sides of the item it is about. `earlier_checked`: the earlier
    answers of its conversation were held to those sides too (`answer_stays_apart`)."""

    sides: tuple[str, ...] = ()
    level: str = "open"
    unknown: bool = False
    bound: bool = False
    earlier_checked: bool = True

    def as_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self) | {"sides": list(self.sides)}


# ---- the side and the level of a record ----------------------------------------------------------------------------


def _has_sides(view: Any, cfg: Any) -> bool:
    return len(sides_module.side_ids(view, cfg)) >= 2


def has_sides(view: Any, cfg: Any) -> bool:
    """Whether there is more than one side, so something can be on a side other than an item's own."""
    return _has_sides(view, cfg)


def side_level(cfg: Any, side: str) -> str:
    """The data level a side's content carries: Personal's own setting, or the one the side sets."""
    project = cfg.workspace.project
    if project.personal and side == project.personal:
        return project.personal_data_level
    entry = next((e for e in project.sides if e.project == side), None)
    return entry.data_level if entry is not None else "open"


def why_level(
    view: Any,
    cfg: Any,
    level: str,
    *,
    chosen: str | None = None,
    sides: Any = (),
    about_record: bool = False,
) -> tuple[str | None, str | None]:
    """Why material counts as `level`: ("chosen", None) when the person gave it that level, ("side", the side's name)
    when a side it is on carries that level, ("record", None) when the record it is about does, else (None, None). One
    answer for the screens that say it, so a stop and the form before it use the same reason."""
    if chosen == level:
        return "chosen", None
    for side in sides or ():
        if side_level(cfg, side) == level:
            return "side", sides_module.side_name_of(view, cfg, side)
    if about_record:
        return "record", None
    return None, None


def project_sides(view: Any, cfg: Any) -> Any:
    """A function from a project id to its side that remembers each answer and lists the sides once. Made for one
    check, so nothing it remembers outlives it."""
    sides = frozenset(sides_module.side_ids(view, cfg))
    found: dict[str | None, str | None] = {}

    def side_of(project_id: str | None) -> str | None:
        if project_id not in found:
            top = sides_module.top_of(view, project_id) if project_id else None
            found[project_id] = top if top is not None and top in sides else None
        return found[project_id]

    side_of.sources = {}  # type: ignore[attr-defined]
    return side_of


def title_of_source(view: Any, source: Any) -> str:
    """What a source is called where an item from it is shown: its title, or no more than its kind when the work being
    done is for sides the source isn't on. A message's subject says what the message is about, and a record whose id a
    packet shows counts as one the work has read (`packet.reads_of`), which this one isn't."""
    scope = current()
    if scope is not None and scope.hides_record(source):
        return "a message on another side"
    return str(source.data["title"])


def sides_of_source(view: Any, cfg: Any, ref: str | None, side_of: Any = None) -> frozenset[str] | None:
    """The sides a source serves: that of a saved source by the projects it names, else the sides a watched source
    serves. None when none can be told."""
    if not ref:
        return None
    if side_of is None:

        def side_of(project: str | None) -> str | None:
            return sides_module.side_of_project(view, cfg, project)

    memo = getattr(side_of, "sources", None)
    if memo is not None:
        if ref not in memo:
            memo[ref] = _sides_of_source(view, cfg, ref, side_of)
        return memo[ref]
    return _sides_of_source(view, cfg, ref, side_of)


def _sides_of_source(view: Any, cfg: Any, ref: str, side_of: Any) -> frozenset[str] | None:
    record = view.get("source", ref)
    if record is not None:
        found: set[str] = set()
        for project in record.data.get("projects") or []:
            side = side_of(project)
            if side is None:
                return None
            found.add(side)
        if found:
            return frozenset(found)
        served, _ = sides_module.source_sides(view, cfg, ref)
        return frozenset(served) if served else None
    served = sides_module.watch_source_sides(view, cfg, ref)
    return frozenset(served) if served else None


def sides_of_data(view: Any, cfg: Any, data: Mapping[str, Any], side_of: Any = None) -> frozenset[str] | None:
    """The sides an item is on: those of the projects it names, else those its source serves. None when it names a
    project on no side, or neither a project nor a source that places it."""
    if side_of is None:

        def side_of(project: str | None) -> str | None:
            return sides_module.side_of_project(view, cfg, project)

    found: set[str] = set()
    for project in sides_module.projects_of(dict(data)):
        side = side_of(project)
        if side is None:
            return None
        found.add(side)
    if found:
        return frozenset(found)
    return sides_of_source(view, cfg, data.get("source"), side_of)


def sides_of_act(view: Any, cfg: Any, data: Mapping[str, Any], side_of: Any = None) -> frozenset[str] | None:
    """The sides a draft is on: its project's, else the one it was written for, else those of the inputs it was written
    from. None when none can be told."""
    if side_of is None:
        side_of = project_sides(view, cfg)
    if data.get("project"):
        side = side_of(data["project"])
        return frozenset([side]) if side else None
    if data.get("home_side"):
        return frozenset([data["home_side"]])
    found = [sides_of_source(view, cfg, source, side_of) for source in data.get("sources") or []]
    return frozenset().union(*(f or () for f in found)) if found and all(found) else None


def _sides_of_record(view: Any, cfg: Any, kind: str, stored: Any, side_of: Any = None) -> frozenset[str] | None:
    if kind == "project":
        side = side_of(stored.id) if side_of else sides_module.side_of_project(view, cfg, stored.id)
        return frozenset([side]) if side else None
    if kind == "source":
        return sides_of_source(view, cfg, stored.id, side_of)
    return sides_of_data(view, cfg, stored.data, side_of)


def _sides_as_part_of(view: Any, cfg: Any, data: Mapping[str, Any], field: str, record_id: str) -> set[str]:
    """The sides on which a person's record says they are part of the organization or team `record_id`, else their only
    side (someone the team lists, whose own record doesn't name it)."""
    from engine import person_facts

    held = sides_module.person_sides(view, cfg, dict(data))
    return {s for s in held if person_facts.value(data, field, s) == record_id} or set(held if len(held) == 1 else ())


def _own_sides_of_business(view: Any, cfg: Any, stored: Any) -> tuple[frozenset[str], bool]:
    """The sides an organization is on by its own side or those of the projects it is linked to, and whether it is
    placed on something that is no side."""
    from engine.organizations import sides_of

    placed = sides_of(view, cfg, stored)
    found = placed & set(sides_module.side_ids(view, cfg))
    return frozenset(found), not found and (bool(placed) or bool(view.find("project", {"organization": stored.id})))


def _sides_of_group(view: Any, cfg: Any, stored: Any) -> tuple[frozenset[str], bool]:
    """The sides an organization or a team is on, and whether it is placed on something that is no side. An organization
    is on its own side, else on those of the projects it is linked to; with neither, and for a team, which holds no
    side, on those its people are part of it on. Someone on several sides who doesn't say which one it is on counts
    only when nobody else does, and a team none of whose people is on a side is on the sides of the businesses they
    work for."""
    from engine import person_facts

    named = False
    if stored.kind == "organization":
        found, named = _own_sides_of_business(view, cfg, stored)
        if found:
            return found, False
    field = "team" if stored.kind == "team" else "org"
    listed = set(stored.data.get("members") or [])
    people = [
        p.data
        for p in view.shared_list("person")
        if p.id in listed
        or p.data.get(field) == stored.id
        or any(m.get(field) == stored.id for m in person_facts.memberships(p.data))
    ]
    found = set().union(*(_sides_as_part_of(view, cfg, p, field, stored.id) for p in people))
    found = found or {s for p in people for s in sides_module.person_sides(view, cfg, dict(p))}
    if not found and stored.kind == "team":
        for each in dict.fromkeys(i for p in people for i in _groups_of(p, "org")):
            if (business := view.get("organization", each)) is not None:
                placed, lost = _own_sides_of_business(view, cfg, business)
                found |= placed
                named = named or lost
    return frozenset(found), named and not found


def group_is_elsewhere(view: Any, cfg: Any, organization: str | None, side: str) -> bool:
    """Whether an organization is on known sides and `side` isn't one of them."""
    stored = view.get("organization", organization) if organization else None
    placed = _sides_of_group(view, cfg, stored)[0] if stored is not None else frozenset()
    return bool(placed) and side not in placed


def _groups_of(data: Mapping[str, Any], field: str) -> list[str]:
    """The organizations or the teams (`field`: org or team) a person's record names, on the person and on each of
    their memberships."""
    from engine import person_facts

    named = [data.get(field), *(m.get(field) for m in person_facts.memberships(data))]
    return list(dict.fromkeys(str(i) for i in named if i))


def _sides_of_person(view: Any, cfg: Any, stored: Any) -> tuple[frozenset[str], bool]:
    """The sides work about a person is on, and whether what places them can't be told: their own sides; with none,
    those of their memberships, and with none there either those of the businesses and teams they are part of. Someone
    none of these places is on no side, and so is the user, who is on all of them."""
    from engine import person_facts

    data = stored.data
    if held := sides_module.person_sides(view, cfg, dict(data)):
        return frozenset(held), False
    if stored.id == cfg.workspace.user.person:
        return frozenset(), False  # the user's own page is their look at everything, whatever business is theirs
    if data.get("sides") or data.get("side"):
        return frozenset(), True
    joined = {str(m["side"]) for m in person_facts.memberships(data)}
    if joined:
        found = joined & set(sides_module.side_ids(view, cfg))
        return frozenset(found), not found
    groups = [view.get("organization", i) for i in _groups_of(data, "org")]
    groups += [view.get("team", i) for i in _groups_of(data, "team")]
    groups += [t for t in view.list("team") if stored.id in (t.data.get("members") or [])]
    placed = [  # worked out once for all of a group's people, since it may read everyone on file
        view.derived(("sides of a group", id(cfg), g.id), partial(_sides_of_group, view, cfg, g))
        for g in {g.id: g for g in groups if g is not None}.values()
    ]
    found = frozenset().union(*(sides for sides, _ in placed))
    return found, not found and any(lost for _, lost in placed)


def sides_about(view: Any, cfg: Any, stored: Any) -> tuple[frozenset[str], bool]:
    """The sides work about a record is on, and whether the record is tied to something whose side can't be told. No
    sides and False is a record that is on no side (a person nobody placed, a rule for everything), so work about it is
    the person's own look at everything. An item (a to-do, a message, a project) is always somewhere, so one that
    nothing places can't be told."""
    kind, data = stored.kind, stored.data
    if kind in _ITEM_KINDS or kind == "act":
        placed = sides_of_act(view, cfg, data) if kind == "act" else _sides_of_record(view, cfg, kind, stored)
        return placed or frozenset(), not placed
    if kind in _KNOWLEDGE_KINDS:
        tied = knowledge_sides(view, cfg, stored)
        if tied is not None:
            return tied, not tied
        if data.get("every_side"):
            return frozenset(), False
        # Nothing ties it to a side, but one that is only about some people is about the sides they are on.
        named = [*((data.get("applies_to") or {}).get("people") or []), data.get("person")]
        people = [_sides_of_person(view, cfg, p) for i in named if i and (p := view.get("person", i)) is not None]
        found = frozenset().union(*(sides for sides, _ in people))
        return found, not found and any(lost for _, lost in people)
    if kind == "person":
        return _sides_of_person(view, cfg, stored)
    if kind in ("organization", "team"):
        return _sides_of_group(view, cfg, stored)
    if "/" in kind and sides_module.projects_of(dict(data)):  # an add-on's own record
        placed = sides_of_data(view, cfg, data)
        return placed or frozenset(), not placed
    return frozenset(), False


def sides_reader(view: Any, cfg: Any) -> Any:
    """A function from a kind and a stored record to the sides it is on, for a check over many records: it remembers
    each project's side and each source's. Made for one check, so nothing it remembers outlives it."""
    side_of = project_sides(view, cfg)
    return lambda kind, stored: _sides_of_record(view, cfg, kind, stored, side_of)


def _source_level(store: Any, cfg: Any, ref: str | None) -> str:
    view = store.read()
    record = view.get("source", ref) if ref else None
    if record is not None:
        return str(record.data.get("sensitivity") or "open")
    if ref:
        from engine import watch

        watched = next((s for s in cfg.watch.sources if s.id == ref), None)
        if watched is not None:
            return watch.data_level_of(cfg, watched)
    return "open"


def level_of_record(store: Any, cfg: Any, kind: str, stored: Any, sides: frozenset[str] | None) -> str:
    """The highest of a record's type, its own kept level, its source's level and its sides' levels."""
    model = store.plugins.records.get(kind)
    levels = [getattr(model, "data_level", "internal"), str(stored.data.get("sensitivity") or "open")]
    levels.append(_source_level(store, cfg, stored.data.get("source") if kind != "source" else None))
    levels += [side_level(cfg, s) for s in sides or ()]
    return _top(levels)


# ---- knowledge: general or tied -----------------------------------------------------------------------------------


def _evidence_refs(data: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    found = []
    for item in (data.get("evidence"), *(data.get("more_evidence") or [])):
        if isinstance(item, Mapping):
            found.append(item)
    return found


def as_it_ran(request: Mapping[str, Any]) -> Mapping[str, Any]:
    """A request as it was when its work ran. An ask the person continued on the record it was opened from is about that
    record from then on, but it read what an ask about nothing in particular reads, so what rests on it isn't placed by
    the record."""
    if request.get("opened_from") and request.get("about"):
        return {k: v for k, v in request.items() if k != "about"}
    return request


def _sides_of_request(view: Any, cfg: Any, request_id: str | None) -> frozenset[str] | None:
    request = view.get("request", request_id) if request_id else None
    if request is None:
        return None
    found: set[str] = set()
    data = as_it_ran(request.data)
    if data.get("project"):
        side = sides_module.side_of_project(view, cfg, data["project"])
        if side:
            found.add(side)
    named = data.get("about") or {}
    record = view.get(named.get("kind", ""), named["id"]) if named.get("id") else None
    if record is not None and record.kind not in _KNOWLEDGE_KINDS:
        found |= sides_about(view, cfg, record)[0]  # an entry's own sides can rest on this request, so it isn't asked
    if data.get("source") and (sides := sides_of_source(view, cfg, data["source"])):
        found |= sides
    return frozenset(found) if found else None


def knowledge_sides(view: Any, cfg: Any, stored: Any) -> frozenset[str] | None:
    """The sides a lesson, rule or glossary entry is tied to, or None when it is general (see `_tied_sides`). The
    person's choice on Keep that it reaches every side makes it general."""
    if stored.data.get("every_side"):
        return None  # the person chose, on Keep, that it reaches every side
    return _tied_sides(view, cfg, stored)


def level_of_knowledge(store: Any, cfg: Any, stored: Any) -> str:
    """The data level a lesson, rule or glossary entry carries: the highest of what its evidence rests on (the source's
    level, the request's kept level) and the levels of the sides it is tied to. Making it apply to every side widens
    where it applies and never lowers this: the level comes from its evidence."""
    view = store.read()
    levels: list[str] = []
    for ref in _evidence_refs(stored.data):
        if ref.get("source") and ref["source"] != "note":
            levels.append(_source_level(store, cfg, ref["source"]))
        for via in (ref.get("request"), _request_of(view, ref)):
            request = view.get("request", via) if via else None
            if request is not None:
                levels.append(level_of(request.data) or "open")
                levels.append(_source_level(store, cfg, request.data.get("source")))
    levels += [side_level(cfg, side) for side in _tied_sides(view, cfg, stored) or ()]
    return _top(levels)


def _request_of(view: Any, ref: Mapping[str, Any]) -> str | None:
    """The request a signal or a change set in an evidence reference came from."""
    changeset = view.get("changeset", ref["changeset"]) if ref.get("changeset") else None
    return changeset.data.get("request") if changeset is not None else None


def level_of_stored(store: Any, cfg: Any, kind: str, stored: Any) -> str:
    """The level of any saved record or knowledge entry, the way a packet counts it."""
    if kind in _KNOWLEDGE_KINDS:
        return level_of_knowledge(store, cfg, stored)
    return level_of_record(store, cfg, kind, stored, _sides_of_record(store.read(), cfg, kind, stored))


_KNOWLEDGE_KINDS = ("lesson", "rule", "glossary_entry", "routing_entry", "style_note")


def _tied_sides(view: Any, cfg: Any, stored: Any) -> frozenset[str] | None:
    """The sides a lesson, rule or glossary entry is tied to, or None when it is general.

    Tied: it names a project (its scope's projects, or its own `project`), or its evidence or origin input came from a
    source, request, correction or record on a side. An entry tied to something whose side can't be told is tied to
    no side that exists (a frozenset with nothing in it), so no bound packet carries it. General: the person wrote it
    for no project and nothing it rests on is on a side, or a pack or a seed gave it with no evidence."""
    data = stored.data
    found: set[str] = set()
    unresolved = False
    projects = list((data.get("applies_to") or {}).get("projects") or [])
    if data.get("project"):
        projects.append(data["project"])
    if data.get("sender") and data.get("side"):
        projects.append(data["side"])  # the rule says whose mail goes to this side
    for project in projects:
        side = sides_module.side_of_project(view, cfg, project)
        if side is None:
            unresolved = True
        else:
            found.add(side)
    filed_on, found = found, set()
    refs = _evidence_refs(data)
    for ref in refs:
        resolved: frozenset[str] | None = None
        pointed = False
        if ref.get("source") and ref["source"] != "note":
            pointed = True
            resolved = sides_of_source(view, cfg, ref["source"])
        if ref.get("watch"):
            pointed = True
            resolved = (resolved or frozenset()) | (sides_of_source(view, cfg, ref["watch"]) or frozenset()) or None
        if ref.get("request"):
            pointed = True
            resolved = (resolved or frozenset()) | (_sides_of_request(view, cfg, ref["request"]) or frozenset())
        for field in ("signal", "changeset"):
            record = view.get(field, ref[field]) if ref.get(field) else None
            if record is None:
                continue
            pointed = True
            via = record.data.get("request") if field == "changeset" else None
            resolved = (resolved or frozenset()) | (_sides_of_request(view, cfg, via) or frozenset())
            for ref_id in [*(record.data.get("refs") or []), *(record.data.get("corrected") or [])]:
                for kind in ("action", "question", "fact", "event"):
                    if (item := view.get(kind, ref_id, include_deleted=True)) is not None:
                        resolved |= sides_of_data(view, cfg, item.data) or frozenset()
        if resolved:
            found |= resolved
        elif pointed:
            unresolved = True
    if not (data.get("mail") and found and _between_own(view, cfg, filed_on | found)):
        found |= filed_on
    if found or unresolved and data.get("origin") not in ("person", "pack", "seed"):
        return frozenset(found)
    return frozenset(found) if found else None


def _between_own(view: Any, cfg: Any, found: set[str]) -> bool:
    """Whether these sides are all the person's own life or own businesses, between which a message in one mailbox may
    be about a project of another (`mail_project`). A lesson kept for one sender's mail about such a project is then
    used where that mail is read, though it is filed on the project."""
    from engine import mail_project

    return found <= mail_project.own_life(view, cfg)


# ---- the scope of a packet -----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Scope:
    """The sides a packet may carry: what the item it is about is on. Bound work keeps other sides' records out."""

    store: Any
    cfg: Any
    sides: frozenset[str]
    #: The item the packet is about sits on no side (or an outside input is placed by nothing): the packet then carries
    #: the items that sit on no side either, and none of any side's.
    unplaced: bool = False
    #: What an unplaced packet is about (`anchors_of`): knowledge learned from a watched source no side places reaches
    #: it only when it is from one of these, so one mailbox's lessons never steer another's (`rests_on`).
    anchors: frozenset[str] = frozenset()

    def _view(self) -> Any:
        return self.store.read()

    def hides(self, data: Mapping[str, Any]) -> bool:
        """True for an item record the packet must leave out: one on a side outside the scope, or on none that can be
        told."""
        found = sides_of_data(self._view(), self.cfg, data)
        if found is None:
            return not self.unplaced
        return not found or not found <= self.sides

    def hides_project(self, project_id: str) -> bool:
        side = sides_module.side_of_project(self._view(), self.cfg, project_id)
        if side is None:
            return not self.unplaced
        return side not in self.sides

    def hides_person(self, stored: Any) -> bool:
        """A person whose sides, or with none those of their businesses and teams, are all outside the scope; one that
        nothing places is general."""
        held, lost = _sides_of_person(self._view(), self.cfg, stored)
        return not self.unplaced if lost else bool(held) and not held & self.sides

    def hides_act(self, data: Mapping[str, Any]) -> bool:
        """True for a draft on a side outside the scope, or on none that can be told."""
        found = sides_of_act(self._view(), self.cfg, data)
        return not self.unplaced if found is None else not found or not found <= self.sides

    def hides_record(self, stored: Any) -> bool:
        """Whether the packet must leave a saved record out, by what kind it is. A person or a record that sits on no
        side by its kind (a team, a list) is never hidden here: a side's own item may name them."""
        if stored.kind == "project":
            return self.hides_project(stored.id)
        if stored.kind == "act":
            return self.hides_act(stored.data)
        if stored.kind in _KNOWLEDGE_KINDS:
            return self.hides_knowledge(stored)
        if stored.kind == "source":
            found = sides_of_source(self._view(), self.cfg, stored.id)
            return not self.unplaced if found is None else not found <= self.sides
        return stored.kind in _ITEM_KINDS and self.hides(stored.data)

    def hides_knowledge(self, stored: Any) -> bool:
        tied = knowledge_sides(self._view(), self.cfg, stored)
        if tied is not None and not tied:
            # Tied to something no side places: only a packet about that same thing carries it.
            return not self.unplaced or not rests_on(self._view(), stored, self.anchors)
        return tied is not None and not tied <= self.sides


_CURRENT: contextvars.ContextVar[Scope | None] = contextvars.ContextVar("packet_scope", default=None)


def current() -> Scope | None:
    """The scope of the packet being built, or None when it is not bound."""
    return _CURRENT.get()


@contextmanager
def bound_to(scope: Scope | None) -> Iterator[None]:
    """Whatever builds a packet inside the block is limited to the scope: what it hides is left out, and words written
    with another side in view are shown as the person's own (`side_words`)."""
    from engine import side_words

    token = _CURRENT.set(scope)
    try:
        with side_words.shown_to(scope.store, scope.sides) if scope is not None else nullcontext():
            yield
    finally:
        _CURRENT.reset(token)


def scope_for(store: Any, cfg: Any, wanted: frozenset[str]) -> Scope | None:
    """The scope for work written from these sides only (the Monday message); None with fewer than two sides."""
    return Scope(store, cfg, wanted) if _has_sides(store.read(), cfg) else None


def _corrected_sides(store: Any, cfg: Any, signal: Mapping[str, Any]) -> tuple[frozenset[str], bool]:
    """The sides a correction is about, and whether one of the things it names could not be placed: those of the records
    it names (`learn.named_records`), a question that only asks about a to-do counting as that to-do; with none, those
    of the request whose work it corrects. A correction that names neither is about nothing in particular."""
    from engine.learn import named_records, original_of

    view = store.read()
    found: set[str] = set()
    unknown = placed = False
    for kind, record_id in named_records(view, signal):
        record = view.get(kind, record_id, include_deleted=True)
        if record is None or kind not in (*_ITEM_KINDS, *_KNOWLEDGE_KINDS, "act"):
            continue
        if kind in _KNOWLEDGE_KINDS:
            sides = knowledge_sides(view, cfg, record)
            if sides is None:
                continue  # general: it belongs to every side
        elif kind == "act":
            sides = sides_of_act(view, cfg, record.data)
        else:
            sides = _sides_of_record(view, cfg, kind, record)
            asks = (record.data.get("resolves") or {}).get("action") if kind == "question" and not sides else None
            if asks and (action := view.get("action", asks, include_deleted=True)) is not None:
                sides = sides_of_data(view, cfg, action.data)
        placed = True
        found |= sides or frozenset()
        unknown = unknown or not sides
    if placed:
        return frozenset(found), unknown
    original = original_of(view, signal)
    if original is None or (original.data.get("about") or {}).get("kind") == "signal":
        return frozenset(), False
    return request_sides(store, cfg, as_it_ran(original.data))


def request_sides(store: Any, cfg: Any, request: Mapping[str, Any]) -> tuple[frozenset[str], bool]:
    """The sides a request is about, and whether something it is attached to could not be placed: from its `side` (an
    Ask the person scoped to one side), its project, the record it is about (`sides_about`; for learning, what the
    correction names) and its source. Nothing attached, or a record on no side, is no side and not unknown: a bare note
    is the person's own, and it carries no other side's items."""
    view = store.read()
    found: set[str] = set()
    unknown = False
    attached = False
    if request.get("side"):
        attached = True
        side = sides_module.resolve_side(view, cfg, request["side"])
        if side:
            found.add(side)
        else:
            unknown = True
    projects = [request["project"]] if request.get("project") else []
    named = request.get("about") or request.get("stage_start") or {}
    record = None
    if named:
        # One deleted since still says where the work was.
        named_id = named.get("id") or named.get("record") or ""
        record = view.get(named.get("kind", ""), named_id, include_deleted=True)
    if record is not None and record.kind == "signal":
        corrected, lost = _corrected_sides(store, cfg, record.data)
        attached = bool(corrected) or lost
        found |= corrected
        unknown = unknown or lost
    elif record is not None:
        placed, lost = sides_about(view, cfg, record)
        attached = bool(placed) or lost
        found |= placed
        unknown = unknown or lost
    for project in projects:
        attached = True
        side = sides_module.side_of_project(view, cfg, project)
        if side:
            found.add(side)
        else:
            unknown = True
    if request.get("source"):
        source = view.get("source", request["source"])
        own = source is not None and source.data.get("trust") == "trusted"
        placed = sides_of_source(view, cfg, request["source"])
        if placed:
            found |= placed
            attached = True
        elif not own and not found:
            # An outside input no project, record or side places; one the request's own project places is placed.
            attached = True
            unknown = True
    return frozenset(found), attached and (unknown or not found)


def scope_of(store: Any, cfg: Any, request: Mapping[str, Any], task: str) -> tuple[Scope | None, bool]:
    """The scope a request's packet is bound to, and whether its side could not be told. None for a task kind that
    reads the whole workspace, and for a workspace with fewer than two sides. An Ask scoped to nothing spans every
    side, so it is bound to none (its ops are cut instead, see `offered_ops`)."""
    if task not in BOUND_KINDS or not _has_sides(store.read(), cfg):
        return None, False
    found, unknown = request_sides(store, cfg, request)
    if not found and not unknown:
        # Nothing attached places it (the person's bare note, an Ask about the whole workspace): it can't be bound to a
        # side, so it reads the whole workspace for the person and its provenance says every side it carries.
        return None, False
    anchors: frozenset[str] = frozenset()
    if unknown:
        about = request.get("about") or {}
        signal = store.read().get("signal", about["id"]) if about.get("kind") == "signal" else None
        if signal is not None:
            from engine.learn import original_of

            # Learning is about what the work it corrects was about.
            original = original_of(store.read(), signal.data)
            request = original.data if original is not None else request
        anchors = anchors_of(store.read(), source=request.get("source"), project=request.get("project"))
    return Scope(store, cfg, found, unplaced=unknown, anchors=anchors), unknown


def knowledge_hider(
    view: Any, cfg: Any, sides: frozenset[str] | None, anchors: frozenset[str] = frozenset()
) -> Callable[[Any], bool] | None:
    """A test for the lessons, rules and terms a run on `sides` must not carry: those tied to a side outside them. None
    (nothing is left out) for a run that reads every side by design (None) or a workspace with one side. An empty set
    is a run whose side could not be told (`UNPLACED`): it keeps general entries and those tied to something no side
    places, except one learned from another watched source than the run's own (`anchors`, from `anchors_of`;
    `rests_on`), and leaves out every entry tied to a side, as `Scope.unplaced` does for a packet. For task
    kinds that are not bound to one item's side, which still bring in no other side's procedures or terms."""
    if sides is None or not _has_sides(view, cfg):
        return None
    if not sides:

        def hides_tied(stored: Any) -> bool:
            tied = knowledge_sides(view, cfg, stored)
            if tied is None:
                return False
            return bool(tied) or not rests_on(view, stored, anchors)

        return hides_tied

    def hides(stored: Any) -> bool:
        tied = knowledge_sides(view, cfg, stored)
        return tied is not None and (not tied or not tied <= sides)

    return hides


#: A search for work whose side could not be told: what sits on no side, and general knowledge, only.
UNPLACED: frozenset[str] = frozenset()


def side_reach(view: Any, cfg: Any, sides: frozenset[str] | None) -> Callable[[Any], bool] | None:
    """For routine work on `sides`: whether an entry reaches it because the person kept it for those sides (Keep
    narrows an entry learned on one side to that side's project, see `knowledge.default_reach`). None for work on no
    side, or on every side."""
    if not sides:
        return None
    known = set(sides_module.side_ids(view, cfg))

    def reaches(stored: Any) -> bool:
        scope = stored.data.get("applies_to") or {}
        named = set(scope.get("projects") or [])
        return (
            scope.get("scope") == "projects"
            and not scope.get("except")
            and not scope.get("people")
            and bool(named)
            and named <= known
            and named <= sides
        )

    return reaches


def anchors_of(
    view: Any, *, source: str | None = None, project: str | None = None, projects: Iterable[str] = ()
) -> frozenset[str]:
    """What a run on no side is about, as the ids knowledge can rest on: its source (a saved input, or a watched
    source's id in the settings), the watched source a saved input was read from, the input's projects, and its own
    project."""
    found: set[str] = {p for p in (project, *projects) if p}
    if source:
        found.add(source)
        record = view.get("source", source)
        if record is not None:
            found.update(record.data.get("projects") or [])
            watched = (record.data.get("watched") or {}).get("source")
            if watched:
                found.add(watched)
    return frozenset(found)


def knowledge_anchors(view: Any, stored: Any) -> frozenset[str]:
    """The watched sources (a mailbox, a feed: their ids in the settings) a lesson, rule or glossary entry was learned
    from: for each piece of its evidence, the watched source it names, the one its saved input was read from, and the
    one of the input of the request it came from (directly, or through the change a correction was about)."""
    found: set[str] = set()

    def watched_of(source_id: str | None) -> None:
        record = view.get("source", source_id) if source_id else None
        watched = ((record.data.get("watched") or {}).get("source")) if record is not None else None
        if watched:
            found.add(watched)

    for ref in _evidence_refs(stored.data):
        if ref.get("watch"):
            found.add(ref["watch"])
        if ref.get("source") and ref["source"] != "note":
            watched_of(ref["source"])
        for request_id in filter(None, (ref.get("request"), _request_of(view, ref))):
            request = view.get("request", request_id)
            if request is not None:
                watched_of(request.data.get("source"))
    return frozenset(found)


def rests_on(view: Any, stored: Any, anchors: frozenset[str]) -> bool:
    """Whether knowledge tied to something no side places reaches work about `anchors` (`anchors_of`). What was learned
    from a watched source reaches only work from that same source, so one mailbox's lessons never steer another's
    (S-0915). What was learned from a pasted input, a note or a request reaches other work on no side, as before, so a
    corrected mistake is not repeated on the next input."""
    learned_from = knowledge_anchors(view, stored)
    return not learned_from or bool(learned_from & anchors)


def search_sides(store: Any, cfg: Any, request: Mapping[str, Any]) -> frozenset[str] | None:
    """The sides a search for a request's work may look in, in the one place the rule is kept: the sides the request is
    about; `UNPLACED` for bound work whose side could not be told (it looks only at what sits on no side, as its
    first packet did, `Scope.unplaced`); None, every side, for deliberate private oversight (an Ask or a note placed on
    no side, the week ahead, the week's goals) and for a workspace with one side. The results of a search on no side are
    never used to place or tie anything (an association still needs its own side)."""
    if not _has_sides(store.read(), cfg):
        return None
    found, unknown = request_sides(store, cfg, request)
    if found:
        return found
    if unknown and request.get("task") in BOUND_KINDS:
        return UNPLACED
    return None


def answer_stays_apart(
    view: Any,
    cfg: Any,
    asked: Mapping[str, Any],
    allowed: tuple[frozenset[str], bool],
    cited: Iterable[str] = (),
) -> bool:
    """Whether the answer to an earlier request (`asked`, its data) must not be shown to work on `allowed` (what
    `request_sides` says of that work now). It is decided by what the earlier run could read, kept with it when it ran,
    never by what the answer says:

    - work on no side reads every side, so nothing is kept from it;
    - an answer from a run that was bound to no side, or of which nothing is kept, may hold any side's words;
    - every side the run was on, as it stands now, must be one of these, and what it read that no side places is shown
      only to work that no side places either;
    - a saved input it read or cited that has since been put on another side takes the answer with it."""
    if not _has_sides(view, cfg):
        return False
    here, unplaced = allowed
    if not here and not unplaced:
        return False
    kept = asked.get("provenance") or {}
    if not kept.get("bound") or (kept.get("unknown") and not unplaced):
        return True
    if any(sides_module.side_of_project(view, cfg, side) not in here for side in kept.get("sides") or []):
        return True
    pointed = [p.get("source") for p in (asked.get("pointed") or {}).get("read") or []]
    for source in dict.fromkeys([asked.get("source"), *pointed, *(asked.get("attached") or []), *cited]):
        placed = sides_of_source(view, cfg, source) if source else None
        if placed and not placed <= here:
            return True
    return False


def spans_sides(store: Any, cfg: Any, request: Mapping[str, Any], task: str) -> bool:
    """Work placed on no side (the person's whole workspace, for their eyes: a bare note, an Ask about nothing in
    particular) in a workspace with more than one side."""
    if task not in BOUND_KINDS or not _has_sides(store.read(), cfg):
        return False
    found, unknown = request_sides(store, cfg, request)
    return not found and not unknown


def offered_ops(store: Any, cfg: Any, request: Mapping[str, Any], task: str, ops: tuple[str, ...]) -> tuple[str, ...]:
    """The ops a run may use: a run on no side, whose packet spans more than one side, has none that makes outward
    content; a note or an Ask is offered `request.needs_side` instead, to say what outward work was asked, and may ask
    the person themselves something (`OWN_QUESTION_OP`). Every other run is offered no `request.needs_side`."""
    if spans_sides(store, cfg, request, task):
        if task in ASKS_FOR_SIDE and NEEDS_SIDE_OP in ops:
            return tuple(op for op in ops if op not in OUTWARD_OPS or op == OWN_QUESTION_OP)
        return tuple(op for op in ops if op not in OUTWARD_OPS and op != NEEDS_SIDE_OP)
    return tuple(op for op in ops if op != NEEDS_SIDE_OP)


# ---- the provenance of a built packet ------------------------------------------------------------------------------


def of_packet(
    store: Any,
    cfg: Any,
    packet: Any,
    reads: Mapping[tuple[str, str], int],
    request: Mapping[str, Any] | None = None,
    scope: Scope | None = None,
    unknown: bool = False,
) -> Provenance:
    """The sides and the level of everything a packet carries: each record it shows (`reads`), the request's source and
    project, and the knowledge entries it gave. A part whose side can't be told sets `unknown`."""
    request = request or {}
    view = store.read()
    sided = _has_sides(view, cfg)
    sides: set[str] = set()
    levels: list[str] = []
    shown = dict.fromkeys(reads)
    for named in (request.get("about"), request.get("stage_start")):
        if named and (named.get("record") or named.get("id")):
            shown[(named["kind"], named.get("record") or named["id"])] = None
    for kind, record_id in shown:
        stored = view.get(kind, record_id)
        if stored is None or kind not in _ITEM_KINDS:
            continue
        found = _sides_of_record(view, cfg, kind, stored)
        if found:
            sides |= found
        elif sided and kind != "source":
            unknown = True
        levels.append(level_of_record(store, cfg, kind, stored, found))
    for named in (request.get("about"), request.get("stage_start")):
        key = (named["kind"], named.get("record") or named.get("id")) if named else (None, None)
        stored = view.get(*key) if key[1] and key[0] not in (*_ITEM_KINDS, "signal") else None
        if stored is not None:  # what the work is about, when it is a person, a business, a rule or the like
            found = sides_about(view, cfg, stored)[0]
            sides |= found
            levels += [side_level(cfg, s) for s in found]
    if request.get("source"):
        found = sides_of_source(view, cfg, request["source"])
        sides |= found or frozenset()
        levels.append(_source_level(store, cfg, request["source"]))
        levels += [side_level(cfg, s) for s in found or ()]
    if request.get("project"):
        side = sides_module.side_of_project(view, cfg, request["project"])
        if side:
            sides.add(side)
            levels.append(side_level(cfg, side))
    if scope is not None:
        sides |= scope.sides
        levels += [side_level(cfg, s) for s in scope.sides]
    given = list(getattr(getattr(packet, "knowledge", None), "given", None) or [])
    for entry_id in given:
        entry = next(
            (
                found
                for kind in ("lesson", "rule", "glossary_entry", "routing_entry", "style_note")
                if (found := view.get(kind, entry_id)) is not None
            ),
            None,
        )
        if entry is None:
            continue
        tied = knowledge_sides(view, cfg, entry)
        levels.append(level_of_knowledge(store, cfg, entry))  # the evidence's level, tied or general
        if tied:
            sides |= tied
            levels += [side_level(cfg, s) for s in tied]
        elif tied is not None and sided:
            unknown = True
    if getattr(packet, "data_level", None):
        levels.append(packet.data_level)
    if unknown:
        levels.append("restricted")
    ordered = tuple(s for s in sides_module.side_ids(view, cfg) if s in sides)
    return Provenance(ordered, _top(levels), unknown, bound=scope is not None)


def _folded(text: str) -> str:
    return " ".join(text.replace("&lt;", "<").split()).casefold()


#: How far a record's own words stand from its id in a packet, at most: a line or an entry of a list.
_NEAR = 400


def _shows(text: str, record_id: str, words: str) -> bool:
    """Whether a text shows a record: its id with the start of its own words beside it."""
    spots = (m.start() for m in re.finditer(rf"\b{re.escape(record_id)}\b", text))
    return any(words in text[max(0, at - _NEAR) : at + _NEAR] for at in spots)


def shown_from_another_side(
    store: Any, scope: Scope | None, packet: Any, shown: Iterable[tuple[str, str]], request: Mapping[str, Any]
) -> list[str]:
    """The ids of the records a finished packet shows that its own side hides: an item, a project, a draft, an input or
    something learned, among `shown` (every record whose id is in the packet) and what the knowledge log says it gave.
    One is shown when its id stands beside the start of its own words, unless the input or the person's note says so
    itself, so mail that mentions one never stops the work. The input itself, and one a shown item was
    made from, belong to the work whether or not their side can be told."""
    if scope is None:
        return []
    from engine.id_words import title_of

    view = store.read()
    carried = _folded(f"{packet.task.stable}\n{packet.task.request}")
    said = _folded(f"{packet.cleaned.text}\n{packet.note}")
    given = getattr(packet.knowledge, "given", None) or []
    learned = {(kind, i) for i in given for kind in _KNOWLEDGE_KINDS if view.get(kind, i) is not None}
    records = [(key, r) for key in dict.fromkeys([*shown, *learned]) if (r := view.get(*key)) is not None]
    origins = {request.get("source")}
    origins |= {r.data.get("source") for (kind, _), r in records if kind != "source" and not scope.hides_record(r)}
    found = []
    for key, stored in records:
        if (key[0] == "source" and key[1] in origins) or not scope.hides_record(stored):
            continue
        words = _folded(title_of(stored.data) or str(stored.data.get("term") or ""))[:40]
        shows = [bool(words) and _shows(text, key[1].casefold(), words) for text in (carried, said)]
        if key in learned or shows == [True, False]:
            found.append(key[1])
    return found


def fold_hits(store: Any, cfg: Any, kept: Mapping[str, Any] | None, hits: list[Any]) -> dict[str, Any]:
    """The provenance a request holds after a search round added `hits` (anything with `record_kind` and `id`): the
    sides and level of what they show joined to what was kept, a hit whose side can't be told setting `unknown` as it
    does in a packet. What a later round adds is part of what the request carries before its next call is admitted
    and before any act it makes copies the provenance."""
    view = store.read()
    sided = _has_sides(view, cfg)
    held = dict(kept or {})
    sides = set(held.get("sides") or [])
    levels = [held.get("level") or "open"]
    unknown = bool(held.get("unknown"))
    for hit in hits:
        stored = view.get(hit.record_kind, hit.id)
        if stored is None:
            continue
        levels.append(level_of_stored(store, cfg, hit.record_kind, stored))
        if hit.record_kind in _KNOWLEDGE_KINDS:
            tied = knowledge_sides(view, cfg, stored)
            sides |= tied or frozenset()
            unknown = unknown or (tied is not None and not tied and sided)
        elif hit.record_kind in _ITEM_KINDS:
            found = _sides_of_record(view, cfg, hit.record_kind, stored)
            sides |= found or frozenset()
            unknown = unknown or (not found and sided and hit.record_kind != "source")
    if unknown:
        levels.append("restricted")
    ordered = [s for s in sides_module.side_ids(view, cfg) if s in sides]
    return {**held, "sides": ordered, "level": _top(levels), "unknown": unknown}


def level_of(request: Mapping[str, Any] | None) -> str | None:
    """The level kept with a request's provenance, if it has one."""
    kept = (request or {}).get("provenance") or {}
    level = kept.get("level")
    return level if level in LEVELS else None


def sides_of_item(view: Any, cfg: Any, kind: str, record_id: str) -> frozenset[str] | None:
    """The sides a saved item (a message, a calendar entry, a to-do) is on, or None when none can be told or there is no
    such record."""
    stored = view.get(kind, record_id)
    return None if stored is None else _sides_of_record(view, cfg, kind, stored)


# ---- an item and the records it names: never across sides by similarity ----------------------------------------------


def item_sides(
    store: Any,
    cfg: Any,
    *,
    project: str | None = None,
    source: str | None = None,
    request: str | None = None,
) -> frozenset[str] | None:
    """The sides an item being made is on: those of its project, else its source, else its request. None when none can
    be told, or when the workspace has fewer than two sides (nothing is kept apart)."""
    view = store.read() if hasattr(store, "read") else store
    if not _has_sides(view, cfg):
        return None
    found = sides_of_data(view, cfg, {"project": project, "source": source})
    if found:
        return found
    stored = view.get("request", request) if request else None
    if stored is not None:
        placed, unknown = request_sides(_Reader(view), cfg, stored.data)
        if placed and not unknown:
            return placed
    return None


class _Reader:
    """A store-shaped wrapper for something that can only read, so `request_sides` takes a view or a transaction."""

    def __init__(self, view: Any):
        self._view = view

    def read(self) -> Any:
        return self._view


def elsewhere(mine: frozenset[str] | None, theirs: frozenset[str] | None) -> bool:
    """Whether a record is on a known side other than the item's own: both are known and share none."""
    return bool(mine) and bool(theirs) and not (mine & theirs)  # type: ignore[operator]


def own_items(view: Any, cfg: Any, mine: frozenset[str] | None) -> Any:
    """A test for the items (to-dos, questions) a check for a likeness may compare a new item with: those on the new
    item's sides, and, for an item on no side, only those on none. Nothing is compared across sides, so no other
    side's words reach the check or its message. With fewer than two sides every item is compared."""
    if not _has_sides(view, cfg):
        return lambda record: True

    side_of = project_sides(view, cfg)

    def keep(record: Any) -> bool:
        theirs = sides_of_data(view, cfg, record.data, side_of)
        return bool(theirs and mine and theirs & mine) if mine else not theirs

    return keep


def kept_to(view: Any, cfg: Any, mine: frozenset[str] | None, kind: str) -> Any:
    """A test for records of `kind` that stay candidates for an item on `mine`: a record on a known side other than the
    item's is not one. With no known side for the item, every record is."""
    if not mine or not _has_sides(view, cfg):
        return lambda record: True
    side_of = project_sides(view, cfg)
    return lambda record: not elsewhere(mine, _sides_of_record(view, cfg, kind, record, side_of))
