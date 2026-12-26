"""A weekly meeting changed "this and following" goes on (design 6.4, "Calendars"; S-1999). The calendar ends the old
series and adds a new one under another id; each later date with the same title and start keeps its entry and its
promise under the new series, in its new room. What the new series doesn't have still comes off and is told, once.
Read through a source's own read, with no network and no AI."""

from __future__ import annotations

from datetime import timedelta

import pytest

from engine.watch import SPLIT_NEW, SPLIT_OLD, removal_hold
from tests.test_calendar_gone import (  # noqa: F401  (`calendar` is the fixture)
    FAR,
    NOW,
    SUPPLIER,
    at,
    calendar,
    calendar_of,
    event,
    renamed,
)
from tests.test_calendar_kept import news, on, told

TUESDAYS = "FREQ=WEEKLY;BYDAY=TU"
CUT = f"{TUESDAYS};UNTIL=20300318T235959Z"


def weekly(uid: str, start, *, rule: str = TUESDAYS, room: str = "Room 1", title: str = "Weekly sync", more: str = ""):
    return event(f"{uid}@example.com", title, start, rule=rule, more=f"LOCATION:{room}\n{more}")


WHOLE = weekly("weekly-1", at(5))
OLD = weekly("weekly-1", at(5), rule=CUT)
NEW = weekly("weekly-1_R20300319", at(19), room="Room 2")


def minutes(count: int):
    return NOW + timedelta(minutes=10 * count)


def places(cal, title: str = "Weekly sync") -> dict[str, str]:
    """Where each date of a meeting that is still on takes place."""
    return {e.data["start"][:10]: e.data["where"] for e in cal.entries(title) if not e.data["cancelled"]}


def untouched(cal, promise: str, due: str) -> None:
    kept = cal.record("action", promise)
    assert (kept["news"], kept["on_hold"], kept["due"]) == ([], None, due)


@pytest.mark.parametrize("order", [(OLD, NEW), (NEW, OLD)], ids=["old first", "new first"])
def test_the_later_dates_of_a_series_changed_from_a_date_on_go_on_in_their_new_room(calendar, order):  # noqa: F811
    cal = calendar()
    cal.read(calendar_of(WHOLE, SUPPLIER, FAR), NOW)
    before = {e.data["start"]: e.id for e in cal.entries("Weekly sync")}
    promise = cal.promise(on(cal, "Weekly sync", 26))
    for read in (1, 2, 3):
        cal.read(calendar_of(*order, SUPPLIER, FAR), minutes(read))
        assert {e.data["start"]: e.id for e in cal.entries("Weekly sync")} == before, f"read {read}"
        assert cal.off() == [] and cal.gone() == set() and told(cal) == [], f"read {read}"
        untouched(cal, promise, "2030-03-26")
    (read_by_the_assistant,) = cal.inputs()  # a promise is due at one of its dates, so the change is read, once
    assert read_by_the_assistant.startswith(f"New in Work calendar: Weekly sync\n{SPLIT_NEW}\n\n")
    rooms = places(cal)
    assert rooms["2030-03-05"] == rooms["2030-03-12"] == "Room 1"
    assert {room for day, room in rooms.items() if day >= "2030-03-19"} == {"Room 2"}
    assert on(cal, "Weekly sync", 26).data["key"].startswith("weekly-1_R20300319@example.com#")
    assert len({e.data["series"] for e in cal.entries("Weekly sync")}) == 1, "what is on its agenda goes on too"
    # From now on the promise follows the new series, and is told once when that is deleted.
    later = weekly("weekly-1_R20300319", at(19, 14), room="Room 2")
    cal.read(calendar_of(OLD, later, SUPPLIER, FAR), minutes(4))
    assert on(cal, "Weekly sync", 26).data["start"][:16] == "2030-03-26T14:00" and cal.off() == []
    untouched(cal, promise, "2030-03-26")
    for read in (5, 6):
        cal.read(calendar_of(OLD, SUPPLIER, FAR), minutes(read))
    assert len(news(cal, promise)) == 1


