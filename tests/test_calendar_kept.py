"""One field that can't be read never calls a real meeting off (design 6.4, "Calendars"; S-1948). An event or a series
that can't be worked out in one read keeps every date it had and is named to the person once, while a real cancellation
beside it is still told. Read through a source's own read, ordinary, odd, odd and ordinary again, with a promise due at
one of the dates. No network and no AI."""

from __future__ import annotations

from datetime import timedelta

import pytest

from engine.connectors import ConnectorContext
from engine.connectors.calendar import CalendarSettings, read_calendar
from engine.today import agenda
from tests.test_calendar_gone import (  # noqa: F401  (`calendar` is the fixture)
    NOW,
    all_day,
    at,
    calendar,
    calendar_of,
    event,
)

STANDUP = event("standup-1@example.com", "Standup", at(4, 16), hours=0.5, rule="FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR")
REVIEW = event("review-1@example.com", "Weekly review", at(1, 15).replace(month=1), rule="FREQ=WEEKLY;BYDAY=TU")
SUPPLIER = event("supplier-1@example.com", "Supplier call", at(6))
GUEST = event("detached-1@example.com", "Guest slot", at(6, 13), more="RECURRENCE-ID:20300306T130000Z\n")
#: A series whose rule ended in January; its one date still ahead is an extra one.
LECTURE = event(
    "lecture-1@example.com",
    "Lecture",
    at(7, 11).replace(month=1),
    rule="FREQ=WEEKLY;COUNT=2",
    more="RDATE:20300313T110000Z\n",
)
#: A series with one of its dates moved an hour.
PLANNING = event("planning-1@example.com", "Planning", at(5, 9), rule="FREQ=WEEKLY;BYDAY=TU")
PLANNING_MOVED = event(
    "planning-1@example.com", "Planning", at(12, 10), more="RECURRENCE-ID:20300312T090000Z\nSEQUENCE:1\n"
)
BOARD = event("board-1@example.com", "Board prep", at(11))
DENTIST = event("dentist-1@example.com", "Dentist", at(7))
HOLIDAY = all_day("holiday-1@example.com", "Office closed", 15)
FAR = event("far-1@example.com", "Quarter end", at(29))
EVENTS = (STANDUP, REVIEW, SUPPLIER, GUEST, LECTURE, PLANNING, PLANNING_MOVED, BOARD, DENTIST, HOLIDAY, FAR)


def swap(text: str, old: str, new: str) -> str:
    assert old in text
    return text.replace(old, new)


def standup(old: str, new: str) -> tuple[str, str]:
    return STANDUP, swap(STANDUP, old, new)


