"""What waits for the person on each screen that lists it, counted for the side menu and each screen's side tabs
(design 7.1, 7.8). Each count is a list of the side every waiting thing is on and the views its project is in, so a
screen's tab for one side counts the things on it and the things on no side, and a view's counts the things in it and
the things on no project, the same rule the screens' lists follow.

- What changed: finished work the person has not been shown yet.
- Follow-ups: what is ready to send.
- To-dos and questions: every open to-do and the questions put to the person (the screen's To-dos and Questions for
  you tabs); the questions the person sent wait on others and are not counted.
- Handled for you: what was handled since the person last opened that screen.
- People: who the assistant added by itself and the person has not looked at yet.

Counting changes nothing. The one write is `mark_looked`, when the person opens a screen that shows what was done: what
it showed counts as looked at (`review_batches.shown`), with nothing for the person to approve.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any, NamedTuple

from engine import change_rows, handled, message_copies, open_items, person_look, review_batches, sides
from engine.followups import sections
from engine.names import People
from engine.storage import Store, WriteContext
from engine.storage.store import id_number
from engine.today_queue import request_project
from engine.views import in_a_project, views_of_project
from engine.workspace import Workspace

#: The screens whose count is "new since the person last opened it".
LOOKED_SCREENS = ("handled", "changed")

_LOOK = WriteContext(actor="pm", trust="trusted", op="waiting.look")


class Thing(NamedTuple):
    """One thing waiting: the side it is on (none for none), the views its projects are in, and whether it is on no
    project at all (a view's count then takes it in, as its side's count does)."""

    side: str | None
    views: tuple[str, ...] = ()
    loose: bool = False
    #: For a handled item, the list it is on (the first of those holding new rows is where the screen opens).
    tab: str | None = None
    #: The other sides whose lists show it as well (a message two of the person's mailboxes hold).
    also: tuple[str, ...] = ()

    def under(self, side: str) -> bool:
        """Whether the list shows it under a side's tab."""
        return self.side is None or self.side == side or side in self.also


@dataclass
class Waiting:
    """For each screen, the side, views and project of each thing waiting on it."""

    changed: list[Thing] = field(default_factory=list)
    followups: list[Thing] = field(default_factory=list)
    open: list[Thing] = field(default_factory=list)
    handled: list[Thing] = field(default_factory=list)
    people: list[Thing] = field(default_factory=list)


def _moment(stamp: Any) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(stamp))
    except (TypeError, ValueError):
        return None
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def looked_at(view: Any, person: str | None, screen: str) -> datetime | None:
    """When the person last opened a screen, or None if they never have."""
    for record in view.list("screen_look"):
        if record.data.get("person") == person and record.data.get("screen") == screen:
            return _moment(record.data["at"])
    return None


def mark_looked(store: Store, cfg: Any, screen: str, now: datetime) -> None:
    """The person opened a screen: what came before now is no longer new there, and every finished change it showed
    counts as looked at. The mark only moves forward."""
    if screen not in LOOKED_SCREENS:
        raise ValueError(f"{screen} has no count of what is new")
    review_batches.shown(store)
    person = People(store, cfg).pm
    stamp = (now if now.tzinfo else now.replace(tzinfo=UTC)).astimezone(UTC)
    with store.transaction() as tx:
        current = next(
            (r for r in tx.list("screen_look") if r.data.get("person") == person and r.data.get("screen") == screen),
            None,
        )
        if current is None:
            tx.create("screen_look", {"person": person, "screen": screen, "at": stamp.isoformat()}, _LOOK)
            return
        before = _moment(current.data["at"])
        if before is None or stamp > before:
            tx.update("screen_look", current.id, {"at": stamp.isoformat()}, _LOOK, read_version=current.version)


def _thing(view: Any, cfg: Any, project: str | None) -> Thing:
    """A thing filed under one project (or none)."""
    return Thing(
        sides.side_of_project(view, cfg, project),
        tuple(views_of_project(view, project)),
        not in_a_project(view, cfg, project),
    )


