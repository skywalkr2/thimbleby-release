"""A shop or company named in a to-do is never asked about as a person (S-1245): a business on file is left out of who a
to-do is promised to, and a name nobody could place can be answered "It's a business, not a person"."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine.names import People
from engine.workspace import init_workspace
from tests.conftest import DEMO_B
from tests.test_knowledge_records import _TEST, apply, source

SHOP = "Libreria Example"
SAID = f"Your order from {SHOP} is waiting for payment."


@pytest.fixture
def app(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={"storage.backups.automatic": False})
    application = create_app(ws, cfg, "own-token", ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(application, headers={"Authorization": "Bearer own-token"}) as client:
        yield client, application.state.store, cfg


def order_todo(store, cfg):
    return {
        "op": "action.add",
        "text": "Pay for the book order",
        "owners": [People(store, cfg).pm],
        "promised_to": [SHOP],
        "evidence": {"quote": SAID},
    }


def held(store, cs_id):
    return [o for o in store.read().get("changeset", cs_id).data["ops"] if o["status"] == "held"]


def test_a_business_on_file_is_left_out_of_who_a_todo_is_promised_to_and_never_asked_about(app):
    _, store, cfg = app
    with store.transaction() as tx:
        tx.create("organization", {"name": SHOP}, _TEST)
    cs_id, statuses = apply(
        store, cfg, [order_todo(store, cfg)], origin="input", trust="untrusted", source_id=source(store), raw=SAID
    )
    assert statuses == ["applied"], held(store, cs_id)
    todo = store.read().list("action")[-1]
    assert todo.data.get("promised_to") in ([], None)
    assert not [q for q in store.read().list("question") if SHOP in str(q.data)]


def test_a_name_nobody_placed_leaves_the_todo_made_and_answered_as_a_business_keeps_the_business(app):
    client, store, cfg = app
    cs_id, statuses = apply(
        store, cfg, [order_todo(store, cfg)], origin="input", trust="untrusted", source_id=source(store), raw=SAID
    )
    assert statuses == ["applied"], "the to-do is made at once; only the name is asked about"
    (question,) = [q.id for q in store.read().list("question") if SHOP in str(q.data) and q.data["status"] == "open"]
    answered = client.post(f"/api/questions/{question}/answer", json={"business": True})
    assert answered.status_code == 200, answered.text
    todo = store.read().list("action")[-1]
    assert todo.data["text"] == "Pay for the book order"
    assert todo.data.get("promised_to") in ([], None)
    assert [o.data["name"] for o in store.read().list("organization") if o.data["name"] == SHOP] == [SHOP]
    assert store.read().get("question", question).data["status"] == "answered"
