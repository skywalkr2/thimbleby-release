"""A correction that says one to-do is really several changes the to-do itself (S-3217): one for each when the person
named them, or a question about which they are, never a lesson alone. The answers are what a low-cost model gave to the
app's own request, word for word except the names."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from engine import add_todo
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.corrections import request_change
from engine.dispatcher import process
from tests.test_corrections import env  # noqa: F401

COVERS_ALL = "Track credit card deductions"
NOW = datetime(2026, 11, 6, 15, tzinfo=UTC)


def _corrected(env, note, answer):  # noqa: F811
    ws, cfg, store = env
    me = cfg.workspace.user.person
    todo, _ = add_todo.add(store, cfg, text=COVERS_ALL, owners=[me])
    request, _ = request_change(ws, store, cfg, "action", todo, note)
    set_responder(lambda task: json.dumps(answer(todo, store.read().get("person", me).data["full_name"])))
    process(ws, store, cfg, Router(cfg, store, env={}), request, now=NOW)
    return store.read(), todo


def test_one_to_do_for_each_the_person_named_and_the_one_for_all_goes(env):  # noqa: F811
    def answer(todo, me):
        adds = [
            {
                "op": "action.add",
                "text": f"Track the {name} card deduction",
                "owners": [me],
                "due": said,
                "due_words": said,
                "evidence": {"quote": f"{name} on {said}"},
            }
            for name, said in parts.items()
        ]
        drop = {"op": "action.drop", "id": todo, "reason": "Split into one to-do for each card"}
        drop["evidence"] = {"quote": "Each card has its own date"}
        return {"summary": "Split it into one to-do for each card.", "topic": "Card dates", "ops": [*adds, drop]}

    soon = datetime.now(UTC).date()
    parts = {"Harbor Bank": str(soon + timedelta(days=20)), "Lantern Store": str(soon + timedelta(days=26))}
    said = "Each card has its own date: " + ", ".join(f"{name} on {day}" for name, day in parts.items())
    view, todo = _corrected(env, said, answer)
    assert view.get("action", todo).data["status"] == "dropped"
    new = {a.data["text"]: a.data for a in view.list("action") if "card deduction" in a.data["text"] and a.id != todo}
    assert len(new) == 2 and all(a["status"] == "open" for a in new.values())
    days = {text: str(a["due"]) for text, a in new.items()}
    assert days == {f"Track the {name} card deduction": day for name, day in parts.items()}


def test_parts_the_person_did_not_name_are_asked_about_on_that_to_do(env):  # noqa: F811
    def answer(todo, me):
        ask = {
            "op": "question.add",
            "to": me,
            "title": "Which cards are there, and when is each due?",
            "text": f"You said each card will have a separate due date. '{COVERS_ALL}' is still open with no due date. "
            "Which cards are there, and what day is each one due?",
            "kind": "question",
            "asks_about": "date",
            "would_change": {"what": "field", "record": todo, "field": "due"},
        }
        return {"summary": "Asked you which cards there are.", "topic": "Card dates", "ops": [ask]}

    before = {q.id for q in env[2].read().list("question")}
    view, todo = _corrected(env, "Each card will have a separate due date", answer)
    assert view.get("action", todo).data["status"] == "open"
    (asked,) = [q.data for q in view.list("question") if q.id not in before]
    assert asked["title"].startswith("Which cards") and asked["status"] == "open"


def test_the_assistant_is_told_that_a_lesson_is_never_the_whole_answer():
    from engine.prompts import render
    from tests.conftest import DEMO_B

    prompt = " ".join(render("notes", {"assistant_name": "The assistant"}, DEMO_B).split())
    assert "leave the record open and ask one question that names it" in prompt
    assert "Learning from such a note is never the whole answer" in prompt
