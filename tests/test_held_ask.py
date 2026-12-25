"""A held item is asked as a question (design 7.6, 7.7): the line says what would change, who was told, and the words it
rests on; keeping things as they are leaves the list, records one correction the assistant learns from, and can be taken
back. Names, ids and texts come from the fixtures."""

from __future__ import annotations

import json

import pytest

from engine import held_ask
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.applier import DECLINED_REASON, decline_held, undecline_held
from engine.dispatcher import process
from engine.intake import hand_in
from engine.names import People
from engine.storage import Store, StoreError
from engine.today_queue import queue
from engine.workspace import init_workspace
from tests.conftest import DEMO_B
from tests.test_corrections import NOW, other_of, signals
from tests.test_hold_drop_fold import _TEST, DROPPING, OPEN, RAW, data, drop_op


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    yield ws, cfg, store
    store.close()
    set_responder(None)


def held_drop(env):
    """A run's drop of an action someone was told about: it waits for the person. Returns the changeset, its index and
    the action."""
    ws, cfg, store = env
    action = OPEN[0]["id"]
    someone = other_of(cfg)
    with store.transaction() as tx:
        tx.update(
            "action",
            action,
            {"told": {someone: NOW.date().isoformat()}},
            _TEST,
            read_version=tx.get("action", action).version,
        )
    set_responder(lambda task: json.dumps({"summary": "Dropped.", "ops": [drop_op(action)]}))
    handed = hand_in(ws, store, pasted=RAW, now=NOW)
    cs_id = process(ws, store, cfg, Router(cfg, store, env={}), handed.request, now=NOW)
    (outcome,) = store.read().get("changeset", cs_id).data["ops"]
    assert outcome["status"] == "held", outcome
    return cs_id, outcome["index"], action


def test_a_held_drop_is_asked_with_who_was_told_and_the_words_it_rests_on(env):
    ws, cfg, store = env
    cs_id, index, action = held_drop(env)
    line = next(line for line in queue(ws, store, cfg, NOW) if line.kind == "held")
    assert line.held["ask"] == "drop"
    assert line.held["item"] == " ".join(data(store, "action", action)["text"].split())
    assert (
        line.held["told"] == [People(store, cfg).name(other_of(cfg))] and line.held["told_on"] == NOW.date().isoformat()
    )
    assert line.held["quote"] == DROPPING


def test_close_date_and_routing_holds_are_asked_as_what_they_would_change(env):
    _, cfg, store = env
    people = People(store, cfg)
    view = store.read()
    mine = OPEN[0]
    close = held_ask.describe(view, people, {"op": "action.close", "id": mine["id"], "evidence": {"quote": "done"}})
    owners = [people.owner(o) for o in view.get("action", mine["id"]).data["owners"]]
    assert close == {
        "ask": "close",
        "item": " ".join(mine["text"].split()),
        "quote": "done",
        "record": mine["id"],
        "record_kind": "action",
        "owners": owners,
        "reporter": None,
    }
    moved = held_ask.describe(
        view, people, {"op": "record.set", "kind": "action", "id": mine["id"], "field": "due", "value": "2030-11-05"}
    )
    assert moved["ask"] == "date" and moved["value"] == "2030-11-05" and moved["item"] == close["item"]
    question = view.list("question")[0]
    target = next(p for p in view.list("person") if p.id != question.data["to"])
    sent = held_ask.describe(view, people, {"op": "question.move", "id": question.id, "to": target.id})
    assert sent["ask"] == "routing" and sent["to_name"] == target.data["full_name"]
    kept = held_ask.describe(view, people, {"op": "note", "text": "x"})
    assert (kept["ask"], kept["step"], kept["item"]) == ("step", "note", "x")


def test_keeping_things_as_they_are_leaves_the_list_and_records_one_correction(env):
    ws, cfg, store = env
    cs_id, index, action = held_drop(env)
    decline_held(store, cs_id, index, now=NOW)
    outcome = store.read().get("changeset", cs_id).data["ops"][index]
    assert outcome["status"] == "undone" and outcome["reason"] == DECLINED_REASON
    assert data(store, "action", action)["status"] == "open"
    assert not [line for line in queue(ws, store, cfg, NOW) if line.kind == "held"]
    (signal,) = signals(store, "held_declined")
    assert action in signal["refs"] and cs_id in signal["refs"]
    with pytest.raises(StoreError):
        decline_held(store, cs_id, index, now=NOW)


