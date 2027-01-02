"""The endings one message asks for are one line of Today with one answer (design 7.7, S-3173): a mail that settles four
to-dos asks once, not four times. The person's path: the message is handed in, the assistant (the stub) proposes the
endings, each waits for a yes, and the one line closes what is ticked and leaves the rest open, with Undo for all."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import brief, endings, learn, notifications, release_hours, sides, todo_now
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.dispatcher import process
from engine.intake import hand_in
from engine.local_day import day_of
from engine.storage import Store, WriteContext
from engine.today import zone
from engine.today_queue import queue
from engine.workspace import init_workspace
from tests.batch_lines import every_batch
from tests.conftest import DEMO_B, without_first_go
from tests.test_corrections import NOW, other_of, pm_of

TOKEN = "message-endings-token"
_TEST = WriteContext(actor="pm", trust="trusted", op="test.endings")
SAID = "The refund came through, so I think everything about this order is settled"
RAW = f"{SAID}. The Lantern Store team"
TODOS = ["Chase the refund", "Send the lamp back", "Ask Maud Orrin about the receipt", "Call the Lantern Store"]


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    without_first_go(ws.config_dir)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    yield ws, cfg, store
    store.close()
    set_responder(None)


def todos(env, texts=TODOS):
    _, cfg, store = env
    with store.transaction() as tx:
        return [
            tx.create("action", {"text": text, "status": "open", "owners": [{"person": pm_of(cfg)}]}, _TEST).id
            for text in texts
        ]


def ending(action, op="action.close"):
    said = {"op": op, "id": action, "evidence": {"quote": SAID}}
    return said | ({"reason": "the order is settled"} if op == "action.drop" else {})


def message(env, ops, raw=RAW):
    """A message the assistant answers with these steps; returns its change."""
    ws, cfg, store = env
    set_responder(lambda task: json.dumps({"summary": "Settled.", "topic": "your refund", "ops": ops}))
    handed = hand_in(ws, store, pasted=raw, now=NOW)
    return process(ws, store, cfg, Router(cfg, store, env={}), handed.request, now=NOW)


def ops_of(env, cs):
    return env[2].read().get("changeset", cs).data["ops"]


def lines(env):
    ws, cfg, store = env
    return queue(ws, store, cfg, NOW)


def endings_lines(env):
    return [line for line in lines(env) if line.kind in ("held", "endings")]


def status_of(env, ids):
    return [env[2].read().get("action", i).data["status"] for i in ids]


def taught(env):
    """The to-dos of each correction the assistant learns from: one the person took back teaches nothing."""
    view = env[2].read()
    found = [s for s in view.list("signal") if s.data["kind"] == "held_declined"]
    return [s.data["refs"][1] for s in found if learn.learn_request(view, s.id).data["state"] != "done"]


@pytest.fixture
def served(env):
    """The app over the workspace, with one message that asks to close four to-dos: the change and their ids."""
    ws, cfg, _ = env
    ids = todos(env)
    cs = message(env, [ending(i) for i in ids])
    app = create_app(ws, cfg, TOKEN, ui_dist=ws.root / "no-ui", start_worker=False)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield (ws, cfg, app.state.store), client, cs, ids


def asked(client):
    """The Today lines the screen gets about endings."""
    return [x for x in client.get("/api/today/queue").json() if x["kind"] in ("held", "endings")]


def answer(client, cs, close=(), keep=()):
    return client.post(f"/api/changesets/{cs}/endings", json={"close": list(close), "keep": list(keep)})


# ---- one line --------------------------------------------------------------------------------------------------------


def test_the_endings_of_one_message_are_one_line_that_counts_as_one_everywhere(env):
    ws, cfg, store = env
    before = len(notifications.decide_keys(ws, store, cfg, NOW))
    asks = sum(line.kind in brief.YES_KINDS for line in lines(env))
    ids = todos(env)
    cs = message(env, [ending(ids[0]), ending(ids[1], "action.drop"), ending(ids[2]), ending(ids[3])])
    (line,) = endings_lines(env)
    assert (line.kind, line.group, line.key, line.count) == ("endings", "decide", f"endings:{cs}", 4)
    assert line.actions == ids and line.title.topic == "your refund"
    assert [part.held["ask"] for part in line.parts] == ["close", "drop", "close", "close"]
    assert [part.held["item"] for part in line.parts] == TODOS
    assert len(notifications.decide_keys(ws, store, cfg, NOW)) == before + 1
    need = [
        x for s in brief.build(ws, store, cfg, NOW, form="morning").sections for x in s.lines if x.key == "today:need"
    ]
    assert need[0].count == asks + 1 and "your refund" in need[0].subjects, "the brief counts it once too"


def test_the_endings_of_two_sides_are_a_line_on_each_and_neither_shows_or_closes_the_others(tmp_path):
    """S-3278: one mailbox serves Personal and a business, and one message settles to-dos of both. What is on no side,
    which every view shows, is a line of its own."""
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    without_first_go(ws.config_dir)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    sides.set_business(ws, store, cfg, "Loom Guild", kind="business")
    cfg = ws.config(env={})
    env = (ws, cfg, store)
    view = store.read()
    here, there = sides.side_ids(view, cfg)
    ids = todos(env, [*TODOS, "Water the fern", "Oil the gate"])
    with store.transaction() as tx:
        for n, action in enumerate(ids[:4]):
            tx.update("action", action, {"project": (here, there)[n % 2]}, _TEST, read_version=1)
    store.close()
    app = create_app(ws, cfg, TOKEN, ui_dist=ws.root / "no-ui", start_worker=False)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        env = (ws, cfg, app.state.store)
        cs = message(env, [ending(i) for i in ids])
        found = {tuple(x["sides"] or [x["side"]]): x for x in asked(client)}
        assert {k: x["actions"] for k, x in found.items()} == {
            (here,): [ids[0], ids[2]],
            (there,): [ids[1], ids[3]],
            (None,): ids[4:],
        }
        assert len({x["key"] for x in found.values()}) == 3
        mine = [part["op"] for part in found[(here,)]["parts"]]
        assert answer(client, cs, close=mine).status_code == 200
        assert status_of(env, ids) == ["done", "open", "done", "open", "open", "open"]


def test_one_ending_is_asked_as_it_always_was(env):
    ids = todos(env, TODOS[:1])
    cs = message(env, [ending(ids[0])])
    (line,) = endings_lines(env)
    assert (line.kind, line.key, line.op, line.held["ask"], line.parts) == ("held", f"held:{cs}:0", 0, "close", [])


def test_an_ending_that_asks_something_more_keeps_its_own_line(env):
    """One that somebody would get a note about, and one whose words leave open how it ended."""
    _, cfg, store = env
    ids = todos(env)
    told = store.read().get("action", ids[3])
    with store.transaction() as tx:
        tx.update("action", ids[3], {"told": {other_of(cfg): "2026-10-01"}}, _TEST, read_version=told.version)
    cs = message(env, [ending(ids[0]), ending(ids[1]), ending(ids[2]), ending(ids[3], "action.drop")])
    change = store.read().get("changeset", cs)
    outcomes = [dict(o) for o in change.data["ops"]]
    outcomes[2]["problems"] = [{"check": endings.CHOICE_CHECK}]
    with store.transaction() as tx:
        tx.update("changeset", cs, {"ops": outcomes}, _TEST, read_version=change.version)
    found = {line.key: line for line in endings_lines(env)}
    assert set(found) == {f"endings:{cs}", f"held:{cs}:2", f"held:{cs}:3"}
    assert found[f"endings:{cs}"].actions == ids[:2]


def test_what_the_message_also_did_says_that_one_question_waits(env):
    _, cfg, _ = env
    ids = todos(env)
    add = {"op": "action.add", "text": "File the receipt", "owners": [pm_of(cfg)], "evidence": {"quote": SAID}}
    cs = message(env, [*(ending(i) for i in ids[:3]), add])
    assert [o["status"] for o in ops_of(env, cs)] == ["held", "held", "held", "applied"]
    ws, cfg, store = env
    (review,) = [x for x in every_batch(ws, store, cfg, NOW) if x.kind == "review" and x.changeset == cs]
    assert review.deciding == [f"endings:{cs}"]


def test_the_line_is_about_every_to_do_in_it(env):
    """A to-do due today asked about there isn't a line of its own, and the sides and the hours are those of each."""
    ws, cfg, store = env
    ids = todos(env)
    for each in ids[:2]:
        found = store.read().get("action", each)
        with store.transaction() as tx:
            today = day_of(NOW, zone(cfg)).isoformat()
            tx.update("action", each, {"due": today}, _TEST, read_version=found.version)
    assert ids[0] in {a for line in lines(env) if line.kind == todo_now.KIND for a in line.actions}
    message(env, [ending(i) for i in ids])
    found = lines(env)
    assert not {a for line in found if line.kind == todo_now.KIND for a in line.actions} & set(ids)
    (line,) = [x for x in found if x.kind == "endings"]
    assert sides.asked_with(line) == line.parts and "endings" in release_hours.HELD_KINDS


