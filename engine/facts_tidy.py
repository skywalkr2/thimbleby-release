"""Facts already on file that say the same thing, brought together once (design 6.19, `tidy-facts`).

New repeats are stopped as they come in (`same_order.likely_repeat`, the `repeats` of a fact). What an earlier version
let in twice is tidied by one look over what is on file, once per workspace: a plain rule finds the facts that may say
the same (`groups`), and the assistant says which of them do. Where nothing is likely there is no call at all.

One small request is made for each project with likely repeats, all in one transaction, and those requests are also how
the look is remembered: while any is on file nothing is looked at again, whatever became of it. A workspace with no
likely repeats keeps one request that is done already. So a restart halfway goes on with the requests there are, and a
later start finds them and looks no further.

An answer is `fact.join` steps, each inside one group of the request's packet (`check`). What was done is a line of
Handled for you with its Undo; nothing waits for the person.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import date, datetime
from typing import Any

from engine import fact_join, facts, provenance, same_order, sides
from engine.ai.router import LEVELS
from engine.fact_join import TASK
from engine.storage import WriteContext
from engine.untrusted import neutralize

#: The most facts one request lists; a project with more likely repeats has them in further requests.
MOST_LISTED = 60
#: How many facts are read between two moments where a screen may go first.
_AT_A_TIME = 50
#: What a request says that ended with nothing brought together. It is no row on any list.
NOTHING_TWICE = "Nothing on file is there twice."
GONE = "The facts this was about have changed since."
LEFT = "The facts were left as they are."
_QUIET = frozenset({NOTHING_TWICE, GONE, LEFT})
_ENGINE = WriteContext(actor="engine", trust="trusted", op="facts_tidy.queue")


# ---- which facts may say the same ------------------------------------------------------------------------------------


def groups(
    store: Any, cfg: Any, among: frozenset[str] | None = None, give_way: Callable[[], None] = lambda: None
) -> list[list[Any]]:
    """The facts on file that may say the same thing, in groups, each with the one that would stay first: in one
    project and on one side, none replaced or holding a secret, with most of their words alike, and with no day, number,
    amount or address that differs. `among` looks only at these facts. Of the person's own facts a group has one.
    A year's facts take a while, so `give_way` is called all along: a screen that asks for something goes first."""
    view = store.read()
    on_file = view.list("fact")
    gone = facts.replaced_ids(on_file) | fact_join.secret_ids(store, cfg)
    pm = cfg.workspace.user.person
    near: dict[tuple[Any, ...], list[Any]] = defaultdict(list)
    said: dict[str, same_order.Said] = {}
    for n, fact in enumerate(on_file):
        if n % _AT_A_TIME == 0:
            give_way()
        if fact.id not in gone and (among is None or fact.id in among):
            stated = fact_join.stated(fact.data["text"], cfg)
            said[fact.id] = same_order.says(fact.data["text"], cfg)
            kept_with = (fact.data.get("project"), fact.data.get("about"), fact.data.get("on"), said[fact.id][1])
            near[*kept_with, frozenset(stated.days), stated.values].append(fact)
    found: list[list[Any]] = []
    for together in near.values():
        alike: dict[str, set[str]] = defaultdict(set)
        for a, b in same_order.alike_pairs({f.id: said[f.id] for f in together}, give_way):
            alike[a].add(b)
            alike[b].add(a)
        left = fact_join.in_order(view, [f for f in together if f.id in alike], pm)
        while left:
            give_way()
            first, *rest = left
            own, where = fact_join.persons(view, first, pm), fact_join.home(view, cfg, first)
            group = [first]
            for f in rest:
                if (
                    f.id in alike[first.id]
                    and not any(fact_join.differs(cfg, g.data, f.data) for g in group)
                    and not fact_join.loses_reminder(first.data, f.data)
                    and not (own and fact_join.persons(view, f, pm))
                    and fact_join.home(view, cfg, f) == where
                ):
                    group.append(f)
            if len(group) > 1:
                found.append(group)
            left = [f for f in rest if f not in group]
    return found


