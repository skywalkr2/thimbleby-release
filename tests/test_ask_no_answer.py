"""A question that ends with nothing to read says so and why, in Ask and on Today; it is never left as "ready to
review" with nothing under it (S-3185)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine.ai.adapters.stub import set_responder
from engine.today_queue import queue
from engine.workspace import init_workspace
from tests.conftest import DEMO_B

QUESTION = "What is the status of my book?"
NOTE = {"op": "note", "text": "The book waits for the cover art."}


def answer(*quotes: str) -> dict:
    return {"op": "answer", "text": "It waits for the cover art.", "cites": [{"quote": q} for q in quotes]}


@pytest.fixture
def app(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={"server.base_path": "/"})
    application = create_app(ws, cfg, "t", start_worker=False)
    client = TestClient(application, headers={"Authorization": "Bearer t"})
    yield client, application.state.store, application.state.worker, cfg, ws
    set_responder(None)


def on_today(app, asked: str) -> list:
    _, store, _, cfg, ws = app
    return [x for x in queue(ws, store, cfg, datetime.now(UTC)) if x.request == asked]


def ask(app, *rounds: list[dict]) -> tuple[dict, list, int]:
    """Ask once, with what the assistant gives on each round (the last one again after that). What Ask shows, the lines
    Today has for it, and how many times the assistant was called."""
    client, _, worker, _, _ = app
    calls: list = []

    def respond(task) -> str:
        calls.append(task)
        return json.dumps({"summary": "Looked it up.", "ops": rounds[min(len(calls), len(rounds)) - 1]})

    set_responder(respond)
    asked = client.post("/api/ask", json={"question": QUESTION}).json()["id"]
    worker.run_pending()
    shown = next(a for a in client.get("/api/asks").json() if a["id"] == asked)
    return shown, on_today(app, asked), len(calls)


@pytest.mark.parametrize(
    ("given", "why"),
    [([], "nothing"), ([answer("words nobody wrote anywhere")], "not_backed"), ([NOTE], "changed")],
)
def test_a_question_left_without_an_answer_says_why(app, given, why):
    shown, lines, _ = ask(app, given)
    assert shown["answer"] is None and shown["unanswered"] == why
    if why == "changed":
        assert not [x for x in lines if x.kind == "answer"], "what changed has its own line"
    else:
        (line,) = lines
        assert (line.kind, line.state, line.text) == ("answer", "none", QUESTION)
        sent = app[0].get("/api/today/queue")
        assert sent.status_code == 200, "the page is given the line"
        assert "none" in [x["state"] for x in sent.json() if x["request"] == shown["id"]]


def test_an_answer_left_out_is_asked_for_once_and_what_came_with_it_is_kept(app):
    shown, _, calls = ask(app, [NOTE], [NOTE, answer(QUESTION)])
    assert calls == 2
    assert shown["answer"]["text"] == "It waits for the cover art." and shown["unanswered"] is None
    assert [o["status"] for o in shown["ops"]] == ["applied"]


def test_an_answer_that_never_comes_costs_one_more_call_not_a_stronger_model(app):
    _, _, calls = ask(app, [])
    assert calls == 2


def test_reading_that_there_is_no_answer_takes_its_line_off_today(app):
    client = app[0]
    shown, lines, _ = ask(app, [])
    assert lines
    assert client.post(f"/api/asks/{shown['id']}/read").status_code == 200
    assert not on_today(app, shown["id"])
