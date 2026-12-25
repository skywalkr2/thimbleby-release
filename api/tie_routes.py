"""Tying a to-do to the calendar entry proposed for it, confirming who is on an entry, and whether two entries are the
same appointment (design 6.32).

The rules only propose (`proposed_event`, `proposed_guests`); these are the person's answers. The guests' two are the
same shape: Yes records the proposed people as on the entry with Undo, Not them records that this set isn't the one. The
tie's two: Tie it is their own change with Undo (the
to-do's `due_event`, so its date follows the entry); Not this records that the pair isn't the one and changes nothing
else, and `POST /api/suggestions/not-now/{signal}/undo` takes it back."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from api.schemas import GuestsDone, NotNowDone, TieDone
from api.scoped import read_scoped
from engine import entry_guests, entry_same, entry_ties
from engine.config import Config
from engine.route_words import refusal_words, said
from engine.storage import Store, StoreError
from engine.worker import Events, Worker


def build_tie_router(cfg: Config, store: Store, events: Events, worker: Worker) -> APIRouter:
    r = APIRouter(prefix="/api", route_class=read_scoped(store))

    def guard(fn: Any) -> Any:
        try:
            return fn()
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None

    @r.post("/actions/{action_id}/tie")
    def tie(action_id: str) -> TieDone:
        """Tie the to-do to the calendar entry proposed for it, as the person's own change with Undo: its date is the
        entry's and follows it when the entry moves. Refused when no entry is proposed for it now."""
        if store.read().get("action", action_id) is None:
            raise HTTPException(
                status_code=404, detail=said("routes.action_actionid_doesnt_exist", action_id=action_id)
            )
        changeset = guard(lambda: entry_ties.tie(store, cfg, action_id))
        events.wrote()
        return TieDone(changeset=changeset)

    @r.post("/actions/{action_id}/not-this")
    def not_this(action_id: str) -> NotNowDone:
        """Say the entry proposed for the to-do isn't its one: it is not proposed again. Nothing else changes."""
        if store.read().get("action", action_id) is None:
            raise HTTPException(
                status_code=404, detail=said("routes.action_actionid_doesnt_exist", action_id=action_id)
            )
        signal = guard(lambda: entry_ties.decline(store, cfg, action_id, worker.now()))
        events.wrote()
        return NotNowDone(signal=signal)

    @r.post("/events/{event_id}/guests/confirm")
    def confirm_guests(event_id: str) -> GuestsDone:
        """Record the people proposed for the calendar entry from its title as on it, as the person's own change with
        Undo. Refused when nobody is proposed for it now."""
        if store.read().get("event", event_id) is None:
            raise HTTPException(status_code=404, detail=said("routes.event_eventid_doesnt_exist", event_id=event_id))
        changeset = guard(lambda: entry_guests.confirm(store, cfg, event_id))
        events.wrote()
        return GuestsDone(changeset=changeset)

    @r.post("/events/{event_id}/guests/not-them")
    def not_them(event_id: str) -> NotNowDone:
        """Say the people proposed for the entry aren't the ones on it: that set is not proposed again. Nothing else
        changes."""
        if store.read().get("event", event_id) is None:
            raise HTTPException(status_code=404, detail=said("routes.event_eventid_doesnt_exist", event_id=event_id))
        signal = guard(lambda: entry_guests.decline(store, cfg, event_id, worker.now()))
        events.wrote()
        return NotNowDone(signal=signal)

    @r.post("/events/{event_id}/same")
    def same(event_id: str) -> GuestsDone:
        """Say the entry made from an input is the same appointment as the calendar event it was asked about, as the
        person's own change with Undo: the two are one entry from then on. Refused when nothing is asked about it."""
        if store.read().get("event", event_id) is None:
            raise HTTPException(status_code=404, detail=said("routes.event_eventid_doesnt_exist", event_id=event_id))
        changeset = guard(lambda: entry_same.confirm(store, cfg, event_id, worker.now()))
        events.wrote()
        return GuestsDone(changeset=changeset)

    @r.post("/events/{event_id}/not-same")
    def not_same(event_id: str) -> NotNowDone:
        """Say the entry and the calendar event it was asked about are different: both stay and they may clash. Nothing
        else changes."""
        if store.read().get("event", event_id) is None:
            raise HTTPException(status_code=404, detail=said("routes.event_eventid_doesnt_exist", event_id=event_id))
        signal = guard(lambda: entry_same.decline(store, cfg, event_id, worker.now()))
        events.wrote()
        return NotNowDone(signal=signal)

    return r
