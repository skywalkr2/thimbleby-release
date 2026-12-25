"""When a to-do ends, the questions about it alone end with it (design 6.8): open ones close and sent ones stop being
chased, in the same change and with the reason, and whatever undoes the ending brings them back. Names and ids come
from the fixtures."""

# ruff: noqa: F811

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from engine import ended_questions, repeats
from engine.applier import apply_as_person
from engine.ended_questions import TODO_DONE, TODO_DROPPED
from engine.endings import PROJECT_ENDED
from engine.followups import they_finished
from engine.ops import CHANGESET
from engine.packet import _closed_questions
from engine.records import Question
from tests.test_done_tab import ME, OTHER, PEOPLE, PROJECT, api, make  # noqa: F401
from tests.test_knowledge_records import apply, source

FRIDAY = "2026-11-06"
COLLEAGUE = PEOPLE[2]["id"]
_WEEKLY = repeats.read_phrase("every Friday", date.fromisoformat(FRIDAY), date(2026, 11, 2))
REPEAT = {"rule": _WEEKLY.rule, "phrase": "every Friday", "start": FRIDAY}


def ask(store, about: str | None, *, title="When will this be done?", field="due", sent=False, to=ME, **more) -> str:
    from engine.storage import WriteContext

    change = {"what": "owner", "record": about} if field == "owner" else {"what": "field", "record": about}
    data = {
        "to": to,
        "title": title,
        "projects": [],
        "status": "sent" if sent else "open",
        "would_change": {**change, **({} if field == "owner" else {"field": field})} if about else None,
        **({"sent_at": datetime.now(UTC).isoformat()} if sent else {}),
        **more,
    }
    with store.transaction() as tx:
        return tx.create("question", data, WriteContext(actor="assistant", trust="trusted", op="question.add#0")).id


def held(store, qid: str) -> dict:
    return store.read().get("question", qid).data


def state(store, *qids: str) -> list[tuple[str, str | None]]:
    return [(held(store, q)["status"], held(store, q).get("dropped_reason")) for q in qids]


def test_ticking_a_to_do_done_closes_its_questions_and_undo_brings_both_back(api):
    """The reported path: one open question about its date and one sent to a colleague, ticked done, then undone."""
    client, store, _ = api
    todo = make(store, "Confirm the hall")
    mine, theirs = ask(store, todo), ask(store, todo, sent=True, to=COLLEAGUE)
    assert f'"{theirs}"' in client.get("/api/followups").text
    done = client.post(f"/api/actions/{todo}/status", json={"status": "done"})
    assert done.status_code == 200 and done.json()["questions_closed"] == 2
    assert state(store, mine, theirs) == [("dropped", TODO_DONE)] * 2
    assert f'"{theirs}"' not in client.get("/api/followups").text
    assert client.post(f"/api/actions/{todo}/status", json={"status": "open"}).status_code == 200
    assert state(store, mine, theirs) == [("open", None), ("sent", None)]
    # Undo of that reopening: done again, and so are they.
    assert client.post(f"/api/actions/{todo}/reopen/undo").status_code == 200
    assert state(store, mine, theirs) == [("dropped", TODO_DONE)] * 2


@pytest.mark.parametrize(
    ("op", "reason"),
    [({"op": "action.close"}, TODO_DONE), ({"op": "action.drop", "reason": "The hall is closed"}, TODO_DROPPED)],
)
def test_an_ending_a_change_makes_closes_them_in_that_change_and_its_undo_brings_them_back(api, op, reason):
    client, store, cfg = api
    todo = make(store, "Confirm the hall")
    mine, theirs = ask(store, todo), ask(store, todo, sent=True, to=COLLEAGUE)
    change = apply_as_person(store, cfg, [{**op, "id": todo}], "Ended")
    assert state(store, mine, theirs) == [("dropped", reason)] * 2
    made = store.read().get("changeset", change).data["ops"][0]["records"]
    assert {"kind": "question", "id": mine} in made and {"kind": "question", "id": theirs} in made
    assert client.post(f"/api/changesets/{change}/undo", json={"ops": None}).status_code == 200
    assert state(store, mine, theirs) == [("open", None), ("sent", None)]


