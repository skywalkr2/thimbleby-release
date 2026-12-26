"""Top priorities and This week on Today, and the schedule (design 7.7). Each is read from the records each time it is
asked for; a row's actions use the routes the other screens use (`POST /api/actions/{id}/status` to mark done, `POST
/api/records/edit` to reassign), each the person's own change with Undo."""

from __future__ import annotations

from dataclasses import asdict
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query

from api.own_clock import on_their_clock
from api.schemas import (
    AcquisitionView,
    AgendaItemView,
    ComingView,
    ConnectedEventView,
    ConnectedPersonView,
    LearningNoticeView,
    OwnerNameView,
    PriorityLineView,
    PriorityThingView,
    ScheduleClashEntryView,
    ScheduleClashView,
    ScheduleDayView,
    ScheduleEntryView,
    ScheduleLeftOutView,
    ScheduleTargetView,
    ScheduleView,
    ThisWeekView,
    TimelineItemView,
    TimelineLaneView,
    TimelineOffView,
    TimelineView,
    TopPrioritiesView,
    WeekDueView,
    WeekWaitingView,
)
from api.scoped import read_scoped
from engine import acquisition, day_clashes, days_off, sides
from engine import schedule as schedule_module
from engine import timeline as timeline_module
from engine.config import Config
from engine.config.schema import WEEKDAYS
from engine.names import People, render_owner
from engine.route_words import said
from engine.storage import Store
from engine.this_week import this_week
from engine.today import zone
from engine.top_priorities import top_priorities
from engine.views import views_of_agenda_item
from engine.worker import Events, Worker
from engine.workspace import Workspace


def _clash_views(found: list[Any]) -> list[ScheduleClashView]:
    """The pairs that clash, each naming the group it counts in (`engine.day_clashes.groups`), so every screen counts
    the same clashes the same way."""
    named = {key: g.key for g in day_clashes.groups(found) for key in g.pair_keys}
    return [_clash_view(c, named[c.key]) for c in found]


def _clash_view(c: Any, group: str) -> ScheduleClashView:
    return ScheduleClashView(
        group=group,
        day=c.day,
        first=ScheduleClashEntryView(snapshot=c.first.item.snapshot, start=c.first.item.start),
        second=ScheduleClashEntryView(snapshot=c.second.item.snapshot, start=c.second.item.start),
        kind=c.state,
        minutes=c.minutes,
        travel_minutes=c.travel,
    )


def _left_out_views(left: list[Any]) -> list[ScheduleLeftOutView]:
    """The pairs on at the same time that make no clash, each with why (`engine.day_clashes.LeftOut`)."""
    return [
        ScheduleLeftOutView(
            day=p.day,
            first=ScheduleClashEntryView(snapshot=p.first.item.snapshot, start=p.first.item.start),
            second=ScheduleClashEntryView(snapshot=p.second.item.snapshot, start=p.second.item.start),
            reason=p.reason,
        )
        for p in left
    ]


def _entry_view(entry: schedule_module.Entry) -> ScheduleEntryView:
    return ScheduleEntryView(
        **vars(entry.item),
        slot=entry.slot,
        begins=entry.begins,
        ends=entry.ends,
        kind=entry.kind,
        side=entry.side,
        sides=entry.sides,
        views=entry.views,
        action=entry.action,
    )


