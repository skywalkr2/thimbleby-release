"""The person's own calendar entry can have a place and repeat (design 5.1, 7.7; sweep X45): none, daily, weekly, every
two weeks or monthly, with an optional last day. Each date shows on Day, Week, Month and the Timeline, worked out with
the same expansion a connected calendar's repeating events get; one date can be moved or called off alone (an exception
on the entry, with Undo) or the whole entry removed. Only the person makes an entry repeat."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import add_meeting, own_repeats
from engine.applier import apply_as_person, undo
from engine.schedule import schedule
from engine.storage import StoreError
from engine.timeline import timeline
from engine.today import agenda
from engine.workspace import init_workspace
from tests.e2e_just_me import the_person
from tests.test_knowledge_records import apply, source
from tests.test_views import CTX, TOKEN, Env

NOW = datetime(2026, 10, 14, 14, 0, tzinfo=UTC)  # a Wednesday
FRIDAY = "2026-10-16"
PLACE = "Room 2"


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", git=False, you=the_person())
    cfg = ws.config(env={"COCKPIT__WORKSPACE__USER__TIMEZONE": "UTC"}, flags={"storage.backups.automatic": False})
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        # Moving a whole series moves the meetings still to come (S-2612), so the real day would change the answers.
        app.state.store.clock = lambda: NOW.isoformat(timespec="seconds")
        yield Env(client, app.state.store, cfg, app)


def make(env, what="Print sync", day=FRIDAY, at="15:00", until_time="16:00", **more):
    return add_meeting.add_meeting(env.store, env.cfg, what, day, at, until_time, **more)


def days_of(env, title="Print sync", count=42):
    """The days a title shows on, from Monday the 12th, as dates."""
    first = date(2026, 10, 12)
    return [
        d.date
        for d in schedule(env.store, env.cfg, NOW, first, count)
        if any(e.item.title == title for e in [*d.all_day, *d.timed])
    ]


def entry_data(env, entry):
    return env.store.read().get("event", entry).data


# ---- adding --------------------------------------------------------------------------------------------------------


def test_a_place_and_a_repeat_are_kept_on_the_entry_and_undo_takes_it_away(env):
    made = make(env, where="  Room   2 ", repeat="week", repeat_until="2026-11-06")
    assert not made.merged and made.entry and made.changeset
    data = entry_data(env, made.entry)
    assert data["where"] == PLACE
    assert data["repeat"] == {"every": "week", "until": "2026-11-06"}
    assert "Room 2" in data["evidence"]["quote"] and "week" in data["evidence"]["quote"]
    undo(env.store, made.changeset)
    assert env.store.read().get("event", made.entry) is None


def test_no_place_and_no_repeat_leave_the_entry_as_before(env):
    made = make(env)
    data = entry_data(env, made.entry)
    assert data["where"] is None and data["repeat"] is None and data["exceptions"] == []
    assert days_of(env) == [date(2026, 10, 16)]


def test_a_repeat_that_cannot_be_read_or_stops_before_it_starts_is_refused_in_plain_words(env):
    for repeat, until, why in (
        ("yearly", None, "how often"),
        (None, "2026-12-01", "how often it repeats"),
        ("week", "2026-10-01", "before it starts"),
        ("week", "soon", "last day"),
    ):
        with pytest.raises(StoreError, match=why):
            make(env, what="Other", repeat=repeat, repeat_until=until)
    assert env.store.read().list("event") == []


def test_only_the_person_makes_an_entry_repeat(env):
    sid = source(env.store)
    op = {
        "op": "event.add",
        "title": "Standup",
        "start": "2026-10-19T09:00:00",
        "repeat": {"every": "day"},
        "evidence": {"quote": "standup every day"},
    }
    cs, statuses = apply(
        env.store, env.cfg, [op], origin="input", trust="untrusted", source_id=sid, raw="standup every day"
    )
    assert statuses == ["refused"]
    assert "only you" in env.store.read().get("changeset", cs).data["ops"][0]["reason"]
    assert env.store.read().list("event") == []
    # The same words as the person's own are fine.
    made = apply_as_person(env.store, env.cfg, [op], "Added a meeting", note="standup every day")
    assert [o["status"] for o in env.store.read().get("changeset", made).data["ops"]] == ["applied"]
    assert env.store.read().list("event")[0].data["repeat"] == {"every": "day", "until": None}


# ---- occurrences in the views --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("every", "until", "expected"),
    [
        ("week", "2026-11-06", ["2026-10-16", "2026-10-23", "2026-10-30", "2026-11-06"]),
        ("two_weeks", None, ["2026-10-16", "2026-10-30", "2026-11-13"]),  # the screen lists up to 42 days
        ("month", None, ["2026-10-16", "2026-11-16"]),
        ("day", "2026-10-19", ["2026-10-16", "2026-10-17", "2026-10-18", "2026-10-19"]),
    ],
)
def test_each_date_of_a_repeat_shows_on_the_schedule_and_the_last_day_is_included(env, every, until, expected):
    make(env, repeat=every, repeat_until=until, where=PLACE)
    assert [d.isoformat() for d in days_of(env)] == expected


def test_an_all_day_entry_repeats_and_keeps_its_last_day(env):
    add_meeting.add_meeting(env.store, env.cfg, "Offsite", FRIDAY, None, repeat="week", repeat_until="2026-10-30")
    assert [d.isoformat() for d in days_of(env, "Offsite")] == ["2026-10-16", "2026-10-23", "2026-10-30"]


def test_the_agenda_says_each_date_is_one_of_a_repeat_with_its_place(env):
    env.cfg.ui.today.agenda_days_ahead = 24
    made = make(env, repeat="week", where=PLACE)
    items = [a for a in agenda(env.store, env.cfg, NOW) if a.title == "Print sync"]
    assert [a.start[:10] for a in items] == ["2026-10-16", "2026-10-23", "2026-10-30", "2026-11-06"]
    assert all(a.own and a.snapshot == made.entry and a.repeats == "week" and a.where == PLACE for a in items)
    assert items[1].occurrence.startswith("2026-10-23T15:00:00")
    assert items[1].end.startswith("2026-10-23T16:00:00")


def test_the_week_and_month_views_read_the_same_days_through_the_api(env):
    make(env, repeat="week", repeat_until="2026-11-06", where=PLACE)
    shown = env.client.get("/api/schedule", params={"from": "2026-10-12", "days": 28}).json()
    days = [d["date"] for d in shown["days"] if any(e["title"] == "Print sync" for e in [*d["all_day"], *d["timed"]])]
    assert days == ["2026-10-16", "2026-10-23", "2026-10-30", "2026-11-06"]
    entry = next(e for d in shown["days"] if d["date"] == "2026-10-23" for e in d["timed"])
    assert entry["repeats"] == "week" and entry["where"] == PLACE and entry["occurrence"].startswith("2026-10-23T15")


def test_the_timeline_has_an_item_for_each_date(env):
    make(env, repeat="week", repeat_until="2026-11-06")
    found = timeline(env.store, env.cfg, NOW, date(2026, 10, 12), "ten_weeks")
    starts = sorted(i.start.isoformat() for lane in found.lanes for i in lane.items if i.title == "Print sync")
    assert starts == ["2026-10-16", "2026-10-23", "2026-10-30", "2026-11-06"]


# ---- one date or the series ----------------------------------------------------------------------------------------


def occurrence_of(env, day):
    entry = next(
        e
        for d in schedule(env.store, env.cfg, NOW, date(2026, 10, 12), 42)
        if d.date.isoformat() == day
        for e in d.timed
        if e.item.title == "Print sync"
    )
    return entry.item.occurrence


def test_one_date_moves_alone_with_undo_and_the_others_stay(env):
    made = make(env, repeat="week", repeat_until="2026-11-06")
    was = occurrence_of(env, "2026-10-23")
    body = {
        "start": "2026-10-24T10:00:00",
        "end": "2026-10-24T11:00:00",
        "read_version": env.store.read().get("event", made.entry).version,
        "occurrence": was,
    }
    moved = env.client.post(f"/api/events/{made.entry}/move", json=body)
    assert moved.status_code == 200 and moved.json()["refused"] is None, moved.text
    assert [d.isoformat() for d in days_of(env)] == ["2026-10-16", "2026-10-24", "2026-10-30", "2026-11-06"]
    data = entry_data(env, made.entry)
    assert data["start"] == f"{FRIDAY}T15:00:00", "the entry itself did not move"
    assert len(data["exceptions"]) == 1 and data["exceptions"][0]["cancelled"] is False
    assert env.client.post(f"/api/changesets/{moved.json()['changeset']}/undo", json={"ops": None}).status_code == 200
    assert [d.isoformat() for d in days_of(env)] == ["2026-10-16", "2026-10-23", "2026-10-30", "2026-11-06"]


def test_one_date_is_called_off_alone_with_undo_and_moving_it_again_replaces_its_exception(env):
    made = make(env, repeat="week", repeat_until="2026-11-06")
    was = occurrence_of(env, "2026-10-30")
    read = lambda: env.store.read().get("event", made.entry).version  # noqa: E731
    off = env.client.post(f"/api/events/{made.entry}/cancel", json={"read_version": read(), "occurrence": was})
    assert off.status_code == 200 and off.json()["refused"] is None, off.text
    assert [d.isoformat() for d in days_of(env)] == ["2026-10-16", "2026-10-23", "2026-11-06"]
    assert env.store.read().get("event", made.entry) is not None
    # Moving that date after it was called off puts one exception there, not two.
    again = env.client.post(
        f"/api/events/{made.entry}/move",
        json={"start": "2026-10-31T09:00:00", "read_version": read(), "occurrence": was},
    )
    assert again.status_code == 200, again.text
    assert len(entry_data(env, made.entry)["exceptions"]) == 1
    assert "2026-10-31" in [d.isoformat() for d in days_of(env)]
    assert env.client.post(f"/api/changesets/{off.json()['changeset']}/undo", json={"ops": None}).status_code == 200


def test_cancelling_without_a_date_removes_the_whole_entry_and_undo_brings_every_date_back(env):
    made = make(env, repeat="week", repeat_until="2026-11-06")
    done = env.client.post(
        f"/api/events/{made.entry}/cancel", json={"read_version": env.store.read().get("event", made.entry).version}
    )
    assert done.status_code == 200 and done.json()["refused"] is None
    assert days_of(env) == []
    assert env.client.post(f"/api/changesets/{done.json()['changeset']}/undo", json={"ops": None}).status_code == 200
    assert len(days_of(env)) == 4


def test_a_date_of_an_entry_that_does_not_repeat_is_refused(env):
    made = make(env)
    version = env.store.read().get("event", made.entry).version
    refused = env.client.post(
        f"/api/events/{made.entry}/cancel", json={"read_version": version, "occurrence": f"{FRIDAY}T15:00:00"}
    )
    assert refused.status_code == 409


def test_the_form_route_takes_a_place_and_a_repeat(env):
    posted = env.client.post(
        "/api/calendar/meetings",
        json={
            "what": "Walk",
            "day": FRIDAY,
            "time": "08:00",
            "where": "The park",
            "repeat": "day",
            "repeat_until": "2026-10-18",
        },
    )
    assert posted.status_code == 200, posted.text
    entry = entry_data(env, posted.json()["entry"])
    assert entry["where"] == "The park" and entry["repeat"] == {"every": "day", "until": "2026-10-18"}
    bad = env.client.post("/api/calendar/meetings", json={"what": "Run", "day": FRIDAY, "repeat_until": "2026-10-18"})
    assert bad.status_code == 409 and "how often" in bad.json()["detail"]


def test_an_entry_that_does_not_repeat_still_lists_once_on_its_day(env):
    make(env, where=PLACE)
    first = date(2026, 10, 12)
    assert [d.date for d in schedule(env.store, env.cfg, NOW, first, 14) if d.timed] == [date(2026, 10, 16)]
    assert CTX is not None


# ---- the series moves as a whole (S-2171) --------------------------------------------------------------------------


@pytest.fixture
def west(env):
    """The same workspace for a person west of UTC, where an evening is the next day in UTC."""
    env.cfg.workspace.user.timezone = "America/Los_Angeles"
    return env


def shown_at(env, title="Print sync", count=42):
    """Each date a title shows on, with the time it shows, in the person's own time."""
    here = env.cfg.workspace.user.timezone
    return [
        datetime.fromisoformat(e.item.start).astimezone(ZoneInfo(here)).strftime("%m-%d %H:%M")
        for d in schedule(env.store, env.cfg, NOW, date(2026, 10, 12), count)
        for e in d.timed
        if e.item.title == title and e.item.start[:10] == d.date.isoformat()
    ]


