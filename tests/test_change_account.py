"""What a change's sentence says while part of it waits (design 7.6): the assistant writes it before the app decides
what goes in, so the app adds what hasn't happened, from the change itself, on every screen that shows the sentence."""

from __future__ import annotations

import pytest

from engine import change_account
from engine.applier import decline_held, release, undecline_held
from tests.test_knowledge_records import _TEST, apply, source
from tests.test_learning_on_its_own import app  # noqa: F401

SAID = "Both projects were added with you as runner"


def project(name):
    return {"op": "project.add", "name": name, "evidence": {"quote": name}}


@pytest.fixture
def change(app):  # noqa: F811
    client, store, cfg = app
    one, two = "Lanternly rebrand", "Harrowgate signs"
    raw = f"We start {one} and {two} this month."
    made, statuses = apply(
        store,
        cfg,
        [project(one), project(two)],
        origin="input",
        trust="untrusted",
        source_id=source(store),
        raw=raw,
    )
    assert statuses == ["held", "held"]
    with store.transaction() as tx:
        held = tx.get("changeset", made)
        tx.update("changeset", made, {"summary": SAID}, _TEST, read_version=held.version)
        request = tx.get("request", held.data["request"])
        tx.update("request", request.id, {"changeset": made, "state": "review"}, _TEST, read_version=request.version)
    return client, store, cfg, made, (one, two)


def shown(client, store, made) -> list[str]:
    """The change's sentence on each screen that shows it."""
    request = store.read().get("changeset", made).data["request"]
    listed = next(i for i in client.get("/api/changes").json() if i["id"] == request)
    whole = client.get(f"/api/changes/{request}").json()
    return [listed["changeset"]["summary"], whole["changeset"]["summary"]]


def test_a_sentence_that_calls_a_waiting_step_done_is_followed_by_what_waits(change):
    client, store, cfg, made, names = change
    for said in shown(client, store, made):
        assert said.startswith(SAID)
        told = said[len(SAID) :]
        assert "Not done yet, waiting for you" in told and all(name in told for name in names)
    data = store.read().get("changeset", made).data
    assert data["summary"] == SAID, "what the assistant wrote is kept as it wrote it"
    assert SAID not in change_account.title(data)


def test_what_it_says_follows_each_answer_and_its_undo(change):
    client, store, cfg, made, (one, two) = change
    release(store, cfg, made, 0)
    decline_held(store, made, 1)
    for said in shown(client, store, made):
        assert one not in said and "waiting for you" not in said
        assert "you said no" in said and two in said
    undecline_held(store, made, 1)
    release(store, cfg, made, 1)
    assert set(shown(client, store, made)) == {SAID}


def test_many_waiting_steps_are_counted_and_a_change_with_no_sentence_stays_without_one():
    steps = [
        {"index": n, "status": "held", "op": {"op": "note", "text": f"Step {n}."}, "label": None} for n in range(5)
    ]
    said = change_account.account(None, {"summary": "All noted.", "ops": steps})
    assert said == "All noted. Not done yet, waiting for you: Step 0; Step 1; Step 2; and 2 more."
    unnamed = [{"index": 0, "status": "held", "op": {"op": "x"}}]
    assert (
        change_account.account(None, {"summary": "Done", "ops": unnamed}) == "Done. Not done yet, waiting for you: 1."
    )
    assert change_account.account(None, {"summary": "", "ops": steps}) == ""
