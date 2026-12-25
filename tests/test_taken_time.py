"""What takes the person's time, read one way (design 6.32, 6.33): the times offered for an invitation, the time left in
the day, the clashes and the lists all go by `engine.day_calendar`. The person here is west of UTC, where an evening is
the next day in UTC. Names come from the fixtures; the day moves with the clock the test passes in."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from engine import brief, day_capacity, day_clashes, propose_times
from engine.connectors import EventDetails
from engine.connectors.calendar import CalendarSettings, read_calendar
from engine.schedule import schedule
from engine.storage import Store, WriteContext
from engine.today import agenda
from engine.workspace import init_workspace
from tests.conftest import DEMO_B
from tests.test_ics_full import NOW as ICS_NOW
from tests.test_ics_full import calendar_of, context, single, source, weekly  # noqa: F401

HERE = ZoneInfo("America/Los_Angeles")
NOW = datetime(2026, 10, 19, 9, 0, tzinfo=HERE)  # a Monday morning
TODAY = NOW.date()
_TEST = WriteContext(actor="pm", trust="trusted", op="test.taken")


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={"workspace.user.timezone": HERE.key})
    cfg.watch.propose_slots = 200
    store = Store(ws.db_path, cfg=cfg, clock=lambda: NOW.isoformat())
    yield ws, cfg, store
    store.close()


def at(offset: int, hour: int, minute: int = 0) -> datetime:
    return datetime(TODAY.year, TODAY.month, TODAY.day, hour, minute, tzinfo=HERE) + timedelta(days=offset)


def make(store, kind, **data) -> str:
    with store.transaction() as tx:
        return tx.create(kind, data, _TEST).id


def entry(store, title, start, end=None, **more) -> str:
    text = [x.isoformat() if x is not None else None for x in (start, end)]
    return make(store, "event", trust="trusted", title=title, start=text[0], end=text[1], **more)


def edit(store, kind, record_id, **fields) -> None:
    with store.transaction() as tx:
        found = tx.get(kind, record_id)
        tx.update(kind, record_id, fields, _TEST, read_version=found.version)


def invitation(store) -> str:
    """A half-hour invitation in the evening, outside the working day, to propose another time for."""
    return entry(store, "Planning call", at(1, 21), at(1, 21, 30))


def offered(store, cfg, about, now=NOW) -> list[datetime]:
    """When each offered time starts. One gap gives one offer, its start: what blocks a morning moves the first one."""
    return [s.start.astimezone(HERE) for s in propose_times.slots(store, cfg, now, about)]


def first_of(starts, day) -> str | None:
    return next((s.strftime("%H:%M") for s in starts if s.date() == day), None)


def test_every_date_of_a_repeating_entry_is_taken_when_times_are_offered(env):
    _, cfg, store = env
    about = invitation(store)
    opens = first_of(offered(store, cfg, about), TODAY + timedelta(days=8))
    entry(store, "Team stand-in", at(-13, 8), at(-13, 11), repeat={"every": "week"})  # a Tuesday, since two weeks ago
    starts = offered(store, cfg, about)
    assert opens is not None and opens < "11:00"
    assert first_of(starts, TODAY + timedelta(days=1)) == "11:00"
    assert first_of(starts, TODAY + timedelta(days=8)) == "11:00"
    # A date the person moved is taken where it is now, and one they called off is free.
    event = next(e for e in store.read().list("event") if e.data["title"] == "Team stand-in")
    was = at(8, 8).isoformat()
    edit(store, "event", event.id, exceptions=[{"was": was, "cancelled": True}])
    assert first_of(offered(store, cfg, about), TODAY + timedelta(days=8)) == opens


def test_a_repeating_entry_kept_only_for_the_brief_still_takes_its_time_on_every_date(env):
    _, cfg, store = env
    cfg.steward.meetings.standup_days_ahead = 3
    about = invitation(store)
    entry(store, "Daily huddle", at(1, 8), at(1, 11), repeat={"every": "week"}, role="brief_only")
    starts = offered(store, cfg, about)
    assert first_of(starts, TODAY + timedelta(days=8)) == "11:00"
    later = agenda(store, cfg, NOW, through=TODAY + timedelta(days=8), start=TODAY + timedelta(days=8))
    assert "Daily huddle" not in [i.title for i in later], "the schedule still shows only the next few of them"


def test_a_stay_a_free_entry_and_one_called_off_or_dropped_take_no_time(env):
    _, cfg, store = env
    about = invitation(store)
    free, left = offered(store, cfg, about), day_capacity.free_minutes(store, cfg, NOW)
    entry(store, "Hotel stay", at(0, 7), at(3, 12), window=True)
    entry(store, "Lunch hold", at(0, 8), at(0, 12), free=True)
    entry(store, "Old review", at(0, 8), at(0, 12), cancelled=True)
    entry(store, "Not needed", at(0, 8), at(0, 12), dropped="2026-10-18")
    entry(store, "Said no", at(0, 8), at(0, 12), response="declined")
    assert offered(store, cfg, about) == free
    assert day_capacity.free_minutes(store, cfg, NOW) == left
    entry(store, "Workshop", at(0, 10), at(0, 11))
    assert day_capacity.free_minutes(store, cfg, NOW) == left - 60


def test_an_all_day_entry_takes_its_days_when_times_are_offered_and_not_from_the_days_minutes(env):
    _, cfg, store = env
    about = invitation(store)
    left = day_capacity.free_minutes(store, cfg, NOW)
    entry(store, "Offsite", TODAY, TODAY + timedelta(days=1))
    starts = offered(store, cfg, about)
    assert first_of(starts, TODAY) is None and first_of(starts, TODAY + timedelta(days=1)) is None
    assert first_of(starts, TODAY + timedelta(days=2)) is not None
    assert day_capacity.free_minutes(store, cfg, NOW) == left


def test_an_evening_that_ends_at_midnight_is_on_that_day_and_not_on_the_next(env):
    _, cfg, store = env
    entry(store, "Late show", at(0, 20), at(1, 0))
    entry(store, "Last train", at(0, 0), at(0, 0))  # an entry at midnight itself is that day's
    listed = agenda(store, cfg, NOW, through=TODAY + timedelta(days=1), start=TODAY - timedelta(days=1))
    assert {i.title: i.days for i in listed} == {"Late show": [TODAY], "Last train": [TODAY]}
    shown = schedule(store, cfg, NOW, TODAY, 2)
    assert [[e.item.title for e in d.timed] for d in shown] == [["Last train", "Late show"], []]


def test_no_time_is_offered_on_a_holiday_or_a_day_the_person_is_away(env):
    _, cfg, store = env
    about = invitation(store)
    before_the_holiday = datetime(2026, 11, 23, 9, 0, tzinfo=HERE)
    edit(store, "person", cfg.workspace.user.person, away=[{"start": "2026-12-01", "end": "2026-12-02"}])
    days = {s.date() for s in offered(store, cfg, about, before_the_holiday)}
    assert not days & {date(2026, 11, 26), date(2026, 12, 1), date(2026, 12, 2)}
    assert {date(2026, 11, 25), date(2026, 11, 30), date(2026, 12, 3)} <= days


def test_the_next_working_day_is_past_a_holiday_and_the_days_the_person_is_away(env):
    _, cfg, store = env
    me = cfg.workspace.user.person
    wednesday = date(2026, 11, 25)
    assert day_capacity.next_workday(store.read(), cfg, wednesday) != date(2026, 11, 26)
    edit(store, "person", me, away=[{"start": "2026-11-27", "end": "2026-12-01", "label": "vacation"}])
    assert day_capacity.next_workday(store.read(), cfg, wednesday) == date(2026, 12, 2)
    thanksgiving = datetime(2026, 11, 26, 9, 0, tzinfo=HERE)
    assert day_capacity.free_minutes(store, cfg, thanksgiving) is None, "a holiday has no working time to count"
    # Away with no return date: there is no day they work in sight, so it is the next day of their week.
    edit(store, "person", me, away=[{"start": "2026-11-27", "open": True}])
    assert day_capacity.next_workday(store.read(), cfg, date(2026, 11, 27)) == date(2026, 11, 30)


def test_the_invitation_being_answered_and_its_copy_on_another_calendar_do_not_block_its_own_time(env):
    _, cfg, store = env
    for name in ("work", "home"):
        for key, day in (("meet", 1), ("other", 2)):
            start, end = at(day, 8).isoformat(), at(day, 11).isoformat()
            event = {"start": start, "end": end, "uid": f"{key}@example.com", "entries": True}
            make(store, "snapshot", source=name, key=key, title=key, content_hash="h", seen_at=start, event=event)
            entry(store, key, at(day, 8), at(day, 11), source=name, key=key)
    about = next(e.id for e in store.read().list("event") if e.data.get("key") == "meet")
    cfg.watch.propose_round_minutes = 30
    starts = offered(store, cfg, about)
    assert first_of(starts, TODAY + timedelta(days=1)) < "11:00"
    assert first_of(starts, TODAY + timedelta(days=2)) == "11:00"


def test_an_event_its_calendar_shows_as_free_makes_no_clash_and_says_why(env):
    _, cfg, store = env
    entry(store, "Vendor visit", at(0, 10), at(0, 11))
    entry(store, "Reading hour", at(0, 10), at(0, 11), free=True)
    found, left_out = day_clashes.in_range_with_left_out(store, cfg, NOW, TODAY, TODAY)
    assert found == [] and [x.reason for x in left_out] == ["free"]


# ---- what the calendar file says -----------------------------------------------------------------------------------


def busy_lines(uid, *lines):
    base = single(uid, "20300306T150000Z", "20300306T160000Z", uid)
    return base.replace("END:VEVENT\n", "".join(f"{x}\n" for x in lines) + "END:VEVENT\n")


@pytest.mark.parametrize(
    "lines, free",
    [
        ((), None),
        (("TRANSP:TRANSPARENT",), True),
        (("TRANSP:OPAQUE",), False),
        (("X-MICROSOFT-CDO-BUSYSTATUS:FREE",), True),
        (("TRANSP:OPAQUE", "X-MICROSOFT-CDO-BUSYSTATUS:FREE"), True),
        (("TRANSP:TRANSPARENT", "X-MICROSOFT-CDO-BUSYSTATUS:OOF"), False),
        (("TRANSP:TRANSPARENT", "X-MICROSOFT-CDO-BUSYSTATUS:SOMETHING"), True),
    ],
)
def test_the_calendar_file_says_whether_the_person_is_free(tmp_path, lines, free):
    path = tmp_path / "one.ics"
    path.write_text(calendar_of(busy_lines("a", *lines)), encoding="utf-8")
    (item,) = read_calendar(CalendarSettings(file=str(path)), {}, context(tmp_path)).items
    assert item.event.free is free
    assert EventDetails.from_dict({"start": item.event.start}).free is None  # an item saved before this was read


def test_an_entry_kept_from_a_calendar_carries_free_and_one_date_can_say_otherwise(source):  # noqa: F811
    _, cfg, store, put = source
    series = weekly("20300305T150000Z", "20300305T160000Z").replace("SUMMARY", "TRANSP:TRANSPARENT\nSUMMARY")
    busy_date = (
        "BEGIN:VEVENT\nUID:sync-1@calendar.example.com\nDTSTAMP:20300301T080000Z\nRECURRENCE-ID:20300312T150000Z\n"
        "DTSTART:20300312T150000Z\nDTEND:20300312T160000Z\nTRANSP:OPAQUE\nSUMMARY:Weekly sync\nEND:VEVENT\n"
    )
    put(calendar_of(series, busy_date))
    kept = sorted(store.read().find("event", {"source": "calendar"}), key=lambda e: e.data["start"])
    assert [bool(e.data.get("free")) for e in kept] == [True, False, True]
    items = agenda(store, cfg, ICS_NOW, through=date(2030, 3, 20), start=date(2030, 3, 4))
    assert [i.free for i in items if i.title == "Weekly sync"] == [True, False, True]
    versions = [e.version for e in kept]
    put(calendar_of(series, busy_date), ICS_NOW + timedelta(hours=1))
    assert [store.read().get("event", e.id).version for e in kept] == versions, "nothing changed, nothing written"


def test_a_moved_meeting_that_no_longer_overlaps_a_free_entry_says_no_clash_was_cleared(env):
    _, _, store = env
    moved = entry(store, "Site visit", at(1, 10), at(1, 11))
    entry(store, "Reading hour", at(1, 10), at(1, 11), free=True)
    standing = entry(store, "Budget call", at(-6, 10), at(-6, 11), repeat={"every": "week"})
    read = SimpleNamespace(view=store.read(), here=HERE)
    found = brief._overlapping(read, moved, (at(1, 10), at(1, 11)))
    assert [e.id for e in found] == [standing], "a date of a repeating entry counts, a free one doesn't"