def change(env, path, **body):
    done = env.client.post(f"/api/events/{path}", json=body)
    assert done.status_code == 200 and done.json()["refused"] is None, done.text
    return done.json()["changeset"]


def test_a_series_moved_as_a_whole_carries_its_called_off_and_moved_dates_and_undo_restores_them(west):
    env = west
    entry = make(env, at="18:00", until_time="19:00", repeat="week", repeat_until="2026-11-20").entry
    read = lambda: env.store.read().get("event", entry).version  # noqa: E731
    change(env, f"{entry}/cancel", read_version=read(), occurrence="2026-10-23T18:00:00")
    change(
        env,
        f"{entry}/move",
        read_version=read(),
        occurrence="2026-10-30T18:00:00",
        start="2026-10-31T10:00:00",
        end="2026-10-31T11:00:00",
    )
    before = shown_at(env)
    assert before == ["10-16 18:00", "10-31 10:00", "11-06 18:00", "11-13 18:00", "11-20 18:00"]
    was = entry_data(env, entry)["exceptions"]
    # The form sends the time in UTC: Thursday the 15th at 17:00 is the 16th there.
    moved = change(
        env,
        f"{entry}/move",
        read_version=read(),
        start="2026-10-16T00:00:00+00:00",
        end="2026-10-16T01:00:00+00:00",
    )
    # A day and an hour earlier: the called-off date stays off, the moved one keeps its distance, clocks change or not.
    assert shown_at(env) == ["10-15 17:00", "10-30 09:00", "11-05 17:00", "11-12 17:00", "11-19 17:00"]
    assert env.client.post(f"/api/changesets/{moved}/undo", json={"ops": None}).status_code == 200
    assert shown_at(env) == before
    assert entry_data(env, entry)["exceptions"] == was


