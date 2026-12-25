"""A meeting added in a short form (design 7.7): `POST /api/calendar/meetings` takes what, the day, the time, an end and
a side, and makes the person's own calendar entry, or says it merged the meeting into one already there. Undo is the
usual changeset undo."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, HTTPException

from api.schemas import (
    EventCancelIn,
    EventChanged,
    EventDropIn,
    EventEditIn,
    EventMoveIn,
    EventNewDateIn,
    MeetingAdded,
    MeetingIn,
)
from api.scoped import read_scoped
from engine import add_meeting, called_off, own_repeats
from engine.applier import apply_as_person
from engine.config import Config
from engine.entry_state import on_connected_calendar
from engine.meeting_dates import same_date
from engine.records import canonical_time
from engine.route_words import refusal_words, said
from engine.storage import Store, StoreError
from engine.today import zone
from engine.worker import Events, Worker
from engine.workspace import Workspace


def build_calendar_router(ws: Workspace, cfg: Config, store: Store, events: Events, worker: Worker) -> APIRouter:
    r = APIRouter(prefix="/api", route_class=read_scoped(store))

    @r.post("/calendar/meetings")
    def add(body: MeetingIn) -> MeetingAdded:
        """Add a meeting, or merge it into the one that is already on the calendar. The person's own act, with Undo."""
        try:
            added = add_meeting.add_meeting(
                store,
                cfg,
                body.what,
                body.day,
                body.time,
                body.until,
                body.side,
                where=body.where,
                repeat=body.repeat,
                repeat_until=body.repeat_until,
                role=body.role,
            )
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        if not added.merged:
            events.wrote()
            worker.poke()
        return MeetingAdded(**vars(added))  # type: ignore[arg-type]

    def own_entry(event_id: str) -> object:
        """The calendar entry the app keeps itself, one read from a message among them; one a connected calendar holds
        is changed through its account's acts, never here."""
        found = store.read().get("event", event_id)
        if found is None:
            raise HTTPException(status_code=404, detail=said("routes.there_is_no_such_calendar_entry"))
        if on_connected_calendar(found.data):
            raise HTTPException(status_code=409, detail=said("routes.that_entry_is_on_a_connected_calendar"))
        return found

    def moment(text: str) -> datetime:
        try:
            return datetime.fromisoformat(text)
        except ValueError:
            raise HTTPException(status_code=409, detail=said("routes.that_isnt_a_time")) from None

    def applied(ops: list[dict], summary: str, note: str) -> EventChanged:
        try:
            cs_id = apply_as_person(store, cfg, ops, summary, note=note)
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.wrote()
        worker.poke()
        return EventChanged(changeset=cs_id)

    def one_date(event_id: str, found: object, occurrence: str, change: dict, note: str) -> EventChanged:
        """Move or call off one date of an entry that repeats, with Undo: an exception on the entry for the date its
        rule had at `occurrence`, which replaces one already there for that date. The other dates stay as they are."""
        data = found.data  # type: ignore[attr-defined]
        if not data.get("repeat"):
            raise HTTPException(status_code=409, detail=said("routes.that_entry_doesnt_repeat"))
        try:
            was = canonical_time(occurrence)
        except ValueError:
            raise HTTPException(status_code=409, detail=said("routes.that_isnt_a_date_of_the_entry")) from None
        kept = [e for e in data.get("exceptions") or [] if not same_date(e["was"], was, zone(cfg))]
        exception = {
            "was": was,
            "start": change.get("start"),
            "end": change.get("end"),
            "cancelled": bool(change.get("cancelled")),
        }
        op = {
            "op": "record.edit",
            "record": {"kind": "event", "id": event_id},
            "fields": {"exceptions": [*kept, exception]},
            "read_version": found.version,  # type: ignore[attr-defined]
        }
        return applied([op], "Changed one date of a calendar entry", note)

    @r.post("/events/{event_id}/move")
    def move(event_id: str, body: EventMoveIn) -> EventChanged:
        """Move the person's own entry to another time, with Undo. Entries from a connected calendar are moved
        through an act the person approves, not here."""
        found = own_entry(event_id)
        if found.version != body.read_version:  # type: ignore[attr-defined]
            return EventChanged(refused="changed")
        start = moment(body.start)
        if body.end is not None and moment(body.end) <= start:
            raise HTTPException(status_code=409, detail=said("routes.it_has_to_end_after_it_starts"))
        note = f"Moved to {body.start}" + (f" until {body.end}" if body.end else "")
        if body.occurrence is not None:
            return one_date(event_id, found, body.occurrence, {"start": body.start, "end": body.end}, note)
        op = {"op": "event.set", "id": event_id, "start": body.start, "evidence": {"quote": note}}
        end = moment(body.end) if body.end is not None else None
        if body.opened is not None and found.data.get("repeat"):  # type: ignore[attr-defined]
            begins, op["moves"] = own_repeats.moved_start(found.data, body.opened, start, zone(cfg), worker.now())  # type: ignore[attr-defined]
            end = end + (begins - start) if end is not None else None
            op["start"], op["moves_earlier"] = begins.isoformat(), begins != start
        if end is not None:
            op["end"] = end.isoformat() if body.opened is not None else body.end
        return applied([op], "Moved a calendar entry", note)

    @r.post("/events/{event_id}/cancel")
    def cancel(event_id: str, body: EventCancelIn) -> EventChanged:
        """Remove the person's own entry, with Undo bringing it back. Refused in a kind when it changed since it was
        read or another record still refers to it."""
        found = own_entry(event_id)
        if found.version != body.read_version:  # type: ignore[attr-defined]
            return EventChanged(refused="changed")
        if body.occurrence is not None:
            return one_date(event_id, found, body.occurrence, {"cancelled": True}, "Called off this date")
        if store.plugins._referrers(store.read())("event", event_id):
            return EventChanged(refused="referred_to")
        op = {"op": "record.delete", "record": {"kind": "event", "id": event_id}, "read_version": body.read_version}
        return applied([op], "Cancelled a calendar entry", "Cancelled by you")

    def held(fn, *args) -> EventChanged:
        """A change to a called-off entry or to the to-dos held for it (design 6.33): the person's own, with Undo."""
        try:
            cs_id = fn(store, cfg, *args)
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.wrote()
        worker.poke()
        return EventChanged(changeset=cs_id)

    @r.post("/events/{event_id}/edit")
    def edit(event_id: str, body: EventEditIn) -> EventChanged:
        """Change the place, the repeat or the role of the person's own entry, with Undo."""
        found = own_entry(event_id)
        if found.version != body.read_version:  # type: ignore[attr-defined]
            return EventChanged(refused="changed")
        try:
            cs_id = add_meeting.edit_entry(
                store, cfg, event_id, body.read_version, body.where, body.repeat, body.repeat_until, body.role
            )
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        if cs_id is not None:
            events.wrote()
            worker.poke()
        return EventChanged(changeset=cs_id)

    @r.post("/events/{event_id}/call-off")
    def call_off_entry(event_id: str) -> EventChanged:
        """Call off the person's own entry: it is held, not removed, and the to-dos tied to it are held with it."""
        own_entry(event_id)
        return held(called_off.call_off, event_id)

    @r.post("/events/{event_id}/new-date")
    def new_date(event_id: str, body: EventNewDateIn) -> EventChanged:
        """Give a called-off entry of the app's own a new time; its to-dos come back with the new day."""
        own_entry(event_id)
        start = moment(body.start)
        if body.end is not None and moment(body.end) <= start:
            raise HTTPException(status_code=409, detail=said("routes.it_has_to_end_after_it_starts"))
        return held(called_off.new_date, event_id, body.start, body.end)

    @r.post("/events/{event_id}/drop")
    def drop(event_id: str, body: EventDropIn) -> EventChanged:
        """Drop a called-off entry with a reason: closed, never done or missed; its held to-dos are asked about."""
        if store.read().get("event", event_id) is None:
            raise HTTPException(status_code=404, detail=said("routes.there_is_no_such_calendar_entry"))
        return held(called_off.drop, event_id, body.reason)

    @r.post("/events/{event_id}/keep-todos")
    def keep_todos(event_id: str) -> EventChanged:
        """Keep the to-dos held for a dropped entry: they come off hold and lose its date."""
        return held(called_off.keep_todos, event_id)

    @r.post("/events/{event_id}/drop-todos")
    def drop_todos(event_id: str) -> EventChanged:
        """Drop the to-dos held for a dropped entry, with the entry's reason."""
        return held(called_off.drop_todos, event_id)

    return r
