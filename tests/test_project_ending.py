"""Ending a project winds down what is open on it (design 6.7, project endings).

A status whose meaning is done drops, in the same changeset and op group, every open action and every open or sent
question filed about the project: dropped, never done, nobody credited. From the person it applies at once with Undo;
read from an input, the ending and its drops wait together, and the person keeps an item by declining its drop. A
status that only pauses leaves everything open. Names and ids come from the fixtures.
"""

from __future__ import annotations

import pytest

from engine.applier import decline_held, release
from engine.dispatcher import undo_changeset
from engine.endings import PROJECT_ENDED, finish_ending, held_endings
from engine.lists import DEFAULTS
from engine.storage import Store, StoreError, WriteContext
from engine.workspace import init_workspace
from engine.yaml_load import load_yaml
from tests.conftest import DEMO_B, fixture_records
from tests.test_knowledge_records import apply, source

_TEST = WriteContext(actor="pm", trust="trusted", op="test.project-ending")
PROJECT = next(p for p in fixture_records(DEMO_B, "project") if p.get("status"))
RAW = "Good news: the whole project is complete, the direction is chosen."
QUOTE = "the whole project is complete"


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    yield cfg, store
    store.close()


def statuses(cfg, store):
    """A value of the shipped project status list for each meaning, read from the list, never written out."""
    shipped = load_yaml(DEFAULTS.read_text(encoding="utf-8"))["lists"]["project-status"]
    return {meaning: value for value, meaning in shipped["meanings"].items()}


def open_of(store):
    view = store.read()
    actions = [
        a.id
        for a in view.list("action")
        if a.data.get("project") == PROJECT["id"] and a.data["status"] in ("open", "held")
    ]
    questions = [
        q.id
        for q in view.list("question")
        if PROJECT["id"] in (q.data.get("projects") or []) and q.data["status"] in ("open", "sent")
    ]
    return actions, questions


def set_status(value, *, quote=None):
    op = {"op": "record.set", "kind": "project", "id": PROJECT["id"], "field": "status", "value": value}
    if quote:
        op["evidence"] = {"quote": quote}
    return op


def ending(cfg, store, which="done"):
    return statuses(cfg, store)[which]


def test_the_person_completing_a_project_drops_everything_open_with_nobody_credited(env):
    cfg, store = env
    actions, questions = open_of(store)
    assert actions and questions
    cs_id, result = apply(store, cfg, [set_status(ending(cfg, store))], actor="pm")
    assert set(result) == {"applied"}
    assert open_of(store) == ([], [])
    view = store.read()
    for a in actions:
        data = view.get("action", a).data
        assert data["status"] == "dropped" and data["dropped_reason"] == PROJECT_ENDED
        assert not data.get("done_by") and not data.get("done_at")
    assert all(view.get("question", q).data["status"] == "dropped" for q in questions)
    groups = {o["group"] for o in view.get("changeset", cs_id).data["ops"]}
    assert len(groups) == 1


def test_one_undo_brings_the_ending_and_every_drop_back(env):
    cfg, store = env
    before = open_of(store)
    cs_id, _ = apply(store, cfg, [set_status(ending(cfg, store))], actor="pm")
    report = undo_changeset(store, cs_id)
    assert not report.skipped if hasattr(report, "skipped") else True
    assert open_of(store) == before
    assert store.read().get("project", PROJECT["id"]).data["status"] == PROJECT["status"]


def test_an_action_told_to_someone_leaves_no_copyable_line_when_its_project_ends(env):
    cfg, store = env
    actions, _ = open_of(store)
    other = next(p["id"] for p in fixture_records(DEMO_B, "person") if p["id"] != PROJECT.get("owner"))
    with store.transaction() as tx:
        cur = tx.get("action", actions[0])
        tx.update("action", actions[0], {"told": {other: "2026-10-01"}}, _TEST, read_version=cur.version)
    before = {q.id for q in store.read().list("question")}
    apply(store, cfg, [set_status(ending(cfg, store))], actor="pm")
    assert store.read().get("action", actions[0]).data["status"] == "dropped"
    assert {q.id for q in store.read().list("question")} == before


def test_a_paused_project_keeps_its_items_open(env):
    cfg, store = env
    before = open_of(store)
    paused = statuses(cfg, store)["blocked"]
    _, result = apply(store, cfg, [set_status(paused)], actor="pm")
    assert set(result) == {"applied"}
    assert open_of(store) == before
    assert store.read().get("project", PROJECT["id"]).data["status"] == paused