def test_a_monthly_entry_moved_to_another_day_of_the_month_keeps_its_called_off_month(env):
    entry = make(env, day="2026-10-16", repeat="month").entry
    read = lambda: env.store.read().get("event", entry).version  # noqa: E731
    change(env, f"{entry}/cancel", read_version=read(), occurrence="2026-12-16T15:00:00")
    change(
        env, f"{entry}/move", read_version=read(), start="2026-11-20T15:00:00+00:00", end="2026-11-20T16:00:00+00:00"
    )
    assert days_of(env, count=42) == [date(2026, 11, 20)]
    later = own_repeats.dates(entry_data(env, entry), ZoneInfo("UTC"), date(2026, 12, 1), date(2027, 2, 28))
    assert [start.date().isoformat() for start, _, _ in later] == ["2027-01-20", "2027-02-20"]


def test_an_all_day_series_moved_a_day_keeps_its_called_off_date(env):
    entry = add_meeting.add_meeting(env.store, env.cfg, "Offsite", FRIDAY, None, repeat="week").entry
    read = lambda: env.store.read().get("event", entry).version  # noqa: E731
    change(env, f"{entry}/cancel", read_version=read(), occurrence="2026-10-23")
    change(env, f"{entry}/move", read_version=read(), start="2026-10-17")
    assert [d.isoformat() for d in days_of(env, "Offsite", 28)] == ["2026-10-17", "2026-10-31", "2026-11-07"]


