"""The same proposal made by several messages is one row, answered once (S-1288 part 5, design 7.6, 7.7). The
owner's list
of 20 held four near-copies of one close, two of them the same words from the same message. The person's path: each copy
is a held step in the change its message made; the review shows one row with the words each message rests on, and
the one
answer (yes, or keep it as it was) applies to every copy, none left waiting. Names and ids are generated; the AI is the
stub."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import held_copies, review_batches
from tests.conftest import without_first_go
from tests.test_people_suggestions import message, who
from tests.test_source_intake import lines_of, make, read, requests_of
from tests.test_source_intake import with_changeset as _with_changeset

pytestmark = pytest.mark.usefixtures("first_window_held")

TOKEN = "held-copies-token"


def held_close(store, request_id, action_id, quote, ops=1):
    """A change a message made: `ops` copies of the close of one to-do, each waiting for the person's yes."""
    cs_id = _with_changeset(store, request_id, [("action.close", "held")] * ops)
    found = store.read().get("changeset", cs_id)
    outcomes = [
        {
            **o,
            "op": {"op": "action.close", "id": action_id, "evidence": {"quote": f"{quote} {o['index']}"}},
            "reason": "comes from what someone else reported; needs your confirmation",
            "label": "Close the to-do",
        }
        for o in found.data["ops"]
    ]
    with store.transaction() as tx:
        tx.update("changeset", cs_id, {"ops": outcomes}, review_batches._PM, read_version=found.version)
    return cs_id


def finish(store, requests):
    for r in requests:
        with store.transaction() as tx:
            cur = tx.get("request", r.id)
            tx.update("request", r.id, {"state": "done"}, review_batches._PM, read_version=cur.version)


def one_todo(store, cfg, text="Send the venue the headcount"):
    with store.transaction() as tx:
        return tx.create(
            "action",
            {"text": text, "status": "open", "owners": [{"person": cfg.workspace.user.person}]},
            review_batches._PM,
        ).id


@pytest.fixture
def env(tmp_path):
    items = [message(f"m{i}", who(0)) for i in range(5)]
    ws, cfg, store = make(tmp_path, items)
    read((ws, cfg, store))
    yield ws, cfg, store
    store.close()


def test_four_copies_of_one_close_are_one_row_with_every_message_s_words_and_the_counts_agree(env):
    ws, cfg, store = env
    action = one_todo(store, cfg)
    requests = requests_of(store, intake="m")
    # Three messages propose it, one of them twice in the same change; another asks about a different to-do.
    held_close(store, requests[0].id, action, "Quote a", ops=2)
    held_close(store, requests[1].id, action, "Quote b")
    held_close(store, requests[2].id, action, "Quote c")
    other = one_todo(store, cfg, "Pay the printer")
    held_close(store, requests[3].id, other, "Quote d")
    finish(store, requests[4:])
    (line,) = lines_of(env, "intake_review")
    rows = [i for i in line.items if i.kind == "held"]
    assert len(rows) == 2, "one row for each thing proposed"
    close = next(r for r in rows if "Send the venue" in (r.held["item"] or ""))
    assert close.copies == 4
    assert close.held["quotes"] == ["Quote a 0", "Quote a 1", "Quote b 0", "Quote c 0"]
    assert line.outcome["held"] == 2, "the line counts what the list shows"


def test_two_different_to_dos_with_the_same_words_are_two_rows_since_each_is_its_own_decision(env):
    ws, cfg, store = env
    first = one_todo(store, cfg)
    second = one_todo(store, cfg)
    requests = requests_of(store, intake="m")
    held_close(store, requests[0].id, first, "Quote a")
    held_close(store, requests[1].id, second, "Quote b")
    finish(store, requests[2:])
    (line,) = lines_of(env, "intake_review")
    assert len([i for i in line.items if i.kind == "held"]) == 2


def test_a_held_step_that_waits_on_its_own_question_is_never_a_copy():
    held = {"status": "held", "op": {"op": "action.close", "id": "ACT-1"}, "question": "QST-1"}
    assert held_copies.key_of(held) is None
    assert held_copies.key_of({**held, "question": None}) is not None
    # Evidence and group say where it came from, not what it does.
    a = {"status": "held", "op": {"op": "action.close", "id": "ACT-1", "evidence": {"quote": "one"}, "group": "g1"}}
    b = {"status": "held", "op": {"op": "action.close", "id": "ACT-1", "evidence": {"quote": "two"}}}
    assert held_copies.key_of(a) == held_copies.key_of(b)


@pytest.fixture
def served(tmp_path):
    """The same five messages, served by the app so a copy is answered the way the screen answers it."""
    items = [message(f"m{i}", who(0)) for i in range(5)]
    ws, cfg, store = make(tmp_path, items)
    read((ws, cfg, store))
    action = one_todo(store, cfg)
    requests = requests_of(store, intake="m")
    changes = [held_close(store, requests[n].id, action, f"Quote {n}") for n in range(3)]
    finish(store, requests[3:])
    store.close()
    without_first_go(ws.config_dir)
    cfg = ws.config(env={}, flags={"storage.backups.automatic": False})
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield app.state.store, client, changes, action


def statuses(store, changes):
    return [store.read().get("changeset", c).data["ops"][0]["status"] for c in changes]


def test_yes_to_the_one_row_applies_it_once_and_settles_every_copy(served):
    """Each copy is settled with the answer, never applied a second time: one change closes the to-do, and Undo of
    that one change takes it back."""
    store, client, changes, action = served
    assert client.post(f"/api/changesets/{changes[0]}/ops/0/release", json={"person": None}).status_code == 200
    assert statuses(store, changes) == ["applied", "undone", "undone"]
    assert store.read().get("action", action).data["status"] == "done"
    assert all(store.read().get("changeset", c).data["status"] == "applied" for c in changes)


def test_keep_it_as_it_was_for_the_one_row_settles_every_copy_the_same_way(served):
    store, client, changes, action = served
    assert client.post(f"/api/changesets/{changes[1]}/ops/0/decline").status_code == 200
    assert statuses(store, changes) == ["undone", "undone", "undone"]
    assert store.read().get("action", action).data["status"] == "open"