def _new_changes(view: Any, cfg: Any, now: datetime) -> list[Thing]:
    """The side of each finished change the person has not been shown yet, as What changed lists them: the rows it
    leaves out (`change_rows.hidden`, the age window included) are not counted."""
    since = change_rows.window_start(cfg, now)
    found: list[Thing] = []
    # A change is new when its request was handed over, or it is done and its change is not marked reviewed
    # (`may_be_new`), so those are found by their state and by their change, not by reading every request
    # that has a change.
    reviewed = {
        changeset_id: marked for changeset_id, marked, _status in view.project("changeset", ("reviewed", "status"))
    }
    asked = {req.id: req for req in view.find("request", {"state": "review"}) if req.data.get("changeset")}
    asked.update(
        (req.id, req) for req in view.requests_of_changesets(c for c, marked in reviewed.items() if not marked)
    )
    mine = [
        req
        for req in sorted(asked.values(), key=lambda s: (id_number(s.id) or 0, s.id))
        if not req.data.get("dismissed")
        and req.data["state"] in ("review", "done")
        and req.data.get("changeset")
        and review_batches.may_be_new(req.data, reviewed.get(req.data["changeset"]))
    ]
    changes = view.get_many("changeset", {r.data["changeset"] for r in mine})
    for req in mine:
        d = req.data
        cs = changes.get(d["changeset"])
        if cs is None or not review_batches.is_new(d, cs.data):
            continue
        if change_rows.hidden(d, cs.data, cfg, since):
            continue
        source = view.get("source", d["source"]) if d.get("source") else None
        read = source.data if source is not None else None
        project = request_project(view, req, cs.data, read)
        project, also = message_copies.shown_on(view, cfg, read, project, cs.data)
        found.append(_thing(view, cfg, project)._replace(also=tuple(also)))
    return found


def _to_send(store: Store, cfg: Any, today: date) -> list[Thing]:
    """The side of each question and to-do ready to send to someone else, as Follow-ups counts them in To send."""
    found: list[Thing] = []
    for section in sections(store, cfg, today):
        if section.is_pm:
            continue
        found += [
            Thing(q["side"], tuple(q["views"]), not q["project_name"])
            for q in section.questions
            if q["status"] == "open"
        ]
        found += [Thing(a["side"], tuple(a["views"]), not a["project_name"]) for a in section.actions if a["to_send"]]
    return found


def _on_the_person(store: Store, cfg: Any, today: date) -> list[Thing]:
    """The side of every open to-do, whoever it waits on and whether or not it is on hold, and of every open question
    put to the person: the same rows the To-dos screen's counted tabs hold (To-dos and Questions for you), so the side
    menu's number and those tabs agree. A question the person sent waits on someone else: it is listed under Asked by
    you, which has no count, and is not counted here."""
    found: list[Thing] = []
    for a in open_items.open_actions(store, cfg, today, light=True):
        found.append(Thing(a.side, tuple(a.views), not a.project_name))
    for q in open_items.open_questions(store, cfg, today):
        if not q.yours:
            continue
        # The side is the one the screen's own row carries, so the count under a side's tab and its rows agree.
        found.append(Thing(q.side, tuple(q.views), not q.projects))
    return found


def _new_handled(ws: Workspace, store: Store, cfg: Any, now: datetime, since: datetime | None) -> list[Thing]:
    """The side of each handled item that came after `since` (all of them when the person never looked). A handled
    item came in from a source, so it is on no project."""
    found: list[Thing] = []
    for tab in handled.TABS:
        for row in handled.light_rows(store, cfg, tab, now):
            at = _moment(row.get("handled_at"))
            if since is None or at is None or at > since:
                found.append(Thing(row.get("side"), (), True, tab))
    return found


def count(ws: Workspace, store: Store, cfg: Any, today: date, now: datetime) -> Waiting:
    """What waits on each screen."""
    view = store.read()
    person = People(store, cfg).pm
    return Waiting(
        changed=_new_changes(view, cfg, now),
        followups=_to_send(store, cfg, today),
        open=_on_the_person(store, cfg, today),
        handled=_new_handled(ws, store, cfg, now, looked_at(view, person, "handled")),
        people=_new_people(view, cfg),
    )


def _new_people(view: Any, cfg: Any) -> list[Thing]:
    """The sides of each person the assistant added whom the person has not looked at yet."""
    new = [sides.person_sides(view, cfg, p.data) for p in view.shared_list("person") if person_look.is_new(p.data)]
    return [Thing(held[0] if held else None, also=tuple(held[1:])) for held in new]