def test_what_was_written_down_for_a_date_stays_with_that_date_when_the_series_moves(env):
    entry = make(env, repeat="week").entry
    with env.store.transaction() as tx:
        marks = [{"was": "2026-10-16T15:00:00+00:00", "at": "2026-10-16T17:00:00+00:00"}]
        tx.update("event", entry, {"captured_dates": marks}, CTX, read_version=tx.get("event", entry).version)
    version = env.store.read().get("event", entry).version
    change(
        env, f"{entry}/move", read_version=version, start="2026-10-15T09:00:00+00:00", end="2026-10-15T10:00:00+00:00"
    )
    [mark] = entry_data(env, entry)["captured_dates"]
    assert mark["was"].startswith("2026-10-15T09:00") and mark["at"].startswith("2026-10-16T17:00")


# ---- a running series starts again on a later date (S-2579) --------------------------------------------------------


def it_is(env, at: str) -> None:
    """The moment it is where a series moves: which date the new start stands for depends on the ones still to come."""
    env.store.clock = lambda: f"{at}:00+00:00"
    env.app.state.worker.now = lambda: datetime.fromisoformat(f"{at}:00+00:00")


def running(env, day: str, every: str, *, off=(), moved=(), at="10:00", ends="11:00") -> str:
    """A series that has been going since `day`, with dates called off and moved (to another day, the same time)."""
    entry = make(env, day=day, at=at, until_time=ends, repeat=every).entry
    version = lambda: env.store.read().get("event", entry).version  # noqa: E731
    for was in off:
        change(env, f"{entry}/cancel", read_version=version(), occurrence=f"{was}T{at}:00")
    for was, to in moved:
        times = {"start": f"{to}T{at}:00", "end": f"{to}T{ends}:00"}
        change(env, f"{entry}/move", read_version=version(), occurrence=f"{was}T{at}:00", **times)
    return entry


def move_all(env, entry: str, day: str, at="10:00", ends="11:00") -> str:
    version = env.store.read().get("event", entry).version
    return change(env, f"{entry}/move", read_version=version, start=f"{day}T{at}:00", end=f"{day}T{ends}:00")


def on_days(env, entry: str, last: str, first="2026-12-01") -> list[str]:
    here = ZoneInfo(env.cfg.workspace.user.timezone)
    shown = own_repeats.dates(entry_data(env, entry), here, date.fromisoformat(first), date.fromisoformat(last))
    return [f"{start.astimezone(here):%m-%d}" for start, _, _ in shown]