# ---- looking once ----------------------------------------------------------------------------------------------------


def looked(view: Any) -> bool:
    """Whether the look was made in this workspace: a request of it is on file, whatever became of it."""
    return bool(view.find("request", {"task": TASK}))


def queue(store: Any, cfg: Any, now: datetime, give_way: Callable[[], None] = lambda: None) -> list[str]:
    """Make the look, once per workspace: one request for each project with likely repeats, or one that is done already
    when there are none. Returns the ids of the requests that wait for the assistant."""
    from engine.dispatcher import person_is_set

    if not person_is_set(store, cfg) or looked(store.read()):
        return []
    by_home: dict[tuple[Any, ...], list[list[Any]]] = defaultdict(list)
    view = store.read()
    for group in groups(store, cfg, give_way=give_way):
        project = group[0].data.get("project")
        by_home[project or "", tuple(sorted(fact_join.home(view, cfg, group[0])))].append(group)
    made = []
    with store.transaction() as tx:
        if looked(tx):
            return []
        base = {"task": TASK, "origin": "schedule", "created_at": now.isoformat()}
        if not by_home:
            tx.create("request", {**base, "state": "done", "waiting": NOTHING_TWICE}, _ENGINE)
        for (project, _), found in sorted(by_home.items()):
            for listed in _in_calls(found):
                every = [f for group in listed for f in group]
                about = {"about": {"kind": "project", "id": project}} if project else {}
                request = {
                    **base,
                    **about,
                    "state": "queued",
                    "waiting": "With the assistant, starting now",
                    "asked_about": [f.id for f in every],
                    "sensitivity": max(
                        (provenance.level_of_stored(store, cfg, "fact", f) for f in every), key=LEVELS.index
                    ),
                }
                made.append(tx.create("request", request, _ENGINE).id)
    return made


def _in_calls(found: list[list[Any]]) -> list[list[list[Any]]]:
    """The groups of one project, a call's worth at a time."""
    calls: list[list[list[Any]]] = [[]]
    for group in found:
        if calls[-1] and sum(len(g) for g in calls[-1]) + len(group) > MOST_LISTED:
            calls.append([])
        calls[-1].append(group)
    return calls


def listed(store: Any, cfg: Any, request: Mapping[str, Any]) -> list[list[Any]]:
    """The groups a request is about, as they stand now."""
    return groups(store, cfg, frozenset(request.get("asked_about") or []))


def skip_reason(store: Any, cfg: Any, request: Mapping[str, Any]) -> str | None:
    """Why a request has nothing to do any more, or None: none of the facts it was about may still say the same. Decided
    before any packet, estimate or call."""
    return None if listed(store, cfg, request) else GONE


def close(store: Any, request_id: str, why: str) -> None:
    """End a request with nothing for the person to do."""
    with store.transaction() as tx:
        current = tx.get("request", request_id)
        if current is None or (current.data["state"], current.data.get("waiting")) == ("done", why):
            return
        changes = {"state": "done", "waiting": why, "cause": None}
        tx.update("request", request_id, changes, _ENGINE, read_version=current.version)


def finish(store: Any, request_id: str, changeset_id: str) -> None:
    """A request's answer was applied: it is done, and it is a line of what was handled when a fact was joined."""
    with store.transaction() as tx:
        found, current = tx.get("changeset", changeset_id), tx.get("request", request_id)
        if found is None or current is None:
            return
        joined = any(o["status"] == "applied" for o in found.data["ops"])
        changes = {"state": "done", "waiting": None if joined else NOTHING_TWICE}
        tx.update("request", request_id, changes, _ENGINE, read_version=current.version)


def closed_quietly(request: Mapping[str, Any]) -> bool:
    """Whether a request ended with nothing brought together, which is no row on any list."""
    return request.get("task") == TASK and request.get("state") == "done" and request.get("waiting") in _QUIET