# ---- the answer ------------------------------------------------------------------------------------------------------


def test_one_answer_closes_what_is_ticked_keeps_the_rest_open_and_undo_brings_every_one_back(served):
    env, client, cs, ids = served
    (line,) = asked(client)
    assert (line["kind"], line["count"], len(line["parts"])) == ("endings", 4, 4)
    said = answer(client, cs, close=[0, 2, 3], keep=[1])
    assert said.status_code == 200 and said.json() == {"closed": [0, 2, 3], "kept": [1], "left": []}
    assert status_of(env, ids) == ["done", "open", "done", "done"]
    assert asked(client) == [], "nothing waits behind"
    assert taught(env) == [ids[1]]
    for index in (0, 2, 3):
        assert client.post(f"/api/changesets/{cs}/ops/{index}/unrelease").json()["restored"] == [index]
    assert client.post(f"/api/changesets/{cs}/ops/1/undecline").status_code == 200
    assert status_of(env, ids) == ["open"] * 4
    (back,) = asked(client)
    assert (back["key"], back["count"]) == (line["key"], 4)


def test_nothing_ticked_keeps_them_all_open_with_a_correction_each_and_undo_takes_back_each(served):
    env, client, cs, ids = served
    assert answer(client, cs, keep=[0, 1, 2, 3]).json()["kept"] == [0, 1, 2, 3]
    assert status_of(env, ids) == ["open"] * 4 and asked(client) == []
    assert sorted(taught(env)) == sorted(ids)
    for index, left in ((0, ids[1:]), (1, ids[2:]), (2, ids[3:]), (3, [])):
        client.post(f"/api/changesets/{cs}/ops/{index}/undecline")
        assert sorted(taught(env)) == sorted(left), "each Undo takes back the correction of its own to-do"
    assert [x["count"] for x in asked(client)] == [4]


