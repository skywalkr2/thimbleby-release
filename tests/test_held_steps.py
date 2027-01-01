"""Every step that can wait is asked as a question about one thing: what it is about, the value now and the new one
(design 6.7, "Act, or ask one thing"). Names and ids come from the fixtures."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import time_machine

from engine import held_ask, held_steps
from engine.applier import Context, Inputs, Problem, apply_as_person, apply_changeset, release, unrelease_held
from engine.names import People
from engine.ops import CHANGESET, OP_MODELS
from engine.storage import Store, StoreError
from engine.today_queue import queue
from engine.workspace import init_workspace
from tests.conftest import DEMO_B
from tests.test_corrections import NOW
from tests.test_held_lapse import _TEST, asked_by
from tests.test_knowledge_records import apply, request, source
from tests.test_made_record_holds import RAW, made_by_the_person

WORDS = json.loads((Path(__file__).parents[1] / "web/src/wording/en.json").read_text(encoding="utf-8"))
#: The ops `held_ask` shapes itself, whatever the state of their record.
SHAPED_THERE = {
    "action.close",
    "action.drop",
    "action.move",
    "action.owners",
    "action.part",
    "person.add",
    "person.contact",
    "question.done",
    "question.drop",
    "question.move",
}


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    yield ws, cfg, store
    store.close()


def held(env, *ops, raw=RAW):
    """What one mail proposes: the change it makes, its steps and the questions they ask."""
    ws, cfg, store = env
    cs_id, _ = apply(store, cfg, list(ops), origin="input", trust="untrusted", source_id=source(store), raw=raw)
    asked_by(store, cs_id)
    outcomes = store.read().get("changeset", cs_id).data["ops"]
    people = People(store, cfg)
    asked = {
        o["index"]: held_ask.of_outcome(store.read(), people, o, cfg=cfg, asked_at=NOW.isoformat())
        for o in outcomes
        if o["status"] == "held"
    }
    return cs_id, outcomes, asked


def test_every_op_that_can_wait_has_a_question_of_its_own_or_is_never_held():
    known = set(held_steps.SHAPES) | SHAPED_THERE | held_steps.LABELLED | set(held_steps.NEVER_HELD)
    assert sorted(set(OP_MODELS) - known) == [], "a new op needs a question (engine/held_steps.py) or is never held"


def test_every_question_has_its_words_and_none_is_only_a_change_to_review():
    for step in sorted(held_steps.STEPS):
        for part in ("q", "a", "k"):
            assert f"queue.held.{part}.step.{step}" in WORDS, (step, part)
    assert "queue.held" not in WORDS, "no held step is worded without its item and its values"
    assert not [k for k, v in WORDS.items() if "Review a waiting change" in str(v)]


def test_every_step_the_shapes_can_give_is_one_the_screen_words():
    code = Path(held_steps.__file__).read_text(encoding="utf-8")
    given = set(re.findall(r'"step": "(\w+)"', code)) | set(re.findall(r'_(?:on|new|of_record|list)\("(\w+)"', code))
    assert given <= set(held_steps.STEPS), given - set(held_steps.STEPS)


@time_machine.travel("2026-10-05T15:00:00+00:00", tick=True)  # a move is asked about while the day is still to come
def test_held_rows_name_their_record_and_show_both_values(env):
    """A mail that rewords a to-do the person made, adds notes, pauses it and moves an entry of theirs (S-1520)."""
    _, cfg, store = env
    mine = made_by_the_person(store, cfg)
    with store.transaction() as tx:
        entry = tx.create("event", {"title": "Hall visit", "start": "2026-10-19"}, _TEST).id
    on = {"kind": "action", "id": mine, "evidence": {"quote": "reworded"}}
    _, outcomes, asked = held(
        env,
        {"op": "record.set", "field": "text", "value": "Book a smaller hall", **on},
        {"op": "record.set", "field": "notes", "value": "Call them first.", **on},
        {"op": "action.hold", "id": mine, "waiting_for": "the proof", "evidence": {"quote": "paused for the proof"}},
        {"op": "event.set", "id": entry, "start": "2026-10-20", "evidence": {"quote": "due on 2026-10-20"}},
    )
    assert [o["status"] for o in outcomes] == ["held"] * 4, outcomes
    text, notes, hold, event = (asked[i] for i in range(4))
    assert (text["step"], text["item"], text["value"], text["from_value"]) == (
        "set",
        "Book the hall",
        "Book a smaller hall",
        "Book the hall",
    )
    assert (notes["item"], notes["field"], notes["value"]) == ("Book the hall", "notes", "Call them first.")
    assert (hold["step"], hold["item"], hold["value"]) == ("hold", "Book the hall", "the proof")
    assert (event["step"], event["item"]) == ("event_move", "Hall visit")
    assert event["value"].startswith("2026-10-20") and event["from_value"].startswith("2026-10-19")
    assert {a["record"] for a in asked.values()} == {mine, entry} and all(a["quote"] for a in asked.values())


def test_a_plain_note_never_waits_under_another_steps_reason(env):
    _, cfg, store = env
    mine = made_by_the_person(store, cfg)
    quote = {"evidence": {"quote": "due on 2026-10-20"}}
    _, outcomes, _ = held(
        env,
        {"op": "event.add", "title": "Hall day", "start": "2026-10-20", **quote},
        {"op": "record.set", "kind": "action", "id": mine, "field": "due", "value": "2026-10-20", **quote},
        {"op": "note", "text": "The hall is nearly booked."},
    )
    assert [o["status"] for o in outcomes] == ["applied", "held", "applied"], outcomes


def two_field_edit(env, mine) -> str:
    """The change that holds an edit of two fields of a to-do, read from the person's folder."""
    _, cfg, store = env
    version = store.read().get("action", mine).version
    fields = {"text": "Book a smaller hall", "due": "2026-10-20"}
    edit = {"op": "record.edit", "record": {"kind": "action", "id": mine}, "fields": fields, "read_version": version}
    cs = CHANGESET.validate_python({"ops": [edit]}, context={"op_models": store.plugins.ops})
    inputs = Inputs(request(store, "pm"), None, "", "", "trusted")
    ctx = Context(store, cfg, People(store, cfg), tuple(store.plugins.ops), inputs, actor="pm")
    cs_id = apply_changeset(cs, [Problem("outside-edit", "hold", 0, "An edit from your folder.")], ctx, run=None)
    asked_by(store, cs_id)
    return cs_id


