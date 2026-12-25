"""The briefing for one side (design 6.32, 7.7): with a side chosen, the brief is built from that side's scope alone.
Its lines, their related evidence, Today's counts, the coverage and its readiness all come from the records on that side
and the sources assigned to it or shared with it. A source whose scope is unknown is left out, and so is a consequence
that names another side's record, while the side's own verified change stays. With everything chosen, the whole picture
shows."""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import brief, sides
from tests.conftest import without_first_go
from tests.test_brief_coverage import (
    _RULE,
    NOW,
    TOKEN,
    ZONE_UTC,
    Clock,
    _build,
    _source,
    a_meeting,
    an_invitation,
    at,
    lines_of,
    make,
    person,
    read,
    update,
)


@pytest.fixture
def two_sides(tmp_path):
    """Two sides, the person's own and a job, and three watched sources: the mail assigned to the job, a calendar
    assigned to the person's own side, and a spare source assigned to neither (its scope unknown)."""
    sources = [
        _source("mail", "Work mail"),
        _source("cal", "Home calendar", connector="calendar"),
        _source("spare", "Spare folder"),
    ]
    ws, _ = _build(tmp_path, sources=sources)
    without_first_go(ws.config_dir)
    cfg = ws.config(env=ZONE_UTC, flags={"server.base_path": "/"})
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
    clock = Clock()
    app.state.store.clock = clock
    app.state.worker.now = lambda: clock.now
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as http:
        made = http.post("/api/setup/business", json={"name": "Weekday job", "kind": "job"})
        assert made.status_code == 200, made.text
        app.state.worker.apply_live()
        store = app.state.store
        job = made.json()["project"]
        home = sides.personal_project(store.read(), cfg)
        assert home and job != home
        by_id = {s.id: s for s in cfg.watch.sources}
        by_id["mail"].sides = [job]
        by_id["cal"].sides = [home]
        # The job's mail was read a minute ago; the home calendar and the spare folder have never been read: both wait.
        read(store, "mail", when=NOW - timedelta(minutes=1))
        clock.now = NOW
        yield http, store, ws, cfg, clock, job, home


def a_day(env):
    """The job's meeting moved overnight onto the home side's dentist, and a home meeting moved too."""
    http, store, ws, cfg, clock, job, home = env
    dentist = a_meeting(store, "Dentist", at(0, "10:00"), at(0, "11:00"), project=home)
    print_call = an_invitation(
        store, clock, NOW - timedelta(days=3), "Print call", at(0, "14:00"), at(0, "15:00"), project=job
    )
    school = an_invitation(
        store, clock, NOW - timedelta(days=3), "School concert", at(0, "18:00"), at(0, "19:00"), project=home
    )
    clock.now = NOW - timedelta(hours=3)
    update(store, "event", print_call, _RULE, start=at(0, "10:30"), end=at(0, "11:30"))
    update(store, "event", school, _RULE, start=at(0, "19:00"), end=at(0, "20:00"))
    clock.now = NOW
    return dentist, print_call, school


def every_link(found: brief.Brief) -> set[tuple[str, str]]:
    links = set()
    for line in lines_of(found):
        if line.link:
            links.add(tuple(line.link))
        links |= {tuple(r.link) for r in line.related if r.link}
    return links


def build(env, side=None) -> brief.Brief:
    http, store, ws, cfg, clock, job, home = env
    return brief.build(ws, store, cfg, NOW, "morning", side=side)


def test_with_one_side_chosen_the_other_sides_change_and_waiting_calendar_are_not_in_its_briefing(two_sides):
    dentist, print_call, school = a_day(two_sides)
    *_, job, home = two_sides
    mine = build(two_sides, side=job)
    links = every_link(mine)
    # The job's own verified move stays.
    assert ("event", print_call) in links
    # The home side's changed meeting is not in the job's briefing, and neither is the dentist the move now overlaps.
    assert ("event", school) not in links
    assert ("event", dentist) not in links
    moved = next(x for x in lines_of(mine) if x.link == ("event", print_call))
    assert not [r for r in moved.related if r.kind == "consequence"], (
        "a consequence naming another side's record is left out"
    )
    # Coverage holds only the job's sources: the home calendar and the spare folder of unknown scope are not there.
    assert [s.source for s in mine.coverage.sources] == ["mail"]
    assert mine.coverage.state == "ready" and mine.coverage.gaps == []