def test_an_input_that_says_it_is_done_closes_them_too_and_one_it_answers_is_answered(api):
    _, store, cfg = api
    todo = make(store, "Confirm the hall")
    when, who = ask(store, todo), ask(store, todo, title="Who signs for it?", field="owner")
    said = "The harbour hall contract is confirmed; Ana Prewitt signed the contract on Tuesday."
    close = {"op": "action.close", "id": todo, "evidence": {"quote": "The harbour hall contract is confirmed"}}
    done = {
        "op": "question.done",
        "id": who,
        "answer": "Ana Prewitt signed it",
        "evidence": {"quote": "Ana Prewitt signed the contract on Tuesday"},
    }
    made, statuses = apply(store, cfg, [close, done], raw=said, source_id=source(store))
    assert statuses == ["applied"] * 2, [o.get("reason") for o in store.read().get("changeset", made).data["ops"]]
    assert held(store, when)["dropped_reason"] == TODO_DONE
    assert held(store, who)["status"] == "answered"


def test_a_question_that_would_change_something_else_too_or_names_nothing_stays(api):
    _, store, cfg = api
    todo, other = make(store, "Confirm the hall"), make(store, "Order the chairs")
    waits = ask(store, todo)
    with store.transaction() as tx:
        from engine.storage import WriteContext

        cur = tx.get("action", other)
        hold = {"waiting_for": "the day of the hall", "since": FRIDAY, "on": waits}
        tx.update("action", other, {"on_hold": hold}, WriteContext("pm", "trusted", "test"), read_version=cur.version)
    stays = [
        waits,
        ask(store, None),
        ask(store, other),
        ask(store, todo, resolves={"kind": "held-op", "changeset": "CS-1", "actions": [todo]}),
        ask(store, None, would_change={"what": "setting", "setting": "ui.done_days"}),
    ]
    apply_as_person(store, cfg, [{"op": "action.close", "id": todo}], "Ended")
    assert [held(store, q)["status"] for q in stays] == ["open"] * 5


def test_dropping_a_to_do_that_waits_for_an_owner_closes_who_does_it(api):
    client, store, cfg = api
    todo = make(store, "Confirm the hall", status="held", owners=[])
    who = ask(store, None, title="Who does this?", kind="routing", resolves={"kind": "owner", "action": todo})
    change = apply_as_person(store, cfg, [{"op": "action.drop", "id": todo, "reason": "Not needed"}], "Dropped")
    assert state(store, who) == [("dropped", TODO_DROPPED)]
    assert client.post(f"/api/changesets/{change}/undo", json={"ops": None}).status_code == 200
    assert state(store, who) == [("open", None)]


def test_a_merged_to_do_passes_its_questions_to_the_one_kept_and_undo_gives_them_back(api):
    client, store, _ = api
    kept, other = make(store, "Order the copies"), make(store, "Order the copies today")
    asked = ask(store, other, sent=True, to=COLLEAGUE)
    versions = {f"{n}version": store.read().get("action", i).version for n, i in (("read_", kept), ("other_", other))}
    done = client.post(f"/api/actions/{kept}/merge", json={"other": other, **versions})
    assert done.status_code == 200, done.text
    assert held(store, asked)["status"] == "sent" and held(store, asked)["would_change"]["record"] == kept
    assert client.post(f"/api/changesets/{done.json()['changeset']}/undo", json={"ops": None}).status_code == 200
    assert held(store, asked)["would_change"]["record"] == other


def test_a_repeating_to_do_keeps_the_question_about_the_series_for_its_next_one(api):
    client, store, cfg = api
    todo = make(store, "Send the update", due=FRIDAY, repeat=REPEAT)
    this_one, series = ask(store, todo), ask(store, todo, title="Who sends it from now on?", field="owner")
    assert client.post(f"/api/actions/{todo}/status", json={"status": "done"}).status_code == 200
    (following,) = store.read().find("action", {"occurrence_of": todo})
    assert held(store, this_one)["dropped_reason"] == TODO_DONE
    assert held(store, series)["status"] == "open" and held(store, series)["would_change"]["record"] == following.id
    assert client.post(f"/api/actions/{todo}/status", json={"status": "open"}).status_code == 200
    assert held(store, this_one)["status"] == "open"
    assert held(store, series)["would_change"]["record"] == todo
    # The last one of all has no next to pass it to.
    apply_as_person(store, cfg, [{"op": "action.repeat", "id": todo}], "Stopped repeating")
    apply_as_person(store, cfg, [{"op": "action.close", "id": todo}], "Done")
    assert held(store, series)["dropped_reason"] == TODO_DONE


