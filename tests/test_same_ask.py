"""A same-looking pair is asked about, and reservations never make a clash (design 6.32, 7.7; S-1112).

The QA data: a tour on the calendar, the same tour again as an entry made from the booking mail (no shared code), and a
parking window from the afternoon into the next day. Names and times are made up here; the clock is the capacity
tests' Monday."""

from __future__ import annotations

from datetime import timedelta

import pytest

from engine import day_clashes, entry_same, schedule, suggestions, today_queue
from engine.dispatcher import undo_changeset
from engine.today import agenda
from tests.test_day_capacity import _TEST, NOW, build, connected, day, make, meeting

TOUR = "Holiday Lights Tour"
PARKING = "Lot B parking"


def _own(store, title, start, end, **more) -> str:
    """An entry made from a saved input: it carries its source and the words that show it, and no code to share."""
    return make(
        store,
        "event",
        trust="trusted",
        title=title,
        start=start,
        end=end,
        source="s",
        evidence={"source": "s", "quote": f"{title} at the time shown"},
        **more,
    )


def _qa(store) -> tuple[str, str]:
    start, end = f"{day(5)}T19:30:00+00:00", f"{day(5)}T21:00:00+00:00"
    connected(store, "tour", TOUR, start, end)
    twin = _own(store, TOUR, start, end)
    parking = _own(store, PARKING, f"{day(5)}T15:30:00+00:00", f"{day(6)}T10:00:00+00:00", window=True)
    return twin, parking


def _lines(ws, store, cfg, kind):
    return [x for x in today_queue.queue(ws, store, cfg, NOW) if x.kind == kind]


def test_the_qa_data_makes_no_clash_and_one_question_about_the_pair(tmp_path):
    ws, cfg, store = build(tmp_path)
    try:
        twin, _ = _qa(store)
        assert day_clashes.upcoming(store, cfg, NOW) == []
        assert _lines(ws, store, cfg, "clash") == []
        (ask,) = _lines(ws, store, cfg, "same")
        assert (ask.key, ask.entry, ask.text, ask.other) == (f"same:{twin}", twin, TOUR, TOUR)
        # The parking window is on the schedule all the same.
        assert PARKING in [a.title for a in agenda(store, cfg, NOW, through=NOW.date() + timedelta(days=6))]
    finally:
        store.close()


@pytest.mark.parametrize(
    ("more", "kind"),
    [
        ({"title": "Subject: Your tour is booked"}, "mail"),
        ({"title": "Tour on Saturday", "trust": "trusted"}, "note"),
        ({"title": "booking.pdf"}, "handed"),
    ],
)
def test_the_question_names_what_the_entry_was_made_from_and_the_others_calendar(tmp_path, more, kind):
    """S-2990: never "your mail" for a note or a file."""
    ws, cfg, store = build(tmp_path)
    try:
        made = {
            "kind": "pasted",
            "content_hash": "c" * 64,
            "received_at": NOW.isoformat(),
            "trust": "untrusted",
            **more,
        }
        with store.transaction() as tx:
            source = tx.create("source", made, _TEST).id
        start, end = f"{day(5)}T19:30:00+00:00", f"{day(5)}T21:00:00+00:00"
        connected(store, "tour", TOUR, start, end)
        twin = make(store, "event", trust="trusted", title=TOUR, start=start, end=end, source=source)
        (ask,) = _lines(ws, store, cfg, "same")
        assert (ask.entry, ask.state, ask.subject) == (twin, kind, more["title"]) and ask.other_source_name
    finally:
        store.close()


def test_a_real_triple_booking_still_names_its_three_entries_and_its_overlap(tmp_path):
    ws, cfg, store = build(tmp_path)
    try:
        for key, title, start, end in (
            ("a", "Planning", "09:00", "10:00"),
            ("b", "Review", "09:30", "10:30"),
            ("c", "Budget call", "09:45", "11:00"),
        ):
            connected(store, key, title, f"{day(2)}T{start}:00+00:00", f"{day(2)}T{end}:00+00:00")
        _qa(store)
        (line,) = _lines(ws, store, cfg, "clash")
        assert line.count == 3
        found = schedule.clashes(store, cfg, NOW, NOW.date(), 7)
        assert {(c.first.item.title, c.second.item.title) for c in found} >= {("Planning", "Review")}
        assert {t for c in found for t in (c.first.item.title, c.second.item.title)} == {
            "Planning",
            "Review",
            "Budget call",
        }
    finally:
        store.close()


def test_a_window_never_clashes_with_a_meeting_and_a_calendar_event_with_no_kind_does(tmp_path):
    ws, cfg, store = build(tmp_path)
    try:
        connected(store, "m", "Planning", f"{day(2)}T09:00:00+00:00", f"{day(2)}T10:00:00+00:00")
        _own(store, "Hotel stay", f"{day(2)}T08:00:00+00:00", f"{day(3)}T11:00:00+00:00", window=True)
        assert day_clashes.upcoming(store, cfg, NOW) == []
        connected(store, "n", "Review", f"{day(2)}T09:30:00+00:00", f"{day(2)}T10:30:00+00:00")
        assert [(c.first.item.title, c.second.item.title) for c in day_clashes.upcoming(store, cfg, NOW)] == [
            ("Planning", "Review")
        ]
    finally:
        store.close()