RULE = "RRULE:FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR\n"
#: What one field of one event says for one read, as (the event as it was, the event as it is now): the auditor's cases
#: by their numbers, then the same harm through other fields. With the day the promise is due at and the id named.
ODD = {
    "t01 a left-out date that is no date": (*standup(RULE, RULE + "EXDATE:Christmas\n"), "Standup", 12),
    "t02 a left-out day for a timed series": (*standup(RULE, RULE + "EXDATE;VALUE=DATE:20300319\n"), "Standup", 12),
    "t03 the 99th Monday": (*standup(RULE, "RRULE:FREQ=MONTHLY;BYDAY=99MO\n"), "Standup", 12),
    "t04 a count and an end": (
        *standup(RULE, RULE.strip() + ";COUNT=40;UNTIL=20301231T000000Z\n"),
        "Standup",
        12,
    ),
    "s08 no id": (SUPPLIER, swap(SUPPLIER, "UID:supplier-1@example.com\n", ""), "Supplier call", 6),
    "s09 an empty id": (SUPPLIER, swap(SUPPLIER, "UID:supplier-1@example.com", "UID:"), "Supplier call", 6),
    "s17 a detached date that says no date": (
        GUEST,
        swap(GUEST, "RECURRENCE-ID:20300306T130000Z", "RECURRENCE-ID:whenever"),
        "Guest slot",
        6,
    ),
    "a rule that says nothing": (*standup(RULE, "RRULE:garbage\n"), "Standup", 12),
    "an empty rule": (REVIEW, swap(REVIEW, "RRULE:FREQ=WEEKLY;BYDAY=TU", "RRULE:"), "Weekly review", 12),
    "a rule this app can't follow": (*standup(RULE, "RRULE:FREQ=WEEKLY;BYWEEKNO=11\n"), "Standup", 12),
    "an extra date that is no date": (*standup(RULE, RULE + "RDATE:soon\n"), "Standup", 12),
    "a left-out date in a series begun in January": (
        REVIEW,
        swap(REVIEW, "SUMMARY", "EXDATE:Christmas\nSUMMARY"),
        "Weekly review",
        12,
    ),
    "the extra date of a series whose rule ended": (
        LECTURE,
        swap(LECTURE, "RDATE:20300313T110000Z", "RDATE:soon"),
        "Lecture",
        13,
    ),
    "a single event given a rule that can't be read": (
        SUPPLIER,
        swap(SUPPLIER, "SUMMARY", "RRULE:FREQ=MONTHLY;BYDAY=99MO\nSUMMARY"),
        "Supplier call",
        6,
    ),
    "a series with no id": (PLANNING, swap(PLANNING, "UID:planning-1@example.com\n", ""), "Planning", 12),
    "no id and another title": (
        SUPPLIER,
        swap(swap(SUPPLIER, "UID:supplier-1@example.com\n", ""), "Supplier call", "Call with the supplier"),
        "Supplier call",
        6,
    ),
    "no id and a start that can't be read": (
        SUPPLIER,
        swap(swap(SUPPLIER, "UID:supplier-1@example.com\n", ""), "DTSTART:20300306T100000Z", "DTSTART:garbage"),
        "Supplier call",
        6,
    ),
    "nothing left of the event": (SUPPLIER, "BEGIN:VEVENT\nDTSTAMP:20300301T080000Z\nEND:VEVENT\n", "Supplier call", 6),
    "another id and a start that can't be read": (
        SUPPLIER,
        swap(swap(SUPPLIER, "UID:supplier-1@", "UID:renamed-7@"), "DTSTART:20300306T100000Z", "DTSTART:garbage"),
        "Supplier call",
        6,
    ),
}


def text_of(*changed: tuple[str, str], without: tuple[str, ...] = (), more: tuple[str, ...] = ()) -> str:
    """The calendar with some events replaced, some left out and some added."""
    now = dict(changed)
    return calendar_of(*(now.get(e, e) for e in EVENTS if e not in without), *more)


def on(calendar, title: str, day: int):  # noqa: F811
    (entry,) = [e for e in calendar.entries(title) if e.data["start"][:10] == f"2030-03-{day:02}"]
    return entry


def told(calendar) -> list[dict]:  # noqa: F811
    """What the person was asked about things in this calendar that couldn't be read: each item named."""
    view = calendar.store.read()
    asked = [q for q in view.list("question") if (q.data.get("resolves") or {}).get("kind") == "watch_unreadable"]
    return [i for q in asked for i in q.data["resolves"]["items"]]


def news(calendar, promise: str) -> list[str]:  # noqa: F811
    return [n["text"] for n in calendar.record("action", promise)["news"]]


# ---- what can't be worked out keeps what it had ----------------------------------------------------------------------


@pytest.mark.parametrize("case", list(ODD))
def test_one_field_that_cant_be_read_calls_nothing_off(calendar, case):  # noqa: F811
    was, now, title, day = ODD[case]
    cal = calendar()
    cal.read(text_of(), NOW)
    before = cal.live()
    assert len([t for t, _ in before if t == "Standup"]) == 43 or len(before) > 60
    promise = cal.promise(on(cal, title, day))
    for read, text in enumerate((text_of((was, now)), text_of((was, now)), text_of(), text_of()), start=2):
        result = cal.read(text, NOW + timedelta(minutes=10 * read))
        assert result.outcome == "ok"
        assert cal.live() == before, f"read {read}"
        assert cal.off() == [] and cal.gone() == set() and news(cal, promise) == [], f"read {read}"
        assert cal.inputs() == [], f"read {read}: nothing changed, so the assistant is handed nothing"
        assert len(told(cal)) == 1, f"read {read}: named once"
    assert title not in told(cal)[0]["reason"] and "Christmas" not in told(cal)[0]["reason"]


