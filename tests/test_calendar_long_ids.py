"""An event's id costs what it is long, never its square (S-2000): one of 100,000 `#` signs is read like any other, and
the rest of its calendar with it. A changed date of a series is still known by its id, `#` and its date, also when the
id holds `#` itself. Memory is measured and the text looked at is counted; nothing here is a time limit."""

from __future__ import annotations

import tracemalloc
from datetime import timedelta

import pytest

from engine.connectors import ConnectorContext, ids_of_date
from engine.connectors.calendar import CalendarSettings, read_calendar
from engine.source_entries import _item_key
from tests.test_calendar_gone import (  # noqa: F401  (`calendar` is the fixture)
    FAR,
    NOW,
    SUPPLIER,
    at,
    calendar,
    calendar_of,
    event,
)
from tests.test_calendar_kept import news, on, swap, told

SIGNS = "#" * 100_000
HASHES = ("abc#1@example.com", "#", "##x##", "a#2030-03-06", "7#8")


def peak_of_second_read(tmp_path, length: int) -> int:
    """The most memory a read took of a calendar it has read before, with an id of `length` `#` signs."""
    path = tmp_path / f"{length}.ics"
    settings, context = CalendarSettings(file=str(path)), ConnectorContext(tmp_path, now=NOW, timezone="UTC")
    odd = event("#" * length, "Odd one", at(8))
    path.write_text(calendar_of(odd, SUPPLIER, FAR), encoding="utf-8")
    state = read_calendar(settings, {}, context).state
    broken = event("", "Unnamed", at(9))  # an event that may be any of them has every known id looked at
    path.write_text(calendar_of(broken, SUPPLIER, FAR), encoding="utf-8")
    tracemalloc.start()
    try:
        read_calendar(settings, state, context)
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_the_memory_a_read_takes_grows_in_step_with_the_length_of_an_id(tmp_path):
    peak_of_second_read(tmp_path, 10)  # what is loaded once isn't counted
    short, long = (peak_of_second_read(tmp_path, length) for length in (5_000, 20_000))
    assert long - short < 100 * 15_000, f"{short:,} bytes for 5,000 signs and {long:,} for 20,000"


def test_a_calendar_with_an_id_of_100000_signs_is_read_and_another_events_move_is_seen(calendar):  # noqa: F811
    odd = event(SIGNS, "Odd one", at(8))
    cal = calendar()
    cal.read(calendar_of(odd, SUPPLIER, FAR), NOW)
    moves, goes = cal.promise(cal.entry("Supplier call")), cal.promise(cal.entry("Odd one"))
    moved = swap(swap(SUPPLIER, "20300305T10", "20300306T14"), "20300305T11", "20300306T15")
    assert cal.read(calendar_of(odd, moved, FAR), NOW + timedelta(minutes=10)).outcome == "ok"
    assert cal.entry("Supplier call").data["start"][:16] == "2030-03-06T14:00"
    assert cal.record("action", moves)["due"] == "2030-03-06" and cal.off() == [] and told(cal) == []
    for read in (2, 3):
        cal.read(calendar_of(moved, FAR), NOW + timedelta(minutes=10 * read))
        assert cal.off() == ["Odd one"] and len(news(cal, goes)) == 1


class Counting(set):
    """A set that counts the signs of what is looked up in it."""

    looked = 0

    def __contains__(self, key: object) -> bool:
        self.looked += len(str(key))
        return super().__contains__(key)


@pytest.mark.parametrize("uid", [SIGNS, "a#2030-03-05" * 8_000, "1#" * 50_000], ids=["signs", "dates", "numbers"])
def test_the_text_looked_at_for_one_key_is_a_few_times_its_length(uid):
    assert sum(map(len, ids_of_date(uid))) <= 4 * len(uid)
    keys = Counting({"another"})
    assert _item_key(uid, keys) is None and keys.looked <= 5 * len(uid)


@pytest.mark.parametrize("uid", HASHES)
def test_a_changed_date_is_known_by_the_whole_of_its_id(uid):
    day = f"{uid}#2030-03-12T09:00:00+00:00"
    for key in (day, f"{day}#2", f"{uid}#2030-03-12"):
        assert uid in ids_of_date(key) and key in ids_of_date(key)
    assert _item_key(day, {uid, "another"}) == uid
    assert _item_key(f"{day}#2#2030-03-12T10:00:00+00:00", {f"{day}#2", uid}) == f"{day}#2"
    assert _item_key(f"{day}#2#2030-03-12T10:00:00+00:00", {uid}) == uid


@pytest.mark.parametrize("uid", HASHES)
def test_a_series_that_cant_be_read_keeps_a_date_listed_alone_whatever_its_id_holds(calendar, uid):  # noqa: F811
    alone = event(uid, "Planning", at(12, 10), more="RECURRENCE-ID:20300312T090000Z\n")
    cal = calendar()
    cal.read(calendar_of(alone, SUPPLIER, FAR), NOW)
    promise = cal.promise(on(cal, "Planning", 12))
    broken = event(uid, "Planning", at(5, 9), rule="FREQ=WEEKLY;BYDAY=TU", more="DURATION:long\n")
    cal.read(
        calendar_of(swap(broken, "DTSTART:20300305T090000Z", "DTSTART:tbd"), SUPPLIER, FAR), NOW + timedelta(hours=1)
    )
    assert cal.off() == [] and news(cal, promise) == [] and len(told(cal)) == 1


def test_an_id_that_begins_like_another_events_is_not_a_date_of_it(calendar):  # noqa: F811
    first, second = event("room", "Room check", at(6)), event("room#2", "Room two check", at(7))
    cal = calendar()
    cal.read(calendar_of(first, second, FAR), NOW)
    promise = cal.promise(cal.entry("Room two check"))
    cal.read(calendar_of(swap(first, "DTSTART:20300306T100000Z", "DTSTART:tbd"), FAR), NOW + timedelta(minutes=10))
    assert cal.off() == ["Room two check"] and len(news(cal, promise)) == 1