@pytest.mark.parametrize(
    ("since", "every", "off", "to", "at", "last", "expected"),
    [
        # Mondays, moved to Tuesdays from the next one that is coming: the week that was called off stays so.
        ("2026-12-07", "week", "2027-01-04", "2026-12-29", "10:00", "2027-01-27", ["12-29", "01-12", "01-19", "01-26"]),
        # Every day at a new time, from a later day on.
        ("2026-12-01", "day", "2026-12-28", "2026-12-24", "15:00", "2026-12-30",
         ["12-24", "12-25", "12-26", "12-27", "12-29", "12-30"]),
        # Started one week later, at the same time.
        ("2026-12-14", "week", "2027-01-04", "2026-12-21", "10:00", "2027-01-18", ["12-21", "12-28", "01-11", "01-18"]),
        # Mondays, moved to the Fridays of the same weeks, and to an earlier day of the week.
        ("2026-12-07", "week", "2027-01-04", "2027-01-01", "10:00", "2027-01-22", ["01-01", "01-15", "01-22"]),
        ("2026-12-10", "week", "2027-01-07", "2026-12-28", "10:00", "2027-01-18", ["12-28", "01-11", "01-18"]),
        # Every two weeks: later in the same weeks, and one week on, into the weeks between.
        ("2026-12-07", "two_weeks", "2027-01-04", "2026-12-22", "10:00", "2027-02-02", ["12-22", "01-19", "02-02"]),
        ("2026-12-07", "two_weeks", "2027-01-04", "2026-12-28", "10:00", "2027-02-08", ["12-28", "01-25", "02-08"]),
        # Monthly, from a month that is coming, on another day.
        ("2026-10-16", "month", "2027-02-16", "2026-12-18", "10:00", "2027-04-20",
         ["12-18", "01-18", "03-18", "04-18"]),
        # The first date itself moved a few days, over the end of a week: every other date goes as far (S-2597).
        ("2027-01-01", "week", "2027-01-15", "2027-01-04", "10:00", "2027-01-25", ["01-04", "01-11", "01-25"]),
        ("2027-01-03", "week", "2027-01-17", "2027-01-04", "10:00", "2027-01-25", ["01-04", "01-11", "01-25"]),
        ("2027-01-04", "week", "2027-01-18", "2027-01-03", "10:00", "2027-01-31",
         ["01-03", "01-10", "01-24", "01-31"]),
        ("2027-01-11", "week", "2027-01-25", "2027-01-08", "10:00", "2027-01-29", ["01-08", "01-15", "01-29"]),
        ("2027-01-01", "two_weeks", "2027-01-29", "2027-01-04", "10:00", "2027-02-15", ["01-04", "01-18", "02-15"]),
        # Over the end of a month and of a year, and back.
        ("2026-12-31", "month", "2027-03-31", "2027-01-01", "10:00", "2027-05-01",
         ["01-01", "02-01", "03-01", "05-01"]),
        ("2027-01-02", "month", "2027-03-02", "2026-12-30", "10:00", "2027-04-30",
         ["12-30", "01-30", "03-30", "04-30"]),
    ],
)  # fmt: skip
def test_a_date_called_off_stays_off_when_a_running_series_starts_on_a_later_date(
    env, since, every, off, to, at, last, expected
):
    entry = running(env, since, every, off=[off])
    it_is(env, "2026-12-20T12:00" if every == "two_weeks" else "2026-12-24T12:00")
    before = entry_data(env, entry)
    moved = move_all(env, entry, to, at, "16:00" if at == "15:00" else "11:00")
    assert on_days(env, entry, last) == expected
    assert env.client.post(f"/api/changesets/{moved}/undo", json={"ops": None}).status_code == 200
    assert entry_data(env, entry) == before


def test_a_date_moved_alone_keeps_its_distance_in_its_own_week(env):
    entry = running(env, "2026-12-07", "week", moved=[("2027-01-04", "2027-01-06")])
    move_all(env, entry, "2026-12-29")
    assert on_days(env, entry, "2027-01-19") == ["12-29", "01-07", "01-12", "01-19"]


def test_an_evening_series_behind_utc_keeps_its_dates_over_the_clock_change(west):
    """Mondays at 20:00, which are Tuesdays in UTC, moved to Tuesdays; the clocks change on March 14."""
    env = west
    entry = running(
        env, "2027-02-22", "week", off=["2027-03-15"], moved=[("2027-03-08", "2027-03-10")], at="20:00", ends="21:00"
    )
    before = entry_data(env, entry)
    moved = move_all(env, entry, "2027-03-02", "20:00", "21:00")
    assert on_days(env, entry, "2027-03-31", "2027-02-20") == ["03-02", "03-11", "03-23", "03-30"]
    assert env.client.post(f"/api/changesets/{moved}/undo", json={"ops": None}).status_code == 200
    assert entry_data(env, entry) == before


