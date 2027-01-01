"""An answer may rest on what the assistant's own search brought, and one quote that can't be found doesn't throw the
answer away: only quotes that stand are shown, and the answer says when part of it couldn't be backed (S-3194)."""

from __future__ import annotations

import json

from engine.ai.adapters.stub import set_responder
from tests.test_cite_places import app, make  # noqa: F401  (the fixture)


def ask(app, *answers: dict, question="What is happening with my parcel?") -> tuple[dict, int]:  # noqa: F811
    """Ask, give these answers one after another (the last one again when more are wanted), and read the row back."""
    client, _, worker, _ = app
    calls = []

    def respond(task):
        calls.append(task)
        return json.dumps(answers[min(len(calls), len(answers)) - 1])

    set_responder(respond)
    asked = client.post("/api/ask", json={"question": question}).json()["id"]
    worker.run_pending()
    return next(a for a in client.get("/api/asks").json() if a["id"] == asked), len(calls)


def answer(*quotes: str, text="The glazier has it until Friday.") -> dict:
    return {"summary": "Answered.", "ops": [{"op": "answer", "text": text, "cites": [{"quote": q} for q in quotes]}]}


SEARCH = {"search": {"words": "bevelled glazier", "kinds": ["facts", "records"]}}
HELD = "The bevelled panes stay with the glazier until Friday"


def test_an_answer_that_quotes_what_its_own_search_found_is_shown(app):  # noqa: F811
    _, store, _, _ = app
    fact = make(store, "fact", text=HELD)
    row, calls = ask(app, SEARCH, answer("stay with the glazier until Friday"))
    assert (row["answer"] or {}).get("text") == "The glazier has it until Friday.", row
    assert calls == 2, "the search and the answer: nothing goes back"
    (cite,) = row["answer"]["cites"]
    assert cite["record"] and cite["record"]["id"] == fact, "the line opens the fact it rests on"


def test_words_the_search_did_not_bring_still_back_nothing(app):  # noqa: F811
    _, store, _, _ = app
    make(store, "fact", text=HELD)
    row, _ = ask(app, SEARCH, answer("the glazier lost every pane"))
    assert row["answer"] is None
    assert row["unanswered"] == "not_backed"


def test_what_was_searched_for_is_no_proof_of_an_answer(app):  # noqa: F811
    row, _ = ask(app, {"search": {"words": "marzipan hovercraft", "kinds": ["facts"]}}, answer("marzipan hovercraft"))
    assert row["answer"] is None


def test_one_quote_that_cannot_be_found_goes_back_once_and_then_costs_only_itself(app):  # noqa: F811
    _, store, _, me = app
    make(store, "action", text="Collect the bevelled panes", owners=[{"person": me}], status="open")
    row, calls = ask(app, answer("Collect the bevelled panes", "words nobody wrote anywhere"))
    assert calls == 2, "it goes back once"
    assert row["answer"]["text"] == "The glazier has it until Friday."
    assert [c["quote"] for c in row["answer"]["cites"]] == ["Collect the bevelled panes"]
    assert row["answer"]["part_unbacked"] is True


def test_an_answer_whose_quotes_all_stand_says_nothing_of_the_kind(app):  # noqa: F811
    _, store, _, me = app
    make(store, "action", text="Collect the bevelled panes", owners=[{"person": me}], status="open")
    row, calls = ask(app, answer("Collect the bevelled panes"))
    assert (calls, row["answer"]["part_unbacked"]) == (1, None)


def test_the_question_itself_backs_nothing_beside_words_that_stand_nowhere(app):  # noqa: F811
    """S-3221: an answer is not shown as partly backed when all that stands of it is what the person asked."""
    row, _ = ask(app, answer("happening with my parcel", "words nobody wrote anywhere"))
    assert row["answer"] is None and row["unanswered"] == "not_backed"