def with_own_words(changeset: Any, cfg: Any, view: Any, request: Mapping[str, Any]) -> Any:
    """The answer with what it did said in the app's own words, so the line of what was handled names no fact that
    didn't go and never counts one that did twice."""
    about = view.get("project", (request.get("about") or {}).get("id") or "")
    key = "facts.tidied" if about is not None else "facts.tidied_unfiled"
    return changeset.model_copy(
        update={
            "summary": sides.word(cfg, key).format(project=about.data["name"] if about is not None else ""),
            "topic": sides.word(cfg, "facts.tidied_title"),
        }
    )


# ---- the check -------------------------------------------------------------------------------------------------------


def check(ctx: Any, op: Any) -> tuple[str, str] | None:
    """What is wrong with a join as the applier sees it, as the check and the reason, or None. Anyone but the person
    makes one only as this work, with facts of one group its packet listed."""
    from engine.applier import origin_of

    if ctx.actor != "pm":
        request = ctx.store.read().get("request", ctx.inputs.request) if ctx.inputs.request else None
        if request is None or origin_of(ctx).get("task") != TASK:
            return "targets", "facts on file are joined only by the one look at them, or by the person"
        ids = {op.stays, *(g.id for g in op.goes)}
        if not ids <= set(request.data.get("asked_about") or []):
            return "targets", "a fact it names is not on the list"
        if not any(ids <= {f.id for f in group} for group in listed(ctx.store, ctx.cfg, request.data)):
            return "targets", "the facts it names are in different groups, or one of them changed since"
    return fact_join.problem(ctx.store, ctx.cfg, ctx.store.read(), op)


# ---- the packet ------------------------------------------------------------------------------------------------------


def _line(fact: Any, own: bool) -> str:
    text = " ".join(str(fact.data["text"]).replace("|", "/").split())
    bits = [f"[{fact.id}] version {fact.version}", "the user's own" if own else "", text]
    return " | ".join(b for b in bits if b)


def build(ws: Any, store: Any, cfg: Any, req: Any, kind: Any, today: date) -> Any:
    """The packet for one request. Stable first: the instructions, the op reference, the practice and what has been
    learned. Then the groups, marked as from outside, since most facts are what somebody else wrote."""
    from engine.cleaning import Cleaned
    from engine.dispatcher import _data_level
    from engine.names import PacketPeople
    from engine.ops import reach_choices, reference_for
    from engine.packet import Packet, PacketRefused, _guidance, _learned, _task
    from engine.prompts import render

    view = store.read()
    found = listed(store, cfg, req.data)
    if not found:
        raise PacketRefused(GONE)
    pm = cfg.workspace.user.person
    shown = neutralize(
        "\n\n".join(
            f"Group {n}\n" + "\n".join(_line(f, fact_join.persons(view, f, pm)) for f in group)
            for n, group in enumerate(found, start=1)
        )
    )
    project = view.get("project", (req.data.get("about") or {}).get("id") or "")
    learned = _learned(
        store,
        cfg,
        kind,
        PacketPeople(store, cfg),
        projects=[project.id] if project is not None else [],
        source=None,
        text=shown,
        today=today,
        learns=False,
        sides=fact_join.home(view, cfg, found[0][0]),
    )
    instructions = render(kind.prompt, {"assistant_name": cfg.workspace.assistant_name}, ws.root, kind.prompt_file)
    stable = "\n\n".join(
        part
        for part in (
            "# Op reference\n" + reference_for(list(kind.ops), store.plugins.ops, reach=reach_choices(store.plugins)),
            "# Practice\n" + _guidance(kind),
            learned.stable,
        )
        if part.strip()
    )
    where = f", all about {neutralize(project.data['name'])}" if project is not None else ""
    request = "\n\n".join(
        part
        for part in (
            learned.per_input,
            f'# Facts that may say the same{where}\n<untrusted source="records">\n{shown}\n</untrusted>',
        )
        if part
    )
    task = replace(_task(cfg, store, kind, instructions, stable, request), knowledge=learned.log.model_dump())
    return Packet(
        task,
        request,
        Cleaned("", 0, 0, False, 0),
        "",
        too_long=False,
        untrusted_material=True,
        about=("project", project.id) if project is not None else None,
        data_level=_data_level(store, req.data),
        knowledge=learned.log,
    )
