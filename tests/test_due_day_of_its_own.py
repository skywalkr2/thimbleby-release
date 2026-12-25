# ruff: noqa: F811
"""A to-do given a day of its own no longer hangs on the calendar entry it was due at (S-2129; design 6.7, 6.33): the
entry moving never writes over the day, the day is marked as the person's, and a hold the called-off entry made ends.
Undo of a hold brings it back whole. Names and ids come from the fixtures."""

from __future__ import annotations

import pytest

from engine import called_off, entry_ties
from engine.applier import apply_as_person
from engine.dispatcher import undo_changeset
from engine.today import zone
from tests import test_called_off
from tests.test_called_off import NOW, data, entry, todo
from tests.test_knowledge_records import source as a_source
from tests.test_on_hold_and_follow_ups import api  # noqa: F401  (the fixture)
from tests.test_since_yesterday import apply_at

env = test_called_off.env
OWN_DAY = "2026-11-16"
MOVED = "2026-11-20T14:00:00+00:00"
MOVED_DAY = "2026-11-20"


def edit(store, item, **fields):
    record = {"kind": "action", "id": item}
    version = store.read().get("action", item).version
    return {"op": "record.edit", "record": record, "fields": fields, "read_version": version}


def by_the_screen(env, item):
    _, cfg, store = env
    ops = [edit(store, item, due=OWN_DAY, due_words=None, due_check=False)]
    return apply_as_person(store, cfg, ops, "Changed the date")


def by_a_move(env, item):
    _, cfg, store = env
    return apply_as_person(store, cfg, [{"op": "action.move", "id": item, "due": OWN_DAY}], "Moved it")


def by_setting_the_field(env, item):
    _, cfg, store = env
    op = {"op": "record.set", "kind": "action", "id": item, "field": "due", "value": OWN_DAY}
    return apply_as_person(store, cfg, [op], "Set the date")


WAYS = pytest.mark.parametrize("give_a_day", [by_the_screen, by_a_move, by_setting_the_field])


def move_the_entry(env, meeting):
    _, cfg, store = env
    record = store.read().get("event", meeting)
    ops = [called_off._edit(record, {"start": MOVED})]
    return apply_as_person(store, cfg, ops, "Moved the meeting")


@WAYS
def test_the_day_the_person_sets_stays_when_the_meeting_moves(env, give_a_day):
    _, _, store = env
    meeting = entry(store)
    item = todo(store, meeting, due_words="by the walkthrough")
    done = give_a_day(env, item)
    now = data(store, "action", item)
    assert now["due"] == OWN_DAY and now["due_by_person"] is True
    assert not now.get("due_event") and not now.get("due_words")
    move_the_entry(env, meeting)
    assert data(store, "action", item)["due"] == OWN_DAY
    undo_changeset(store, done)
    back = data(store, "action", item)
    assert back["due_event"] == meeting and not back.get("due_by_person") and back["due_words"] == "by the walkthrough"


def test_a_to_do_whose_day_nobody_changed_still_follows_its_meeting(env):
    """Editing the words, or saving the same day again, leaves the tie: only a day of its own ends it."""
    _, cfg, store = env
    meeting = entry(store)
    item = todo(store, meeting)
    apply_as_person(store, cfg, [edit(store, item, text="Send the agenda and the floor plan")], "Reworded it")
    apply_as_person(store, cfg, [edit(store, item, due=data(store, "action", item)["due"])], "Saved it")
    assert data(store, "action", item)["due_event"] == meeting
    move_the_entry(env, meeting)
    assert data(store, "action", item)["due"] == MOVED_DAY


@WAYS
def test_a_hold_the_called_off_meeting_made_ends_when_the_to_do_gets_a_day_of_its_own(env, give_a_day):
    _, cfg, store = env
    meeting = entry(store)
    item = todo(store, meeting)
    called_off.call_off(store, cfg, meeting)
    held = data(store, "action", item)["on_hold"]
    assert held["entry"] == meeting
    done = give_a_day(env, item)
    assert not data(store, "action", item).get("on_hold")
    # The meeting's new date changes nothing of it: neither its day nor a hold that would come back.
    fresh = called_off.new_date(store, cfg, meeting, MOVED)
    now = data(store, "action", item)
    assert now["due"] == OWN_DAY and not now.get("on_hold")
    undo_changeset(store, fresh)
    undo_changeset(store, done)
    back = data(store, "action", item)
    assert back["on_hold"] == held and back["due_event"] == meeting


@WAYS
def test_a_hold_the_person_made_stays_when_the_day_changes(env, give_a_day):
    _, _, store = env
    hold = {"waiting_for": "the venue", "since": "2026-11-01"}
    item = todo(store, entry(store), on_hold=hold)
    give_a_day(env, item)
    assert data(store, "action", item)["on_hold"] == hold


def test_tying_a_to_do_held_for_one_meeting_to_another_ends_the_first_ones_hold(env):
    _, cfg, store = env
    first, second = entry(store), entry(store, title="Rehearsal", start=MOVED)
    item = todo(store, first)
    called_off.call_off(store, cfg, first)
    tied = entry_ties.tied_fields(store.read().get("event", second), zone(cfg))
    apply_as_person(store, cfg, [edit(store, item, **tied)], "Tied it to the rehearsal")
    now = data(store, "action", item)
    assert now["due_event"] == second and now["due"] == MOVED_DAY and not now.get("on_hold")


def test_a_day_read_from_outside_is_never_marked_as_the_persons(env):
    """An untrusted input that moves the to-do ends the tie as before, and the day stays its own reading."""
    _, _, store = env
    item = todo(store, entry(store))
    said = "The agenda will be with you on 2026-11-16 instead."
    op = {"op": "action.move", "id": item, "due": OWN_DAY, "due_words": "on 2026-11-16", "evidence": {"quote": said}}
    apply_at(env, [op], NOW, quote_in=said)
    now = data(store, "action", item)
    assert now.get("due_by_person") in (None, False)
    assert (now["due"], bool(now.get("due_event"))) in ((OWN_DAY, False), ("2026-11-12", True))


def test_undo_of_a_hold_brings_back_what_made_it_and_the_outside_mark(api):
    """Take off hold, or put on hold anew, then Undo: the hold is exactly what it was, so its words read from an input
    are still shown to the assistant as outside words, and the called-off entry still ends it."""
    client, base, store, _ = api
    meeting = entry(store)
    was = {
        "waiting_for": "Waits for a new date for the walkthrough",
        "since": "2026-11-01",
        "entry": meeting,
        "source": a_source(store),
    }
    item = todo(store, meeting, on_hold=was)
    off = client.post(f"{base}/actions/{item}/unhold")
    assert off.status_code == 200 and not data(store, "action", item).get("on_hold")
    client.post(f"{base}/actions/{item}/hold/restore", json={"hold": off.json()["previous"]})
    assert data(store, "action", item)["on_hold"] == was
    again = client.post(f"{base}/actions/{item}/hold", json={"waiting_for": "the printer"})
    assert "source" not in data(store, "action", item)["on_hold"]
    client.post(f"{base}/actions/{item}/hold/restore", json={"hold": again.json()["previous"]})
    assert data(store, "action", item)["on_hold"] == was