def test_an_ending_read_from_an_input_waits_whole_and_nothing_is_dropped(env):
    cfg, store = env
    before = open_of(store)
    cs_id, result = apply(
        store,
        cfg,
        [set_status(ending(cfg, store), quote=QUOTE)],
        origin="input",
        trust="untrusted",
        source_id=source(store),
        raw=RAW,
    )
    assert set(result) == {"held"} and len(result) == 1 + len(before[0]) + len(before[1])
    assert open_of(store) == before
    assert store.read().get("project", PROJECT["id"]).data["status"] == PROJECT["status"]


def test_the_person_keeps_an_item_by_declining_its_drop_and_releases_the_rest(env):
    cfg, store = env
    actions, questions = open_of(store)
    cs_id, _ = apply(
        store,
        cfg,
        [set_status(ending(cfg, store), quote=QUOTE)],
        origin="input",
        trust="untrusted",
        source_id=source(store),
        raw=RAW,
    )
    ops = store.read().get("changeset", cs_id).data["ops"]
    keep = next(o["index"] for o in ops if o["op"]["op"] == "action.drop" and o["op"]["id"] == actions[0])
    decline_held(store, cs_id, keep)
    for o in ops:
        if o["index"] != keep:
            release(store, cfg, cs_id, o["index"])
    view = store.read()
    assert view.get("action", actions[0]).data["status"] in ("open", "held")
    assert all(view.get("action", a).data["status"] == "dropped" for a in actions[1:])
    assert all(view.get("question", q).data["status"] == "dropped" for q in questions)
    assert view.get("project", PROJECT["id"]).data["status"] == ending(cfg, store)


def test_an_action_waiting_for_an_owner_is_dropped_with_its_pick_an_owner_question(env):
    cfg, store = env
    held = next(
        a for a in store.read().list("action") if a.data["status"] == "held" and a.data.get("project") == PROJECT["id"]
    )
    with store.transaction() as tx:
        asking = tx.create(
            "question",
            {
                "title": "Pick an owner",
                "kind": "routing",
                "to": PROJECT["owner"],
                "projects": [PROJECT["id"]],
                "resolves": {"kind": "owner", "action": held.id},
            },
            _TEST,
        )
    cs_id, result = apply(store, cfg, [set_status(ending(cfg, store))], actor="pm")
    assert "refused" not in result
    view = store.read()
    assert view.get("action", held.id).data["status"] == "dropped"
    assert not view.get("action", held.id).data.get("done_by")
    assert view.get("question", asking.id).data["status"] == "dropped"
    undo_changeset(store, cs_id)
    view = store.read()
    assert view.get("action", held.id).data["status"] == "held"
    assert view.get("question", asking.id).data["status"] == "open"


# ---- what the same change finishes stays finished -------------------------------------------------------------------

REPORT = "I sent the final report"
ANSWERED = "they chose the blue cover"
FINISHED = f"{REPORT}, and {ANSWERED}, so {QUOTE}."


def finishing(store):
    """A to-do done and a question answered on the project, as two steps: with the ids they end."""
    view = store.read()
    actions, questions = open_of(store)
    action = next(a for a in actions if view.get("action", a).data["status"] == "open")
    question = next(q for q in questions if view.get("question", q).data.get("kind") != "routing")
    close = {"op": "action.close", "id": action, "evidence": {"quote": REPORT}}
    answer = {"op": "question.done", "id": question, "answer": "The blue one", "evidence": {"quote": ANSWERED}}
    return action, question, [close, answer]


def of(store, kind, item):
    return store.read().get(kind, item).data


@pytest.mark.parametrize("last", [True, False], ids=["the ending said last", "the ending said first"])
def test_work_the_person_says_is_done_as_the_project_ends_is_done_not_dropped(env, last):
    """ "I sent the final report, so the project is complete": the report is done, the answer kept, the rest dropped."""
    cfg, store = env
    action, question, steps = finishing(store)
    before = open_of(store)
    end = set_status(ending(cfg, store), quote=QUOTE)
    note = {"actor": "pm", "raw": FINISHED, "source_id": source(store, kind="note", trust="trusted")}
    cs_id, result = apply(store, cfg, [*steps, end] if last else [end, *steps], **note)
    assert set(result) == {"applied"}
    done = of(store, "action", action)
    assert done["status"] == "done" and done["done_by"] and not done.get("dropped_reason")
    assert of(store, "question", question)["status"] == "answered"
    assert open_of(store) == ([], [])  # everything else on the project went with it
    undo_changeset(store, cs_id)
    assert open_of(store) == before


