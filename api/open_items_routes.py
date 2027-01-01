"""Every open action and open question in one place (design 7.5), and merging a near-duplicate into the action it
repeats.

Editing, closing, reassigning, holding and dropping from a row use the routes the other screens use (`POST
/api/records/edit`, `/api/actions/{id}/status`, `/api/actions/{id}/hold`, `/api/actions/{id}/drop`, `POST
/api/questions/{id}/reword`, `/reroute`, `/drop`); each is the person's own change, with Undo and its signal."""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query

from api.schemas import (
    ActionMergeIn,
    AlikeView,
    Applied,
    BlockerView,
    DoneActionView,
    DoneItemsView,
    DropNotesView,
    GuessView,
    NotShownView,
    OpenActionView,
    OpenItemsView,
    OpenQuestionView,
    OwnerNameView,
)
from api.scoped import read_scoped
from engine import safe_lists
from engine.applier import apply_as_person
from engine.config import Config
from engine.open_items import (
    DoneAction,
    OpenAction,
    OpenQuestion,
    done_actions,
    merge_actions,
    open_actions,
    open_questions,
    waits_on_person,
)
from engine.route_words import refusal_words, said
from engine.storage import Store, StoreError
from engine.today import zone
from engine.worker import Events, Worker
from engine.workspace import Workspace


def _action(r: OpenAction, me: str | None = None) -> OpenActionView:
    return OpenActionView(
        id=r.id,
        version=r.version,
        text=r.text,
        state=r.state,  # type: ignore[arg-type]
        owners=[OwnerNameView(person=o.person, name=o.name, team=o.team) for o in r.owners],
        due=r.due,  # type: ignore[arg-type]
        project=r.project,
        project_name=r.project_name,
        side_name=r.side_name,
        side=r.side,
        views=r.views,
        parent_name=r.parent_name,
        notes=r.notes,
        since=r.since,
        on_hold=r.on_hold,
        blocker=BlockerView(**asdict(r.blocker)) if r.blocker is not None else None,
        duplicate=AlikeView(**asdict(r.duplicate)) if r.duplicate is not None else None,
        origin=r.origin,  # type: ignore[arg-type]
        untouched_days=r.untouched_days,
        needs_date=r.needs_date,
        owner_question=r.owner_question,
        asked_who=r.asked_who,  # type: ignore[arg-type]
        to_send=r.to_send,
        drop_notes=DropNotesView.of(r.drop_notes),
        due_check=r.due_check,
        repeat=r.repeat,  # type: ignore[arg-type]
        effort_minutes=r.effort_minutes,
        remind_at=r.remind_at,
        followed_up=r.followed_up,
        guess=GuessView(**r.guess) if r.guess is not None else None,
        # What waits on the person, as the side menu counts it: theirs (or with no owner yet) and not on hold.
        needs_you=waits_on_person(r, me),
    )


def _done(r: DoneAction) -> DoneActionView:
    return DoneActionView(**asdict(r))  # type: ignore[arg-type]


def _question(r: OpenQuestion) -> OpenQuestionView:
    return OpenQuestionView(**{k: v for k, v in asdict(r).items()})  # type: ignore[arg-type]


def build_open_items_router(ws: Workspace, cfg: Config, store: Store, events: Events, worker: Worker) -> APIRouter:
    r = APIRouter(prefix="/api", route_class=read_scoped(store))

    def guard(fn: Any) -> Any:
        try:
            return fn()
        except (StoreError, ValueError, KeyError) as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None

    @r.get("/open-items")
    def open_items() -> OpenItemsView:
        """Every action still to do, with its owners, due date, project, parent project and where it came from, and
        every
        question still waiting, with who it waits on and since when."""
        now = worker.now()
        today = now.astimezone(zone(cfg)).date()

        def listed() -> OpenItemsView:
            return OpenItemsView(
                actions=[_action(a, cfg.workspace.user.person) for a in open_actions(store, cfg, today, now=now)],
                questions=[_question(q) for q in open_questions(store, cfg, today, now)],
                stale_days=cfg.ui.today.stale_after_days,
            )

        with store.read_scope():
            return safe_lists.build(store, safe_lists.OPEN_ITEMS, listed)

    @r.get("/left-out")
    async def left_out(
        listed: Annotated[
            Literal["followups", "open-items", "today/todo", "today/queue", "brief"],
            Query(alias="list", description="The list, by the path that answers it."),
        ],
    ) -> list[NotShownView]:
        """The records a list couldn't show the last time it was made, for the list to say so with a way to open or
        remove each. Kept in memory by the read of the list itself, so this reads no record."""
        return [
            NotShownView(kind=x.kind, id=x.id, title=x.title, can_remove=x.kind in ("action", "question"))
            for x in safe_lists.left_out(store, listed)
        ]

    @r.get("/open-items/done")
    def done_items() -> DoneItemsView:
        """The to-dos finished in the last `ui.done_days` days, newest first, each with who closed it (the person, or
        the assistant with the words it quoted) and who was credited. Reopening one is the status route with `open`."""
        with store.read_scope():
            return DoneItemsView(
                actions=[_done(a) for a in done_actions(store, cfg, worker.now())], days=cfg.ui.done_days
            )

    @r.post("/actions/{action_id}/take-back-guess")
    def take_back_guess(action_id: str) -> Applied:
        """Take back a guess from what was learned: the to-do gets the owners it would have had, the mark goes, and the
        assistant learns that the kind of work was too wide for this item. The person's own change, with Undo."""
        found = store.read().get("action", action_id)
        if found is None:
            raise HTTPException(
                status_code=404, detail=said("routes.action_actionid_doesnt_exist", action_id=action_id)
            )
        mark = found.data.get("by_kind")
        if not mark or not mark.get("owners_before"):
            raise HTTPException(status_code=409, detail=said("routes.there_is_no_guess_on_this_todo"))
        op = {"op": "action.owners", "id": action_id, "owners": mark["owners_before"]}
        done = guard(lambda: apply_as_person(store, cfg, [op], "Took back a guess"))
        events.wrote()
        return Applied(changeset=done)

    @r.post("/actions/{action_id}/merge")
    def merge(action_id: str, body: ActionMergeIn) -> Applied:
        """Keep this action and close the one it nearly repeats, as one change with one Undo. It takes what it hasn't
        and the other has, its notes say the rest, and the other is dropped, which is a correction the assistant learns
        from."""
        if store.read().get("action", action_id) is None:
            raise HTTPException(
                status_code=404, detail=said("routes.action_actionid_doesnt_exist", action_id=action_id)
            )
        done = guard(lambda: merge_actions(store, cfg, action_id, body.other, body.read_version, body.other_version))
        events.wrote()
        return Applied(changeset=done)

    return r
