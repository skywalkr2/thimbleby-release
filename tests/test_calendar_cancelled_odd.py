"""A meeting its calendar says is cancelled comes off, whatever else about it can't be read (design 6.4, "Calendars";
S-2001): it and its promise are told once and nothing is asked. One cancelled date never takes its series off. Read
through a source's own read, with no network and no AI."""

from __future__ import annotations

from datetime import timedelta

import pytest

from engine.watch import removal_hold
from tests.test_calendar_gone import NOW, all_day, at, calendar, calendar_of, event  # noqa: F401  (a fixture)
from tests.test_calendar_kept import (
    FAR,
    GUEST,
    LECTURE,
    ODD,
    PLANNING,
    REVIEW,
    STANDUP,
    SUPPLIER,
    news,
    on,
    swap,
    text_of,
    told,
)

CANCELLED = "STATUS:CANCELLED\nSUMMARY"


def off(text: str) -> str:
    return swap(text, "SUMMARY", CANCELLED)


START, END = "DTSTART:20300306T100000Z\n", "DTEND:20300306T110000Z\n"
#: What is cancelled with a field that can't be read: the event as it was, as it is now, and the day of the promise.
WHOLE = {
    "an end time": (SUPPLIER, swap(SUPPLIER, END, "DTEND:2030-03-06 11:00\n"), "Supplier call", 6),
    "a start time": (SUPPLIER, swap(SUPPLIER, START, "DTSTART:tbd\n"), "Supplier call", 6),
    "no start": (SUPPLIER, swap(SUPPLIER, START, ""), "Supplier call", 6),
    "a length": (SUPPLIER, swap(SUPPLIER, END, "DURATION:P99999999D\n"), "Supplier call", 6),
    "a date left out of a series begun in January": (
        REVIEW,
        swap(REVIEW, "SUMMARY", "EXDATE:Christmas\nSUMMARY"),
        "Weekly review",
        12,
    ),
    "an extra date of a series whose rule ended": (
        LECTURE,
        swap(LECTURE, "RDATE:20300313T110000Z", "RDATE:soon"),
        "Lecture",
        13,
    ),
    "the start of a series": (STANDUP, swap(STANDUP, "DTSTART:20300304T160000Z", "DTSTART:tbd"), "Standup", 12),
    "the date a change was for": (
        GUEST,
        swap(GUEST, "RECURRENCE-ID:20300306T130000Z", "RECURRENCE-ID:whenever"),
        "Guest slot",
        6,
    ),
    "the date a change was for, and its start": (
        GUEST,
        swap(
            swap(GUEST, "RECURRENCE-ID:20300306T130000Z", "RECURRENCE-ID:whenever"),
            "DTSTART:20300306T130000Z",
            "DTSTART:tbd",
        ),
        "Guest slot",
        6,
    ),
    "the end of a date listed alone": (GUEST, swap(GUEST, "DTEND:20300306T140000Z", "DTEND:2 pm"), "Guest slot", 6),
}


@pytest.mark.parametrize("case", list(WHOLE))
def test_a_cancelled_meeting_with_a_field_that_cant_be_read_comes_off_and_is_told_once(calendar, case):  # noqa: F811
    was, now, title, day = WHOLE[case]
    cal = calendar()
    cal.read(text_of(), NOW)
    others = {line for line in cal.live() if line[0] != title}
    promise = cal.promise(on(cal, title, day))
    # Read three times with the odd field, then with the field put right, then with the event deleted.
    texts = [text_of((was, off(now)))] * 3 + [text_of((was, off(was)))] * 2 + [text_of(without=(was,))]
    for read, text in enumerate(texts, start=2):
        cal.read(text, NOW + timedelta(minutes=10 * read))
        assert set(cal.live()) == others and set(cal.off()) == {title}, f"read {read}"
        (line,) = news(cal, promise)
        assert line == f"{title} on 2030-03-{day:02} was called off"
        assert told(cal) == [], f"read {read}: nothing to ask, it is cancelled"
    # Its day passes and it is forgotten: still nothing to ask.
    cal.read(texts[0], NOW + timedelta(days=70))
    assert told(cal) == []


@pytest.mark.parametrize("case", list(WHOLE))
def test_the_same_field_on_a_meeting_that_is_not_cancelled_still_keeps_it(calendar, case):  # noqa: F811
    was, now, title, day = WHOLE[case]
    cal = calendar()
    cal.read(text_of(), NOW)
    before, promise = cal.live(), cal.promise(on(cal, title, day))
    cal.read(text_of((was, now)), NOW + timedelta(minutes=10))
    assert cal.live() == before and news(cal, promise) == [] and len(told(cal)) == 1


def test_the_only_meeting_of_a_calendar_comes_off_when_it_is_cancelled(calendar):  # noqa: F811
    """The calendar says so itself, so it isn't held and asked about, as a calendar that suddenly lists nothing is."""
    was, now, title, _ = WHOLE["an end time"]
    cal = calendar()
    cal.read(calendar_of(was), NOW)
    promise = cal.promise(cal.entry(title))
    cal.read(calendar_of(off(now)), NOW + timedelta(minutes=10))
    assert cal.off() == [title] and len(news(cal, promise)) == 1
    assert removal_hold(cal.store.read(), cal.cfg.watch.sources[0]) is None