def test_with_everything_chosen_the_whole_picture_shows(two_sides):
    dentist, print_call, school = a_day(two_sides)
    whole = build(two_sides)
    links = every_link(whole)
    assert {("event", print_call), ("event", school), ("event", dentist)} <= links
    moved = next(x for x in lines_of(whole) if x.link == ("event", print_call))
    assert [r.other for r in moved.related if r.kind == "consequence"] == ["Dentist"]
    assert {s.source for s in whole.coverage.sources} == {"mail", "cal", "spare"}
    assert whole.coverage.state == "preparing" and set(whole.coverage.gaps) == {"cal", "spare"}


def test_the_chosen_sides_counts_come_from_its_own_queue_and_every_line_is_on_it(two_sides):
    from engine import provenance
    from engine.today_queue import queue

    a_day(two_sides)
    http, store, ws, cfg, clock, job, home = two_sides
    mine = build(two_sides, side=job)
    view = store.read()
    on_today = {line.key for line in queue(ws, store, cfg, NOW, side=job)}
    for line in lines_of(mine):
        for item in [line, *line.related]:
            if item.link:
                record = view.get(*item.link)
                assert record is not None
                assert job in (provenance.sides_of_data(view, cfg, record.data) or frozenset()), item
            elif item.queue:
                assert item.queue in on_today, item


def test_a_change_on_the_other_side_leaves_the_chosen_sides_briefing_and_its_revision_as_they_were(two_sides):
    a_day(two_sides)
    http, store, ws, cfg, clock, job, home = two_sides
    before_mine, before_whole = build(two_sides, side=job), build(two_sides)
    late = an_invitation(
        store, clock, NOW - timedelta(days=2), "Piano lesson", at(0, "17:00"), at(0, "17:30"), project=home
    )
    clock.now = NOW - timedelta(minutes=30)
    update(store, "event", late, _RULE, start=at(0, "17:30"), end=at(0, "18:00"))
    clock.now = NOW
    after_mine, after_whole = build(two_sides, side=job), build(two_sides)
    assert after_mine.revision == before_mine.revision, (
        "nothing on the job's side changed, so nothing offers an update there"
    )
    assert after_whole.revision != before_whole.revision


def test_the_brief_route_builds_for_the_side_asked_and_refuses_one_that_isnt_there(two_sides):
    dentist, print_call, school = a_day(two_sides)
    http, store, ws, cfg, clock, job, home = two_sides
    got = http.get("/api/brief", params={"form": "morning", "side": job})
    assert got.status_code == 200, got.text
    body = got.json()
    shown = {
        (line["link"]["kind"], line["link"]["id"]) for s in body["sections"] for line in s["lines"] if line.get("link")
    }
    assert ("event", school) not in shown and ("event", print_call) in shown
    assert [s["source"] for s in body["coverage"]["sources"]] == ["mail"]
    assert http.get("/api/brief", params={"side": "PRJ-9999"}).status_code == 422


@pytest.fixture
def one_side(tmp_path):
    """Only the person's own side, with its mail assigned to it and a spare source assigned to nothing (scope unknown),
    neither read yet."""
    ws, _ = _build(tmp_path, sources=[_source("mail", "Home mail"), _source("spare", "Spare folder")])
    without_first_go(ws.config_dir)
    cfg = ws.config(env=ZONE_UTC, flags={"server.base_path": "/"})
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
    clock = Clock()
    app.state.store.clock = clock
    app.state.worker.now = lambda: clock.now
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as http:
        store = app.state.store
        home = sides.personal_project(store.read(), cfg)
        assert home and sides.side_ids(store.read(), cfg) == [home], "one side only"
        next(s for s in cfg.watch.sources if s.id == "mail").sides = [home]
        read(store, "mail", when=NOW - timedelta(minutes=1))
        clock.now = NOW
        yield http, home