def test_one_that_was_answered_meanwhile_is_left_and_named_and_the_others_close(served):
    env, client, cs, ids = served
    client.post(f"/api/changesets/{cs}/ops/3/decline")
    said = answer(client, cs, close=[0, 1, 3], keep=[2]).json()
    assert (said["closed"], said["kept"]) == ([0, 1], [2])
    assert said["left"] == [{"index": 3, "item": TODOS[3], "reason": "it was already answered"}]
    assert status_of(env, ids) == ["done", "done", "open", "open"]
    again = answer(client, cs, close=[0, 1])
    assert again.status_code == 409 and "already answered" in again.json()["detail"]


def test_one_that_fails_to_close_is_named_and_the_others_close(served, monkeypatch):
    from engine import applier
    from engine.storage import StoreError

    env, client, cs, ids = served
    real = applier.release

    def refuses(store, cfg, change, index, **more):
        if index == 1:
            raise StoreError("somebody else is changing it")
        return real(store, cfg, change, index, **more)

    monkeypatch.setattr(applier, "release", refuses)
    said = answer(client, cs, close=[0, 1, 2, 3]).json()
    assert said["closed"] == [0, 2, 3]
    assert [(x["item"], x["reason"]) for x in said["left"]] == [(TODOS[1], "somebody else is changing it")]
    (line,) = asked(client)
    assert (line["kind"], line["op"]) == ("held", 1), "the last one left is asked as a single one is"


