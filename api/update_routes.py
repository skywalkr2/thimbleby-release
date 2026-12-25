"""The rows on Today about the app's own version (`engine.update_offer`, `engine.app_update`): the offer of a newer one
(Update and restart, Later with Undo) and the note that an update finished. The install starts the update from the
installed app's window; a copy that isn't the installed app has no install."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import APIRouter, HTTPException

from api.schemas import Ok, UpdateLook
from engine import app_update, update_offer
from engine.route_words import said
from engine.sides import word
from engine.worker import Events
from engine.workspace import Workspace


def build_update_router(
    ws: Workspace, events: Events, cfg, on_update: Callable[[str], None] | None = None
) -> APIRouter:
    r = APIRouter(prefix="/api/update")

    def known(version: str) -> None:
        found = update_offer.offer_for(ws, cfg)
        if found is None or found.version != version:
            raise HTTPException(status_code=404, detail=said("routes.that_version_isnt_on_offer_any_more"))

    @r.get("/look")
    def look() -> UpdateLook:
        """How the last look for a newer version ended and when, and the version running."""
        ended = update_offer.looked(ws.private_dir)
        running = update_offer.current_version()
        if ended is None:
            return UpdateLook(running=running)
        return UpdateLook(running=running, at=ended.at, state=ended.state, version=ended.version, reason=ended.reason)

    @r.post("/{version}/later")
    def put_off(version: str) -> Ok:
        """Hide the offer of this version; a newer version is offered again. Undo is POST /{version}/later/undo."""
        known(version)
        update_offer.later(ws.private_dir, version)
        events.changed()
        return Ok(ok=version)

    @r.post("/{version}/later/undo")
    def put_off_undo(version: str) -> Ok:
        """Take Later back: the offer is on Today again."""
        update_offer.later(ws.private_dir, version, on=False)
        events.changed()
        return Ok(ok=version)

    @r.post("/{version}/install")
    def install(version: str) -> Ok:
        """Update to this version and restart: the app's window shows the steps and the app ends when the new version
        takes over. Answers at once; the steps run on their own thread. Only the installed app can update itself."""
        known(version)
        if on_update is None:
            raise HTTPException(status_code=400, detail=word(cfg, "desktop.update.reason.not_installed"))
        on_update(version)
        return Ok(ok=version)

    @r.post("/updated/seen")
    def seen() -> Ok:
        """The person has seen that the app was updated: its line leaves Today."""
        app_update.mark_seen(ws)
        events.changed()
        return Ok(ok="updated")

    return r
