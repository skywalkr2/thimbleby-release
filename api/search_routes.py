"""The header search (design 7.12): people, projects and open to-dos matching what was typed; and the user guide it
also finds sections of. Free: no AI call."""

from __future__ import annotations

from fastapi import APIRouter

from api.schemas import GuideSection, GuideView, SearchHit, SearchResults
from api.scoped import read_scoped
from engine.config import Config
from engine.header_search import search_with_totals
from engine.help import guide_sections, readable_text, section_id
from engine.storage import Store
from engine.today import zone
from engine.worker import Worker


def build_search_router(cfg: Config, store: Store, worker: Worker) -> APIRouter:
    r = APIRouter(prefix="/api", route_class=read_scoped(store))

    @r.get("/search")
    def find(q: str = "", all: str = "") -> SearchResults:
        """What matches the typed words, up to a few of each kind (every match of the kinds named in `all`), and how
        many of each kind matched; nothing for empty words."""
        today = worker.now().astimezone(zone(cfg)).date()
        hits, totals = search_with_totals(store, cfg, q[:200], today, show_all=frozenset(all.split(",")))
        return SearchResults(
            results=[SearchHit(kind=h.kind, id=h.id, title=h.title, detail=h.detail) for h in hits],  # type: ignore[arg-type]
            totals=totals,
        )

    return r


def build_guide_router() -> APIRouter:
    r = APIRouter(prefix="/api")

    @r.get("/guide")
    def guide() -> GuideView:
        """The user guide shipped with the app, every section in order: read from the install, so it opens offline,
        costs nothing and needs no AI account."""
        return GuideView(
            sections=[
                GuideSection(id=section_id(s.title), title=s.title, text=readable_text(s.text))
                for s in guide_sections()
            ]
        )

    return r
