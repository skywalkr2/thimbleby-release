"""What a to-do says of a correction typed on it (design 7.18, S-2992): that it was taken, that it is being worked on or
what it waits for, and then what it changed, that it changed nothing and why, or what it asks; what was learned from it
stands under it. Names and ids come from the fixtures; the AI is the stub."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import add_todo, correction_told
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.corrections import request_change
from engine.dispatcher import process, send_back
from engine.learn import signal_of
from engine.review_batches import shown
from engine.storage import WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B

NOW = datetime.now(UTC)
TODO = "Send the sponsor letters"
NOTE = "Each letter goes out a week later than that, because the printer is closed until then"
_TEST = WriteContext(actor="pm", trust="trusted", op="test.told")
NOTHING = {"summary": "Nothing to generalize.", "topic": "", "ops": []}


@pytest.fixture
def app(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={"storage.backups.automatic": False})
    application = create_app(ws, cfg, "told-token", ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(application, headers={"Authorization": "Bearer told-token"}) as client:
        yield client, (ws, cfg, application.state.store)
    set_responder(None)


def todo_of(env) -> str:
    _, cfg, store = env
    return add_todo.add(store, cfg, text=TODO, when="tomorrow", owners=[cfg.workspace.user.person])[0]


def corrected(client, todo: str, note: str = NOTE) -> str:
    done = client.post(f"/api/items/action/{todo}/change", json={"note": note})
    assert done.status_code == 200, done.text
    return done.json()["request"]


def run(env, request: str, answer: dict) -> None:
    ws, cfg, store = env
    set_responder(lambda task: json.dumps(answer))
    process(ws, store, cfg, Router(cfg, store, env={}), request, now=NOW)


def learning_of(env, request: str) -> str:
    """The learning request of the correction that started `request`."""
    view = env[2].read()
    (signal,) = [s.id for s in view.list("signal") if s.data.get("request") == request]
    return next(r.id for r in view.list("request") if signal_of(r.data) == signal)


def moved(todo: str) -> dict:
    later = (NOW + timedelta(days=12)).date().isoformat()
    op = {"op": "action.move", "id": todo, "due": later}
    op |= {"evidence": {"quote": "a week later than that"}}
    return {"summary": "Moved it a week.", "topic": "Letters", "ops": [op]}


def read(client) -> tuple[list[dict], list[dict]]:
    got = client.get("/api/knowledge/learned").json()
    return got["corrections"], got["lines"]


def test_a_correction_is_told_from_the_moment_it_is_sent_to_what_it_changed_and_its_undo(app):
    client, env = app
    todo = todo_of(env)
    request = corrected(client, todo)
    (told,), lines = read(client)
    assert (told["about"], told["said"], told["state"]) == ({"kind": "action", "id": todo}, NOTE, "working")
    assert told["waiting"] is None and told["ops"] == [] and lines == [], "one line, nothing of the learning yet"

    run(env, learning_of(env, request), NOTHING)  # the learning ends first
    (told,), lines = read(client)
    assert told["state"] == "working" and lines == [], "no word of what was not learned while the change is worked on"

    run(env, request, moved(todo))
    (told,), lines = read(client)
    assert told["state"] == "changed" and told["request"] == request
    (op,) = told["ops"]
    assert (op["op"], op["status"], op["record"]) == ("action.move", "applied", {"kind": "action", "id": todo})
    history = {c["changeset"]["id"] for c in client.get("/api/changes").json() if c["changeset"]}
    assert told["changeset"] in history, "the change What changed lists"

    assert client.post(f"/api/changesets/{told['changeset']}/undo", json={}).status_code == 200
    (told,), _ = read(client)
    assert told["state"] == "undone"
    undone = [s.data for s in env[2].read().list("signal") if s.data["kind"] == "undone"]
    assert [s["changeset"] for s in undone] == [told["changeset"]], "the same signal as Undo in What changed"


def test_what_taught_nothing_says_the_correction_still_changed_this_one(app):
    client, env = app
    todo = todo_of(env)
    request = corrected(client, todo)
    run(env, request, moved(todo))
    run(env, learning_of(env, request), NOTHING)
    (told,), (line,) = read(client)
    assert (line["state"], line["under"], line["still_changed"]) == ("nothing", told["id"], True)


def test_what_holds_a_correction_up_is_said(app):
    client, env = app
    request = corrected(client, todo_of(env))
    store = env[2]

    def put(**fields):
        with store.transaction() as tx:
            tx.update("request", request, fields, _TEST, read_version=tx.get("request", request).version)

    put(waiting="Paused until 5:00 PM: the account reached its limit")
    (told,), _ = read(client)
    assert (told["state"], told["waiting"]) == ("working", "Paused until 5:00 PM: the account reached its limit")
    put(state="needs_you", waiting="No AI account may read this")
    (told,), _ = read(client)
    assert (told["state"], told["waiting"]) == ("stopped", "No AI account may read this")
    put(dismissed=True)
    assert read(client)[0] == []


def test_a_correction_that_changed_nothing_says_why(app):
    client, env = app
    request = corrected(client, todo_of(env))
    run(env, request, {"summary": "The letters already go out a week later.", "topic": "Letters", "ops": []})
    (told,), _ = read(client)
    assert (told["state"], told["why"], told["ops"]) == ("nothing", "The letters already go out a week later.", [])


def test_a_correction_that_ends_in_a_question_leads_to_it_and_goes_once_it_is_answered(app):
    client, env = app
    store = env[2]
    todo = todo_of(env)
    request = corrected(client, todo)
    title = "Which day does the printer open again?"
    ask = {"op": "question.add", "to": env[1].workspace.user.person, "title": title, "kind": "question"}
    ask |= {"text": f"You said the letters for '{TODO}' wait for the printer. Which day does it open?"}
    ask |= {"asks_about": "date", "would_change": {"what": "field", "record": todo, "field": "due"}}
    run(env, request, {"summary": "Asked which day.", "topic": "Letters", "ops": [ask]})
    (told,), _ = read(client)
    assert told["state"] == "asks"
    ((question, asked),) = [(a["id"], a["title"]) for a in told["asks"]]
    assert asked == title
    with store.transaction() as tx:
        version = tx.get("question", question).version
        tx.update("question", question, {"status": "answered", "answer": "Monday"}, _TEST, read_version=version)
    assert read(client)[0] == []


def test_the_newest_is_first_and_an_earlier_one_goes_once_it_was_seen_or_its_days_are_over(app):
    client, env = app
    cfg, store = env[1:]
    todo = todo_of(env)
    first = corrected(client, todo)
    run(env, first, moved(todo))
    second = corrected(client, todo, "Call it the thank-you letters, and nothing else about it changes")
    assert [c["id"] for c in read(client)[0]] == [second, first]
    shown(store)
    assert [c["id"] for c in read(client)[0]] == [second]
    run(env, second, {"summary": "It is called that already.", "topic": "Letters", "ops": []})
    assert [c["id"] for c in read(client)[0]] == [second], "the last one stays, seen or not"
    over = NOW + timedelta(days=cfg.watch.handled_keep_days + 2)
    assert correction_told.corrections(store, cfg, over) == []


def test_what_an_earlier_correction_taught_is_marked_so_with_its_day(app):
    client, env = app
    todo = todo_of(env)
    first = corrected(client, todo)
    lesson = {
        "op": "lesson.add",
        "text": "Letters wait for the printer to open.",
        "guard": "Check that the printer is open.",
        "evidence": {"quote": "the printer is closed until then"},
    }
    run(env, learning_of(env, first), {"summary": "A lesson.", "topic": "Letters", "ops": [lesson]})
    (line,) = read(client)[1]
    assert (line["state"], line["earlier"]) == ("learned", False)
    corrected(client, todo, "The envelopes are blue this year and not white")
    (line,) = read(client)[1]
    assert line["earlier"] and datetime.fromisoformat(line["at"]).date() == NOW.date()


def test_a_correction_sent_back_follows_the_try_that_took_its_place(app):
    client, env = app
    store = env[2]
    todo = todo_of(env)
    request = corrected(client, todo)
    run(env, request, moved(todo))
    again = send_back(store, store.read().get("request", request).data["changeset"], "Two weeks, not one", now=NOW)
    (told,), _ = read(client)
    assert (told["id"], told["request"], told["said"], told["state"]) == (request, again, NOTE, "working")


def test_a_message_pasted_with_no_words_is_told_as_what_was_pasted(app):
    client, env = app
    ws, cfg, store = env
    todo = todo_of(env)
    request_change(ws, store, cfg, "action", todo, "", "From: Press <press@example.com>\n\nWe open again on Monday.")
    (told,), _ = read(client)
    assert told["pasted"] and told["said"] and told["state"] == "working"


def test_what_only_added_another_to_do_is_not_said_to_have_changed_this_one(app):
    client, env = app
    request = corrected(client, todo_of(env), "Please also send back the form for the envelopes before then")
    me = env[1].workspace.user.person
    op = {"op": "action.add", "text": "Send back the form for the envelopes", "owners": [me]}
    op |= {"evidence": {"quote": "send back the form for the envelopes"}}
    run(env, request, {"summary": "Added it.", "topic": "Letters", "ops": [op]})
    run(env, learning_of(env, request), NOTHING)
    (told,), (line,) = read(client)
    assert told["state"] == "changed"
    assert (line["state"], line["still_changed"]) == ("nothing", False)