def test_the_days_dates_stay_on_today_while_their_series_cant_be_worked_out(calendar):  # noqa: F811
    cal = calendar()
    cal.read(text_of(), NOW)
    later = NOW + timedelta(days=1)
    was, now, _, _ = ODD["t01 a left-out date that is no date"]
    cal.read(text_of((was, now)), later)
    assert "Standup" in [line.title for line in agenda(cal.store, cal.cfg, later)]


def test_a_series_kept_through_many_odd_reads_is_still_whole_weeks_later(calendar):  # noqa: F811
    cal = calendar()
    cal.read(text_of(), NOW)
    before = [e.data["start"] for e in cal.entries("Standup")]
    was, now, _, _ = ODD["t04 a count and an end"]
    for days in (0, 20, 40, 63, 70):
        cal.read(text_of((was, now)), NOW + timedelta(days=days, hours=1))
    entries = cal.entries("Standup")
    assert [e.data["start"] for e in entries] == before and not any(e.data["cancelled"] for e in entries)
    assert len(told(cal)) == 1


# ---- a real cancellation is still told -------------------------------------------------------------------------------


@pytest.mark.parametrize("case", list(ODD))
def test_a_meeting_deleted_in_the_read_that_holds_an_odd_event_is_still_told(calendar, case):  # noqa: F811
    was, now, title, day = ODD[case]
    cal = calendar()
    cal.read(text_of(), NOW)
    promise = cal.promise(on(cal, "Board prep", 11))
    cal.read(text_of((was, now), without=(BOARD,)), NOW + timedelta(minutes=10))
    if case == "nothing left of the event":  # it says neither what nor when it is, so it could be either of the two
        assert cal.off() == [] and news(cal, promise) == []
        return
    assert cal.off() == ["Board prep"] and len(news(cal, promise)) == 1
    assert not on(cal, title, day).data["cancelled"]


@pytest.mark.parametrize("case", list(ODD))
def test_a_calendar_that_always_holds_the_odd_event_still_tells_a_real_cancellation(calendar, case):  # noqa: F811
    was, now, _, _ = ODD[case]
    cal = calendar()
    cal.read(text_of((was, now)), NOW)
    promise = cal.promise(on(cal, "Board prep", 11))
    cal.read(text_of((was, now)), NOW + timedelta(minutes=10))
    assert cal.off() == [] and cal.inputs() == []
    cal.read(text_of((was, now), without=(BOARD,)), NOW + timedelta(minutes=20))
    assert cal.off() == ["Board prep"]
    (line,) = news(cal, promise)
    assert "Board prep on" in line and "was called off" in line


def test_an_event_with_no_id_that_was_always_there_never_stands_for_one_of_the_same_title(calendar):  # noqa: F811
    bare = swap(event("x", "Focus time", at(20)), "UID:x\n", "")
    real = event("focus-1@example.com", "Focus time", at(8))
    cal = calendar()
    cal.read(text_of(more=(bare, real)), NOW)
    cal.read(text_of(more=(bare,)), NOW + timedelta(minutes=10))
    assert cal.off() == ["Focus time"]


def test_an_event_deleted_after_its_id_was_missing_for_a_read_comes_off(calendar):  # noqa: F811
    was, now, _, _ = ODD["s08 no id"]
    cal = calendar()
    cal.read(text_of(), NOW)
    cal.read(text_of((was, now)), NOW + timedelta(minutes=10))
    cal.read(text_of(without=(SUPPLIER,)), NOW + timedelta(minutes=20))
    assert cal.off() == ["Supplier call"]


