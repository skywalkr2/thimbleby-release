"""What a refused write says on the screen (S-1287): the wording sheet's plain sentence, never the code's own words with
a kind, an id or a state in them. Names and ids come from the fixtures."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine.route_words import refusal_words, said
from engine.storage import StoreError, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, fixture_records

TOKEN = "refusal-token"
_W = WriteContext(actor="pm", trust="trusted", op="test.refusal")


@pytest.fixture
def api(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={"server.base_path": "/", "storage.backups.automatic": False})
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui")
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield client, app.state.store, cfg


def a_todo(store, cfg, **more) -> str:
    owner = fixture_records(DEMO_B, "person")[0]["id"]
    data = {"text": "Send the agenda", "owners": [{"person": owner}], "status": "open", "due": None, **more}
    with store.transaction() as tx:
        return tx.create("action", data, _W).id


def test_reopening_a_dropped_todo_is_refused_in_the_wording_sheets_words(api):
    client, store, cfg = api
    dropped = a_todo(store, cfg, status="dropped", dropped_reason="No longer needed")
    reply = client.post(f"/api/actions/{dropped}/status", json={"status": "open"})
    assert reply.status_code == 409
    assert reply.json()["detail"] == said("routes.todo_was_dropped")
    assert dropped not in reply.json()["detail"] and "action" not in reply.json()["detail"].lower()


def test_finishing_a_todo_that_waits_for_an_owner_is_refused_in_the_wording_sheets_words(api):
    client, store, cfg = api
    held = a_todo(store, cfg, status="held", owners=[])
    reply = client.post(f"/api/actions/{held}/status", json={"status": "done"})
    assert reply.status_code == 409 and reply.json()["detail"] == said("routes.todo_needs_owner")
    assert "action" not in reply.json()["detail"].lower()


def test_a_write_to_a_record_that_went_away_or_changed_says_so_plainly():
    gone = StoreError("action ACT-9 doesn't exist", code="missing_record")
    stale = StoreError("action ACT-9 has no version 7", code="stale_version")
    for err, key in ((gone, "routes.record_gone"), (stale, "routes.record_changed")):
        assert refusal_words(err) == said(key)
        assert not any(w in refusal_words(err) for w in ("ACT-9", "action", "version"))


def test_a_lookup_that_found_nothing_never_shows_the_bare_key():
    assert refusal_words(KeyError("ACT-9")) == said("routes.record_gone")
    assert "ACT-9" not in refusal_words(KeyError("ACT-9"))


def test_a_refusal_with_no_known_code_keeps_its_own_words():
    assert refusal_words(StoreError("Say why it is dropped.")) == "Say why it is dropped."
    assert refusal_words(ValueError("Choose a different name.")) == "Choose a different name."


def test_an_act_that_cant_go_out_or_be_taken_back_has_no_state_names_in_its_refusal():
    for code in ("act_cant_go_out", "act_cant_be_taken_back", "missing_record"):
        words = refusal_words(StoreError("this act can't be sent: it is stale, not approved", code=code))
        assert "stale" not in words and "approved" not in words.replace("isn't approved", "")