def ending_read(env):
    """An input that says the work is done and the project complete: everything it says waits for the person."""
    cfg, store = env
    action, question, steps = finishing(store)
    made = {"origin": "input", "trust": "untrusted", "source_id": source(store), "raw": FINISHED}
    cs_id, result = apply(store, cfg, [*steps, set_status(ending(cfg, store), quote=QUOTE)], **made)
    (waiting,) = held_endings(store.read(), cs_id, store.read().get("changeset", cs_id).data["ops"])
    return cs_id, waiting, action, question, result


def test_an_ending_finished_later_leaves_what_the_same_input_says_is_done_to_its_own_answer(env):
    cfg, store = env
    others = {i for ids in open_of(store) for i in ids}
    cs_id, waiting, action, question, _ = ending_read(env)
    assert {i.id for i in waiting.items} == others - {action, question}  # the choice never offers to drop them
    finish_ending(store, cfg, cs_id, waiting.index, [])
    assert of(store, "project", PROJECT["id"])["status"] == ending(cfg, store)
    assert of(store, "action", action)["status"] != "dropped"
    assert of(store, "question", question)["status"] != "dropped"
    for outcome in of(store, "changeset", cs_id)["ops"]:
        if outcome["status"] == "held":  # the yes to "it is done", given after the project ended
            release(store, cfg, cs_id, outcome["index"])
    assert of(store, "action", action)["status"] == "done" and of(store, "action", action)["done_by"]
    assert of(store, "question", question)["status"] == "answered"


def test_a_waiting_ending_that_already_holds_a_drop_beside_a_done_never_drops_it(env):
    """An ending that began to wait with a drop of the very to-do its input says is done: the drop ends nothing and
    leaves the list with the ending."""
    cfg, store = env
    cs_id, waiting, action, _, _ = ending_read(env)
    change = store.read().get("changeset", cs_id)
    ops = change.data["ops"]
    drop = next(o for o in ops if o["op"]["op"] == "action.drop")
    extra = {**drop, "index": len(ops), "op": {**drop["op"], "id": action}}
    with store.transaction() as tx:
        tx.update("changeset", cs_id, {"ops": [*ops, extra]}, _TEST, read_version=change.version)
    finish_ending(store, cfg, cs_id, waiting.index, [])
    assert of(store, "action", action)["status"] != "dropped"
    assert of(store, "changeset", cs_id)["ops"][extra["index"]]["status"] == "undone"


def test_an_item_that_ended_while_the_ending_waited_never_stops_it(env):
    cfg, store = env
    cs_id, waiting, _, _, _ = ending_read(env)
    ended = next(i.id for i in waiting.items if i.kind == "action" and of(store, "action", i.id)["status"] == "open")
    now = store.read().get("action", ended)
    with store.transaction() as tx:
        tx.update("action", ended, {"status": "done"}, _TEST, read_version=now.version)
    finish_ending(store, cfg, cs_id, waiting.index, [])
    assert of(store, "action", ended)["status"] == "done"
    assert of(store, "project", PROJECT["id"])["status"] == ending(cfg, store)


def test_an_ending_comes_in_whole_or_not_at_all(env, monkeypatch):
    """One drop that can't be written leaves the project and every item as they were, to try again."""
    from engine import applier

    cfg, store = env
    untouched = open_of(store)
    cs_id, waiting, _, _, _ = ending_read(env)
    before = open_of(store), of(store, "changeset", cs_id)
    assert waiting.items and len(waiting.items) > 1
    last, real = waiting.items[-1].id, applier._apply_op

    def breaks(tx, op, *rest):
        if getattr(op, "id", None) == last:
            raise StoreError("the disk is full")
        return real(tx, op, *rest)

    monkeypatch.setattr(applier, "_apply_op", breaks)
    with pytest.raises(StoreError):
        finish_ending(store, cfg, cs_id, waiting.index, [])
    assert (open_of(store), of(store, "changeset", cs_id)) == before
    assert of(store, "project", PROJECT["id"])["status"] == PROJECT["status"]
    monkeypatch.undo()
    finish_ending(store, cfg, cs_id, waiting.index, [])
    assert of(store, "project", PROJECT["id"])["status"] == ending(cfg, store)
    undo_changeset(store, cs_id)
    assert open_of(store) == untouched