def test_an_answer_that_names_anything_but_these_endings_does_nothing(served):
    env, client, cs, ids = served
    _, cfg, _ = env
    add = {"op": "action.add", "text": "File the receipt", "owners": [pm_of(cfg)], "evidence": {"quote": SAID}}
    other = message(env, [add])
    for refused in (
        answer(client, cs, close=[0, 9]),
        answer(client, cs, close=[0, -1]),
        answer(client, cs, close=[0], keep=[0]),
        answer(client, cs),
        answer(client, other, close=[0]),
    ):
        assert refused.status_code == 409
    assert answer(client, "CS-999", close=[0]).status_code == 404
    assert status_of(env, ids) == ["open"] * 4 and asked(client)[0]["count"] == 4


def test_one_that_asks_something_more_since_it_was_shown_is_never_closed_by_this_answer(served):
    env, client, cs, ids = served
    _, cfg, store = env
    change = store.read().get("changeset", cs)
    outcomes = [dict(o) for o in change.data["ops"]]
    outcomes[1]["problems"] = [{"check": endings.CHOICE_CHECK}]
    with store.transaction() as tx:
        tx.update("changeset", cs, {"ops": outcomes}, _TEST, read_version=change.version)
    said = answer(client, cs, close=[0, 1, 2, 3]).json()
    assert said["closed"] == [0, 2, 3] and [x["index"] for x in said["left"]] == [1]
    assert status_of(env, ids) == ["done", "open", "done", "done"]


def test_the_same_ending_asked_by_another_message_is_settled_with_it(served):
    """Two messages already read before either was answered: the to-dos both ask about are on the first one's line."""
    env, client, cs, ids = served
    _, _, store = env
    change = store.read().get("changeset", cs)
    other = message(env, [ending(i) for i in todos(env, ["Return the cable"])], raw=RAW + " again")
    found = store.read().get("changeset", other)
    copies = [{**o, "index": n + 1, "group": f"op{n + 1}"} for n, o in enumerate(change.data["ops"][:2])]
    with store.transaction() as tx:
        tx.update("changeset", other, {"ops": [*found.data["ops"], *copies]}, _TEST, read_version=found.version)
    shown = {x["key"]: x for x in asked(client)}
    assert set(shown) == {f"endings:{cs}", f"held:{other}:0"}
    assert [p["copies"] for p in shown[f"endings:{cs}"]["parts"]] == [2, 2, 1, 1]
    answer(client, cs, close=[0, 2, 3], keep=[1])
    assert [o["status"] for o in ops_of(env, other)] == ["held", "undone", "undone"]


def test_not_now_takes_the_one_line_off_today_and_undo_brings_it_back(served):
    _, client, cs, _ = served
    put = client.post("/api/suggestions/not-now", json={"key": f"endings:{cs}"})
    assert put.status_code == 200 and put.json()["until"]
    assert asked(client) == []
    client.post(f"/api/suggestions/not-now/{put.json()['signal']}/undo")
    assert [x["key"] for x in asked(client)] == [f"endings:{cs}"]
