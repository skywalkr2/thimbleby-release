"""Routes for the records screens (design 7.14): what the assistant filed under no project, and the pages of a series
and a fact that need more than a record's own fields."""

from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, HTTPException

from api.schemas import (
    Applied,
    AreaDismiss,
    AreaDismissed,
    AreaKeep,
    AreaKept,
    AreaReaderIn,
    FilingItem,
    FilingKept,
    FilingMove,
    FilingMoved,
    FilingQuestion,
    FilingQuestions,
    FilingSide,
    FilingWronged,
    FilingWrongSide,
    ProjectKnowsView,
    ProjectReading,
    SamePersonAnswer,
    SamePersonAnswered,
    SamePersonAsk,
    SamePersonAsks,
    SamePersonJoin,
    SamePersonLost,
    SamePersonMoves,
    SamePersonPreview,
    SeriesPageView,
    UnfiledFile,
    UnfiledItem,
    UnfiledView,
    WhoseAnswer,
    WhoseAnswered,
    WhoseCandidate,
    WhoseItem,
    WhoseQuestion,
    WhoseQuestions,
    WhoseWrong,
)
from api.scoped import read_scoped
from engine import (
    area_readers,
    areas,
    filing,
    likely_same,
    offer_mail,
    person_same,
    project_knows,
    series_page,
    shared_mailbox,
    sides,
    whose,
)
from engine import unfiled as unfiled_module
from engine.applier import apply_as_person
from engine.config import Config, ConfigError, load_config
from engine.names import People
from engine.route_words import needs_headers, refusal_words, said
from engine.storage import Store, StoreError
from engine.today import zone
from engine.worker import Events, Worker
from engine.workspace import Workspace