def test_taking_that_back_makes_it_wait_again_and_the_correction_is_not_learned_from(env):
    ws, cfg, store = env
    cs_id, index, action = held_drop(env)
    before = store.read().get("changeset", cs_id).data["ops"][index]["reason"]
    decline_held(store, cs_id, index, now=NOW)
    undecline_held(store, cs_id, index)
    outcome = store.read().get("changeset", cs_id).data["ops"][index]
    assert outcome["status"] == "held" and outcome["reason"] == before
    assert any(line.kind == "held" for line in queue(ws, store, cfg, NOW))
    with pytest.raises(StoreError):
        undecline_held(store, cs_id, index)


def test_the_changes_card_carries_the_same_question_and_the_reason_in_todays_words(env):
    """The card of a change (the inspector) asks a held drop as Today's line does, and says why it waits in the words
    checks use now, even for a hold stored before they changed."""
    from api.routes import _op_view
    from engine.applier import REACHED_WAITS

    ws, cfg, store = env
    cs_id, index, action = held_drop(env)
    outcome = dict(store.read().get("changeset", cs_id).data["ops"][index])
    outcome["reason"] = "Someone has already been sent this: look at it before dropping it?"  # an older wording
    asked_at = store.read().get("changeset", cs_id).data["created_at"]
    shown = _op_view(outcome, store, People(store, cfg), {}, cfg=cfg, asked_at=asked_at)
    line = next(line for line in queue(ws, store, cfg, NOW) if line.kind == "held")
    assert shown.held is not None and shown.held.model_dump(exclude_defaults=True) == {
        k: v for k, v in line.held.items() if v
    }
    assert shown.reason == REACHED_WAITS and "?" not in shown.reason


def test_a_held_move_says_the_date_it_has_now(env):
    _, cfg, store = env
    people = People(store, cfg)
    mine = OPEN[0]
    op = {"op": "action.move", "id": mine["id"], "due": "2026-12-01", "evidence": {"quote": "the move"}}
    asked = held_ask.describe(store.read(), people, op)
    assert asked["ask"] == "move" and asked["value"] == "2026-12-01"
    assert asked["from_value"] == (str(mine["due"]) if mine.get("due") else None)


def test_a_held_asks_told_names_are_exactly_who_is_told_when_it_is_dropped(env):
    """The person themself and anyone they only watch are left out of `told`, for a drop and for the ending question."""
    ws, cfg, store = env
    action = OPEN[0]["id"]
    me = People(store, cfg).pm
    other = other_of(cfg)
    watched = next(p.id for p in store.read().list("person") if p.id not in (me, other))
    with store.transaction() as tx:
        found = tx.get("person", watched)
        tx.update("person", watched, {"stance": "watch"}, _TEST, read_version=found.version)
        found = tx.get("action", action)
        told = {me: NOW.date().isoformat(), other: NOW.date().isoformat(), watched: NOW.date().isoformat()}
        tx.update("action", action, {"told": told}, _TEST, read_version=found.version)
    view = store.read()
    people = People(store, cfg)
    names = [people.name(other)]
    dropped = held_ask.describe(view, people, drop_op(action), cfg=cfg)
    assert dropped["told"] == names
    asked = held_ask.describe(view, people, {"op": "action.close", "id": action}, choice=True, cfg=cfg)
    assert asked["ask"] == "ending" and asked["told"] == names and asked["told_on"] == NOW.date().isoformat()
    # Without the config there is no stance to read, so nothing is left out.
    assert len(held_ask.describe(view, people, drop_op(action))["told"]) == 3


def test_a_day_the_rules_found_is_asked_as_a_question_about_that_day_and_its_hold_has_no_internal_word(env):
    from engine.applier import DATED_WAITS

    _, _, store = env
    op = {
        "op": "fact",
        "text": "Your next payment is due 2026-12-01.",
        "on": "2026-12-01",
        "on_kind": "renewal",
        "group": "dates-found",
        "evidence": {"quote": "Your next payment is due 2026-12-01."},
    }
    shown = held_ask.describe(store.read(), None, op)
    assert shown["ask"] == "fact_date" and shown["value"] == "2026-12-01" and shown["day"] == "renewal"
    assert shown["quote"] == "Your next payment is due 2026-12-01."
    assert "input" not in DATED_WAITS.lower()
    # A fact with no such group is not this question.
    assert held_ask.describe(store.read(), None, {**op, "group": None})["step"] == "fact"