def test_a_step_that_would_change_two_fields_is_two_questions_answered_apart(env):
    ws, cfg, store = env
    mine = made_by_the_person(store, cfg)
    cs_id = two_field_edit(env, mine)
    outcomes = store.read().get("changeset", cs_id).data["ops"]
    assert [(o["status"], sorted(o["op"]["fields"])) for o in outcomes] == [("held", ["text"]), ("held", ["due"])]
    lines = [line for line in queue(ws, store, cfg, NOW) if line.kind == "held" and line.changeset == cs_id]
    assert [line.held["field"] for line in lines] == ["text", "due"]
    release(store, cfg, cs_id, 1, now=NOW)
    now = store.read().get("action", mine).data
    assert (now["text"], str(now["due"])) == ("Book the hall", "2026-10-20")
    release(store, cfg, cs_id, 0, now=NOW)  # the other answer still goes through: their own answer moved the record on
    assert store.read().get("action", mine).data["text"] == "Book a smaller hall"
    unrelease_held(store, cs_id, 1)
    now = store.read().get("action", mine).data
    assert (now["text"], now["due"]) == ("Book a smaller hall", None)


def test_undo_of_one_answer_never_carries_a_change_nobody_saw_into_the_other_question(env):
    """The record changed between the answer and its Undo: the other part is refused, never written over it."""
    _, cfg, store = env
    mine = made_by_the_person(store, cfg)
    cs_id = two_field_edit(env, mine)
    release(store, cfg, cs_id, 1, now=NOW)
    apply_as_person(
        store, cfg, [{"op": "record.set", "kind": "action", "id": mine, "field": "text", "value": "Book the barn"}],
        "Changed on another screen", note="",
    )  # fmt: skip
    unrelease_held(store, cs_id, 1)
    with pytest.raises(StoreError):
        release(store, cfg, cs_id, 0, now=NOW)
    assert store.read().get("action", mine).data["text"] == "Book the barn"


def test_an_answer_taken_back_and_given_again_leaves_the_other_question_answerable(env):
    _, cfg, store = env
    mine = made_by_the_person(store, cfg)
    cs_id = two_field_edit(env, mine)
    release(store, cfg, cs_id, 1, now=NOW)
    unrelease_held(store, cs_id, 1)
    release(store, cfg, cs_id, 1, now=NOW)
    unrelease_held(store, cs_id, 1)
    release(store, cfg, cs_id, 0, now=NOW)
    now = store.read().get("action", mine).data
    assert (now["text"], now["due"]) == ("Book a smaller hall", None)


def test_two_steps_of_one_message_are_two_questions_and_a_step_that_comes_with_another_asks_nothing(env):
    ws, cfg, store = env
    mine = made_by_the_person(store, cfg)
    cs_id, outcomes, _ = held(
        env,
        {"op": "record.set", "kind": "action", "id": mine, "field": "due", "value": "2026-10-20",
         "evidence": {"quote": "due on 2026-10-20"}},
        {"op": "record.set", "kind": "action", "id": mine, "field": "notes", "value": "Call first.",
         "evidence": {"quote": "reworded"}},
        {"op": "project.add", "name": "Hall hire"},
        {"op": "record.log", "project": "$new:2", "text": "The proof comes first."},
    )  # fmt: skip
    assert [o["status"] for o in outcomes] == ["held"] * 4, outcomes
    assert outcomes[3]["waits_for"] == 2
    lines = [line for line in queue(ws, store, cfg, NOW) if line.kind == "held" and line.changeset == cs_id]
    assert [line.op for line in lines] == [0, 1, 2], "its log line comes in with the project, so it asks nothing itself"
    every = [line.key for line in queue(ws, store, cfg, NOW)]
    first = every.index(lines[0].key)
    assert every[first : first + 3] == [line.key for line in lines], "they stand together"
    assert len({line.title for line in lines}) == 1, "each is under the message's own name"


def test_a_step_with_no_shape_or_whose_record_is_gone_is_asked_by_its_label(env):
    _, cfg, store = env
    view, people = store.read(), People(store, cfg)
    asked = held_ask.describe(view, people, {"op": "someone/thing", "n": 1}, label="Order two boxes of paper")
    assert (asked["ask"], asked["step"], asked["item"]) == ("step", "other", "Order two boxes of paper")
    gone = held_ask.describe(view, people, {"op": "action.close", "id": "ACT-999"}, label="Close the poster")
    assert (gone["step"], gone["item"]) == ("other", "Close the poster")
