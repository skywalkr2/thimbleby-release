"""API routes for what waits on each screen (design 7.1, 7.8): the counts the side menu and each screen's side tabs
show, and marking a screen opened so what is new there is counted from then."""

from __future__ import annotations

from fastapi import APIRouter

from api.schemas import LookedAt, Ok, SideCount, ViewCount, WaitingCount, WaitingCounts
from api.scoped import read_scoped
from engine import handled, sides, waiting
from engine.config import Config
from engine.storage import Store
from engine.today import zone
from engine.views import view_records
from engine.worker import Events, Worker
from engine.workspace import Workspace


def first_tab(things: list[waiting.Thing]) -> str | None:
    """The first Handled list that holds one of these things, in the lists' order; none when none is on a list."""
    on = {t.tab for t in things}
    return next((tab for tab in handled.TABS if tab in on), None)


def tab_counts(things: list[waiting.Thing]) -> dict[str, int]:
    """How many of these things are on each Handled list, in the lists' order; a list with none is left out."""
    return {tab: n for tab in handled.TABS if (n := sum(1 for t in things if t.tab == tab))}


def counted(
    found: list[waiting.Thing], held: list[str], held_views: list[tuple[str, str]] | None = None
) -> WaitingCount:
    """The total, and for each side its own things plus those on no side (they show under every side), and the things
    from a connection that serves no side counted once, as not assigned. For each view (its id and its side): the
    things in it, those on no project at all in its side, and those on no side."""
    # What came from a connection that serves no side is counted once, as not assigned, never under every side.
    held = [*held, sides.UNASSIGNED] if held and any(t.side == sides.UNASSIGNED for t in found) else held
    return WaitingCount(
        total=len(found),
        tab=first_tab(found),
        tabs=tab_counts(found),
        sides=[
            SideCount(
                side=side,
                count=sum(1 for t in found if t.under(side)),
                tab=first_tab([t for t in found if t.under(side)]),
                tabs=tab_counts([t for t in found if t.under(side)]),
            )
            for side in held
        ],
        views=[
            ViewCount(
                view=view_id,
                count=sum(1 for t in found if t.side is None or view_id in t.views or (t.loose and t.side == side)),
                tab=first_tab(
                    [t for t in found if t.side is None or view_id in t.views or (t.loose and t.side == side)]
                ),
                tabs=tab_counts(
                    [t for t in found if t.side is None or view_id in t.views or (t.loose and t.side == side)]
                ),
            )
            for view_id, side in held_views or []
        ],
    )


def build_waiting_router(ws: Workspace, cfg: Config, store: Store, events: Events, worker: Worker) -> APIRouter:
    r = APIRouter(prefix="/api", route_class=read_scoped(store))

    @r.get("/waiting")
    def counts() -> WaitingCounts:
        """How many things wait on each screen that lists them: What changed (finished work not shown yet),
        Follow-ups (ready to send), To-dos and questions (waiting on the person), Handled for you (handled since the
        person last opened it) and People (added by the assistant, not looked at yet). Each carries a count for every
        side, which includes what is on no side."""
        now = worker.now()
        found = waiting.count(ws, store, cfg, now.astimezone(zone(cfg)).date(), now)
        held = sides.side_ids(store.read(), cfg) if sides.side_list(store.read(), cfg) else []
        mine = [(v.id, v.data["side"]) for v in view_records(store.read())] if held else []
        return WaitingCounts(
            changed=counted(found.changed, held, mine),
            followups=counted(found.followups, held, mine),
            open=counted(found.open, held, mine),
            handled=counted(found.handled, held, mine),
            people=counted(found.people, held, mine),
        )

    @r.post("/waiting/looked")
    def looked(body: LookedAt) -> Ok:
        """The person opened a screen that shows what was done: what came before now stops counting as new there, and
        every finished change counts as looked at."""
        waiting.mark_looked(store, cfg, body.screen, worker.now())
        events.wrote()
        return Ok(ok=body.screen)

    return r