def build_today_router(ws: Workspace, cfg: Config, store: Store, events: Events, worker: Worker) -> APIRouter:
    r = APIRouter(prefix="/api", route_class=read_scoped(store))

    def owners_of(people: People, data: dict[str, Any]) -> list[OwnerNameView]:
        return [
            OwnerNameView(
                person=o["person"],
                name=render_owner(
                    people.owner_format, people.name(o["person"]), people.team_names.get(o.get("team") or "")
                ),
                team=o.get("team"),
            )
            for o in data.get("owners") or []
        ]

    def owner_ids(people: People, ids: list[str]) -> list[OwnerNameView]:
        return [OwnerNameView(person=p, name=people.name(p)) for p in ids]

    @r.get("/today/learning")
    def today_learning() -> LearningNoticeView:
        """Whether a read of older mail is under way, and how far along it is, for the notice above Today's lines."""
        from engine import learning_notice

        now = worker.now()
        found = learning_notice.from_snapshot(acquisition.current(store, cfg, now), cfg, now)
        return LearningNoticeView(**vars(found))

    @r.get("/today/acquisition")
    def today_acquisition() -> AcquisitionView:
        """How far the reading of the person's sources has got, in messages: the one snapshot the header, the notice
        above Today and Came in all read. Older mail (history) is kept apart from mail arriving from now on."""
        found = asdict(acquisition.current(store, cfg, worker.now()))
        return AcquisitionView.model_validate(on_their_clock(found, zone(cfg)))

    @r.get("/today/priorities")
    def priorities() -> TopPrioritiesView:
        """Top priorities: a short ranked list across every project, by rules and never by an AI call. Overdue first,
        then waiting on the person, due within the follow-up window, then at risk; one line for each other person; a
        blocked action only as the question or action that holds it up; the blocked counted; and the dated to-dos of
        the next days after the lines."""
        reader = store.read()
        people = People(store, cfg)
        projects = sides.project_names(reader, cfg)
        found = top_priorities(store, cfg, worker.now())
        lines = []
        for line in found.lines:
            record = reader.get("action", line.action) if line.action else None
            lines.append(
                PriorityLineView(
                    key=line.key,
                    rank=line.rank,  # type: ignore[arg-type]
                    kind=line.kind,  # type: ignore[arg-type]
                    person=line.person,
                    person_name=people.name(line.person) if line.person else None,
                    text=line.text,
                    project=line.project,
                    project_name=projects.get(line.project or ""),
                    side_name=sides.side_name_of(reader, cfg, line.project),
                    due=line.due,
                    days=line.days,
                    action=line.action,
                    question=line.question,
                    version=record.version if record is not None else None,
                    owners=owners_of(people, record.data) if record is not None else [],
                    holds_up=line.holds_up,
                    send=line.send,
                    chase=line.chase,
                    overdue=line.overdue,
                    due_soon=line.due_soon,
                    waiting_days=line.waiting_days,
                    things=[PriorityThingView(**vars(t)) for t in line.things],  # type: ignore[arg-type]
                )
            )
        return TopPrioritiesView(
            lines=lines,
            more=found.more,
            blocked=found.blocked,
            coming=[
                ComingView(
                    action=c.action,
                    text=c.text,
                    due=c.due,
                    project=c.project,
                    project_name=projects.get(c.project or ""),
                    side_name=sides.side_name_of(reader, cfg, c.project),
                    owners=owner_ids(people, c.owners),
                    mine=c.mine,
                )
                for c in found.coming
            ],
        )

    @r.get("/today/week")
    def week() -> ThisWeekView:
        """This week, from today through the configured last working day: what is due, who is waiting on the person and
        the meetings to hold, across projects."""
        people = People(store, cfg)
        projects = sides.project_names(store.read(), cfg)
        found = this_week(store, cfg, worker.now())
        return ThisWeekView(
            first=found.first,
            last=found.last,
            due=[
                WeekDueView(
                    action=d.action,
                    text=d.text,
                    due=d.due,
                    project=d.project,
                    project_name=projects.get(d.project or ""),
                    side_name=sides.side_name_of(store.read(), cfg, d.project),
                    owners=owner_ids(people, d.owners),
                    mine=d.mine,
                    kind=d.kind,
                    side=d.side,
                    views=d.views,
                )
                for d in found.due
            ],
            waiting=[
                WeekWaitingView(
                    person=w.person,
                    person_name=people.name(w.person),
                    count=w.count,
                    due=w.due,
                    side=w.side,
                    views=w.views,
                )
                for w in found.waiting
            ],
            meetings=[
                AgendaItemView(
                    **vars(m),
                    side=sides.side_of_agenda_item(store.read(), cfg, m),
                    views=views_of_agenda_item(store.read(), m),
                )
                for m in found.meetings
            ],
        )

    @r.get("/schedule")
    def schedule(
        start: Annotated[date | None, Query(alias="from", description="The first day; today when none.")] = None,
        days: Annotated[
            int | None,
            Query(ge=1, le=schedule_module.MOST_DAYS, description="How many days; `ui.today.schedule_days` when none."),
        ] = None,
    ) -> ScheduleView:
        """A run of days from `from`, each with its all-day entries apart and its timed entries in time order, from the
        connected calendars and the app's own entries, in the person's time zone."""
        now = worker.now()
        try:
            found = schedule_module.schedule(store, cfg, now, start, days)
        except (OverflowError, ValueError):
            raise HTTPException(status_code=422, detail=said("routes.that_day_is_out_of_range")) from None
        clashing, left_out = schedule_module.clashes_and_left_out(store, cfg, now, start, days)
        return ScheduleView(
            today=now.astimezone(zone(cfg)).date(),
            first=found[0].date,
            days=[
                ScheduleDayView(
                    date=d.date,
                    all_day=[_entry_view(e) for e in d.all_day],
                    timed=[_entry_view(e) for e in d.timed],
                )
                for d in found
            ],
            on_its_way=[_entry_view(e) for e in schedule_module.on_its_way(store, cfg, now)],
            clashes=_clash_views(clashing),
            left_out=_left_out_views(left_out),
            work_days=schedule_module.work_days(cfg),
            week_starts_on=WEEKDAYS.index(cfg.ui.schedule.week_starts_on),
            grid_starts=cfg.ui.schedule.day_starts,
            grid_ends=cfg.ui.schedule.day_ends,
            month_entries=cfg.ui.schedule.month_entries,
            event_minutes=cfg.ui.schedule.event_minutes,
            off_days=[
                TimelineOffView(day=d, kind="holiday", reason=reason)
                for d, reason in days_off.week_days_off(
                    store.read(), cfg, People(store, cfg).pm, found[0].date, found[-1].date
                )
            ],
            overdue=[_entry_view(e) for e in schedule_module.overdue(store, cfg, now)],
            targets=[
                ScheduleTargetView(day=d, project=pid, name=name, side=side, views=views)
                for d, pid, name, side, views in schedule_module.targets(store, cfg, found[0].date, found[-1].date)
            ],
        )

    @r.get("/schedule/timeline")
    def schedule_timeline(
        start: Annotated[
            date | None, Query(alias="from", description="The first day; the first day of this week when none.")
        ] = None,
        range_name: Annotated[
            str | None,
            Query(
                alias="range", description="two_weeks, ten_weeks or quarter; `ui.schedule.timeline_range` when none."
            ),
        ] = None,
    ) -> TimelineView:
        """One lane for each project that has something between the first day and the last: its calendar entries,
        to-dos and promises with a day, its target day and its dated facts, and the days people don't work. Read
        only."""
        if range_name is not None and range_name not in timeline_module.RANGES:
            raise HTTPException(status_code=422, detail=said("routes.that_isnt_a_range"))
        now = worker.now()
        try:
            found = timeline_module.timeline(store, cfg, now, start, range_name)
        except (OverflowError, ValueError):
            raise HTTPException(status_code=422, detail=said("routes.that_day_is_out_of_range")) from None
        people = People(store, cfg)

        def owners(raw: list[dict[str, Any]]) -> list[OwnerNameView]:
            return [
                OwnerNameView(
                    person=o["person"],
                    name=render_owner(
                        people.owner_format, people.name(o["person"]), people.team_names.get(o.get("team") or "")
                    ),
                    team=o.get("team"),
                )
                for o in raw
            ]

        def off(days: list[timeline_module.OffDay]) -> list[TimelineOffView]:
            return [TimelineOffView(day=o.day, kind=o.kind, reason=o.reason) for o in days]

        return TimelineView(
            today=now.astimezone(zone(cfg)).date(),
            first=found.first,
            last=found.last,
            range=found.range,  # type: ignore[arg-type]
            days=(found.last - found.first).days + 1,
            lanes=[
                TimelineLaneView(
                    **{k: v for k, v in vars(lane).items() if k not in ("days_off", "items")},
                    days_off=off(lane.days_off),
                    items=[
                        TimelineItemView(
                            kind=i.kind,
                            id=i.id,
                            title=i.title,
                            start=i.start,
                            end=i.end,
                            state=i.state,
                            owners=owners(i.owners),
                            detail=i.detail,
                            entry=_entry_view(i.entry) if i.entry is not None else None,
                        )
                        for i in lane.items
                    ],
                )
                for lane in found.lanes
            ],
            off_days=off(found.off_days),
            clashes=_clash_views(found.clashes),
            work_days=schedule_module.work_days(cfg),
            week_starts_on=WEEKDAYS.index(cfg.ui.schedule.week_starts_on),
            default_range=cfg.ui.schedule.timeline_range,
        )

    @r.get("/schedule/events/{snapshot}")
    def schedule_event(
        snapshot: str,
        start: Annotated[
            str | None, Query(description="The start of the date of a repeating event to show; the first when none.")
        ] = None,
    ) -> ConnectedEventView:
        """What a connected calendar says about one event the app keeps no entry for: title, time, place, who is
        coming and where to open it. Nothing is read from the service."""
        found = schedule_module.connected_event(store, cfg, snapshot, start)
        if found is None:
            raise HTTPException(status_code=404, detail=said("routes.that_event_isnt_on_a_connected_calendar"))
        return ConnectedEventView(
            **{k: v for k, v in vars(found).items() if k not in ("organizer", "attendees")},
            organizer=ConnectedPersonView(**vars(found.organizer)) if found.organizer else None,
            attendees=[ConnectedPersonView(**vars(p)) for p in found.attendees],
        )

    return r