def test_with_one_side_a_briefing_asked_for_it_by_name_leaves_out_a_source_of_unknown_scope(one_side):
    http, home = one_side
    mine = http.get("/api/brief", params={"form": "morning", "side": home}).json()
    assert [s["source"] for s in mine["coverage"]["sources"]] == ["mail"]
    assert mine["coverage"]["state"] == "ready"
    whole = http.get("/api/brief", params={"form": "morning"}).json()
    assert {s["source"] for s in whole["coverage"]["sources"]} == {"mail", "spare"}
    assert whole["coverage"]["state"] == "preparing" and whole["coverage"]["gaps"] == ["spare"]


def test_the_monday_briefing_for_one_side_keeps_only_that_sides_placed_goals_and_leaves_the_message_to_all(two_sides):
    from engine import week_plan

    http, store, ws, cfg, clock, job, home = two_sides
    week, _ = week_plan.week_bounds(cfg, NOW.date())
    from engine.names import People

    me = People(store, cfg).pm
    owner = person(store)
    job_task = make(store, "action", text="Ship the catalogue", owners=[{"person": owner}], project=job)
    home_task = make(store, "action", text="Book the plumber", owners=[{"person": owner}], project=home)
    offer = [{"words": "Ship the catalogue", "source": job_task}, {"words": "Book the plumber", "source": home_task}]
    make(
        store,
        "week_plan",
        person=me,
        week=week.isoformat(),
        goals=["Ship the catalogue", "Book the plumber", "Clear the inbox"],
        confirmed_at=NOW.isoformat(),
        goals_offer=offer,
    )
    whole = brief.build(ws, store, cfg, NOW, "monday")
    mine = brief.build(ws, store, cfg, NOW, "monday", side=job)
    # Everything shows every goal, the one the person typed included.
    assert whole.goals is not None and whole.goals.goals == [
        "Ship the catalogue",
        "Book the plumber",
        "Clear the inbox",
    ]
    # The job's briefing keeps the goal its offer placed on the job; the home goal and the typed one (no side) are left
    # out.
    assert mine.goals is not None and mine.goals.goals == ["Ship the catalogue"]
    assert mine.goals.can_offer is False, "asking for goals is for every side"
    # Confirming or changing replaces the whole week's list, so only the brief for every side lets the person do it.
    assert whole.goals.editable is True
    assert mine.goals.editable is False, "one side's part of the goals is never offered to be kept as the whole list"
    shown = http.get("/api/brief", params={"form": "monday", "side": job}).json()["goals"]
    assert shown["goals"] == ["Ship the catalogue"] and shown["editable"] is False
    assert http.get("/api/brief", params={"form": "monday"}).json()["goals"]["editable"] is True
    # The message to whoever the person reports to is for every side: never in one side's briefing.
    assert mine.message is None


def _clashes_named(found: brief.Brief) -> list[tuple[str | None, str | None]]:
    """The clash lines a brief lists, each as its two meetings."""
    return [(x.text, x.other) for x in lines_of(found) if x.kind == "clash"]


def _clash_count(found: brief.Brief) -> int:
    """How many clashes the brief counts as already on Today."""
    return sum(x.count or 0 for x in lines_of(found) if x.kind == "on_today" and x.change == "clash")


def _content(found: brief.Brief) -> dict:
    from dataclasses import asdict

    data = asdict(found)
    data.pop("prepared_at", None)
    return data


