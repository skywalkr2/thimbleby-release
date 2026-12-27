"""Where the words under an answer's "Based on" stand: the to-do, question, person or project that holds them, else the
guide or the settings, else nothing at all (S-2813)."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine.ai.adapters.stub import set_responder
from engine.storage import WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B

_TEST = WriteContext(actor="pm", trust="trusted", op="test.cite_places")


@pytest.fixture
def app(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={"server.base_path": "/"})
    application = create_app(ws, cfg, "t", start_worker=False)
    client = TestClient(application, headers={"Authorization": "Bearer t"})
    yield client, application.state.store, application.state.worker, cfg.workspace.user.person
    set_responder(None)


def make(store, record, /, **data) -> str:
    with store.transaction() as tx:
        return tx.create(record, data, _TEST).id


def cites_of(app, *quotes: str, question="What about the shed?") -> list[dict]:
    """Ask, have the answer rest on these words, and read its lines as the screen does."""
    client, _, worker, _ = app
    answer = {"op": "answer", "text": "Here it is.", "cites": [{"quote": q} for q in quotes]}
    set_responder(lambda task: json.dumps({"summary": "Answered.", "ops": [answer]}))
    asked = client.post("/api/ask", json={"question": question}).json()["id"]
    worker.run_pending()
    return next(a for a in client.get("/api/asks").json() if a["id"] == asked)["answer"]["cites"]


def test_words_of_a_todo_a_question_a_person_and_a_project_name_that_record(app):
    client, store, _, me = app
    shed = make(store, "project", name="Greenhouse rebuild")
    todo = make(
        store, "action", text="Order larch boards for the frame", owners=[{"person": me}], status="open", project=shed
    )
    mira = make(store, "person", full_name="Mirabel Fictional")
    asked = make(store, "question", title="Which hinges suit the lid?", to=me, kind="question", status="open")
    found = cites_of(
        app, "larch boards for the frame", "Which hinges suit the lid?", "Mirabel Fictional", "Greenhouse rebuild"
    )
    assert [(c["record"]["kind"], c["record"]["id"]) for c in found] == [
        ("action", todo),
        ("question", asked),
        ("person", mira),
        ("project", shed),
    ]
    assert found[0]["record"]["words"] == "“Order larch boards for the frame”"
    assert client.get(f"/api/record-pages/{todo}?kind=action").status_code == 200, "the line opens it"


def test_words_that_stand_in_two_records_alike_name_neither(app):
    _, store, _, me = app
    for text in ("Ring the glazier about panes", "Pay the glazier about panes"):
        make(store, "action", text=text, owners=[{"person": me}], status="open")
    (found,) = cites_of(app, "the glazier about panes")
    assert (found["record"], found["place"]) == (None, None)


def test_a_record_that_is_gone_since_leaves_no_place(app):
    client, store, _, me = app
    todo = make(store, "action", text="Order larch boards for the frame", owners=[{"person": me}], status="open")
    (found,) = cites_of(app, "Order larch boards for the frame")
    assert found["record"]["id"] == todo
    with store.transaction() as tx:
        tx.delete("action", todo, _TEST, read_version=tx.get("action", todo).version)
    (after,) = client.get("/api/asks").json()[0]["answer"]["cites"]
    assert (after["quote"], after["record"], after["place"]) == ("Order larch boards for the frame", None, None)


def test_an_answer_kept_before_places_were_written_still_opens(app):
    client, store, _, _ = app
    request = make(
        store, "request", task="ask", note="Old?", origin="pm", state="done", created_at="2026-10-01T09:00:00+00:00"
    )
    make(store, "answer", request=request, text="Yes.", cites=[{"quote": "old words", "source": "help"}])
    (found,) = next(a for a in client.get("/api/asks").json() if a["id"] == request)["answer"]["cites"]
    assert found == {"quote": "old words", "source": "help", "record": None, "place": None}
