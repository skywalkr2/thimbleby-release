"""A correction that says one to-do is really several changes the to-do itself (S-3217): one for each when the person
named them, or a question about which they are, never a lesson alone. The answers are what a low-cost model gave to the
app's own request, word for word except the names."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from engine import add_todo
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.corrections import request_change
from engine.dispatcher import process
from engine.intake import hand_in
from engine.learn import quotes_the_person
from engine.storage import WriteContext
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


NOTICES = {"Harbor Bank": "2026-11-24", "Lantern Store": "2026-12-02"}


def _looked_up(env, note, extra=(), cards=tuple(NOTICES), **whole):  # noqa: F811
    """The note as a correction of the to-do for all cards, when the assistant first looks for the cards in the mail."""
    ws, cfg, store = env
    me = cfg.workspace.user.person
    name = store.read().get("person", me).data["full_name"]
    for card, day in NOTICES.items():
        sent = f"From: {card} <notices@example.com>\n\nThe automatic payment for the {card} card is set for {day}."
        got = hand_in(ws, store, cfg=cfg, pasted=sent, now=NOW)
        set_responder(lambda _: json.dumps({"summary": "Nothing to do.", "topic": "Card notice", "ops": []}))
        process(ws, store, cfg, Router(cfg, store, env={}), got.request, now=NOW)
    todo, _ = add_todo.add(store, cfg, text=COVERS_ALL, owners=[me])
    if whole:
        with store.transaction() as tx:
            at = tx.get("action", todo).version
            tx.update("action", todo, whole, WriteContext("engine", "trusted", "test"), read_version=at)
    request, _ = request_change(ws, store, cfg, "action", todo, note)
    asked = []

    def respond(task):
        asked.append(task.request)
        if len(asked) == 1:
            return json.dumps({"search": {"words": "card automatic payment", "kinds": ["facts", "inputs"]}})
        quote = {"quote": "each card has its own date"}
        adds = [
            {
                "op": "action.add",
                "text": f"Track the {card} card deduction",
                "owners": [name],
                "due": day,
                "due_words": day,
                "evidence": quote,
            }
            for card, day in NOTICES.items()
            if card in cards
        ]
        drop = {"op": "action.drop", "id": todo, "reason": "Split into one to-do for each card", "evidence": quote}
        return json.dumps({"summary": "Split it.", "topic": "Card dates", "ops": [*adds, *extra, drop]})

    set_responder(respond)
    process(ws, store, cfg, Router(cfg, store, env={}), request, now=NOW)
    assert all(day in asked[1] for day in NOTICES.values())
    return store.read(), todo


def _cards(view):
    return {a.data["text"]: str(a.data["due"]) for a in view.list("action") if "card deduction" in a.data["text"]}


def test_parts_found_in_the_mail_take_the_place_of_the_one_for_all(env):  # noqa: F811
    view, todo = _looked_up(env, "This is wrong, each card has its own date")
    assert view.get("action", todo).data["status"] == "dropped"
    new = {text: day for text, day in _cards(view).items() if text != COVERS_ALL}
    assert new == {f"Track the {card} card deduction": day for card, day in NOTICES.items()}


@pytest.mark.parametrize(
    "case", [{"cards": ("Harbor Bank",)}, {"reply_owed": True}], ids=["one thing in its place", "it owes a reply"]
)
def test_one_thing_in_its_place_or_a_reply_it_owes_asks_before_the_one_for_all_goes(env, case):  # noqa: F811
    """S-3274"""
    view, todo = _looked_up(env, "This is wrong, each card has its own date", **case)
    assert view.get("action", todo).data["status"] == "open"


def test_the_one_for_all_stays_while_a_part_could_not_be_added(env):  # noqa: F811
    unproven = {
        "op": "action.add",
        "text": "Track the Harrier Air card deduction",
        "owners": ["Nobody Known Here"],
        "evidence": {"quote": "words that stand nowhere in any of it"},
    }
    view, todo = _looked_up(env, "This is wrong, each card has its own date", [unproven])
    assert view.get("action", todo).data["status"] == "open"
    dropped = [o for c in view.list("changeset") for o in c.data["ops"] if o["op"]["op"] == "action.drop"]
    assert dropped and dropped[-1]["status"] == "held" and "takes its place" in dropped[-1]["reason"]


def test_words_a_search_found_never_drop_the_to_do_by_themselves(env):  # noqa: F811
    """The quote has to be the person's: a message that says the same thing asks, as any message does."""
    ws, cfg, store = env
    me = cfg.workspace.user.person
    sent = "From: Harbor Bank <notices@example.com>\n\nTracking credit card deductions is no longer needed."
    hand_in(ws, store, cfg=cfg, pasted=sent, now=NOW)
    todo, _ = add_todo.add(store, cfg, text=COVERS_ALL, owners=[me])
    request, _ = request_change(ws, store, cfg, "action", todo, "Put the card dates in this")
    asked = []

    def respond(task):
        asked.append(task.request)
        if len(asked) == 1:
            return json.dumps({"search": {"words": "credit card deductions", "kinds": ["inputs"]}})
        drop = {"op": "action.drop", "id": todo, "reason": "Not needed", "evidence": {"quote": "no longer needed"}}
        add = {
            "op": "action.add",
            "text": "Track the cards",
            "owners": [store.read().get("person", me).data["full_name"]],
        }
        return json.dumps(
            {"summary": "Dropped.", "topic": "Cards", "ops": [add | {"evidence": {"quote": "card dates"}}, drop]}
        )

    set_responder(respond)
    process(ws, store, cfg, Router(cfg, store, env={}), request, now=NOW)
    assert store.read().get("action", todo).data["status"] == "open"


def test_the_assistant_is_told_that_a_lesson_is_never_the_whole_answer():
    from engine.prompts import render
    from tests.conftest import DEMO_B

    prompt = " ".join(render("notes", {"assistant_name": "The assistant"}, DEMO_B).split())
    assert "leave the record open and ask one question that names it" in prompt
    assert "search first (facts and messages) and split by what you find" in prompt
    assert 'each with the day the results give it in "due"' in prompt
    assert 'each keeps that day in "due", so splitting never loses it' in prompt
    assert "Learning from such a note is never the whole answer" in prompt


def test_a_lesson_from_a_correction_quotes_the_person_as_themselves(env):  # noqa: F811
    """Only words they typed are theirs: not the assistant's, not what they pasted, not another message's."""
    ws, cfg, store = env
    todo, _ = add_todo.add(store, cfg, text=COVERS_ALL, owners=[cfg.workspace.user.person])
    _, typed = request_change(ws, store, cfg, "action", todo, "Each card has its own date")
    _, brought = request_change(ws, store, cfg, "action", todo, "Each card has its own date", brought=True)
    view = store.read()

    def theirs(signal, quote):
        return quotes_the_person(view, {"origin": "assistant", "evidence": {"quote": quote, "signal": signal}})

    assert theirs(typed, "each card has its own  date")
    assert not theirs(typed, "Track credit card deductions")
    assert not theirs(brought, "Each card has its own date")
    assert not theirs(None, "Each card has its own date") and not theirs(typed, None)
    assert quotes_the_person(view, {"origin": "person", "evidence": {"quote": "as they wrote it"}})