def test_the_assistant_is_told_that_the_dates_of_the_new_series_were_not_called_off(calendar):  # noqa: F811
    cal = calendar()
    asks = "ORGANIZER;CN=Sam Reed:mailto:sam.reed@example.com\nDESCRIPTION:Please bring the numbers.\n"
    cal.read(calendar_of(weekly("weekly-1", at(5), more=asks), SUPPLIER, FAR), NOW)
    old = weekly("weekly-1", at(5), rule=CUT, more=asks)
    cal.read(calendar_of(old, weekly("weekly-2", at(19), room="Room 2", more=asks), SUPPLIER, FAR), minutes(1))
    ended, new = sorted(cal.inputs(), key=lambda text: SPLIT_NEW in text)
    assert ended.startswith(f"Changed in Work calendar: Weekly sync\n{SPLIT_OLD}\n\n")
    assert new.startswith(f"New in Work calendar: Weekly sync\n{SPLIT_NEW}\n\n")
    # A meeting that really is new, or that only ends, is handed in with nothing said of a split.
    other = weekly("weekly-3", at(20), rule="FREQ=WEEKLY;BYDAY=WE", title="Planning", more=asks)
    cal.read(calendar_of(old, weekly("weekly-2", at(19), room="Room 2", more=asks), other, SUPPLIER, FAR), minutes(2))
    assert any(text.startswith("New in Work calendar: Planning\n\n") for text in cal.inputs())


def test_a_later_date_the_new_series_does_not_have_comes_off_and_is_told_once(calendar):  # noqa: F811
    cal = calendar()
    cal.read(calendar_of(WHOLE, SUPPLIER, FAR), NOW)
    goes, stays = (cal.promise(on(cal, "Weekly sync", day)) for day in (26, 19))
    fortnightly = weekly("weekly-2", at(19), rule="FREQ=WEEKLY;INTERVAL=2;BYDAY=TU", room="Room 2")
    for read in (1, 2, 3):
        cal.read(calendar_of(OLD, fortnightly, SUPPLIER, FAR), minutes(read))
        assert news(cal, goes) == ["Weekly sync on 2030-03-26 was called off"]
        untouched(cal, stays, "2030-03-19")
    assert places(cal)["2030-03-19"] == "Room 2" and "2030-03-26" not in places(cal)


#: A series begun in January and changed from this week on: the old one has no date left in what is read.
SINCE_JANUARY = weekly("weekly-1", at(8).replace(month=1))
ENDED = weekly("weekly-1", at(8).replace(month=1), rule=f"{TUESDAYS};UNTIL=20300228T235959Z")


@pytest.mark.parametrize("others", [(SUPPLIER, FAR), ()], ids=["among others", "the only meeting"])
def test_a_series_whose_every_date_ahead_went_to_the_new_one_is_not_said_to_be_gone(calendar, others):  # noqa: F811
    cal = calendar()
    cal.read(calendar_of(SINCE_JANUARY, *others), NOW)
    before = [e.id for e in cal.entries("Weekly sync")]
    promise = cal.promise(on(cal, "Weekly sync", 12))
    new = weekly("weekly-2", at(5), room="Room 2")
    for read in (1, 2, 3):
        cal.read(calendar_of(ENDED, new, *others), minutes(read))
        assert [e.id for e in cal.entries("Weekly sync")] == before and cal.off() == []
        untouched(cal, promise, "2030-03-12")
        (told_of,) = cal.inputs()  # the new series, since a promise is due at it; never that the old one is gone
        assert told_of.startswith(f"New in Work calendar: Weekly sync\n{SPLIT_NEW}\n\n")
        assert removal_hold(cal.store.read(), cal.cfg.watch.sources[0]) is None
    assert set(places(cal).values()) == {"Room 2"}
    # The old series is listed nowhere, so each date is on the agenda once.
    snapshots = [s for s in cal.store.read().find("snapshot", {"source": "calendar"}) if not s.data["gone"]]
    assert len([s for s in snapshots if s.data["title"] == "Weekly sync"]) == 1


