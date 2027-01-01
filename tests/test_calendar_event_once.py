"""An event of a connected calendar stands once on the schedule (S-2991): the assistant's reading of the event's own
text never makes a second entry for it, whatever the calendar says or leaves out about its notes. The calendars are made
up; the AI is the stub."""

from __future__ import annotations

import json
import os
from datetime import timedelta

import pytest

from engine import entry_same
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.connectors import calendar as calendar_connector
from engine.dispatcher import process
from engine.ops import CHANGESET
from engine.storage import WriteContext
from engine.today import agenda
from engine.watch import refresh
from tests.test_calendar_edit_news import NEXT_WEEK, _source, calendar, event
from tests.test_watch import NOW, make

DAY = NEXT_WEEK + timedelta(days=1)
NOTE = "Call the printer about the keys before we go, and be at the ferry on the day after at 9:00."


def add(title: str, start: str, quote: str) -> dict:
    return {"op": "event.add", "title": title, "start": start, "evidence": {"quote": quote}}


@pytest.fixture
def trip(tmp_path, monkeypatch):
    """A calendar read once already; `trip(note, *ops, told=...)` puts a new event in it, reads it and lets the
    assistant answer with `ops`. `told=False` is an add-on's calendar that doesn't say whether an event has notes."""
    path = tmp_path / "personal.ics"
    ws, cfg, store = make(tmp_path, [_source({"file": str(path)})])
    real = calendar_connector.EventDetails

    def put(text, at):
        path.write_text(text, encoding="utf-8")
        os.utime(path, (at.timestamp(), at.timestamp()))
        return refresh(ws, store, cfg, "s", at)

    def go(note, *ops, told=True, moved=False):
        if not told:
            silent = {"described": None, "entries": False}
            monkeypatch.setattr(calendar_connector, "EventDetails", lambda **k: real(**{**k, **silent}))
        first = event("a", "Planning session", NEXT_WEEK, "")
        put(calendar(first), NOW - timedelta(hours=2))
        got = put(calendar(first, event("b", "Leave for st Alder", DAY, note)), NOW)
        if moved:
            got = put(calendar(first, event("b", "Leave for st Alder", DAY + timedelta(days=1), note)), NOW)
        set_responder(lambda _task: json.dumps({"summary": "A trip.", "ops": list(ops)}))
        handed = [*got.new, *got.changed]
        return store, cfg, [process(ws, store, cfg, Router(cfg, store, env={}), r, now=NOW) for r in handed]

    yield go
    set_responder(None)
    store.close()


def own(store) -> list[str]:
    """The entries the app holds of its own, with no calendar's key."""
    return [e.data["title"] for e in store.read().list("event") if not e.data.get("key")]


def on_the_day(store, cfg, day=DAY) -> list[str]:
    return [i.title for i in agenda(store, cfg, NOW, day.date(), day.date())]


@pytest.mark.parametrize("told, note", [(False, ""), (False, NOTE), (True, NOTE)])
def test_a_new_calendar_event_is_never_entered_a_second_time_from_its_own_text(trip, told, note):
    at = f"{DAY:%Y-%m-%d}T15:00:00+00:00"
    store, cfg, done = trip(note, add("Leave for St Alder", at, "Leave for st Alder"), told=told)
    assert len(done) == 1  # the event reached the assistant, or this proves nothing
    assert own(store) == []
    assert on_the_day(store, cfg) == ["Leave for st Alder"]
    assert entry_same.proposals(store, cfg, NOW) == []


def test_a_moved_event_leaves_no_copy_at_its_new_time(trip):
    at = f"{DAY + timedelta(days=1):%Y-%m-%d}T15:00:00+00:00"
    store, _, done = trip(NOTE, add("Leave for St Alder", at, "Leave for st Alder"), moved=True)
    assert len(done) == 1 and own(store) == []


def test_another_time_in_the_events_notes_and_the_to_do_beside_the_copy_are_kept(trip):
    at = f"{DAY:%Y-%m-%d}T15:00:00+00:00"
    ferry = f"{DAY + timedelta(days=1):%Y-%m-%d}T09:00:00+00:00"
    store, _, _ = trip(
        NOTE,
        add("Leave for St Alder", at, "Leave for st Alder"),
        add("Be at the ferry", ferry, "be at the ferry on the day after at 9:00"),
        {"op": "note", "text": "The keys are with the printer."},
    )
    assert own(store) == ["Be at the ferry"]
    assert store.read().list("note")


def test_a_copy_kept_by_an_earlier_version_is_listed_as_the_event_and_not_asked_about(trip):
    """The doubled entry an earlier version made: the same record, made from the event's own saved text."""
    store, cfg, _ = trip(NOTE)
    read_from = next(s.id for s in store.read().list("source") if (s.data.get("watched") or {}).get("key"))
    kept = {"start": f"{DAY:%Y-%m-%d}T15:00:00+00:00", "source": read_from, "trust": "untrusted"}
    with store.transaction() as tx:
        ctx = WriteContext("engine", "untrusted", "event.add")
        tx.create("event", {"title": "Leave for St Alder", **kept}, ctx)
    assert own(store) == ["Leave for St Alder"]
    assert on_the_day(store, cfg) == ["Leave for st Alder"]
    assert entry_same.proposals(store, cfg, NOW) == []
    # An entry about something else at that moment, read from the same text, stays an entry of its own.
    with store.transaction() as tx:
        tx.create("event", {"title": "Phone the printer", **kept}, ctx)
    assert sorted(on_the_day(store, cfg)) == ["Leave for st Alder", "Phone the printer"]