def build_records_router(ws: Workspace, cfg: Config, store: Store, events: Events, worker: Worker) -> APIRouter:
    r = APIRouter(prefix="/api", route_class=read_scoped(store))

    def current() -> Config:
        """The settings as the files hold them now; the running app may have started with older ones."""
        try:
            return load_config(ws.config_dir, env=dict(os.environ))
        except ConfigError:
            return cfg

    @r.get("/unfiled")
    def unfiled() -> UnfiledView:
        """The notes, actions, questions and facts the assistant filed under no project (or under one since removed),
        newest first."""
        items = [
            UnfiledItem(
                kind=i.kind,  # type: ignore[arg-type]
                id=i.id,
                version=i.version,
                text=i.text,
                created_at=i.created_at or None,
                trust=i.trust,  # type: ignore[arg-type]
            )
            for i in unfiled_module.unfiled(store.read())
        ]
        return UnfiledView(count=len(items), items=items)

    @r.post("/unfiled/file")
    def file_unfiled(body: UnfiledFile) -> Applied:
        """File several items under one project as the person's own edit, in one change with Undo. Each item's
        project is an edit of the assistant's work, so each is recorded as a correction."""
        view = store.read()
        if view.get("project", body.project) is None:
            raise HTTPException(
                status_code=404, detail=said("routes.there_is_no_project_project", project=body.project)
            )
        try:
            ops = unfiled_module.file_ops(view, [(i.kind, i.id, i.read_version) for i in body.items], body.project)
            cs_id = apply_as_person(store, cfg, ops, "Filed under a project")
        except (StoreError, ValueError) as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.wrote()
        return Applied(changeset=cs_id)

    @r.get("/filing/questions")
    def filing_questions() -> FilingQuestions:
        """The questions of which side unsure items belong to: the items waiting under Personal and the ones the rules
        filed beside a side on a guess, each in one question with the sides it could be on (none for sides the person
        answered today)."""
        asked = filing.questions(store.read(), cfg, worker.now())
        return FilingQuestions(
            questions=[
                FilingQuestion(
                    side=q.side,
                    name=q.name,
                    sides=[FilingSide(side=c.project, name=c.name) for c in q.sides],
                    items=[
                        FilingItem(kind=i.kind, id=i.id, version=i.version, text=i.text)  # type: ignore[arg-type]
                        for i in q.items
                    ],
                    kept_under=FilingSide(side=q.kept_under.project, name=q.kept_under.name) if q.kept_under else None,
                )
                for q in asked
            ]
        )

    @r.post("/filing/move")
    def filing_move(body: FilingMove) -> FilingMoved:
        """Move unsure items from Personal to a side, as the person's own change with Undo; each is a correction. A
        second move of the same sender's items proposes a rule for it, held for Keep."""
        try:
            done = filing.move(
                store,
                cfg,
                body.side,
                [(i.kind, i.id, i.read_version) for i in body.items],
                worker.now(),
                [(i.kind, i.id, i.read_version) for i in body.keep],
            )
        except (StoreError, ValueError) as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.wrote()
        return FilingMoved(changeset=done.changeset, count=done.count, rule=done.rule, kept=done.kept)

    @r.post("/filing/wrong-side")
    def filing_wrong_side(body: FilingWrongSide) -> FilingWronged:
        """Say an item the assistant filed by its own judgment is on the wrong side: it moves to the chosen side (with
        the other items of its message or thread when asked) as the person's own change with Undo, and one describing
        lesson is recorded and active at once."""
        try:
            done = filing.wrong_side(
                store,
                cfg,
                body.side,
                body.kind,
                body.id,
                body.read_version,
                with_message=body.with_message,
                project=body.project,
                now=worker.now(),
            )
        except (StoreError, ValueError) as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.wrote()
        return FilingWronged(changeset=done.changeset, count=done.count, lesson=done.lesson)

    @r.post("/filing/keep")
    def filing_keep(body: FilingMove) -> FilingKept:
        """Keep unsure items under Personal: they are not asked about again, and nothing about them changes."""
        try:
            made = filing.keep(
                store, cfg, body.side, [(i.kind, i.id, i.read_version) for i in body.items], worker.now()
            )
        except (StoreError, ValueError) as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.wrote()
        return FilingKept(signal=made)

    @r.get("/whose")
    def whose_questions() -> WhoseQuestions:
        """Who something is from, and which side they are on: one question for each sender, for what was made with its
        place left open (design 6.7)."""
        view = store.read()
        people = People(store, cfg)
        names = sides.side_names(view, cfg)
        return WhoseQuestions(
            questions=[
                WhoseQuestion(
                    key=a.key,
                    about=a.about,
                    name=a.name,
                    address=a.address,
                    person=a.person,
                    person_name=people.name(a.person) if a.person else None,
                    forged=a.forged,
                    items=[WhoseItem(kind=i.kind, id=i.id, text=i.text) for i in a.items],  # type: ignore[arg-type]
                    candidates=[WhoseCandidate(person=c.person, name=c.name, why=c.why) for c in a.candidates],
                )
                for a in whose.asks(store, cfg, view)
            ],
            sides=[FilingSide(side=s, name=names[s]) for s in sides.side_ids(view, cfg) if s in names],
        )

    @r.post("/whose/answer")
    def whose_answer(body: WhoseAnswer) -> WhoseAnswered:
        """Answer one of those questions, as the person's own change with Undo: it is kept on the person's own record
        (or as the rule for a sender that is no person), and what waited for it is filed in the same step."""
        try:
            done = shared_mailbox.answer(
                store,
                cfg,
                body.key,
                person=body.person,
                name=body.name,
                business=body.business,
                on=body.sides,
                distinct=bool(body.distinct),
                ws=ws,
                now=worker.now(),
            )
        except (StoreError, ValueError) as err:
            raise HTTPException(status_code=409, detail=refusal_words(err), headers=needs_headers(err)) from None
        events.wrote()
        return WhoseAnswered(
            changeset=done.changeset,
            person_name=People(store, cfg).name(done.person) if done.person else None,
            count=done.filed,
            side=sides.side_names(store.read(), cfg).get(done.side) if done.side else None,
        )

    @r.post("/whose/wrong")
    def whose_wrong(body: WhoseWrong) -> Applied:
        """ "That's wrong" on an item filed from one of those answers: the answer is taken back, what it filed waits
        again with its place open, and the question is asked again; the person's own change with Undo."""
        try:
            change = whose.ask_again(store, cfg, body.kind, body.id, now=worker.now())
        except (StoreError, ValueError) as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.wrote()
        return Applied(changeset=change)

    @r.get("/same-person")
    def same_person_asks() -> SamePersonAsks:
        """The questions that wait about whether two entries, or a sender and an entry, are one person (design
        6.11)."""
        view, people = store.read(), People(store, cfg)
        return SamePersonAsks(
            questions=[
                SamePersonAsk(
                    key=a.key,
                    person=a.person,
                    person_name=people.name(a.person),
                    other=a.other,
                    name=people.name(a.other) if a.other else a.name,
                    address=a.address,
                    why=a.why,
                    shared=a.shared,
                )
                for a in likely_same.asks(store, cfg, view)
            ]
        )

    @r.post("/same-person/answer")
    def same_person_answer(body: SamePersonAnswer) -> SamePersonAnswered:
        """Answer one of those questions, as the person's own change with Undo. Yes makes one entry, or puts the
        sender's address on the entry there is; no is kept, and that pair is never asked about again."""
        try:
            done = likely_same.answer(ws, store, cfg, body.key, body.same, keep=body.keep)
        except (StoreError, ValueError) as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.wrote()
        return SamePersonAnswered(
            changeset=done.changeset, person=done.person, person_name=People(store, cfg).name(done.person)
        )

    @r.get("/same-person/preview")
    def same_person_preview(person: str, other: str) -> SamePersonPreview:
        """What making one entry of two would do: what moves to `person`, what it gets, what is lost because both have
        it, and why it can't be done when it can't. Changes nothing."""
        try:
            found = person_same.preview(store, cfg, person, other)
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        names = sides.side_names(store.read(), cfg)
        return SamePersonPreview(
            person=person,
            person_name=found.kept.data["full_name"],
            other=other,
            other_name=found.other.data["full_name"],
            read_version=found.kept.version,
            other_read_version=found.other.version,
            problem=found.problem,
            moves=[SamePersonMoves(kind=k, count=n) for k, n in found.moves],
            reach=found.reach,
            names=found.names,
            sides=[names.get(s, s) for s in found.sides],
            lost=[_lost(x, names) for x in found.lost],
            rules=found.rules,
            approved=found.approved,
            into_you=found.into_you,
        )

    def _lost(lost: person_same.Lost, names: dict[str, str]) -> SamePersonLost:
        """A detail both entries have, with an organization, a team or a side by its name."""
        view = store.read()

        def shown(value: Any) -> str:
            for kind in ("organization", "team", "project"):
                found = view.get(kind, value) if isinstance(value, str) else None
                if found is not None:
                    return str(found.data["name"])
            return str(value)

        return SamePersonLost(
            field=lost.field, side=names.get(lost.side or ""), kept=shown(lost.kept), lost=shown(lost.other)
        )

    @r.post("/same-person/join")
    def same_person_join(body: SamePersonJoin) -> SamePersonAnswered:
        """Make one entry of two, as the person's own change: everything that names `other` names `person`, and `other`
        is removed. Undo puts both back. Refused when either changed since the preview."""
        try:
            change = person_same.join(
                ws,
                store,
                cfg,
                body.person,
                body.other,
                read_version=body.read_version,
                other_read_version=body.other_read_version,
            )
        except (StoreError, ValueError) as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.wrote()
        name = People(store, cfg).name(body.person)
        return SamePersonAnswered(changeset=change, person=body.person, person_name=name)

    @r.post("/areas/keep")
    def keep_area(body: AreaKeep) -> AreaKept:
        """Keep an area the assistant offered: start it under the personal project and file its items under it, as the
        person's own edits with Undo (two changes, filing first)."""
        try:
            kept = areas.keep(store, cfg, body.offer, body.name, body.side)
        except (StoreError, ValueError) as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        offer_mail.settle(store, cfg, worker.now())  # the mail that waited with it is read, filed under the area
        events.wrote()
        worker.poke()
        return AreaKept(project=kept.project, filed=kept.filed, started=kept.started)

    @r.post("/areas/dismiss")
    def dismiss_area(body: AreaDismiss) -> AreaDismissed:
        """Turn an offered area down for good: the offer is marked dismissed as the person's own edit with Undo, and no
        later reading offers the same items or the same name again. Its mail goes to the Set aside folder."""
        try:
            changeset = areas.dismiss(store, cfg, body.offer)
        except (StoreError, ValueError) as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        moved = offer_mail.turned_down(store, cfg, body.offer, worker.now())
        events.wrote()
        return AreaDismissed(changeset=changeset, mail=moved)

    @r.get("/series/{series_id}/page")
    def series(series_id: str) -> SeriesPageView:
        """A series' page: the next meeting with what is open for it by person (the person last), and the meetings
        that passed, each with what was settled and what moved on."""
        here = zone(cfg)
        found = series_page.page(
            store.read(),
            series_id,
            worker.now().astimezone(here).date(),
            here,
            pm=cfg.workspace.user.person,
            owner_format=cfg.workspace.owner_format,
            settings=cfg.ui.series,
        )
        if found is None:
            raise HTTPException(status_code=404, detail=said("routes.there_is_no_series_seriesid", series_id=series_id))
        return SeriesPageView(**found)

    @r.get("/projects/{project_id}/knows")
    def project_knows_view(project_id: str) -> ProjectKnowsView:
        """What the assistant knows about a project: where its inputs come from and the last of each, its facts with
        who they rest on and when, the glossary terms used there, who answers what, and what is still unknown with the
        question asked for it."""
        found = project_knows.knows(store.read(), project_id, current())
        if found is None:
            raise HTTPException(status_code=404, detail=said("routes.there_is_no_project_project", project=project_id))
        return ProjectKnowsView(**found)

    @r.post("/projects/{project_id}/readers")
    def set_area_reader(project_id: str, body: AreaReaderIn) -> ProjectReading:
        """Say whether one AI account may read an area: ticked, it takes the area's own level of content; unticked, it
        doesn't (the area gets a level of its own the first time). Every other account stays as it is now, so two
        presses or two open windows both hold. The settings and the change that records the choice are saved together,
        and its Undo gives back only this account's reading. Refused for a project that isn't an area, an account that
        couldn't read one, and an account a level above the area keeps out."""
        project = store.read().get("project", project_id)
        if project is None:
            raise HTTPException(status_code=404, detail=said("routes.there_is_no_project_project", project=project_id))
        if not project.data.get("area"):
            raise HTTPException(status_code=409, detail=said("routes.only_an_area_of_life_has_accounts"))
        try:
            made = area_readers.choose(
                ws, store, current, project_id, body.account, body.may_read, env=dict(os.environ)
            )
        except (ValueError, StoreError) as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        if made is not None:
            events.changed()
        return ProjectReading(**project_knows.reading_of(store.read(), current(), project_id))

    return r
