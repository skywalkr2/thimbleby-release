"""What's new (`engine.whats_new`): the highlights the person hasn't seen yet, every version's for Help, and that they
have been seen. A hosted install has none: whoever runs it updates it, not the person at the screen."""

from __future__ import annotations

from fastapi import APIRouter

from api.schemas import Ok, WhatsNewRelease, WhatsNewView
from engine import whats_new
from engine.worker import Events
from engine.workspace import Workspace


def build_whats_new_router(ws: Workspace, events: Events, cfg) -> APIRouter:
    r = APIRouter(prefix="/api/whats-new")

    @r.get("")
    def look() -> WhatsNewView:
        """The versions whose highlights the person hasn't seen, newest first, and every version that has some."""
        if cfg.server.mode == "hosted":
            return WhatsNewView(show=[], all=[])
        return WhatsNewView(
            show=[WhatsNewRelease(**x) for x in whats_new.unseen(ws)],
            all=[WhatsNewRelease(**x) for x in whats_new.releases()],
            page=whats_new.page(ws),
        )

    @r.post("/seen")
    def seen() -> Ok:
        """The person has seen what is new: the page doesn't open by itself again, and its line leaves Today."""
        whats_new.mark_seen(ws)
        events.changed("whats-new", "today")
        return Ok(ok="seen")

    return r
