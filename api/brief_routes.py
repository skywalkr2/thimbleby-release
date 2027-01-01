"""The morning brief, the evening wrap-up and the Monday briefing (design 6.32): the form that is due, the week's goals
and the message to whoever the person reports to.

Reading writes nothing. Confirming goals is the person's own change, answered with what it replaced so that sending that
back is Undo. Asking for the message queues one request that goes the usual way (estimate, the person's go above the
configured amount); copying it marks the draft as the person's. Nothing here sends anything."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query

from api.schemas import (
    BriefChoiceView,
    BriefClosedView,
    BriefCoverageView,
    BriefGoalsIn,
    BriefGoalsKept,
    BriefGoalsView,
    BriefLineView,
    BriefMessageAsk,
    BriefMessageFor,
    BriefMessageForSaved,
    BriefMessageView,
    BriefSectionView,
    BriefSourceCoverageView,
    BriefView,
    HandedOver,
    Ok,
    OwnerNameView,
    RecordRef,
)
from api.scoped import read_scoped
from engine import brief, brief_coverage, person_facts, safe_lists, sides, week_goals, week_plan
from engine.config import Config
from engine.names import People
from engine.route_words import refusal_words, said
from engine.storage import Store, StoreError
from engine.worker import Events, Worker
from engine.workspace import Workspace


def coverage_view(found: brief_coverage.Coverage) -> BriefCoverageView:
    return BriefCoverageView(
        **{k: v for k, v in vars(found).items() if k != "sources"},
        sources=[BriefSourceCoverageView(**vars(x)) for x in found.sources],
    )


def build_brief_router(ws: Workspace, cfg: Config, store: Store, events: Events, worker: Worker) -> APIRouter:
    r = APIRouter(prefix="/api", route_class=read_scoped(store))

    def line_view(line: brief.Line) -> BriefLineView:
        values: dict[str, Any] = {k: v for k, v in vars(line).items() if k not in ("link", "related")}
        return BriefLineView(
            **values,
            related=[line_view(x) for x in line.related],
            link=RecordRef(kind=line.link[0], id=line.link[1]) if line.link else None,
            side=sides.side_of_record(store.read(), cfg, *line.link) if line.link else None,
        )

    @r.get("/brief")
    def get_brief(form: Literal["morning", "evening", "monday"] | None = None, side: str | None = None) -> BriefView:
        """The form of the brief that is due now, or the one named. `form` is none before the morning time, and when the
        brief is turned off. With `side` (a side's id, or `unassigned`), the brief for that side alone: its lines,
        related evidence, Today's counts, coverage and readiness come from that side's records and sources."""
        with store.read_scope():
            if side is not None and side != sides.UNASSIGNED and side not in sides.side_ids(store.read(), cfg):
                raise HTTPException(status_code=422, detail=said("routes.not_a_side_of_workspace"))
            return safe_lists.build(store, safe_lists.BRIEF, lambda: _get_brief(form, side))

    def _get_brief(form: Literal["morning", "evening", "monday"] | None, side: str | None = None) -> BriefView:
        found = brief.build(ws, store, cfg, worker.now(), form, side=side)
        people = People(store, cfg)
        on_side = side if side in sides.side_ids(store.read(), cfg) else None
        goals = found.goals
        message = found.message
        return BriefView(
            form=found.form,  # type: ignore[arg-type]
            day=found.day,
            forms=found.forms,  # type: ignore[arg-type]
            sections=[
                BriefSectionView(key=s.key, lines=[line_view(x) for x in s.lines], more=s.more) for s in found.sections
            ],
            quiet=found.quiet,
            afternoon_from_hour=cfg.ui.afternoon_from_hour,
            evening_from=cfg.steward.brief.evening_from,
            on_today=found.on_today,
            next_meeting=line_view(found.next_meeting) if found.next_meeting is not None else None,
            coverage=coverage_view(found.coverage),
            prepared_at=found.prepared_at,  # type: ignore[arg-type]
            revision=found.revision,
            goals=BriefGoalsView(**{**vars(goals), "changed": {w: vars(c) for w, c in goals.changed.items()}})
            if goals is not None
            else None,
            message=BriefMessageView(
                state=message.state,  # type: ignore[arg-type]
                to=[OwnerNameView(person=p, name=people.name(p)) for p in message.to],
                choices=[
                    BriefChoiceView(
                        person=p,
                        name=people.name(p),
                        role=(person_facts.value(store.read().get("person", p).data, "role", on_side) or None),
                    )
                    for p in message.choices
                ],
                text=message.text,
                week=message.week,
                act=message.act,
                act_status=message.act_status,  # type: ignore[arg-type]
                why=message.why,
                sent_at=message.sent_at,  # type: ignore[arg-type]
                estimate_usd=message.estimate_usd,
                secret_left_out=message.secret_left_out or None,
                left_out_goals=message.unplaced_goals or None,
            )
            if message is not None
            else None,
        )

    @r.get("/brief/closed")
    def get_closed(todo: Annotated[list[str], Query(min_length=1, max_length=50)]) -> BriefClosedView:
        """Which of these to-dos are done or dropped by now: what a card that keeps the lines it drew marks as over."""
        return BriefClosedView(closed=brief.closed_among(store.read(), todo))  # type: ignore[arg-type]

    @r.post("/brief/seen")
    def brief_seen() -> Ok:
        """The brief was shown: the first showing on a day is kept, so the next brief covers everything since it, even
        when the app was shut for days. Showing it again the same day changes nothing."""
        brief.mark_brief_seen(store, cfg, worker.now())
        return Ok(ok="seen")

    @r.put("/brief/goals")
    def put_goals(body: BriefGoalsIn) -> BriefGoalsKept:
        """Confirm the goals for this week as the person's own, or take them back out with none. Sending the previous
        goals again is Undo. `seen` says which confirmed goals the person was looking at: when the week holds others by
        now (saved in another window), nothing is written and the answer is 409, "look again"."""
        try:
            kept = week_plan.cleaned(body.goals, cfg)
            previous = week_plan.set_goals(store, cfg, kept, worker.now(), seen=body.seen, of=body.week)
        except week_plan.GoalsError as err:
            raise HTTPException(status_code=422, detail=refusal_words(err)) from None
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.wrote()
        return BriefGoalsKept(previous=previous, goals=kept)

    @r.post("/brief/goals/offer")
    def offer_goals() -> HandedOver:
        """Ask the assistant to offer goals for this week, from what is due, promised and on the calendar and the goals
        the person kept before. Estimated first and held for the person's go above the configured amount."""
        try:
            request = week_goals.ask(store, cfg, worker.now())
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.wrote()
        worker.poke()
        return HandedOver(request=request)

    @r.post("/brief/weekly/dismiss")
    def dismiss_weekly() -> Ok:
        """Dismiss the offer of this week's briefing: the morning brief stops offering it for the week. Undo is
        POST /api/brief/weekly/undismiss."""
        week_plan.set_offer_dismissed(store, cfg, worker.now(), True)
        events.wrote()
        return Ok(ok="dismissed")

    @r.post("/brief/weekly/undismiss")
    def undismiss_weekly() -> Ok:
        """Take back the dismissal: the week's briefing is offered again."""
        week_plan.set_offer_dismissed(store, cfg, worker.now(), False)
        events.wrote()
        return Ok(ok="offered")

    @r.post("/brief/message")
    def ask_for_message(body: BriefMessageAsk) -> HandedOver:
        """Ask the assistant to draft this week's message to whoever the person reports to."""
        try:
            request = week_plan.ask_for_message(store, cfg, worker.now(), body.note)
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.wrote()
        worker.poke()
        return HandedOver(request=request)

    @r.post("/brief/message/for")
    def message_for(body: BriefMessageFor) -> BriefMessageForSaved:
        """Answer, once, who the Monday message is for: mark a person as someone the person reports to (an ordinary
        change with Undo), or say nobody, so the briefing stops asking. `nobody` false takes the last answer back."""
        changeset = None
        try:
            if body.person is not None:
                changeset = week_plan.set_report_to(store, cfg, body.person)
            else:
                week_plan.set_reports_to_nobody(store, cfg, worker.now(), bool(body.nobody))
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.wrote()
        return BriefMessageForSaved(changeset=changeset)

    @r.post("/brief/message/copied")
    def message_copied() -> Ok:
        """The person copied the message: the draft waiting for review is theirs as it is."""
        if not week_plan.copied(store, cfg, worker.now()):
            raise HTTPException(status_code=409, detail=said("routes.there_is_no_message_waiting_to_be"))
        events.wrote()
        return Ok(ok="copied")

    return r