@pytest.mark.parametrize("case", ["t03 the 99th Monday", "s08 no id", "s17 a detached date that says no date"])
def test_a_series_that_really_ended_and_a_skipped_date_are_told_beside_an_odd_event(calendar, case):  # noqa: F811
    was, now, _, _ = ODD[case]
    cal = calendar()
    cal.read(text_of(), NOW)
    ended, skipped = cal.promise(on(cal, "Planning", 19)), cal.promise(on(cal, "Weekly review", 12))
    ends = swap(PLANNING, "FREQ=WEEKLY;BYDAY=TU", "FREQ=WEEKLY;BYDAY=TU;UNTIL=20300313T000000Z")
    skips = swap(REVIEW, "SUMMARY", "EXDATE:20300312T150000Z\nSUMMARY")
    cal.read(text_of((was, now), (PLANNING, ends), (REVIEW, skips)), NOW + timedelta(minutes=10))
    assert len(news(cal, ended)) == 1 and len(news(cal, skipped)) == 1
    left = [day for title, day in cal.live() if title == "Planning"]
    assert left == ["2030-03-05T09:00", "2030-03-12T10:00"]
    off = [e.data["start"][:10] for e in cal.entries("Weekly review") if e.data["cancelled"]]
    assert off == ["2030-03-12"]


def test_a_series_that_was_odd_and_is_then_deleted_comes_off(calendar):  # noqa: F811
    was, now, _, _ = ODD["t01 a left-out date that is no date"]
    cal = calendar()
    cal.read(text_of(), NOW)
    promise = cal.promise(on(cal, "Standup", 12))
    cal.read(text_of((was, now)), NOW + timedelta(minutes=10))
    cal.read(text_of(without=(STANDUP,)), NOW + timedelta(minutes=20))
    assert set(cal.off()) == {"Standup"} and len(news(cal, promise)) == 1


# ---- a series that never could be worked out -------------------------------------------------------------------------


def test_a_first_read_shows_the_first_date_and_names_the_series(calendar):  # noqa: F811
    was, now, _, _ = ODD["t04 a count and an end"]
    cal = calendar()
    cal.read(text_of((was, now)), NOW)
    (entry,) = cal.entries("Standup")
    assert entry.data["start"] == "2030-03-04T16:00:00+00:00"
    assert "only its first date is shown" in entry.data["notes"][0]
    (named,) = told(cal)
    assert named["key"] == "standup-1@example.com" and "2030-03-04" in named["reason"]
    assert "left out" not in named["reason"], "it is shown, by its first date"
    cal.read(text_of(), NOW + timedelta(minutes=10))
    assert len(cal.entries("Standup")) > 40 and cal.off() == []


@pytest.mark.parametrize("day", [4, 5])
def test_a_series_known_only_by_its_first_date_follows_that_date_when_it_moves(calendar, day):  # noqa: F811
    was, now, _, _ = ODD["t04 a count and an end"]
    cal = calendar()
    cal.read(text_of((was, now)), NOW)
    promise = cal.promise(cal.entry("Standup"))
    moved = swap(
        swap(now, "20300304T160000Z", f"203003{day:02}T170000Z"), "20300304T163000Z", f"203003{day:02}T173000Z"
    )
    cal.read(text_of((was, moved)), NOW + timedelta(minutes=10))
    assert cal.entry("Standup").data["start"] == f"2030-03-{day:02}T17:00:00+00:00"
    assert cal.off() == [] and news(cal, promise) == []
    assert cal.record("action", promise)["due"] == f"2030-03-{day:02}"


def test_an_ended_series_whose_only_odd_field_is_a_left_out_date_is_still_taken_as_ended(calendar):  # noqa: F811
    cal = calendar()
    cal.read(text_of(), NOW)
    ends = swap(REVIEW, "FREQ=WEEKLY;BYDAY=TU", "FREQ=WEEKLY;BYDAY=TU;UNTIL=20300201T000000Z")
    ends = swap(ends, "SUMMARY", "EXDATE:Christmas\nSUMMARY")
    cal.read(text_of((REVIEW, ends)), NOW + timedelta(minutes=10))
    assert set(cal.off()) == {"Weekly review"}


