"""The day's capacity and the attention rules (design 6.32): the proposal of what to move out of today, and "Not now"
on a suggestion line.

The proposal is read only; moving a to-do is the person's own change of its date (POST /api/records/edit), with Undo.
"Not now" records a signal and holds the suggestion back until something about it changes. A choice on a pattern or
stale line acts at once with Undo and records its own signal."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException

from api.schemas import (
    CapacityMoveView,
    CapacityView,
    ChooseDone,
    ChooseIn,
    DateReminderIn,
    NotNowDone,
    NotNowIn,
    Ok,
    QuietFollowUpView,
    SnoozeDone,
    SnoozeIn,
)
from api.scoped import read_scoped
from engine import dated_facts, day_capacity, line_ways, patterns, quiet_follow_up, suggestions, todo_now
from engine.config import Config
from engine.names import People
from engine.route_words import refusal_words, said
from engine.storage import Store, StoreError
from engine.today import local_day, zone
from engine.today_queue import queue_split
from engine.worker import Events, Worker
from engine.workspace import Workspace


def build_day_router(ws: Workspace, cfg: Config, store: Store, events: Events, worker: Worker) -> APIRouter:
    r = APIRouter(prefix="/api", route_class=read_scoped(store))

    @r.get("/capacity")
    def capacity() -> CapacityView:
        """Whether the free time left today holds the to-dos due today or late, and what is proposed to move when it
        doesn't. Nothing is moved or scheduled."""
        held = day_capacity.check(store, cfg, worker.now())
        if held is None:
            return CapacityView(fits=True)
        return CapacityView(
            fits=False,
            free_minutes=held.free_minutes,
            needed_minutes=held.needed_minutes,
            over_minutes=held.over_minutes,
            still_over=held.still_over,
            next_day=held.next_day,
            moves=[
                CapacityMoveView(**vars(m))
                for m in held.moves  # type: ignore[arg-type]
            ],
        )

    @r.post("/suggestions/not-now")
    def not_now(body: NotNowIn) -> NotNowDone:
        """Put a suggestion line off until something about it changes, or a line that waits off Today until it comes
        back by itself (`engine.line_ways`). It records a signal and changes nothing else."""
        now = worker.now()
        split = queue_split(ws, store, cfg, now, handover=worker.handover_state(), stuck=worker.stuck_since_text())
        lines = [*split.shown, *split.digest]
        inside = [part for x in lines if x.kind == todo_now.KIND for part in x.parts]  # the to-dos one line holds
        line = next((x for x in [*lines, *inside] if x.key == body.key), None)
        # The backup line can be put off only as the nudge to pick a folder or the one ask to lock: a failed or old
        # copy can't be.
        asked = line is not None and line.kind == "backup" and line.state in ("unset", "unlocked")
        nudge = line is not None and line.kind == "backup" and line.state == "unset"
        known = (*suggestions.KINDS, *suggestions.QUESTIONS, "clash", *line_ways.LATER, line_ways.DATED)
        if line is None or (line.kind not in known and not asked):
            raise HTTPException(status_code=404, detail=said("routes.that_suggestion_isnt_on_today_now"))
        today = now.astimezone(zone(cfg)).date()
        day = None
        if line.kind == line_ways.DATED:
            if body.until is None or body.until.isoformat() not in {x["on"] for x in line.snooze_days}:
                raise HTTPException(status_code=422, detail=said("routes.that_isnt_one_of_the_days_the"))
            day = body.until
        elif line.kind in suggestions.QUESTIONS:
            day = today + timedelta(days=cfg.steward.attention.question_again_days)
        elif line.kind in line_ways.LATER:
            day = line_ways.back_on(cfg, line, today)
        if day is not None:
            made = suggestions.snooze(store, cfg, line.key, line.facts, day, now, line_ways.holds(line))
            events.wrote()
            return NotNowDone(signal=made, until=datetime.combine(day, time(), zone(cfg)).isoformat())
        made = suggestions.put_off(store, cfg, line, now)
        events.wrote()
        back = now + timedelta(days=cfg.storage.backups.nudge_again_days) if nudge else None
        return NotNowDone(signal=made, until=back.isoformat() if back else None)

    @r.post("/suggestions/not-now/{signal_id}/undo")
    def not_now_undo(signal_id: str) -> Ok:
        """Undo "Not now": the suggestion shows again at once."""
        if not suggestions.take_back(store, signal_id):
            raise HTTPException(status_code=404, detail=said("routes.there_is_no_not_now_to_take"))
        events.wrote()
        return Ok(ok=signal_id)

    @r.post("/date-reminders/put-away")
    def put_away(body: DateReminderIn) -> NotNowDone:
        """A renewal, expiry, warranty end, bill or deadline on Today that is done, or that the person doesn't need:
        its line goes at once and nothing tells of it again; the fact stays on record. Undo is
        POST /api/suggestions/not-now/{signal}/undo."""
        now = worker.now()
        split = queue_split(ws, store, cfg, now, handover=worker.handover_state(), stuck=worker.stuck_since_text())
        line = next((x for x in split.shown if x.key == body.key and x.kind == line_ways.DATED), None)
        if line is None:
            raise HTTPException(status_code=404, detail=said("routes.that_suggestion_isnt_on_today_now"))
        made = dated_facts.put_fact_away(store, cfg, line.facts, body.how, now)
        events.wrote()
        return NotNowDone(signal=made)

    @r.post("/suggestions/choose")
    def choose(body: ChooseIn) -> ChooseDone:
        """Do one of the choices a suggestion line offers, at once, and record it as a signal. A choice that changes a
        to-do is the person's own change with Undo; one that only says leave it, keep or snooze changes nothing."""
        now = worker.now()
        split = queue_split(ws, store, cfg, now, handover=worker.handover_state(), stuck=worker.stuck_since_text())
        line = next((x for x in [*split.shown, *split.digest] if x.key == body.key), None)
        if line is None or not line.choices:
            raise HTTPException(status_code=404, detail=said("routes.that_suggestion_isnt_on_today_now"))
        words = patterns.Words(reason=body.reason, waiting=body.waiting, weekly=body.weekly)
        try:
            done = patterns.choose(store, cfg, line, body.choice, words, now, suggestions.change_key(line))
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.changed()
        return ChooseDone(signal=done.signal, changeset=done.changeset)

    @r.post("/suggestions/choose/{signal_id}/undo")
    def choose_undo(signal_id: str) -> Ok:
        """Take a choice back: what it changed goes back and a suggestion it kept away shows again."""
        try:
            taken = patterns.undo(store, signal_id)
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        if not taken:
            raise HTTPException(status_code=404, detail=said("routes.there_is_no_choice_to_take_back"))
        events.changed()
        return Ok(ok=signal_id)

    def quiet_line(action_id: str, now: Any) -> Any:
        split = queue_split(ws, store, cfg, now, handover=worker.handover_state(), stuck=worker.stuck_since_text())
        key = f"quiet_promise:{action_id}"
        line = next((x for x in split.shown if x.key == key), None)
        if line is None:
            raise HTTPException(status_code=404, detail=said("routes.that_promise_isnt_on_today_as_gone"))
        return line

    @r.post("/quiet-promises/{action_id}/snooze")
    def snooze(action_id: str, body: SnoozeIn) -> SnoozeDone:
        """Put the line about a promise gone quiet off until a day it offers. It records a signal and changes nothing
        else; taking the signal back makes the line show again."""
        now = worker.now()
        line = quiet_line(action_id, now)
        if body.until.isoformat() not in {x["on"] for x in line.snooze_days}:
            raise HTTPException(status_code=422, detail=said("routes.that_isnt_one_of_the_days_the"))
        made = suggestions.snooze(store, cfg, line.key, line.actions, body.until, now)
        events.wrote()
        return SnoozeDone(signal=made, until=body.until)

    @r.get("/quiet-promises/{action_id}/follow-up")
    def quiet_follow_up_message(action_id: str) -> QuietFollowUpView:
        """The follow-up written for whoever owes the person a promise that has gone quiet, for the person to draft as
        an act. Nothing is sent. A promise the person made themselves has none."""
        now = worker.now()
        quiet_line(action_id, now)
        found = quiet_follow_up.draft(store, cfg, action_id, local_day(now, zone(cfg)))
        if found is None:
            raise HTTPException(status_code=409, detail=said("routes.only_a_promise_someone_owes_you_has"))
        return QuietFollowUpView(
            person=found.person,
            person_name=People(store, cfg).name(found.person),
            parts={"subject": found.subject, "body": found.body},
            secret_left_out=found.secret_left_out or None,
        )

    return r
