"""A question is answered and changes no to-do: what a search brought, or is saved here and came with the question,
backs the answer alone. A step rests on the person's own typed words, or waits for their yes (S-3220)."""

from __future__ import annotations

import json

import pytest

from engine.ai.adapters.stub import set_responder
from tests.test_ask_found_words import SEARCH, ask
from tests.test_cite_places import app, make  # noqa: F401  (the fixture)

FACT = "The bevelled panes were delivered by the glazier and paid."
TODO = "Pay the glazier for the bevelled panes"
ELSEWHERE = "How does the hovercraft matter stand?"
ABOUT_IT = "How do the bevelled panes from the glazier stand?"
PAID = "delivered by the glazier and paid"


@pytest.fixture
def panes(app):  # noqa: F811
    _, store, _, me = app
    fact = make(store, "fact", text=FACT)
    todo = make(store, "action", text=TODO, owners=[{"person": me}], status="open")
    return app, fact, todo


def with_step(*steps: dict) -> dict:
    said = {"op": "answer", "text": "The panes came and are paid.", "cites": [{"quote": PAID}]}
    return {"summary": "Answered.", "ops": [said, *steps]}


def steps_on(todo: str, quote: str) -> dict[str, dict]:
    rests = {"evidence": {"quote": quote}}
    return {
        "close": {"op": "action.close", "id": todo, **rests},
        "drop": {"op": "action.drop", "id": todo, "reason": "It is paid.", **rests},
        "reword": {"op": "record.set", "kind": "action", "id": todo, "field": "text", "value": "Thank him", **rests},
        "reword with no quote": {
            "op": "record.set", "kind": "action", "id": todo, "field": "text", "value": "Thank the glazier"
        },
        "make": {"op": "action.add", "text": "Thank the glazier for the panes", "owners": ["me"], **rests},
    }  # fmt: skip


KINDS = list(steps_on("", ""))


def statuses(store, row) -> list[str]:
    return [o["status"] for o in store.read().get("changeset", row["changeset"]).data["ops"]]


@pytest.mark.parametrize("kind", KINDS)
def test_what_the_search_brought_changes_no_to_do(panes, kind):
    app, _, todo = panes  # noqa: F811
    store = app[1]
    row, calls = ask(app, SEARCH, with_step(steps_on(todo, PAID)[kind]), question=ELSEWHERE)
    assert row["answer"]["text"] == "The panes came and are paid.", "the answer itself stands"
    assert statuses(store, row) == ["applied", "held"]
    assert calls == 3, "the search, the answer, and one return for the step"
    assert [
        (a.id, a.data["status"], a.data["text"]) for a in store.read().list("action") if "lazier" in a.data["text"]
    ] == [(todo, "open", TODO)]


@pytest.mark.parametrize("kind", KINDS)
def test_what_came_with_the_question_changes_no_to_do_either(panes, kind):
    app, _, todo = panes  # noqa: F811
    store = app[1]
    row, _ = ask(app, with_step(steps_on(todo, PAID)[kind]), question=ABOUT_IT)
    assert statuses(store, row) == ["applied", "held"]
    assert store.read().get("action", todo).data["status"] == "open"


@pytest.mark.parametrize("kind", [k for k in KINDS if k != "reword with no quote"])
@pytest.mark.parametrize(
    "asked", [ABOUT_IT, "can you tell me how the bevelled panes from the glazier stand", "Are the bevelled panes paid?"]
)
def test_quoting_the_question_itself_asks_for_nothing(panes, kind, asked):
    app, _, todo = panes  # noqa: F811
    store = app[1]
    row, _ = ask(app, with_step(steps_on(todo, asked)[kind]), question=asked)
    assert statuses(store, row) == ["applied", "held"]


def test_the_question_that_waits_says_what_it_would_do_and_a_yes_does_it(panes):
    app, _, todo = panes  # noqa: F811
    client, store, _, _ = app
    row, _ = ask(app, SEARCH, with_step(steps_on(todo, PAID)["close"]), question=ELSEWHERE)
    held = store.read().get("changeset", row["changeset"]).data["ops"][1]
    assert held["reason"] == "The question didn't ask for this. Do it?"
    done = client.post(f"/api/changesets/{row['changeset']}/ops/1/release", json={})
    assert done.status_code == 200, done.text
    assert store.read().get("action", todo).data["status"] == "done"


def test_a_step_sent_back_may_be_left_out_or_rest_on_what_was_asked(panes):
    app, _, todo = panes  # noqa: F811
    store = app[1]
    row, calls = ask(app, with_step(steps_on(todo, PAID)["close"]), with_step(), question=ABOUT_IT)
    assert (calls, statuses(store, row)) == (2, ["applied"])