def test_a_delivery_window_never_clashes(tmp_path):
    ws, cfg, store = build(tmp_path)
    try:
        connected(store, "m", "Planning", f"{day(2)}T09:00:00+00:00", f"{day(2)}T10:00:00+00:00")
        _own(
            store,
            "Parcel delivery",
            f"{day(2)}T08:00:00+00:00",
            f"{day(2)}T12:00:00+00:00",
            delivery={"order": "ord-1", "status": "on_its_way", "dated": True},
        )
        assert day_clashes.upcoming(store, cfg, NOW) == []
    finally:
        store.close()


def test_same_links_them_as_one_entry_with_undo_and_the_question_is_gone(tmp_path):
    ws, cfg, store = build(tmp_path)
    try:
        twin, _ = _qa(store)
        changeset = entry_same.confirm(store, cfg, twin, NOW)
        assert store.read().get("event", twin).data["same_as"]
        assert _lines(ws, store, cfg, "same") == [] and _lines(ws, store, cfg, "clash") == []
        shown = [a.title for a in agenda(store, cfg, NOW, through=NOW.date() + timedelta(days=6))]
        assert shown.count(TOUR) == 1, "one entry on the schedule"
        undo_changeset(store, changeset)
        assert store.read().get("event", twin).data["same_as"] is None
        assert len(_lines(ws, store, cfg, "same")) == 1
    finally:
        store.close()


def test_different_keeps_both_and_they_may_clash_and_taking_it_back_asks_again(tmp_path):
    ws, cfg, store = build(tmp_path)
    try:
        twin, _ = _qa(store)
        made = entry_same.decline(store, cfg, twin, NOW)
        assert _lines(ws, store, cfg, "same") == []
        (line,) = _lines(ws, store, cfg, "clash")
        assert (line.text, line.other) == (TOUR, TOUR)
        assert suggestions.take_back(store, made)
        assert len(_lines(ws, store, cfg, "same")) == 1 and _lines(ws, store, cfg, "clash") == []
    finally:
        store.close()


def test_a_person_typed_entry_with_the_calendars_title_is_a_real_clash_and_no_question(tmp_path):
    ws, cfg, store = build(tmp_path)
    try:
        start, end = f"{day(5)}T19:30:00+00:00", f"{day(5)}T21:00:00+00:00"
        connected(store, "tour", TOUR, start, end)
        meeting(store, TOUR, start, end)
        assert _lines(ws, store, cfg, "same") == [] and len(_lines(ws, store, cfg, "clash")) == 1
    finally:
        store.close()


def test_a_different_title_at_the_same_time_is_not_asked_about(tmp_path):
    ws, cfg, store = build(tmp_path)
    try:
        start, end = f"{day(5)}T19:30:00+00:00", f"{day(5)}T21:00:00+00:00"
        connected(store, "tour", TOUR, start, end)
        _own(store, "Dentist", start, end)
        assert _lines(ws, store, cfg, "same") == [] and len(_lines(ws, store, cfg, "clash")) == 1
    finally:
        store.close()


def test_the_routes_answer_same_and_different_with_undo_and_refuse_when_nothing_is_asked(tmp_path):
    from datetime import UTC, datetime

    from fastapi.testclient import TestClient

    from api.app import create_app

    ws, cfg, store = build(tmp_path)
    today = datetime.now(UTC).date()
    start, end = f"{today + timedelta(days=2)}T19:30:00+00:00", f"{today + timedelta(days=2)}T21:00:00+00:00"
    try:
        connected(store, "tour", TOUR, start, end)
        twin = _own(store, TOUR, start, end)
        other = _own(store, "Another tour", f"{today + timedelta(days=3)}T10:00:00+00:00", None)
    finally:
        store.close()
    client = TestClient(create_app(ws, cfg, "t", start_worker=False))
    client.headers["Authorization"] = "Bearer t"
    api = cfg.server.base_path.rstrip("/") + "/api"
    assert client.post(f"{api}/events/{other}/same").status_code == 409
    assert client.post(f"{api}/events/{other}/not-same").status_code == 409
    assert client.post(f"{api}/events/EVT-none/same").status_code == 404
    made = client.post(f"{api}/events/{twin}/same")
    assert made.status_code == 200
    page = client.get(f"{api}/schedule", params={"from": today.isoformat(), "days": 7}).json()
    assert [e["title"] for d in page["days"] for e in d["timed"]].count(TOUR) == 1 and page["clashes"] == []
    assert client.post(f"{api}/changesets/{made.json()['changeset']}/undo", json={"ops": None}).status_code == 200
    put = client.post(f"{api}/events/{twin}/not-same")
    assert put.status_code == 200
    page = client.get(f"{api}/schedule", params={"from": today.isoformat(), "days": 7}).json()
    assert len(page["clashes"]) == 1
    assert client.post(f"{api}/suggestions/not-now/{put.json()['signal']}/undo", json={"ops": None}).status_code == 200
    page = client.get(f"{api}/schedule", params={"from": today.isoformat(), "days": 7}).json()
    assert page["clashes"] == []