def test_a_personal_appointment_moving_into_and_out_of_a_clash_with_the_jobs_meeting_leaves_the_jobs_briefing_as_it_was(
    two_sides,
):
    # The job's print call has moved onto the home side's dentist (`a_day`); two of the job's own meetings overlap
    # each other in the afternoon. With the job chosen, a clash counts only when both its meetings are on the job.
    dentist, print_call, school = a_day(two_sides)
    http, store, ws, cfg, clock, job, home = two_sides
    a_meeting(store, "Layout check", at(0, "16:00"), at(0, "17:00"), project=job)
    a_meeting(store, "Vendor call", at(0, "16:30"), at(0, "17:30"), project=job)

    def both():
        return build(two_sides, side=job), build(two_sides)

    def move_dentist(start: str, end: str) -> None:
        clock.now = NOW - timedelta(minutes=20)
        update(store, "event", dentist, _RULE, start=start, end=end)
        clock.now = NOW

    overlapping_mine, overlapping_whole = both()
    # The job's briefing: the verified print call move stays, the job-only clash counts, and nothing names the dentist.
    assert ("event", print_call) in every_link(overlapping_mine)
    assert ("event", dentist) not in every_link(overlapping_mine)
    assert _clash_count(overlapping_mine) + len(_clashes_named(overlapping_mine)) == 1, "the job-only clash counts"
    assert all("Dentist" not in pair for pair in _clashes_named(overlapping_mine))
    moved = next(x for x in lines_of(overlapping_mine) if x.link == ("event", print_call))
    assert not [r for r in moved.related if r.kind == "consequence"]
    # Everything: the overlap with the dentist is there beside the job-only clash.
    assert _clash_count(overlapping_whole) + len(_clashes_named(overlapping_whole)) == 2
    whole_moved = next(x for x in lines_of(overlapping_whole) if x.link == ("event", print_call))
    assert [r.other for r in whole_moved.related if r.kind == "consequence"] == ["Dentist"]

    # The dentist moves out of the clash, then back into it: the job's briefing reads the same throughout.
    move_dentist(at(0, "07:00"), at(0, "08:00"))
    apart_mine, apart_whole = both()
    move_dentist(at(0, "10:00"), at(0, "11:00"))
    again_mine, again_whole = both()
    for later in (apart_mine, again_mine):
        assert _content(later) == _content(overlapping_mine)
        assert later.revision == overlapping_mine.revision, "a move on the home side offers no update on the job's"
    # Everything follows the dentist: one clash while it is apart, the overlap again once it is back.
    assert _clash_count(apart_whole) + len(_clashes_named(apart_whole)) == 1
    assert _clash_count(again_whole) + len(_clashes_named(again_whole)) == 2
    assert apart_whole.revision != overlapping_whole.revision


def test_a_job_clash_sharing_a_run_with_a_personal_appointment_is_linked_by_its_own_clash_whatever_that_does(
    two_sides,
):
    # The job's review overlaps the moved print call, which also overlaps the home side's dentist: Today draws the
    # three as one run. The job's brief counts the job's own clash and links it by that clash, which Today's line holds,
    # so the link never names the dentist and the brief reads the same whether the dentist is in the run or not.
    from engine.today_queue import queue

    dentist, print_call, school = a_day(two_sides)
    http, store, ws, cfg, clock, job, home = two_sides
    a_meeting(store, "Proof review", at(0, "11:00"), at(0, "12:00"), project=job)

    def counted(found: brief.Brief) -> list[brief.Line]:
        return [x for x in lines_of(found) if x.kind == "on_today" and x.change == "clash"]

    def held_on_today(key: str) -> bool:
        return any(key == line.key or key in line.holds for line in queue(ws, store, cfg, NOW, side=job))

    in_run = build(two_sides, side=job)
    assert [x.count for x in counted(in_run)] == [1], "the job's own clash counts"
    link = counted(in_run)[0].queue
    assert link and dentist not in link, "the link names no meeting of another side"
    assert held_on_today(link)
    clock.now = NOW - timedelta(minutes=20)
    update(store, "event", dentist, _RULE, start=at(0, "07:00"), end=at(0, "08:00"))
    clock.now = NOW
    out_of_run = build(two_sides, side=job)
    assert _content(out_of_run) == _content(in_run)
    assert out_of_run.revision == in_run.revision
    assert held_on_today(link)


def test_the_monday_form_is_not_quiet_for_a_side_whether_or_not_a_goal_is_on_it(two_sides):
    """S-2244: the Monday form is the week's goals and the week ahead, with no sections of its own on any side."""
    http, store, ws, cfg, clock, job, home = two_sides
    for source in ("mail", "cal", "spare"):
        read(store, source, when=NOW - timedelta(minutes=1))
    for side in (None, job, home, sides.UNASSIGNED):
        made = brief.build(ws, store, cfg, NOW, "monday", side=side)
        assert made.coverage.state != "preparing" and made.quiet is False, side
    # A morning with nothing on the side is quiet still.
    assert brief.build(ws, store, cfg, NOW, "morning", side=home).quiet is True