def test_a_change_with_no_date_in_the_new_pattern_brings_nothing_back_and_loses_no_meeting(env):
    """The dates before the new start are gone. One of them that was moved past it is still on; one that was moved to an
    earlier day is gone with the rest, and a called-off one never comes back when the series starts earlier again."""
    entry = running(
        env, "2026-12-07", "week", off=["2026-12-14"],
        moved=[("2026-12-21", "2026-12-30"), ("2026-12-07", "2026-12-08")],
    )  # fmt: skip
    move_all(env, entry, "2026-12-28")
    assert on_days(env, entry, "2027-01-04") == ["12-28", "12-30", "01-04"]
    move_all(env, entry, "2026-12-07")
    assert on_days(env, entry, "2027-01-04") == ["12-07", "12-28", "12-30", "01-04"]


def test_a_month_without_the_day_keeps_the_meeting_that_was_moved_out_of_it(env):
    entry = running(env, "2027-01-28", "month", off=["2027-04-28"], moved=[("2027-02-28", "2027-03-02")])
    move_all(env, entry, "2027-01-31")
    assert on_days(env, entry, "2027-07-31") == ["01-31", "03-02", "03-31", "05-31", "07-31"]


def test_the_day_the_person_starts_the_series_on_is_on_even_when_that_week_was_called_off(env):
    entry = running(env, "2026-12-07", "week", off=["2026-12-28"])
    move_all(env, entry, "2026-12-29")
    assert on_days(env, entry, "2027-01-05") == ["12-29", "01-05"]
    # A new time alone changes nothing of what is off, the first date included.
    first_off = running(env, "2026-12-07", "week", off=["2026-12-07"])
    move_all(env, first_off, "2026-12-07", "15:00", "16:00")
    assert on_days(env, first_off, "2026-12-14") == ["12-14"]


def test_the_week_begins_on_the_day_the_person_set(env):
    """Sundays that become the Mondays after them stay together only where a week begins on Sunday."""
    env.cfg.ui.schedule.week_starts_on = "sunday"
    entry = running(env, "2026-12-06", "week", off=["2027-01-10"])
    move_all(env, entry, "2026-12-28")
    assert on_days(env, entry, "2027-01-18") == ["12-28", "01-04", "01-18"]


def test_a_called_off_series_given_a_new_date_keeps_its_own_called_off_dates_off(env):
    entry = running(env, "2026-12-07", "week", off=["2027-01-04"])
    with env.store.transaction() as tx:
        tx.update("event", entry, {"cancelled": True}, CTX, read_version=tx.get("event", entry).version)
    version = env.store.read().get("event", entry).version
    body = {"read_version": version, "start": "2026-12-29T10:00:00", "end": "2026-12-29T11:00:00"}
    done = env.client.post(f"/api/events/{entry}/new-date", json=body)
    assert done.status_code == 200, done.text
    assert on_days(env, entry, "2027-01-19") == ["12-29", "01-12", "01-19"]


# ---- which meeting each date of a moved series is (S-2612) ----------------------------------------------------------

HERE = ZoneInfo("America/New_York")
THURSDAY = datetime(2026, 12, 24, 14, 0, tzinfo=UTC)  # nine in the morning


def _days(data, last=date(2027, 6, 30)) -> list[date]:
    return [start.astimezone(HERE).date() for start, _, _ in own_repeats.dates(data, HERE, date(2026, 10, 1), last)]


def _at(day: date, hour=10) -> str:
    return datetime.combine(day, time(hour), HERE).isoformat()


@pytest.mark.parametrize("every", ["week", "two_weeks", "month"])
@pytest.mark.parametrize("opens", ["the next one", "the one after it", "no date"])
def test_every_meeting_still_to_come_moves_as_far_whenever_the_series_began(every, opens):
    """First dates from today to two times back, moved by every distance shorter than the time between two dates. The
    next one or the one after it is the date the person opened, or none is named and the next one is meant."""
    apart = own_repeats.BETWEEN[every]
    far = apart if opens != "no date" or every != "month" else 15
    for back in range(2 * apart + 1):
        first = date(2026, 12, 24) - timedelta(days=back)
        plain = {"start": _at(first), "end": _at(first, 11), "repeat": {"every": every}, "exceptions": []}
        old = [d for d in _days(plain) if d >= date(2026, 12, 24)]
        if every == "month" and first.day > 28:
            continue  # a month without the day has its own test
        coming, second, third = old[0], old[1], old[2]
        data = {**plain, "captured_dates": [{"was": _at(first), "at": THURSDAY.isoformat()}]}
        data["exceptions"] = [
            {"was": _at(third), "cancelled": True},
            {"was": _at(old[3]), "start": _at(old[3] + timedelta(days=1)), "end": None},
        ]
        opened = {"the next one": coming, "the one after it": second, "no date": None}[opens]
        for by in range(1 - far, far):
            to = (opened or coming) + timedelta(days=by)
            if by == 0 or (opened or coming) + timedelta(days=by) < date(2026, 12, 24) or to.day > 28:
                continue
            start, moves = _at(to, 12), None
            if opened is not None:
                begins, moves = own_repeats.moved_start(
                    data, _at(opened), datetime.combine(to, time(12), HERE), HERE, THURSDAY
                )
                start = begins.isoformat()
            new = {**data, "start": start, "end": None}
            new |= own_repeats.carried(data, start, HERE, THURSDAY, 0, moves)
            case = (every, opens, back, by)
            fresh = _days({"start": start, "end": None, "repeat": {"every": every}, "exceptions": []})
            shown = _days(new)
            # The meetings still to come are the same ones in the same order: the third is off, the fourth a day later.
            assert shown[:2] == fresh[:2], case
            assert shown[2:4] == [fresh[3] + timedelta(days=1), fresh[4]], case
            assert fresh[old.index(opened or coming)] == to, case
            notes = own_repeats.stands_for(data, start, HERE, THURSDAY, 0, moves=moves, onto_start=True)
            assert [notes(d) for d in old[:4]] == fresh[:4], case
            assert first >= date(2026, 12, 24) or notes(first) is None, case
            marks = [date.fromisoformat(m["was"][:10]) for m in new["captured_dates"]]
            assert first >= date(2026, 12, 24) or fresh[0] not in marks or fresh[0] == first, case


