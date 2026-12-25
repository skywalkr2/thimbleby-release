"""API route for the quality view (design 6.20, 6.13): how well the loop of correcting and learning is working, from the
records alone."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException

from api.schemas import (
    Ok,
    QualityAnswers,
    QualityAnswerWeek,
    QualityApart,
    QualityApartWeek,
    QualityCloseDay,
    QualityCloses,
    QualityCountBefore,
    QualityCountDay,
    QualityCountIn,
    QualityCounts,
    QualityCountSaved,
    QualityCountUndo,
    QualityEndingDay,
    QualityEndings,
    QualityKnowledgeUsed,
    QualityLost,
    QualityLostDay,
    QualityLostItem,
    QualityMissedTotal,
    QualityMissedWeek,
    QualityMissingGroup,
    QualityMissingWeek,
    QualityOutcome,
    QualityOutcomeWeek,
    QualityRepeatWeek,
    QualityReplays,
    QualityReview,
    QualityReviewDay,
    QualitySample,
    QualitySampleItem,
    QualitySampleReadIn,
    QualitySampleReadSaved,
    QualitySourceDay,
    QualitySources,
    QualityView,
    ReviewTimeIn,
    ReviewTimeSaved,
)
from api.scoped import read_scoped
from engine import gate_measures, gate_sample, outcome, quality
from engine.config import Config
from engine.names import People
from engine.route_words import refusal_words
from engine.storage import Store, StoreError
from engine.today import zone
from engine.worker import Events, Worker
from engine.workspace import Workspace


def window_week_end(week: date, now: datetime, here: Any) -> date:
    """The last day of a week as far as the window goes: its Sunday, or today for the week still under way."""
    return min(week + timedelta(days=6), now.astimezone(here).date())


def _outcome(view: Any, person: str | None, now: datetime, days: int, here: Any) -> QualityOutcome:
    weeks = outcome.per_week(view, person, now, days, here)
    return QualityOutcome(
        promises_found=sum(w.found for w in weeks),
        promises_kept=sum(w.kept for w in weeks),
        dismissed=sum(w.dismissed for w in weeks),
        corrected=sum(w.corrected for w in weeks),
        review_seconds=sum(w.review_seconds for w in weeks),
        review_visits=sum(w.review_visits for w in weeks),
        follow_ups_completed=sum(w.follow_ups for w in weeks),
        weeks=[
            QualityOutcomeWeek(
                week=w.week,
                week_end=window_week_end(w.week, now, here),
                promises_found=w.found,
                promises_kept=w.kept,
                dismissed=w.dismissed,
                corrected=w.corrected,
                review_seconds=w.review_seconds,
                review_visits=w.review_visits,
                follow_ups_completed=w.follow_ups,
            )
            for w in weeks
        ],
    )


def _sample(found: gate_sample.SampleMeasure) -> QualitySample | None:
    if found.id is None or found.drawn_at is None:
        return None
    return QualitySample(
        id=found.id,
        drawn_at=found.drawn_at,
        since=found.since,
        until=found.until,
        candidates=found.candidates,
        size=found.size,
        read=found.read,
        present=found.present,
        missed=found.missed,
        items=[
            QualitySampleItem(
                source=i.source, title=i.title, received_at=i.received_at, present=i.present, missed=i.missed
            )
            for i in found.items
        ],
    )


def build_quality_router(ws: Workspace, cfg: Config, store: Store, events: Events, worker: Worker) -> APIRouter:
    r = APIRouter(prefix="/api", route_class=read_scoped(store))

    @r.get("/quality")
    def quality_view() -> QualityView:
        """The knowledge-used rate for each kind of work, the repeat-correction rate for each kind of work and week
        (only weeks with enough corrections have a rate), and the weekly list of what runs said no op could do,
        grouped by wording with counts, "Missed one" for each person and week (design 6.32), and missed, declined and
        dropped each counted on its own (a drop is not a correction of the assistant), over the configured window;
        and the gate week's instruments, each a count with its denominator for each day and for the window: silent
        closes out of all closes, wrong endings out of endings made, the person's own missed out of present,
        and the replay set."""
        view = store.read()
        people = People(store, cfg)
        now = worker.now()
        settings = cfg.dispatch.knowledge
        days, here = settings.quality_window_days, zone(cfg)
        span = gate_measures.window(now, days, here)
        shut = gate_measures.closes_measure(view, span, here)
        ended = gate_measures.endings_measure(view, view.ledger(kind="action"), span, here)
        person = people.pm
        apart = quality.apart_per_week(view, now, days, here)
        answered = quality.answers_per_week(view, now, days, here)
        counted = gate_measures.counts_measure(view, person, span)
        reviewed = gate_measures.review_measure(view, span, here)
        vanished = gate_measures.lost_measure(view, view.ledger(kind="action"), span, here)
        unread = gate_measures.sources_measure(view, cfg, span, here)
        sampled = gate_sample.measure(view)
        return QualityView(
            answers=QualityAnswers(
                helpful=sum(w.helpful for w in answered),
                not_helpful=sum(w.not_helpful for w in answered),
                weeks=[
                    QualityAnswerWeek(
                        week=w.week,
                        week_end=window_week_end(w.week, now, here),
                        helpful=w.helpful,
                        not_helpful=w.not_helpful,
                    )
                    for w in answered
                ],
            ),
            since=span.since,
            until=span.until,
            closes=QualityCloses(
                total=shut.total,
                silent=shut.silent,
                days=[QualityCloseDay(day=d.day, total=d.total, silent=d.silent) for d in shut.days],
            ),
            endings=QualityEndings(
                made=ended.made,
                wrong=ended.wrong,
                declined=ended.declined,
                undone=ended.undone,
                reopened=ended.reopened,
                days=[QualityEndingDay(day=d.day, made=d.made, wrong=d.wrong) for d in ended.days],
            ),
            counts=QualityCounts(
                person=person,
                present=counted.present,
                missed=counted.missed,
                entered=counted.entered,
                days=[QualityCountDay(day=d.day, present=d.present, missed=d.missed) for d in counted.days],
                limit=gate_measures.COUNT_LIMIT,
            ),
            replays=QualityReplays(count=gate_measures.replay_count(ws.root)),
            review=QualityReview(
                median_seconds=reviewed.median_seconds,
                days_reviewed=reviewed.days_reviewed,
                total_seconds=reviewed.total_seconds,
                visits=reviewed.visits,
                days=[QualityReviewDay(day=d.day, seconds=d.seconds, visits=d.visits) for d in reviewed.days],
            ),
            lost=QualityLost(
                existed=vanished.existed,
                lost=vanished.lost,
                days=[QualityLostDay(day=d.day, existed=d.existed, lost=d.lost) for d in vanished.days],
                items=[QualityLostItem(id=i.id, text=i.text, day=i.day) for i in vanished.items],
            ),
            sources=QualitySources(
                checked=unread.checked,
                over_a_day=unread.over_a_day,
                silent=unread.silent,
                days=[
                    QualitySourceDay(day=d.day, checked=d.checked, over_a_day=d.over_a_day, silent=d.silent)
                    for d in unread.days
                ],
            ),
            sample=_sample(sampled),
            sample_allowed=settings.sample_consent,
            missed_total=QualityMissedTotal(
                present=counted.present + sampled.present,
                missed=counted.missed + sampled.missed,
                days=counted.entered,
                messages=sampled.read,
            ),
            outcome=_outcome(view, person, now, days, here),
            days=days,
            min_corrections_per_week=settings.min_corrections_per_week,
            min_promises=settings.quality_min_promises,
            knowledge_used=[
                QualityKnowledgeUsed(
                    task=k.task, runs_given=k.given, runs_applied=k.applied, dropped=k.dropped, rate=k.rate
                )
                for k in quality.knowledge_used(view, now, days)
            ],
            repeat_corrections=[
                QualityRepeatWeek(
                    task=w.task,
                    week=w.week,
                    corrections=w.corrections,
                    repeats=w.repeats,
                    enough=w.enough,
                    rate=w.rate,
                )
                for w in quality.repeat_corrections(
                    view, store.plugins.records, now, days, settings.min_corrections_per_week, here
                )
            ],
            apart=QualityApart(
                missed=sum(w.missed for w in apart),
                declined=sum(w.declined for w in apart),
                dropped=sum(w.dropped for w in apart),
                weeks=[
                    QualityApartWeek(
                        week=w.week,
                        week_end=window_week_end(w.week, now, here),
                        missed=w.missed,
                        declined=w.declined,
                        dropped=w.dropped,
                    )
                    for w in apart
                ],
            ),
            missing=[
                QualityMissingWeek(
                    week=w.week,
                    groups=[
                        QualityMissingGroup(
                            wording=g.wording,
                            count=g.count,
                            tasks=g.tasks,
                            changesets=g.changesets,
                            last_seen=g.last_seen,
                        )
                        for g in w.groups
                    ],
                )
                for w in quality.missing_list(view, now, days, here)
            ],
            missed=[
                QualityMissedWeek(
                    person=w.person,
                    person_name=people.name(w.person),
                    week=w.week,
                    week_end=window_week_end(w.week, now, here),
                    count=w.count,
                )
                for w in quality.missed_per_week(view, now, days, here)
            ],
        )

    @r.post("/quality/review-time")
    def review_time(body: ReviewTimeIn) -> ReviewTimeSaved:
        """Record how long a screen that looks over the assistant's work was open and in view on one visit, for the
        time spent reviewing. A visit counts for at most the configured seconds."""
        try:
            counted = outcome.record_review_time(store, cfg, body.screen, body.seconds, worker.now())
        except StoreError as err:
            raise HTTPException(status_code=422, detail=refusal_words(err)) from None
        return ReviewTimeSaved(seconds=counted)

    @r.put("/quality/counts/{day}")
    def save_count(day: date, body: QualityCountIn) -> QualityCountSaved:
        """Save the person's own count for a day, or correct it: how many promises they counted on their own list
        (`present`) and how many of those the app didn't have (`missed`). Returns what the day held before, which
        Undo takes."""
        try:
            previous = gate_measures.save_count(store, cfg, day, body.present, body.missed, now=worker.now())
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        found = next(
            c
            for c in store.read().list("promise_count")
            if c.data.get("person") == People(store, cfg).pm and str(c.data["day"]) == day.isoformat()
        )
        events.changed()
        return QualityCountSaved(
            id=found.id,
            day=day,
            present=body.present,
            missed=body.missed,
            previous=QualityCountBefore(**previous) if previous else None,
        )

    @r.post("/quality/counts/{day}/undo")
    def undo_count(day: date, body: QualityCountUndo) -> Ok:
        """Undo a save: the day holds what it held before, or nothing."""
        try:
            gate_measures.restore_count(
                store, cfg, day, body.previous.model_dump() if body.previous is not None else None
            )
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.changed()
        return Ok(ok=day.isoformat())

    @r.post("/quality/sample")
    def draw_sample() -> QualitySample:
        """Draw the sample of messages for the person's own reading, from the quality window. Refused without their
        consent (`dispatch.knowledge.sample_consent`), with no message to draw from, or when one was already drawn in
        the window."""
        try:
            gate_sample.draw(store, cfg, worker.now())
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.changed()
        found = _sample(gate_sample.measure(store.read()))
        assert found is not None
        return found

    @r.put("/quality/sample/{sample}/items/{source}")
    def read_sample_message(sample: str, source: str, body: QualitySampleReadIn) -> QualitySampleReadSaved:
        """Save what the person found reading one message of the sample: how many promises it holds and how many of
        those the app didn't have. Saving again corrects it. Returns what the message held before, which Undo takes."""
        try:
            previous = gate_sample.record_reading(store, sample, source, body.present, body.missed, now=worker.now())
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.changed()
        return QualitySampleReadSaved(
            source=source,
            present=body.present,
            missed=body.missed,
            previous=QualityCountBefore(**previous) if previous else None,
        )

    @r.post("/quality/sample/{sample}/items/{source}/undo")
    def undo_sample_message(sample: str, source: str, body: QualityCountUndo) -> Ok:
        """Undo a save: the message holds what it held before, or is unread."""
        try:
            gate_sample.restore_reading(
                store, sample, source, body.previous.model_dump() if body.previous is not None else None
            )
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.changed()
        return Ok(ok=source)

    return r
