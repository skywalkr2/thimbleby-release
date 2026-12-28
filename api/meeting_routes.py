"""Prep and capture for calendar entries, and people memory (design 6.32, 7.14).

Reading writes nothing. Writing down what happened at an entry hands the person's words in like any note typed on a
record, so what comes out of them is read with evidence, reviewed and undone on its own. A prep note is one request of a
draft kind that goes the usual way (estimate, the person's go above the configured amount); nothing is sent."""

from __future__ import annotations

from dataclasses import asdict
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, HTTPException

from api.schemas import (
    DatedView,
    HandedOver,
    InvitationChangeView,
    KeptView,
    LeftOpenView,
    MeetingCaptured,
    MeetingCaptureIn,
    MeetingCaptureUndo,
    MeetingPrepView,
    OpenItemView,
    PersonMemoryView,
    PersonPrepView,
    PrepGuestView,
    PrepGuideView,
    PrepKnownView,
    PrepNoteAsk,
    PrepNoteView,
    ReachView,
    TouchView,
)
from api.scoped import read_scoped
from engine import invitation_history, meeting_prep, people_memory
from engine.config import Config
from engine.intake import IntakeError
from engine.names import People
from engine.route_words import refusal_words, said
from engine.storage import Store, StoreError
from engine.today import zone
from engine.worker import Events, Worker
from engine.workspace import Workspace


def build_meeting_router(ws: Workspace, cfg: Config, store: Store, events: Events, worker: Worker) -> APIRouter:
    r = APIRouter(prefix="/api", route_class=read_scoped(store))

    def items(found: list[people_memory.Item]) -> list[OpenItemView]:
        return [OpenItemView(**asdict(i)) for i in found]

    def touch(found: people_memory.Touch | None) -> TouchView | None:
        return TouchView(**asdict(found)) if found is not None else None

    @r.get("/meetings/{event_id}/prep")
    def get_prep(event_id: str, occurrence: str | None = None) -> MeetingPrepView:
        """The prep for a calendar entry, by rules: who is coming, what is open with each of them, the last time in
        touch and what the last entry with them left open."""
        found = meeting_prep.prep(store, cfg, event_id, worker.now(), occurrence=occurrence)
        if found is None:
            raise HTTPException(
                status_code=404, detail=said("routes.there_is_no_calendar_entry_eventid", event_id=event_id)
            )
        names = People(store, cfg)
        view = store.read()
        entry = view.get("event", event_id)
        changed = (
            invitation_history.changes_since(
                view,
                entry,
                zone(cfg),
                worker.now() - timedelta(days=cfg.steward.meetings.changes_days),
            )
            if entry is not None
            else None
        )
        return MeetingPrepView(
            event=found.event,
            title=found.title,
            start=found.start,
            end=found.end,
            where=found.where,
            untrusted=found.untrusted,
            over=found.over,
            captured_at=meeting_prep.captured_on(entry, found.occurrence, zone(cfg)) if entry is not None else None,
            changed_at=changed[0] if changed else None,
            changes=[InvitationChangeView(**invitation_history.describe(c)) for c in changed[1]] if changed else [],
            coming=[
                PrepGuestView(
                    person=g.person,
                    name=names.name(g.person) if g.person else g.name,
                    address=g.address,
                    response=g.response,
                )
                for g in found.coming
            ],
            people=[
                PersonPrepView(
                    person=p.person,
                    name=names.name(p.person),
                    asked_of=items(p.asked_of),
                    asked_by=items(p.asked_by),
                    promised_to=items(p.promised_to),
                    promised_by=items(p.promised_by),
                    more=p.more,
                    last_in_touch=touch(p.last_in_touch),
                    left_open=LeftOpenView(
                        event=p.left_open.event,
                        title=p.left_open.title,
                        on=p.left_open.on,
                        items=items(p.left_open.items),
                        untrusted=p.left_open.untrusted,
                    )
                    if p.left_open is not None
                    else None,
                )
                for p in found.people
            ],
            note=PrepNoteView(**asdict(meeting_prep.note_state(view, event_id, found.occurrence, zone(cfg)))),
            role=found.role,  # type: ignore[arg-type]
            occurrence=found.occurrence,
            since_last=items(found.since_last),
            guide=[PrepGuideView(key=g.key, items=items(g.items)) for g in found.guide],  # type: ignore[arg-type]
            no_agenda=found.no_agenda,
            known=PrepKnownView(**asdict(found.known)) if found.known is not None else None,
        )

    @r.post("/meetings/{event_id}/capture")
    def capture(event_id: str, body: MeetingCaptureIn) -> MeetingCaptured:
        """Write down what happened at a calendar entry, as the person's own words typed on it, or say there is nothing
        to note. The words are read like any note; either way the entry's line on Today goes."""
        try:
            done = meeting_prep.capture(
                ws, store, cfg, event_id, body.text, worker.now(), body.pasted, body.occurrence, brought=body.brought
            )
        except (StoreError, IntakeError) as err:
            raise HTTPException(
                status_code=404 if "no calendar entry" in str(err) else 409, detail=refusal_words(err)
            ) from None
        events.wrote()
        worker.poke()
        return MeetingCaptured(request=done.request, captured_at=done.captured_at)

    @r.post("/meetings/{event_id}/capture/undo")
    def undo_capture(event_id: str, body: MeetingCaptureUndo) -> MeetingCaptured:
        """Take back "nothing to note": the entry is asked about again. It names the moment the entry was marked, so
        a later capture is never undone from here."""
        try:
            meeting_prep.uncapture(store, event_id, body.captured_at)
        except StoreError as err:
            raise HTTPException(
                status_code=404 if "no calendar entry" in str(err) else 409, detail=refusal_words(err)
            ) from None
        events.wrote()
        return MeetingCaptured(request=None, captured_at=body.captured_at)

    @r.post("/meetings/{event_id}/prep-note")
    def ask_for_prep_note(event_id: str, body: PrepNoteAsk) -> HandedOver:
        """Ask the assistant to draft a prep note for a calendar entry. It is filed as a draft on the entry's page,
        estimated and held for the person's go like any draft."""
        try:
            was = meeting_prep.date_asked_about(store, cfg, event_id, worker.now(), body.occurrence)
            request = meeting_prep.ask_for_note(store, event_id, body.note, was, zone(cfg), worker.now())
        except StoreError as err:
            raise HTTPException(
                status_code=404 if "no calendar entry" in str(err) else 409, detail=refusal_words(err)
            ) from None
        events.wrote()
        worker.poke()
        return HandedOver(request=request)

    @r.get("/people/{person_id}/memory")
    def get_memory(person_id: str) -> PersonMemoryView:
        """What the records say about one person, by rules, each part with the words or the record it rests on."""
        found = people_memory.memory(store, cfg, person_id, worker.now())
        if found is None:
            raise HTTPException(status_code=404, detail=said("routes.there_is_no_person_personid", person_id=person_id))
        fields: dict[str, Any] = {
            "asked_of": items(found.asked_of),
            "asked_by": items(found.asked_by),
            "promised_to": items(found.promised_to),
            "promised_by": items(found.promised_by),
        }
        return PersonMemoryView(
            person=found.person,
            name=found.name,
            last_in_touch=touch(found.last_in_touch),
            reach=ReachView(**asdict(found.reach)),
            dates=[DatedView(**asdict(d)) for d in found.dates],
            matters=[KeptView(**asdict(k)) for k in found.matters],
            **fields,
        )

    return r
