"""The one reader of the dates of meetings (`engine/meeting_dates.py`, design 6.32): each date once, whatever holds it
(a connected calendar's entry for each date, the person's own entry with a rule, one invitation on two calendars), with
the meeting it is a date of, and nothing worked out outside the span asked for. The calendars are real files."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from engine import add_meeting, meeting_dates, own_repeats
from tests.repeating_calendar import START, TEST, Calendars, meeting

HERE = ZoneInfo("UTC")


@pytest.fixture
def two(tmp_path):
    made = Calendars(tmp_path, "work", "home")
    yield made
    made.store.close()


def at(day, hour=9):
    return datetime(2030, 3, day, hour, 0, tzinfo=UTC)


def dates(env, first, last, **more):
    return meeting_dates.between(env.store.read(), HERE, first, last, **more)


def test_a_series_gives_each_date_once_and_all_its_dates_are_one_meeting(two):
    two.write("work", meeting())
    two.read_each_morning(START, 5)
    found = dates(two, at(10), at(31))
    assert [d.start for d in found] == [at(11), at(18), at(25)]
    assert len({d.family for d in found}) == 1 and all(len(d.copies) == 1 for d in found)


def test_one_series_on_two_calendars_gives_each_date_once_with_both_entries_and_one_meeting(two):
    two.write("work", meeting())
    two.write("home", meeting())
    two.read_each_morning(START, 3)
    found = dates(two, at(10), at(31))
    assert [d.start for d in found] == [at(11), at(18), at(25)] and len({d.family for d in found}) == 1
    assert [sorted(c.data["source"] for c in d.copies) for d in found] == [["home", "work"]] * 3


def test_a_date_one_calendar_moved_and_the_other_has_not_heard_of_is_two_dates_of_one_meeting(two):
    two.write("work", meeting(changed=[("20300318T090000Z", "20300319T140000Z", "20300319T150000Z")]))
    two.write("home", meeting())
    two.read(START)
    found = dates(two, at(17), at(20))
    assert [d.start for d in found] == [at(18), at(19, 14)] and len({d.family for d in found}) == 1


def test_two_meetings_at_one_time_and_two_entries_of_one_calendar_are_never_joined(two):
    two.write("work", meeting(), meeting(uid="other@calendar.example.com", title="Dock check"))
    two.read(START)
    found = dates(two, at(11, 8), at(11, 12))
    assert len(found) == 2 and len({d.family for d in found}) == 2


def test_a_date_called_off_on_one_calendar_is_read_from_the_one_that_still_has_it(two):
    two.write("work", meeting())
    two.write("home", meeting())
    two.read(START)
    (one,) = dates(two, at(11, 8), at(11, 12))
    first = one.entry
    with two.store.transaction() as tx:
        tx.update("event", first.id, {"cancelled": True}, TEST, read_version=first.version)
    (one,) = dates(two, at(11, 8), at(11, 12))
    assert one.entry.id != first.id and {c.id for c in one.copies} == {one.entry.id, first.id}


def test_the_entry_a_side_may_name_stands_for_the_date_when_there_is_one(two):
    two.write("work", meeting())
    two.write("home", meeting())
    two.read(START)
    for name in ("work", "home"):
        (one,) = dates(two, at(11, 8), at(11, 12), ours=lambda e, name=name: e.data["source"] == name)
        assert one.entry.data["source"] == name


def test_the_persons_own_repeating_meeting_gives_its_dates_in_the_span_with_when_its_rule_had_them(two):
    own = add_meeting.add_meeting(two.store, two.cfg, "Print sync", "2030-03-12", "09:00", repeat="week").entry
    found = dates(two, at(18), at(27))
    assert [(d.entry.id, d.start, d.was) for d in found] == [
        (own, at(19), "2030-03-19T09:00:00+00:00"),
        (own, at(26), "2030-03-26T09:00:00+00:00"),
    ]


def test_nothing_is_worked_out_for_a_date_outside_the_span(two, monkeypatch):
    """The rule of a repeating meeting is expanded over the days asked for only, and a date that only touches the span
    (it ended as the span began) is not in it."""
    add_meeting.add_meeting(two.store, two.cfg, "Print sync", "2030-03-12", "09:00", repeat="day")
    asked = []
    real = own_repeats.dates

    def watched(data, here, first, last):
        asked.append((last - first).days)
        return real(data, here, first, last)

    monkeypatch.setattr(own_repeats, "dates", watched)
    found = dates(two, at(20, 10), at(21, 9))
    assert [d.start for d in found] == [at(21)] and max(asked) <= 3


def test_an_all_day_date_and_a_timed_one_at_midnight_are_not_one(two):
    timed = meeting(start="20300311T000000Z", end="20300311T010000Z", rule=None)
    all_day = meeting(rule=None).replace("DTSTART:20300311T090000Z", "DTSTART;VALUE=DATE:20300311")
    two.write("work", timed)
    two.write("home", all_day.replace("DTEND:20300311T100000Z", "DTEND;VALUE=DATE:20300312"))
    two.read(START)
    assert len(dates(two, at(10, 23), at(11, 23))) == 2


def test_which_date_was_next_and_which_had_ended_at_a_moment():
    data = {"title": "Print sync", "start": "2030-03-12T09:00:00", "end": "2030-03-12T10:00:00"}
    data["repeat"] = {"every": "week"}
    during = at(12) + timedelta(minutes=30)
    assert meeting_dates.coming_at(data, HERE, during)[:10] == "2030-03-12"
    assert meeting_dates.ended_at(data, HERE, during) is None
    assert meeting_dates.ended_at(data, HERE, at(20))[:10] == "2030-03-19"


def test_the_dates_of_a_late_evening_meeting_are_told_apart_by_the_persons_own_day_through_the_change_of_clocks():
    """A date written in UTC falls on the next day there; the week the clocks go back has no two dates on one day."""
    eastern = ZoneInfo("America/New_York")
    late = {
        "title": "Evening check",
        "start": "2030-10-31T03:30:00+00:00",
        "end": "2030-10-31T03:45:00+00:00",
        "repeat": {"every": "day"},
    }
    found = [was for _, _, was in meeting_dates.occurrences(late, eastern, date(2030, 10, 30), date(2030, 11, 6))]
    assert len(found) == 8
    same = [(a, b) for a in found for b in found if a != b and meeting_dates.same_date(a, b, eastern)]
    assert same == []
    assert meeting_dates.same_date(found[0], "2030-10-30T23:30:00-04:00", eastern)
    assert not meeting_dates.same_date(found[0], None, eastern) and not meeting_dates.same_date(
        "no day", "no day", eastern
    )
