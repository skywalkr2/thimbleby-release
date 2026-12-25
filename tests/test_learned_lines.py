"""What the screens need to show learning on a correction's card (design 7.18): the line for each correction (still
learning, or in use), the change it was learned from, and the knowledge a
run applied on its changeset. Names and ids come from the fixtures; the AI is the stub.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine.dispatcher import send_back
from engine.records import REGISTRY
from engine.storage import WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B
from tests.test_knowledge_records import apply, lesson_saying, person_adds
from tests.test_learn_correction import (
    NOW,
    interior,
    learning,
    lesson_answer,
    run_learning,
    scripted,
)

NOTE = "Interior files go to the editor first."
_TEST = WriteContext(actor="pm", trust="trusted", op="test.learned")


@pytest.fixture
def app(tmp_path):
    from engine.ai.adapters.stub import set_responder

    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={"storage.backups.automatic": False})
    application = create_app(ws, cfg, "learned-token", ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(application, headers={"Authorization": "Bearer learned-token"}) as client:
        yield client, (ws, cfg, application.state.store)
    set_responder(None)


def lines(client):
    return client.get("/api/knowledge/learned").json()["lines"]


def test_a_send_back_is_a_learning_line_then_what_was_learned_with_the_change_it_came_from(app):
    client, env = app
    store = env[2]
    cs_id, _, _ = interior(env)
    assert lines(client) == []
    send_back(store, cs_id, NOTE, now=NOW)
    (queued,) = learning(store)
    (line,) = lines(client)
    assert (line["state"], line["kind"], line["changeset"]) == ("learning", "sent_back", cs_id)
    assert line["entry"] is None and line["waiting"] == queued.data["waiting"]
    scripted(lesson_answer("go to the editor first"))
    run_learning(env, queued.id)
    (line,) = lines(client)
    entry = line["entry"]
    assert (line["state"], line["changeset"], line["signal"]) == ("learned", cs_id, entry["evidence"]["signal"])
    assert (entry["status"], entry["activated"]) == ("active", "correction")
    assert entry["evidence"]["quote"] == "go to the editor first"
    # The redo of the sent-back work points back at the corrected change.
    from engine import learned as learned_records

    redone = [r for r in store.read().list("request") if r.data.get("previous")]
    assert [learned_records.request_changeset(store.read(), r.data["previous"]) for r in redone] == [cs_id]
    # Taken out where it is shown: the line goes with it, and Undo brings both back.
    done = client.post(f"/api/knowledge/{entry['id']}/wrong", json={"read_version": entry["version"]})
    assert done.status_code == 200 and lines(client) == []
    assert client.post(f"/api/changesets/{done.json()['changeset']}/undo", json={}).status_code == 200
    assert [x["entry"]["id"] for x in lines(client)] == [entry["id"]]


def test_what_an_input_taught_has_no_line_under_a_correction(app):
    client, env = app
    store = env[2]
    from tests.test_knowledge_records import learned

    learned(store, env[1])
    assert lines(client) == []


def test_the_persons_own_words_are_a_line_with_the_entry_they_made(app):
    client, env = app
    store = env[2]
    cs_id, _, _ = interior(env)
    send_back(store, cs_id, NOTE, now=NOW)
    (queued,) = learning(store)
    signal_id = queued.data["about"]["id"]
    own = person_adds(store, env[1], {**lesson_saying("My own rule."), "signal": signal_id})
    (line,) = lines(client)
    assert line["state"] == "learned" and line["entry"]["id"] == own and line["entry"]["status"] == "active"


def test_the_changes_view_carries_what_a_run_applied_and_the_account_it_first_ran_on(app):
    client, env = app
    store = env[2]
    cs_id, _, _ = interior(env)
    entry = person_adds(store, env[1], lesson_saying("Name the editor first."))
    with store.transaction() as tx:
        found = tx.get("changeset", cs_id)
        tx.update(
            "changeset",
            cs_id,
            {"applied": [entry, "NOPE-9"], "first_on_account": "second"},
            _TEST,
            read_version=found.version,
        )
    listed = next(c for c in client.get("/api/changes").json() if c["changeset"] and c["changeset"]["id"] == cs_id)
    item = client.get(f"/api/changes/{listed['id']}").json()
    shown = item["changeset"]
    assert shown["first_on_account"] == "second"
    (applied,) = shown["applied"]
    stored = store.read().get("lesson", entry)
    assert (applied["id"], applied["kind"], applied["text"], applied["status"]) == (
        entry,
        "lesson",
        "Name the editor first.",
        "active",
    )
    assert applied["version"] == stored.version and applied["applies_to"]["scope"] == "workspace"


def test_an_applied_rule_or_fact_is_listed_with_its_kind(app):
    client, env = app
    store = env[2]
    cs_id, _, _ = interior(env)
    rule_cs, _ = apply(store, env[1], [{"op": "rule.add", "text": "Every risk names who raised it."}], origin="pm")
    rule = store.read().get("changeset", rule_cs).data["ops"][0]["records"][0]["id"]
    with store.transaction() as tx:
        fact = tx.create("fact", {"text": "The interior is due on the 16th."}, _TEST).id
        found = tx.get("changeset", cs_id)
        tx.update("changeset", cs_id, {"applied": [rule, fact]}, _TEST, read_version=found.version)
    listed = next(c for c in client.get("/api/changes").json() if c["changeset"] and c["changeset"]["id"] == cs_id)
    item = client.get(f"/api/changes/{listed['id']}").json()
    kinds = {a["id"]: a["kind"] for a in item["changeset"]["applied"]}
    assert kinds == {rule: "rule", fact: "fact"}
    (the_fact,) = [a for a in item["changeset"]["applied"] if a["kind"] == "fact"]
    assert the_fact["applies_to"] is None and the_fact["id"].startswith(REGISTRY["fact"].prefix)
