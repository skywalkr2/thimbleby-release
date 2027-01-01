"""A question that ends with nothing to read says so and why, in Ask and on Today; it is never left as "ready to
review" with nothing under it (S-3185)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import asked_again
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


@pytest.mark.parametrize(
    ("second", "applied"),
    [
        ([answer(QUESTION)], ["note"]),
        ([{**NOTE, "text": "The book waits for its cover."}, answer(QUESTION)], ["note"]),
        ([NOTE, answer(QUESTION)], ["note"]),
    ],
    ids=["left out", "in other words", "as it was"],
)
def test_what_came_without_an_answer_is_kept_once_whatever_the_second_try_says(app, second, applied):
    """S-3191: what the second answer leaves out is kept, and what it says in other words isn't made twice."""
    shown, _, calls = ask(app, [NOTE], second)
    assert calls == 2 and shown["answer"]["text"] == "It waits for the cover art."
    assert [o["op"] for o in shown["ops"] if o["status"] == "applied"] == applied


@pytest.mark.parametrize("fails", ["refused key", "offline", "unreadable"])
def test_what_came_without_an_answer_is_kept_when_the_second_try_fails(app, fails):
    """S-3191"""
    from engine.ai.router import NetworkOffline
    from engine.ai.task import AiError

    client, _, worker, _, _ = app
    calls: list = []

    def respond(task) -> str:
        calls.append(task)
        if len(calls) == 1:
            return json.dumps({"summary": "Looked it up.", "ops": [NOTE]})
        if fails == "unreadable":
            return "Sorry, here it is in prose."
        raise NetworkOffline("no network") if fails == "offline" else AiError("auth", "the key was refused")

    set_responder(respond)
    asked = client.post("/api/ask", json={"question": QUESTION}).json()["id"]
    worker.run_pending()
    shown = next(a for a in client.get("/api/asks").json() if a["id"] == asked)
    assert len(calls) >= 2
    assert [o["status"] for o in shown["ops"]] == ["applied"] and shown["unanswered"] == "changed"


def test_undoing_everything_says_so_and_puts_no_line_on_today(app):
    """S-3191: the answer went with the rest because the person took it back, never for want of its quoted words."""
    client, store, _, _, _ = app
    shown, _, _ = ask(app, [NOTE, answer(QUESTION)])
    change = store.read().get("request", shown["id"]).data["changeset"]
    assert client.post(f"/api/changesets/{change}/undo", json={}).status_code == 200
    row = next(a for a in client.get("/api/asks").json() if a["id"] == shown["id"])
    assert row["answer"] is None and row["unanswered"] == "taken_back"
    assert not [x for x in on_today(app, shown["id"]) if x.kind == "answer"]


def test_a_question_answered_by_a_suggested_setting_or_a_report_takes_one_call(app):
    """S-3191"""
    report = {"op": "report.draft", "title": "Undo for imports", "text": "There is no way to take an import back."}
    shown, _, calls = ask(app, [report])
    assert calls == 1 and shown["unanswered"] is None, shown


def test_an_answer_that_never_comes_costs_one_more_call_not_a_stronger_model(app):
    _, _, calls = ask(app, [])
    assert calls == 2


def test_reading_that_there_is_no_answer_takes_its_line_off_today(app):
    client = app[0]
    shown, lines, _ = ask(app, [])
    assert lines
    assert client.post(f"/api/asks/{shown['id']}/read").status_code == 200
    assert not on_today(app, shown["id"])


def test_a_question_asked_again_stands_once_with_the_earlier_tries_in_it(app):
    """Asked again after a try with nothing to read, and once more on the earlier one: one question, its latest try,
    and what came of each before it. Today says nothing more of the tries it takes the place of (S-3205)."""
    client, _, worker, _, _ = app
    first, lines, _ = ask(app, [])
    assert lines
    ids = [first["id"]]
    again = {"question": QUESTION, "again": first["id"], "picked": []}
    for given in ([answer("words nobody wrote anywhere")], [answer(QUESTION)]):
        set_responder(lambda _, given=given: json.dumps({"summary": "Looked it up.", "ops": given}))
        ids.append(client.post("/api/ask", json=again).json()["id"])
        assert not on_today(app, first["id"]), "the earlier try was read: it is what they asked again"
        worker.run_pending()
    other = client.post("/api/ask", json={"question": "And the cover?"}).json()["id"]
    rows = client.get("/api/asks").json()
    assert [r["id"] for r in rows if r["question"] in (QUESTION, "And the cover?")] == [other, ids[2]]
    row = next(r for r in rows if r["id"] == ids[2])
    assert row["answer"]["text"] == "It waits for the cover art."
    assert [(x["id"], x["unanswered"]) for x in row["earlier_tries"]] == [(ids[1], "not_backed"), (ids[0], "nothing")]