def test_of_a_series_that_went_to_a_shorter_one_only_the_dates_it_lacks_come_off(calendar):  # noqa: F811
    cal = calendar()
    cal.read(calendar_of(SINCE_JANUARY, SUPPLIER, FAR), NOW)
    stays, goes = (cal.promise(on(cal, "Weekly sync", day)) for day in (12, 26))
    new = weekly("weekly-2", at(5), rule=f"{TUESDAYS};COUNT=2", room="Room 2")
    for read in (1, 2):
        cal.read(calendar_of(ENDED, new, SUPPLIER, FAR), minutes(read))
        assert list(places(cal)) == ["2030-03-05", "2030-03-12"]
        untouched(cal, stays, "2030-03-12")
        assert news(cal, goes) == ["Weekly sync on 2030-03-26 was called off"]


def test_a_series_changed_from_a_date_on_twice_goes_on_both_times(calendar):  # noqa: F811
    cal = calendar()
    cal.read(calendar_of(WHOLE, SUPPLIER, FAR), NOW)
    before = [e.id for e in cal.entries("Weekly sync")]
    promise = cal.promise(on(cal, "Weekly sync", 26))
    cal.read(calendar_of(OLD, NEW, SUPPLIER, FAR), minutes(1))
    second = weekly("weekly-1_R20300319", at(19), rule=f"{TUESDAYS};UNTIL=20300325T235959Z", room="Room 2")
    third = weekly("weekly-1_R20300326", at(26), room="Room 3")
    cal.read(calendar_of(OLD, second, third, SUPPLIER, FAR), minutes(2))
    assert [e.id for e in cal.entries("Weekly sync")] == before and cal.off() == []
    assert (places(cal)["2030-03-19"], places(cal)["2030-03-26"]) == ("Room 2", "Room 3")
    untouched(cal, promise, "2030-03-26")


def test_a_date_moved_on_its_own_goes_on_when_the_new_series_moves_it_too(calendar):  # noqa: F811
    def moved(uid: str) -> str:
        return event(f"{uid}@example.com", "Weekly sync", at(27, 15), more="RECURRENCE-ID:20300326T100000Z\n")

    cal = calendar()
    cal.read(calendar_of(WHOLE, moved("weekly-1"), SUPPLIER, FAR), NOW)
    promise = cal.promise(on(cal, "Weekly sync", 27))
    cal.read(calendar_of(OLD, NEW, moved("weekly-1_R20300319"), SUPPLIER, FAR), minutes(1))
    assert cal.off() == [] and "2030-03-26" not in places(cal)
    untouched(cal, promise, "2030-03-27")


def test_a_calendar_that_gives_new_ids_at_every_read_keeps_a_series_changed_from_a_date_on(calendar):  # noqa: F811
    cal = calendar()
    cal.read(calendar_of(renamed(WHOLE, 0), SUPPLIER, FAR), NOW)
    before = [e.id for e in cal.entries("Weekly sync")]
    promise = cal.promise(on(cal, "Weekly sync", 26))
    for read in (1, 2, 3):
        cal.read(calendar_of(renamed(NEW, read), renamed(OLD, read), SUPPLIER, FAR), minutes(read))
        assert [e.id for e in cal.entries("Weekly sync")] == before and cal.off() == []
        untouched(cal, promise, "2030-03-26")
    assert (places(cal)["2030-03-12"], places(cal)["2030-03-26"]) == ("Room 1", "Room 2")


# ---- what must not happen --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "new",
    [
        weekly("weekly-2", at(19), title="Weekly planning"),
        weekly("weekly-2", at(19, 15)),
        weekly("weekly-2", at(20), rule="FREQ=WEEKLY;BYDAY=WE"),
    ],
    ids=["another title", "another hour", "another day"],
)
def test_a_new_series_with_another_title_or_start_is_another_meeting(calendar, new):  # noqa: F811
    cal = calendar()
    cal.read(calendar_of(WHOLE, SUPPLIER, FAR), NOW)
    promise = cal.promise(on(cal, "Weekly sync", 26))
    for read in (1, 2, 3):
        cal.read(calendar_of(OLD, new, SUPPLIER, FAR), minutes(read))
        assert news(cal, promise) == ["Weekly sync on 2030-03-26 was called off"]