def test_the_date_the_person_opened_is_the_one_that_moves_and_none_before_it_is_lost(env):
    """A Wednesday series begun yesterday, opened at its second meeting still to come and moved to the Tuesday before:
    the next meeting moves with it, the one called off stays off, and one Undo puts all of it back."""
    entry = running(env, "2026-12-23", "week", off=["2027-01-13"])
    it_is(env, "2026-12-24T12:00")
    before = entry_data(env, entry)
    version = env.store.read().get("event", entry).version
    moved = change(
        env, f"{entry}/move", read_version=version, opened="2027-01-06T10:00:00+00:00",
        start="2027-01-05T11:00:00+00:00", end="2027-01-05T12:00:00+00:00",
    )  # fmt: skip
    assert on_days(env, entry, "2027-01-31") == ["12-29", "01-05", "01-19", "01-26"]
    assert entry_data(env, entry)["end"].startswith("2026-12-29T12:00")
    assert env.client.post(f"/api/changesets/{moved}/undo", json={"ops": None}).status_code == 200
    assert entry_data(env, entry) == before


@pytest.mark.parametrize(
    ("since", "every", "last", "expected"),
    [
        ("2026-12-09", "week", "2027-01-13", ["12-09", "12-16", "12-23", "12-30", "01-13"]),
        ("2026-12-28", "day", "2026-12-31", ["12-28", "12-29", "12-30", "12-31"]),
    ],
)
def test_a_new_time_alone_keeps_the_dates_before_the_one_opened(env, since, every, last, expected):
    entry = running(env, since, every, off=["2027-01-06"])
    it_is(env, "2026-12-24T12:00")
    version = env.store.read().get("event", entry).version
    change(
        env, f"{entry}/move", read_version=version, opened="2026-12-30T10:00:00+00:00",
        start="2026-12-30T15:00:00+00:00", end="2026-12-30T16:00:00+00:00",
    )  # fmt: skip
    assert on_days(env, entry, last) == expected


def test_the_first_date_changed_in_the_entrys_details_is_the_one_that_moves(env):
    """Edit details shows the date the entry holds, here one already over, and what is typed there is about that date:
    the others move as far as it did, the called-off one with them, and Undo puts all of it back."""
    entry = running(env, "2026-12-21", "week", off=["2027-01-04"])
    it_is(env, "2026-12-24T12:00")
    before, found = entry_data(env, entry), env.store.read().get("event", entry)
    saved = env.client.post(
        "/api/records/edit",
        json={
            "kind": "event", "id": entry, "read_version": found.version,
            "fields": {"start": "2026-12-25T10:00:00", "end": "2026-12-25T11:00:00"},
        },
    )  # fmt: skip
    assert saved.status_code == 200, saved.text
    assert on_days(env, entry, "2027-01-20") == ["12-25", "01-01", "01-15"]
    undone = env.client.post(f"/api/changesets/{saved.json()['changeset']}/undo", json={"ops": None})
    assert undone.status_code == 200 and entry_data(env, entry) == before


