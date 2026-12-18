"""What waits for the person on each screen that lists it, counted for the side menu and each screen's side tabs
(design 7.1, 7.8). Each count is a list of the side every waiting thing is on and the views its project is in, so a
screen's tab for one side counts the things on it and the things on no side, and a view's counts the things in it and
the things on no project, the same rule the screens' lists follow.

- What changed: finished work the person has not yet checked.
- Follow-ups: what is ready to send.
- To-dos and questions: what waits on the person themselves: their own to-dos (and any with no owner yet) and the
  questions put to them.
- Handled for you: what was handled since the person last opened that screen.

Counting changes nothing. The one write is `mark_looked`, when the person opens a screen whose count is "new since".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any, NamedTuple

from engine import change_rows, handled, open_items, review_batches, sides
from engine.followups import sections
from engine.names import People
from engine.storage import Store, WriteContext
from engine.storage.store import id_number
from engine.today_queue import request_project
from engine.views import in_a_project, views_of_project
from engine.workspace import Workspace

#: The screens whose count is "new since the person last opened it".
LOOKED_SCREENS = ("handled",)

_LOOK = WriteContext(actor="pm", trust="trusted", op="waiting.look")


class Thing(NamedTuple):
    """One thing waiting: the side it is on (none for none), the views its projects are in, and whether it is on no
    project at all (a view's count then takes it in, as its side's count does)."""

    side: str | None
    views: tuple[str, ...] = ()
    loose: bool = False
    #: For a handled item, the list it is on (the first of those holding new rows is where the screen opens).
    tab: str | None = None


@dataclass
class Waiting:
    """For each screen, the side, views and project of each thing waiting on it."""

    changed: list[Thing] = field(default_factory=list)
    followups: list[Thing] = field(default_factory=list)
    open: list[Thing] = field(default_factory=list)
    handled: list[Thing] = field(default_factory=list)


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
    """The person opened a screen: what came before now is no longer new there. The mark only moves forward."""
    if screen not in LOOKED_SCREENS:
        raise ValueError(f"{screen} has no count of what is new")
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


def _unchecked(view: Any, cfg: Any, now: datetime) -> list[Thing]:
    """The side of each finished change the person has not yet checked, as What changed lists them: the rows it leaves
    out (`change_rows.hidden`, the age window included) are not counted."""
    since = change_rows.window_start(cfg, now)
    found: list[Thing] = []
    # A request waits for a look when it was handed to review, or it is done and its change is not marked reviewed
    # (`may_wait_for_looks_good`), so those are found by their state and by their change, not by reading every request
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
        and review_batches.may_wait_for_looks_good(req.data, reviewed.get(req.data["changeset"]))
    ]
    changes = view.get_many("changeset", {r.data["changeset"] for r in mine})
    for req in mine:
        d = req.data
        cs = changes.get(d["changeset"])
        if cs is None or not review_batches.waits_for_looks_good(d, cs.data):
            continue
        if change_rows.hidden(d, cs.data, cfg, since):
            continue
        found.append(_thing(view, cfg, request_project(view, req, cs.data)))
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
    """The side of each to-do that waits on the person (theirs, or with no owner yet, and not on hold) and of each
    question put to them."""
    me = cfg.workspace.user.person
    found: list[Thing] = []
    for a in open_items.open_actions(store, cfg, today, light=True):
        if open_items.waits_on_person(a, me or None):
            found.append(Thing(a.side, tuple(a.views), not a.project_name))
    for q in open_items.open_questions(store, cfg, today):
        if q.state == "yours":
            # The side is the one the screen's own row carries, so the count under a side's tab and its rows agree.
            found.append(Thing(q.side, tuple(q.views), not q.projects))
    return found


def _new_handled(ws: Workspace, store: Store, cfg: Any, now: datetime, since: datetime | None) -> list[Thing]:
    """The side of each handled item that came after `since` (all of them when the person never looked). A handled
    item came in from a source, so it is on no project."""
    found: list[Thing] = []
    for tab in handled.TABS:
        for row in handled.rows(ws, store, cfg, tab, now):
            at = _moment(row.get("handled_at"))
            if since is None or at is None or at > since:
                found.append(Thing(row.get("side"), (), True, tab))
    return found


def count(ws: Workspace, store: Store, cfg: Any, today: date, now: datetime) -> Waiting:
    """What waits on each screen."""
    view = store.read()
    person = People(store, cfg).pm
    return Waiting(
        changed=_unchecked(view, cfg, now),
        followups=_to_send(store, cfg, today),
        open=_on_the_person(store, cfg, today),
        handled=_new_handled(ws, store, cfg, now, looked_at(view, person, "handled")),
    )