def test_a_meeting_already_known_is_never_taken_for_the_rest_of_a_series_that_ended(calendar):  # noqa: F811
    """Two meetings of one name at one hour, both on the calendar; one of them ends."""
    twin = weekly("weekly-9", at(5), room="Room 9")
    cal = calendar()
    cal.read(calendar_of(WHOLE, twin, SUPPLIER, FAR), NOW)
    first, second = sorted(
        (e for e in cal.entries("Weekly sync") if e.data["start"][:10] == "2030-03-26"), key=lambda e: e.data["key"]
    )
    ended, goes_on = cal.promise(first), cal.promise(second)
    for read in (1, 2, 3):
        cal.read(calendar_of(OLD, twin, SUPPLIER, FAR), minutes(read))
        assert news(cal, ended) == ["Weekly sync on 2030-03-26 was called off"]
        untouched(cal, goes_on, "2030-03-26")
    assert cal.record("event", second.id)["where"] == "Room 9"


def test_two_meetings_of_one_name_and_hour_are_never_made_one(calendar):  # noqa: F811
    twin = weekly("weekly-9", at(5), room="Room 9")
    cal = calendar()
    cal.read(calendar_of(WHOLE, twin, SUPPLIER, FAR), NOW)
    count = len(cal.entries("Weekly sync"))
    # A third of the same name comes while both go on: it is a meeting of its own.
    cal.read(calendar_of(WHOLE, twin, NEW, SUPPLIER, FAR), minutes(1))
    third = [e for e in cal.entries("Weekly sync") if e.data["where"] == "Room 2"]
    assert len(cal.entries("Weekly sync")) == count + len(third) and len(third) > 3 and cal.off() == []


def test_when_both_of_two_like_meetings_end_one_new_series_goes_on_with_one_of_them(calendar):  # noqa: F811
    cal = calendar()
    cal.read(calendar_of(WHOLE, weekly("weekly-9", at(5), room="Room 9"), SUPPLIER, FAR), NOW)
    promises = [cal.promise(e) for e in cal.entries("Weekly sync") if e.data["start"][:10] == "2030-03-26"]
    for read in (1, 2):
        cal.read(
            calendar_of(OLD, weekly("weekly-9", at(5), rule=CUT, room="Room 9"), NEW, SUPPLIER, FAR), minutes(read)
        )
        assert sorted(len(news(cal, p)) for p in promises) == [0, 1]
    on_the_day = [e for e in cal.entries("Weekly sync") if e.data["start"][:10] == "2030-03-26"]
    assert sorted(e.data["cancelled"] for e in on_the_day) == [False, True]


def test_a_series_moved_to_another_hour_keeps_its_promise_beside_a_new_one_at_its_old_hour(calendar):  # noqa: F811
    cal = calendar()
    cal.read(calendar_of(WHOLE, SUPPLIER, FAR), NOW)
    promise = cal.promise(on(cal, "Weekly sync", 26))
    kept = cal.record("action", promise)["due_event"]
    cal.read(calendar_of(weekly("weekly-1", at(5, 11)), NEW, SUPPLIER, FAR), minutes(1))
    assert cal.record("event", kept)["start"][:16] == "2030-03-26T11:00" and cal.off() == []
    untouched(cal, promise, "2030-03-26")


def test_a_series_that_only_ends_or_is_deleted_is_still_told_once(calendar):  # noqa: F811
    cal = calendar()
    cal.read(calendar_of(WHOLE, SUPPLIER, FAR), NOW)
    late, soon = (cal.promise(on(cal, "Weekly sync", day)) for day in (26, 12))
    for read in (1, 2):
        cal.read(calendar_of(OLD, SUPPLIER, FAR), minutes(read))
        assert (len(news(cal, late)), len(news(cal, soon))) == (1, 0)
    for read in (3, 4):
        cal.read(calendar_of(SUPPLIER, FAR), minutes(read))
        assert (len(news(cal, late)), len(news(cal, soon))) == (1, 1)