def test_work_someone_else_finished_closes_them_too(api):
    _, store, cfg = api
    todo = make(store, "Return the form", owners=[{"person": OTHER}])
    asked = ask(store, todo, sent=True, to=OTHER)
    assert they_finished(store, cfg, todo, OTHER) == 1
    assert state(store, asked) == [("dropped", TODO_DONE)]


def test_a_projects_ending_closes_a_question_about_its_to_do_that_was_filed_nowhere(api):
    client, store, cfg = api
    todo = make(store, "Confirm the hall")
    filed, nowhere = ask(store, todo, projects=[PROJECT["id"]]), ask(store, todo, title="Which door is it?")
    over = cfg.workspace.project.completed_status
    op = {"op": "record.set", "kind": "project", "id": PROJECT["id"], "field": "status", "value": over}
    change = apply_as_person(store, cfg, [op], "Ended")
    assert state(store, filed, nowhere) == [("dropped", PROJECT_ENDED), ("dropped", TODO_DROPPED)]
    assert client.post(f"/api/changesets/{change}/undo", json={"ops": None}).status_code == 200
    assert state(store, filed, nowhere) == [("open", None)] * 2


def test_the_same_words_may_be_asked_about_the_next_to_do(api):
    """Nobody answered or dropped it, so it is no "no" to asking again, and the assistant isn't told it was."""
    from engine.applier import Context, Inputs, check
    from engine.names import People

    _, store, cfg = api
    todo, later = make(store, "Confirm the hall"), make(store, "Confirm the caterer")
    ask(store, todo, to=COLLEAGUE)
    apply_as_person(store, cfg, [{"op": "action.close", "id": todo}], "Done")
    assert "When will this be done" not in _closed_questions(store, People(store, cfg))
    again = {
        "op": "question.add",
        "to": COLLEAGUE,
        "title": "When will this be done?",
        "text": "The caterer needs a day.",
        "matters_for": "the caterer",
        "would_change": {"what": "field", "record": later, "field": "due"},
    }
    cs = CHANGESET.validate_python({"ops": [again]}, context={"op_models": store.plugins.ops})
    inputs = Inputs("REQ-1", None, "The caterer needs a day.", "", "untrusted")
    found = check(cs, Context(store, cfg, People(store, cfg), tuple(store.plugins.ops), inputs))
    assert not [p for p in found if p.check in ("question-asked-before", "question-reworded-before")]


def test_undo_of_an_ending_leaves_a_question_the_person_changed_since(api):
    client, store, cfg = api
    todo = make(store, "Confirm the hall")
    asked = ask(store, todo)
    change = apply_as_person(store, cfg, [{"op": "action.close", "id": todo}], "Done")
    apply_as_person(store, cfg, [{"op": "question.ask_again", "id": asked}], "Asked again")
    assert client.post(f"/api/changesets/{change}/undo", json={"ops": None}).json()["skipped"] == []
    assert store.read().get("action", todo).data["status"] == "open" and held(store, asked)["status"] == "open"


def test_the_ones_left_standing_by_an_earlier_version_close_once_with_undo(api):
    client, store, cfg = api
    done, live = make(store, "Confirm the hall", status="done"), make(store, "Order the chairs")
    left, sent, stays = ask(store, done), ask(store, done, sent=True, to=COLLEAGUE), ask(store, live)
    change = ended_questions.settle_standing(store, cfg)
    assert state(store, left, sent, stays) == [("dropped", TODO_DONE)] * 2 + [("open", None)]
    assert "2 questions" in store.read().get("changeset", change).data["summary"]
    assert ended_questions.settle_standing(store, cfg) is None
    assert client.post(f"/api/changesets/{change}/undo", json={"ops": None}).status_code == 200
    assert state(store, left, sent) == [("open", None), ("sent", None)]
    assert ended_questions.settle_standing(store, cfg) is None, "what the person brought back stays"


def test_the_kinds_of_field_that_are_one_occurrences_own_are_fields_of_a_to_do():
    from engine.records import Action

    assert set(Action.model_fields) >= ended_questions.ONE_OCCURRENCE
    assert "would_change" in Question.model_fields
