# ruff: noqa: F811
"""A question for someone else is asked only once it is sent (design 6.8): until then it is written, and waits in
Follow-ups for the person to send. Every place that says who was asked what reads one rule. The person's steps are
followed through the API: the assistant writes a question, the person looks, marks it sent, and looks again. Names and
ids come from the fixtures."""

from __future__ import annotations

from typing import Any

import pytest

from engine import people_memory
from engine.question_sent import unsent
from tests.test_changes_history_rule import _CTX, _request
from tests.test_followup_mark_sent_held import WHO, add_question, copied, mark, shown
from tests.test_sent_version import api, env  # noqa: F401  (the fixtures)

ME = "PER-me"


@pytest.mark.parametrize(
    ("question", "undone", "expected"),
    [
        ({"to": WHO, "status": "open"}, False, "waits"),
        ({"to": WHO, "status": "sent", "sent_at": "2026-10-12T09:00:00+00:00"}, False, None),
        ({"to": WHO, "status": "answered"}, False, None),
        ({"to": WHO, "status": "dropped"}, False, "never"),
        ({"to": WHO, "status": "dropped", "sent_at": "2026-10-12T09:00:00+00:00"}, False, None),
        ({"to": WHO, "status": "open"}, True, "never"),
        ({"to": ME, "status": "open"}, False, None),
        ({"to": ME, "status": "dropped"}, True, None),
    ],
)
def test_a_question_for_someone_else_is_unsent_until_it_goes_and_one_to_the_person_never_is(question, undone, expected):
    assert unsent(question, ME, undone=undone) == expected


def _change_that_wrote(store, question: str) -> str:
    """The request of a change of the assistant's whose one op wrote the question."""
    request = _request(store, task="extract", origin="pm", note="Find out about the paper.")
    data = store.read().get("question", question).data
    op = {"op": "question.add", "kind": "question", "to": data["to"], "title": data["title"], "text": data["text"]}
    outcome = {"index": 0, "op": op, "status": "applied", "label": data["title"], "group": "g0"}
    with store.transaction() as tx:
        cs = tx.create(
            "changeset",
            {
                "request": request,
                "summary": "Wrote it.",
                "ops": [outcome | {"records": [{"kind": "question", "id": question, "version": 1, "created": True}]}],
                "status": "applied",
                "trust": "trusted",
                "created_at": store.read().get("request", request).data["created_at"],
            },
            _CTX,
        )
        found = tx.get("request", request)
        tx.update("request", request, {"state": "review", "changeset": cs.id}, _CTX, read_version=found.version)
    return request


def _said(api, request: str, question: str) -> dict[str, Any]:
    """How each place says the question stands: the history's row and its detail, the page of who it is for, and what is
    open with them."""
    row = next(c for c in api.get("/api/changes").json() if c["id"] == request)["changeset"]["ops"][0]
    whole = api.get(f"/api/changes/{request}").json()["changeset"]["ops"][0]
    page = api.get(f"/api/record-pages/{WHO}?kind=person").json()
    memory = api.get(f"/api/people/{WHO}/memory").json()
    return {
        "row": row["meta"]["unsent"],
        "detail": whole["meta"]["unsent"],
        "open": next(q["unsent"] for q in page["open_questions"] if q["id"] == question),
        "activity": next(e["unsent"] for e in page["activity"] if e["id"] == question and e["made"]),
        "memory": next(i["unsent"] for i in memory["asked_of"] if i["id"] == question),
    }


def test_every_place_says_a_question_waits_to_be_sent_until_the_person_marks_it_sent(api):
    question = add_question(api.store)
    request = _change_that_wrote(api.store, question)
    assert set(_said(api, request, question).values()) == {"waits"}

    section = shown(api)
    assert question in mark(api, section, copied(section))["question_ids"]
    assert set(_said(api, request, question).values()) == {None}


def test_todays_line_over_what_the_assistant_did_says_the_question_is_unsent_until_it_goes(api):
    from engine.today_queue import _did

    question = add_question(api.store)
    outcome = {"op": {"op": "question.add", "title": "Which paper?"}, "records": [{"kind": "question", "id": question}]}
    assert _did(api.store.read(), outcome, None)["unsent"] == "waits"
    section = shown(api)
    mark(api, section, copied(section))
    assert _did(api.store.read(), outcome, None)["unsent"] is None


def test_what_is_open_with_someone_tells_a_question_to_send_from_one_they_were_asked(api):
    assert people_memory.Item("asked_of", "question", "Q-1", "Which paper?").unsent is None
    question = add_question(api.store)
    memory = api.get(f"/api/people/{WHO}/memory").json()
    assert next(i for i in memory["asked_of"] if i["id"] == question)["unsent"] == "waits"