@pytest.mark.parametrize("every", ["week", "two_weeks", "month"])
@pytest.mark.parametrize("alone", ["called off", "moved"])
def test_a_change_to_the_next_date_alone_stays_when_a_later_date_moves_every_date(every, alone):
    """The next meeting is off, or on another day, and the person moves the one after it with every other date: the next
    one is still off, or still moved, however far they go."""
    for back in (0, 3, 6):
        first = date(2026, 12, 24) - timedelta(days=back)
        plain = {"start": _at(first), "end": _at(first, 11), "repeat": {"every": every}, "exceptions": []}
        old = [d for d in _days(plain) if d >= date(2026, 12, 24)]
        change = (
            {"cancelled": True} if alone == "called off" else {"start": _at(old[0] + timedelta(days=1)), "end": None}
        )
        data = {**plain, "exceptions": [{"was": _at(old[0]), **change}]}
        for by in (-3, -1, 1, 3):
            to = old[1] + timedelta(days=by)
            if to.day > 28 or old[0] + timedelta(days=by) < date(2026, 12, 24):
                continue
            begins, moves = own_repeats.moved_start(
                data, _at(old[1]), datetime.combine(to, time(12), HERE), HERE, THURSDAY
            )
            start = begins.isoformat()
            new = {**data, "start": start, "end": None}
            new |= own_repeats.carried(data, start, HERE, THURSDAY, 0, moves, worked_out=begins.date() != to)
            fresh = _days({"start": start, "end": None, "repeat": {"every": every}, "exceptions": []})
            expected = fresh[1:3] if alone == "called off" else [fresh[0] + timedelta(days=1), *fresh[1:2]]
            assert _days(new)[:2] == expected, (every, alone, back, by)


def test_the_next_date_called_off_stays_off_when_the_one_after_it_moves_every_date(env):
    entry = running(env, "2026-12-23", "week", off=["2026-12-30"])
    it_is(env, "2026-12-24T12:00")
    version = env.store.read().get("event", entry).version
    change(
        env, f"{entry}/move", read_version=version, opened="2027-01-06T10:00:00+00:00",
        start="2027-01-07T10:00:00+00:00", end="2027-01-07T11:00:00+00:00",
    )  # fmt: skip
    assert on_days(env, entry, "2027-01-31", "2026-12-24") == ["01-07", "01-14", "01-21", "01-28"]


def test_the_date_the_details_showed_is_the_one_that_moves(env):
    """A Monday series long under way, its next date off. Its details show the coming Monday, and the day typed there is
    that one's: the called-off date stays off, whatever is nearer to the first date of all."""
    entry = running(env, "2026-12-21", "week", off=["2027-01-04"])
    it_is(env, "2026-12-24T12:00")
    before, found = entry_data(env, entry), env.store.read().get("event", entry)

    def save(**fields):
        body = {"kind": "event", "id": entry, "read_version": found.version, "opened": "2026-12-28T10:00:00+00:00"}
        return env.client.post("/api/records/edit", json={**body, "fields": fields})

    saved = save(start="2026-12-29T10:00:00", end="2026-12-29T11:00:00")
    assert saved.status_code == 200, saved.text
    assert on_days(env, entry, "2027-01-20", "2026-12-24") == ["12-29", "01-12", "01-19"]
    undone = env.client.post(f"/api/changesets/{saved.json()['changeset']}/undo", json={"ops": None})
    assert undone.status_code == 200 and entry_data(env, entry) == before


def test_a_new_time_typed_in_the_details_keeps_the_dates_already_held(env):
    entry = running(env, "2026-12-09", "week")
    it_is(env, "2026-12-24T12:00")
    found = env.store.read().get("event", entry)
    saved = env.client.post(
        "/api/records/edit",
        json={
            "kind": "event", "id": entry, "read_version": found.version, "opened": "2026-12-30T10:00:00+00:00",
            "fields": {"start": "2026-12-30T15:00:00", "end": "2026-12-30T16:00:00"},
        },
    )  # fmt: skip
    assert saved.status_code == 200, saved.text
    assert on_days(env, entry, "2027-01-06") == ["12-09", "12-16", "12-23", "12-30", "01-06"]
    data = entry_data(env, entry)
    assert (data["start"], data["end"]) == ("2026-12-09T15:00:00", "2026-12-09T16:00:00")


def test_the_prep_note_and_the_written_up_mark_of_a_held_meeting_never_reach_the_new_first_one():
    """A Friday series held once, moved to Thursday: the meeting that was held stays the one written up."""
    data = {
        "start": _at(date(2026, 12, 18)), "end": None, "repeat": {"every": "week"},
        "exceptions": [{"was": _at(date(2026, 12, 18)), "cancelled": True}],
        "captured_dates": [{"was": _at(date(2026, 12, 18)), "at": "2026-12-18T17:00:00+00:00"}],
    }  # fmt: skip
    start = _at(date(2026, 12, 24), 12)
    new = {**data, "start": start, **own_repeats.carried(data, start, HERE, THURSDAY)}
    assert _days(new)[:3] == [date(2026, 12, 24), date(2026, 12, 31), date(2027, 1, 7)]
    assert new["captured_dates"] == data["captured_dates"]