@pytest.mark.parametrize(
    ("asked", "quote"),
    [
        (f"{ABOUT_IT} Close the to-do about them.", "Close the to-do about them"),
        ("Can you close the to-do for the glazier and the bevelled panes?", "close the to-do for the glazier"),
        ("I paid the glazier for the bevelled panes. What is left?", "I paid the glazier for the bevelled panes"),
        ("Please mark the bevelled panes as paid", "mark the bevelled panes as paid"),
    ],
)
def test_the_persons_own_words_close_it_at_once(panes, asked, quote):
    app, _, todo = panes  # noqa: F811
    store = app[1]
    row, _ = ask(app, with_step(steps_on(todo, quote)["close"]), question=asked)
    assert statuses(store, row) == ["applied", "applied"]
    assert store.read().get("action", todo).data["status"] == "done"


def test_a_value_the_person_typed_needs_no_quote(panes):
    app, _, todo = panes  # noqa: F811
    store = app[1]
    new = "Thank the glazier"
    step = {"op": "record.set", "kind": "action", "id": todo, "field": "text", "value": new}
    row, _ = ask(app, with_step(step), question=f'Change "{TODO}" to "{new}".')
    assert statuses(store, row) == ["applied", "applied"]
    assert store.read().get("action", todo).data["text"] == new


def why_held(store, row) -> str:
    return store.read().get("changeset", row["changeset"]).data["ops"][1].get("reason")


@pytest.mark.parametrize("kind", ["close", "drop"])
def test_a_request_worded_as_a_question_waits_in_words_that_are_true(panes, kind):
    """S-3266"""
    app, _, todo = panes  # noqa: F811
    asked = "Can we drop the to-do for the glazier and the bevelled panes?"
    row, _ = ask(app, with_step(steps_on(todo, asked)[kind]), question=asked)
    assert statuses(app[1], row) == ["applied", "held"]
    assert why_held(app[1], row) == "You asked about this. Do it?"


def test_a_question_that_only_mentions_new_words_never_renames_a_to_do(panes):
    """S-3266"""
    app, _, todo = panes  # noqa: F811
    store = app[1]
    step = {"op": "record.set", "kind": "action", "id": todo, "field": "text", "value": "Thank the glazier"}
    row, _ = ask(app, with_step(step), question=f'Is "{TODO}" the same as "Thank the glazier"?')
    assert statuses(store, row) == ["applied", "held"]
    assert why_held(store, row) == "You asked about this. Do it?"
    assert store.read().get("action", todo).data["text"] == TODO
    told = f'What is left of "{TODO}"? Change it to "Thank the glazier".'
    row, _ = ask(app, with_step(step), question=told)
    assert statuses(store, row) == ["applied", "applied"]


CLOSE_IT = "Close the to-do for the glazier and the bevelled panes."


def go_on(app, first, *answers) -> dict:  # noqa: F811
    """The person's next message in the conversation, and what its run came to."""
    assert app[0].post(f"/api/asks/{first['id']}/continue").status_code == 200
    client, store, worker, _ = app
    set_responder(lambda task: json.dumps(answers[0]))
    more = {"question": "The one for the glazier.", "thread": first["id"]}
    asked = client.post("/api/ask", json=more).json()["id"]
    worker.run_pending()
    return {"changeset": store.read().get("request", asked).data["changeset"]}


def test_what_i_asked_for_is_done_once_i_answered_what_was_asked_back(panes):
    """S-3266"""
    app, _, todo = panes  # noqa: F811
    back = {
        "op": "answer",
        "text": "There are two.",
        "cites": [{"quote": "Close the to-do"}],
        "asks": "Which one do you mean?",
    }
    first, _ = ask(app, {"summary": "Asked back.", "ops": [back]}, question=CLOSE_IT)
    row = go_on(app, first, with_step(steps_on(todo, CLOSE_IT)["close"]))
    assert statuses(app[1], row) == ["applied", "applied"]
    assert app[1].read().get("action", todo).data["status"] == "done"


def test_what_i_asked_for_in_an_earlier_message_waits_and_says_so(panes):
    """S-3266"""
    app, _, todo = panes  # noqa: F811
    first, _ = ask(app, with_step(), question=CLOSE_IT)
    row = go_on(app, first, with_step(steps_on(todo, CLOSE_IT)["close"]))
    assert statuses(app[1], row) == ["applied", "held"]
    assert why_held(app[1], row) == "You asked for this earlier. Do it?"