def test_a_cancelled_meeting_comes_off_while_the_rest_that_went_is_held(calendar):  # noqa: F811
    was, now, title, _ = WHOLE["an end time"]
    others = [event(f"n{n}@example.com", f"Meeting {n}", at(7 + n)) for n in range(8)]
    cal = calendar()
    cal.read(calendar_of(was, *others), NOW)
    promise = cal.promise(cal.entry(title))
    for read in (1, 2):
        cal.read(calendar_of(off(now), others[0]), NOW + timedelta(minutes=10 * read))
        assert cal.off() == [title] and len(news(cal, promise)) == 1
        held = removal_hold(cal.store.read(), cal.cfg.watch.sources[0])
        assert held is not None and (held.count, held.known) == (7, 8)


# ---- one cancelled date of a series ----------------------------------------------------------------------------------

#: A date of the Tuesday planning, cancelled, that says its own start but not which date it changes.
ONE = event("planning-1@example.com", "Planning", at(19, 9), more="RECURRENCE-ID:whenever\nSTATUS:CANCELLED\n")
BY_ITS_START = {
    "the date it is for": ONE,
    "its end": swap(swap(ONE, "ID:whenever", "ID:20300319T090000Z"), "DTEND:20300319T100000Z", "DTEND:10 am"),
    "its start": swap(swap(ONE, "ID:whenever", "ID:20300319T090000Z"), "DTSTART:20300319T090000Z", "DTSTART:tbd"),
}


@pytest.mark.parametrize("case", list(BY_ITS_START))
def test_one_cancelled_date_of_a_series_comes_off_alone(calendar, case):  # noqa: F811
    cal = calendar()
    cal.read(text_of(), NOW)
    before, promise, next_one = cal.live(), cal.promise(on(cal, "Planning", 19)), cal.promise(on(cal, "Planning", 26))
    for read in (1, 2, 3):
        cal.read(text_of(more=(BY_ITS_START[case],)), NOW + timedelta(minutes=10 * read))
        assert cal.live() == [line for line in before if line != ("Planning", "2030-03-19T09:00")]
        assert news(cal, promise) == ["Planning on 2030-03-19 was called off"]
        assert news(cal, next_one) == [] and told(cal) == []


@pytest.mark.parametrize("start", ["DTSTART:tbd", "DTSTART:20300320T090000Z"], ids=["none", "of no date it has"])
def test_a_cancelled_date_that_cant_be_told_leaves_the_series_and_is_asked_about_once(calendar, start):  # noqa: F811
    cal = calendar()
    cal.read(text_of(), NOW)
    before = cal.live()
    odd = swap(swap(ONE, "DTSTART:20300319T090000Z", start), "DTEND:20300319T100000Z\n", "")
    for read in (1, 2):
        cal.read(text_of(more=(odd,)), NOW + timedelta(minutes=10 * read))
        assert cal.live() == before and cal.off() == [] and len(told(cal)) == 1


def test_a_cancelled_date_left_alone_in_the_calendar_never_takes_its_whole_series_off(calendar):  # noqa: F811
    cal = calendar()
    cal.read(text_of(), NOW)
    before, promise = cal.live(), cal.promise(on(cal, "Planning", 26))
    cal.read(text_of(without=(PLANNING,), more=(ONE,)), NOW + timedelta(minutes=10))
    assert cal.live() == before and news(cal, promise) == [] and len(told(cal)) == 1


def test_of_two_dates_listed_alone_only_the_cancelled_one_comes_off(calendar):  # noqa: F811
    other = event("detached-1@example.com", "Guest slot", at(13, 13), more="RECURRENCE-ID:20300313T130000Z\n")
    cal = calendar()
    cal.read(text_of(more=(other,)), NOW)
    promise = cal.promise(on(cal, "Guest slot", 13))
    odd = off(swap(GUEST, "RECURRENCE-ID:20300306T130000Z", "RECURRENCE-ID:whenever"))
    cal.read(text_of((GUEST, odd), more=(other,)), NOW + timedelta(minutes=10))
    assert cal.off() == ["Guest slot"] and on(cal, "Guest slot", 6).data["cancelled"] and news(cal, promise) == []
    # With neither its date nor its start, it may be either: nothing comes off.
    unsaid = swap(swap(odd, "DTSTART:20300306T130000Z\n", ""), "DTEND:20300306T140000Z\n", "")
    cal.read(text_of((GUEST, unsaid), without=(other,)), NOW + timedelta(minutes=20))
    assert cal.off() == ["Guest slot"]


def test_a_cancelled_meeting_never_takes_another_whose_id_begins_like_its_own(calendar):  # noqa: F811
    first, second = event("room", "Room check", at(6)), event("room#2", "Room two check", at(7))
    cal = calendar()
    cal.read(calendar_of(first, second, FAR), NOW)
    cancelled = off(swap(first, "DTSTART:20300306T100000Z", "DTSTART:tbd"))
    unread = swap(second, "DTSTART:20300307T100000Z", "DTSTART:tbd")
    cal.read(calendar_of(cancelled, unread, FAR), NOW + timedelta(minutes=10))
    assert cal.off() == ["Room check"]


# ---- the words -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "case", ["t01 a left-out date that is no date", "a left-out date in a series begun in January"]
)
def test_the_question_says_that_later_changes_to_the_series_are_not_followed(calendar, case):  # noqa: F811
    was, now, _, _ = ODD[case]
    cal = calendar()
    cal.read(text_of(), NOW)
    cal.read(text_of((was, now)), NOW + timedelta(minutes=10))
    (named,) = told(cal)
    day = "2030-03-04" if was == STANDUP else "2030-01-01"
    assert named["reason"] == (
        f"the series that began on {day} keeps the dates it had because its dates left out can't be read, and later "
        "changes to it aren't followed until it can be read"
    )