@pytest.mark.parametrize("case", ["t01 a left-out date that is no date", "t04 a count and an end"])
def test_a_series_the_calendar_says_is_cancelled_comes_off_whatever_else_is_odd(calendar, case):  # noqa: F811
    was, now, _, _ = ODD[case]
    cal = calendar()
    cal.read(text_of(), NOW)
    promise = cal.promise(on(cal, "Standup", 12))
    for read in (1, 2, 3):
        cal.read(text_of((was, swap(now, "SUMMARY", "STATUS:CANCELLED\nSUMMARY"))), NOW + timedelta(minutes=10 * read))
    assert set(cal.off()) == {"Standup"} and len(cal.off()) == len(cal.entries("Standup"))
    assert len(news(cal, promise)) == 1


def test_an_event_with_no_id_is_never_taken_for_one_told_as_called_off_before(calendar):  # noqa: F811
    bare = swap(event("x", "Supplier call", at(20)), "UID:x\n", "")
    cal = calendar()
    cal.read(text_of(), NOW)
    cal.read(text_of(without=(SUPPLIER,)), NOW + timedelta(minutes=10))
    assert cal.off() == ["Supplier call"]
    cal.read(text_of(without=(SUPPLIER,), more=(bare,)), NOW + timedelta(minutes=20))
    assert cal.off() == ["Supplier call"] and told(cal) == [], "it was called off, so it isn't said to be kept"


def test_an_extra_date_written_as_a_period_is_still_a_date_of_its_series(calendar):  # noqa: F811
    cal = calendar()
    cal.read(text_of(), NOW)
    before = cal.live()
    period = swap(LECTURE, "RDATE:20300313T110000Z", "RDATE;VALUE=PERIOD:20300313T110000Z/PT1H")
    cal.read(text_of((LECTURE, period)), NOW + timedelta(minutes=10))
    assert cal.live() == before and cal.off() == []


def test_a_changed_date_listed_alone_before_its_series_is_not_called_off_when_the_series_comes(calendar):  # noqa: F811
    cal = calendar()
    cal.read(text_of(without=(PLANNING,)), NOW)
    promise = cal.promise(on(cal, "Planning", 12))
    cal.read(text_of(), NOW + timedelta(minutes=10))
    assert cal.off() == [] and news(cal, promise) == []
    assert ("Planning", "2030-03-12T10:00") in cal.live() and len(cal.entries("Planning")) > 5


def test_a_series_an_earlier_version_knew_only_by_its_first_date_goes_on_by_that_date(tmp_path):
    path = tmp_path / "work.ics"
    settings, context = CalendarSettings(file=str(path)), ConnectorContext(tmp_path, now=NOW, timezone="UTC")
    was, now, _, _ = ODD["t04 a count and an end"]
    path.write_text(text_of((was, now)), encoding="utf-8")
    state = read_calendar(settings, {}, context).state
    old = {k: v for k, v in state.items() if k in ("listed", "names", "missing", "dates_to")}
    poll = read_calendar(settings, old, context)
    assert "Standup" in [i.title for i in poll.items] and poll.state["in_part"] == ["standup-1@example.com"]


def test_a_state_an_earlier_version_kept_is_enough_to_keep_the_dates(tmp_path):
    """The first read after an update has only what the version before wrote."""
    path = tmp_path / "work.ics"
    settings, context = CalendarSettings(file=str(path)), ConnectorContext(tmp_path, now=NOW, timezone="UTC")
    path.write_text(text_of(), encoding="utf-8")
    state = read_calendar(settings, {}, context).state
    old = {k: v for k, v in state.items() if k in ("listed", "names", "missing", "dates_to")}
    was, now, _, _ = ODD["t01 a left-out date that is no date"]
    path.write_text(text_of((was, now)), encoding="utf-8")
    poll = read_calendar(settings, old, context)
    assert "Standup" not in [i.title for i in poll.items] and poll.removed == []
    assert [u.key for u in poll.unreadable] == ["standup-1@example.com"]