def _copy_kept(store, **more) -> None:
    """The doubled entry an earlier version made from the event's own saved text."""
    read_from = next(s.id for s in store.read().list("source") if (s.data.get("watched") or {}).get("key"))
    kept = {"title": "Leave for St Alder", "start": f"{DAY:%Y-%m-%d}T15:00:00+00:00", "source": read_from}
    with store.transaction() as tx:
        tx.create("event", {**kept, "trust": "untrusted", **more}, WriteContext("engine", "untrusted", "event.add"))


def test_a_copy_kept_by_an_earlier_version_doesnt_come_back_when_its_event_moves(trip):
    """S-3104"""
    store, cfg, _ = trip(NOTE, moved=True)
    _copy_kept(store, where="Pier 4")
    assert on_the_day(store, cfg) == [], "where the event stood before it moved"
    (left,) = agenda(store, cfg, NOW, (DAY + timedelta(days=1)).date(), DAY.date())
    assert (left.title, left.where, left.own) == ("Leave for st Alder", "Pier 4", False)


def test_a_place_only_the_assistants_copy_carries_is_the_events_then(trip):
    """S-3104"""
    at = f"{DAY:%Y-%m-%d}T15:00:00+00:00"
    store, cfg, _ = trip(NOTE, {**add("Leave for St Alder", at, "Leave for st Alder"), "where": "Pier 4"})
    (only,) = agenda(store, cfg, NOW, DAY.date(), DAY.date())
    assert (only.title, only.where, only.own) == ("Leave for st Alder", "Pier 4", False)


def test_a_change_that_added_nothing_never_says_it_did(trip):
    """S-3104"""
    at = f"{DAY:%Y-%m-%d}T15:00:00+00:00"
    store, _, (made,) = trip(NOTE, add("Leave for St Alder", at, "Leave for st Alder"))
    assert store.read().get("changeset", made).data["summary"] == (
        "It's on your calendar already, so nothing was added."
    )


def test_events_read_as_one_input_after_a_time_away_make_no_copies(trip):
    """S-3104: what was missed comes as one input, which names no single event."""
    store, cfg, _ = trip(NOTE)
    with store.transaction() as tx:
        fields = {
            "kind": "watched:s",
            "title": "2 missed changes",
            "trust": "untrusted",
            "received_at": NOW.isoformat(),
            "content_hash": "c" * 64,
        }
        watched = {"source": "s", "key": "burst:", "change": "new"}
        read_from = tx.create("source", {**fields, "watched": watched}, WriteContext("engine", "untrusted", "x")).id
    at = f"{DAY:%Y-%m-%d}T15:00:00+00:00"
    ops = [add("Leave for St Alder", at, "x"), add("Call the printer", at, "x")]
    cs = CHANGESET.validate_python({"summary": "Two.", "ops": ops}, context={"op_models": store.plugins.ops})
    left = entry_same.without_copies(cs, cfg, store.read(), read_from)
    assert [op.title for op in left.ops] == ["Call the printer"] and left.summary == "Two."
    _copy_kept(store, source=read_from)
    assert on_the_day(store, cfg) == ["Leave for st Alder"], "one already kept is listed as the event"


def test_what_stands_on_the_first_day_of_an_all_day_event_is_never_taken_for_the_event(tmp_path):
    """The check-in on the day a trip begins shares a word and the day with the trip, and is something else."""
    path = tmp_path / "personal.ics"
    ws, cfg, store = make(tmp_path, [_source({"file": str(path)})])
    whole = (
        "BEGIN:VEVENT\nUID:t\nSUMMARY:Trip to St Alder\nDTSTART;VALUE=DATE:{0:%Y%m%d}\nDTEND;VALUE=DATE:{1:%Y%m%d}\n"
    )
    whole = whole.format(DAY, DAY + timedelta(days=3)) + f"DESCRIPTION:{NOTE}\nEND:VEVENT\n"
    first = event("a", "Planning session", NEXT_WEEK, "")
    for text, at in ((calendar(first), NOW - timedelta(hours=2)), (calendar(first, whole), NOW)):
        path.write_text(text, encoding="utf-8")
        os.utime(path, (at.timestamp(), at.timestamp()))
        got = refresh(ws, store, cfg, "s", at)
    day, quote = f"{DAY:%Y-%m-%d}", "Call the printer about the keys before we go"
    kept = ["Check in at the Alder Inn", "Trip form due", "Trip dinner"]
    ops = [add(title, day, quote) for title in (*kept, "St Alder trip")]
    set_responder(lambda _task: json.dumps({"summary": "A trip.", "ops": ops}))
    try:
        for r in [*got.new, *got.changed]:
            process(ws, store, cfg, Router(cfg, store, env={}), r, now=NOW)
        assert sorted(own(store)) == sorted(kept)  # the trip under its own name again is the only copy
        assert sorted(on_the_day(store, cfg)) == sorted([*kept, "Trip to St Alder"])
    finally:
        set_responder(None)
        store.close()


@pytest.mark.parametrize(
    "title, event_title, same",
    [
        ("Leave for St Alder", "Leave for st Alder", True),
        ("Dentist appointment", "Dentist", True),
        ("Lunch with Mira", "Swimming with Ada for Tom", False),
        ("Budget meeting", "Board meeting", False),
        ("Dentist for Tom Vane", "Optician for Anna Vane", False),
    ],
)
def test_two_things_at_one_moment_are_one_only_when_named_nearly_the_same(title, event_title, same):
    assert entry_same._named_alike(title, event_title, False, 60) is same