def test_a_question_asked_again_is_told_what_its_earlier_try_made(app):
    """S-3221: a try that noted something and gave no answer, then Ask again: the next one reads that it stands, so it
    isn't made a second time. A first try says nothing of the kind."""
    client, store, worker, _, _ = app
    seen: list[str] = []

    def respond(task, ops) -> str:
        seen.append(task.request)
        return json.dumps({"summary": "Looked it up.", "ops": ops})

    first, _, _ = ask(app, [NOTE])
    change = store.read().get("request", first["id"]).data["changeset"]
    (kept,) = [r["id"] for o in store.read().get("changeset", change).data["ops"] for r in o["records"]]
    for given in ([], [answer(QUESTION)]):
        set_responder(lambda task, given=given: respond(task, given))
        client.post("/api/ask", json={"question": QUESTION, "again": first["id"], "picked": []})
        worker.run_pending()
    assert all("already did" in text and kept in text for text in seen), seen[0][-600:]
    set_responder(lambda task: respond(task, [answer("And the cover?")]))
    client.post("/api/ask", json={"question": "And the cover?"})
    worker.run_pending()
    assert "already did" not in seen[-1]


def test_asked_again_and_left_without_an_answer_again_it_says_so_again(app):
    """The same nothing twice is no answer twice, never "gave the same answer again after your note": the person wrote
    no note, and that state has no way on (S-3205)."""
    client, _, worker, _, _ = app
    first, _, _ = ask(app, [])
    again = {"question": QUESTION, "again": first["id"], "picked": []}
    second = client.post("/api/ask", json=again).json()["id"]
    worker.run_pending()
    row = next(r for r in client.get("/api/asks").json() if r["id"] == second)
    assert (row["state"], row["unanswered"], row["waiting"]) == (first["state"], "nothing", None)
    (line,) = on_today(app, second)
    assert (line.kind, line.state) == ("answer", "none")


def test_a_question_asked_in_other_words_or_grown_into_a_conversation_keeps_its_own_row(app):
    client = app[0]
    first, _, _ = ask(app, [answer(QUESTION)])
    same = {"question": QUESTION, "again": first["id"], "picked": []}
    reworded = client.post("/api/ask", json={**same, "question": "Is my book late?"}).json()["id"]
    assert client.post(f"/api/asks/{first['id']}/continue").status_code == 200
    again = client.post("/api/ask", json=same).json()["id"]
    rows = {r["id"]: r["earlier_tries"] for r in client.get("/api/asks").json()}
    assert rows[first["id"]] == rows[reworded] == rows[again] == []


def test_the_same_words_typed_again_are_another_try_and_the_old_line_goes(app):
    client, store, *_ = app
    first, lines, _ = ask(app, [])
    assert [x.state for x in lines] == ["none"]
    (quote,) = [a.data["text"] for a in store.read().list("action")][:1]
    again, now, _ = ask(app, [answer(quote)])
    assert again["answer"] is not None
    assert not on_today(app, first["id"]), "the question that got no answer was asked afresh and answered"
    assert [x.request for x in now if x.kind == "answer"] == [again["id"]]
    assert [a["id"] for a in client.get("/api/asks").json() if a["question"] == QUESTION] == [again["id"]]


def test_a_question_answered_on_its_second_try_keeps_its_answer_when_asked_afresh(app):
    """S-3274: the first try got nothing, the second was answered; typing it again another day is a new question, so
    the answer isn't folded under it."""
    client, store, *_ = app
    quote = store.read().list("action")[0].data["text"]
    ask(app, [])
    answered, _, _ = ask(app, [answer(quote)])
    afresh, _, _ = ask(app, [answer(quote)])
    assert [a["id"] for a in client.get("/api/asks").json() if a["question"] == QUESTION] == [
        afresh["id"],
        answered["id"],
    ]


def test_a_question_that_was_answered_or_asked_on_another_side_is_not_another_try(app):
    _, store, *_ = app
    quote = store.read().list("action")[0].data["text"]
    answered, _, _ = ask(app, [answer(quote)])
    later, _, _ = ask(app, [])
    assert asked_again.typed_again(store.read(), f"  {QUESTION.upper()} ", None) == later["id"]
    assert asked_again.typed_again(store.read(), QUESTION, "work") is None
    assert store.read().get("request", later["id"]).data.get("asked_before") is None, answered["id"]
