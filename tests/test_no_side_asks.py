"""What a note on no side may ask and make in a workspace with several sides (design 6.18): a question only the person
will read is asked at once, anything for someone else is asked about first (which side is it for), and new projects at
the employer the note names go under that side. Tokens and ids come from `tests/trust_fixture.py`."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from engine import packet as packets
from engine import sides
from engine.ai.adapters.stub import set_responder
from engine.applier import apply_as_person
from engine.intake import hand_in
from engine.today_queue import queue
from tests import trust_fixture as shared
from tests.test_question_sides import LINK, Screen
from tests.test_side_needed import drafts, hand, lines, pick, run
from tests.test_trust_boundaries import ops_in
from tests.trust_fixture import TODAY, TOKENS

base, env, four = shared.base, shared.env, shared.four

NOW = datetime(2026, 10, 19, 14, 0, tzinfo=UTC)
CHOICE = "For the party we still have to pick the caterer: Bayside or Fennel. I haven't decided."
ASKED = "Draft a short note to Marco asking for the crate sizes he needs, by Monday."
#: Words only the assistant's own wording holds, never the person's note.
WORDED = "Bayside against Fennel, weighed"


@pytest.fixture(autouse=True)
def _no_responder():
    yield
    set_responder(None)


def decision(**more) -> dict:
    return {
        "op": "question.add",
        "to": "me",
        "kind": "decision",
        "asks_about": "decision",
        "would_change": {"what": "setting", "setting": "ui.today.stale_after_days"},
        "title": "Bayside or Fennel for the party?",
        "text": f"{WORDED}. " + " ".join(TOKENS.values()),
        **more,
    }


def draft(f) -> dict:
    return {
        "op": "act.draft",
        "channel": "copy",
        "target": {"kind": "message", "recipients": [{"person": f.held["job"].person, "kind": "email"}]},
        "parts": {"subject": "Crate sizes", "body": "Which crate sizes do you need?"},
    }


def answers(f, request: str, *rounds: dict) -> tuple[dict, list[str]]:
    """The change a request ends with, given what the model answers round by round (the last one again after that), and
    what each round was sent."""
    seen: list[str] = []

    def respond(task) -> str:
        seen.append(f"{task.stable}\n{task.request}")
        return json.dumps(rounds[min(len(seen), len(rounds)) - 1])

    change = run(f, request, respond)
    return f.store.read().get("changeset", change).data, seen


def says(*ops: dict, summary: str = "Filed it.") -> dict:
    return {"summary": summary, "ops": list(ops)}


def the_question(f):
    (found,) = [q for q in f.store.read().list("question") if "Fennel" in q.data["title"]]
    return found


def needs(f, request: str) -> dict:
    return f.store.read().get("request", request).data.get("needs_side") or {}


# ---- a question only the person will read --------------------------------------------------------------------------


@pytest.mark.parametrize("task", ["notes", "ask"])
def test_a_note_or_an_ask_on_no_side_is_offered_a_question_and_nothing_else_that_reaches_anyone(four, task):
    offered = ops_in(packets.build(four.ws, four.store, four.cfg, hand(four, task=task), TODAY).task.output_schema)
    assert {"question.add", "request.needs_side"} <= offered
    assert not {"act.draft", "report.draft"} & offered


def test_a_choice_still_open_is_asked_of_the_person_at_once_and_a_later_note_settles_it(four):
    change, seen = answers(four, hand(four, CHOICE), says(decision(), summary="Asked you to choose."))
    assert len(seen) == 1 and change["ops"][0]["status"] == "applied"
    asked = the_question(four)
    assert asked.data["to"] == four.me and asked.data["kind"] == "decision"
    assert any(x.kind == "decision" and "Fennel" in x.text for x in queue(four.ws, four.store, four.cfg, NOW))
    done = {"op": "question.done", "id": asked.id, "answer": "Fennel", "evidence": {"quote": "We went with Fennel"}}
    answers(four, hand(four, "We went with Fennel."), says(done, summary="Closed the choice."))
    assert four.store.read().get("question", asked.id).data["status"] == "answered"


def test_a_decision_with_nobody_named_is_the_persons(four):
    op = decision()
    del op["to"]
    change, seen = answers(four, hand(four, CHOICE), says(op, summary="Asked you to choose."))
    assert len(seen) == 1 and change["ops"][0]["status"] == "applied"
    assert the_question(four).data["to"] == four.me


@pytest.mark.parametrize("who", ["a colleague", "Somebody Unknown"])
def test_a_question_to_anyone_else_on_no_side_is_never_made_and_its_side_is_asked(four, who):
    to = four.held["job"].person if who == "a colleague" else who
    op = decision(to=to, kind="question", links=[LINK], matters_for="the date")
    request = hand(four, "Ask Pat whether Fennel can do the party.")
    _, seen = answers(four, request, says(op), says(summary="Nothing more."))
    assert not [q for q in four.store.read().list("question") if "Fennel" in q.data["title"]]
    assert "request.needs_side" in seen[1].split("isn't an op", 1)[-1] or "request.needs_side" in seen[1]
    assert needs(four, request)["wants"] and len(lines(four)) == 1


def test_the_question_passed_to_someone_else_waits_for_the_sides_it_may_draw_on(four):
    answers(four, hand(four, CHOICE), says(decision(), summary="Asked you to choose."))
    move = {"op": "question.move", "id": the_question(four).id, "to": four.held["job"].person}
    apply_as_person(four.store, four.cfg, [move], "Moved")
    screen = Screen(four)
    section = screen.section()
    assert section["message"] == "" and "This uses information from" in section["withheld"]
    assert screen.mark_sent().status_code == 409


# ---- a message asked for on no side --------------------------------------------------------------------------------


def test_a_run_on_no_side_is_told_to_ask_for_the_side_and_never_to_draft(four):
    for task in ("notes", "ask"):
        task_text = packets.build(four.ws, four.store, four.cfg, hand(four, ASKED, task=task), TODAY).task
        told = f"{task_text.instructions}\n{task_text.stable}"
        assert '"request.needs_side"' in told and 'one "act.draft"' not in told, task
        on_job = hand_in(four.ws, four.store, note=ASKED, cfg=four.cfg, project=four.ids["job"]).request
        placed = packets.build(four.ws, four.store, four.cfg, on_job, TODAY).task
        assert 'one "act.draft"' in placed.instructions and "request.needs_side" not in placed.instructions


def test_a_refused_draft_names_the_step_that_works_and_the_next_answer_asks_for_the_side(four):
    request = hand(four, ASKED)
    wants = {"op": "request.needs_side", "wants": "A note to Marco asking for the crate sizes"}
    _, seen = answers(four, request, says(draft(four)), says(wants, summary="It waits for the side."))
    assert len(seen) == 2 and '"request.needs_side"' in seen[1].rsplit("act.draft isn't", 1)[-1]
    assert needs(four, request)["wants"] == wants["wants"]


@pytest.mark.parametrize("last", ["a note", "nothing", "the draft again"])
def test_a_message_asked_for_is_never_lost_when_the_assistant_never_asks_for_the_side(four, last):
    """However the answer ends, the person's request to draft waits on Today in their own words, and the side they pick
    drafts it."""
    request = hand(four, ASKED)
    end = {"a note": says({"op": "note", "text": ASKED}), "nothing": says(), "the draft again": says(draft(four))}
    answers(four, request, says(draft(four)), end[last])
    assert four.store.read().list("act") == []
    assert needs(four, request)["wants"] == ASKED
    (line,) = lines(four)
    assert line.request == request
    pick(four, request, four.ids["job"])
    (queued,) = drafts(four)
    assert queued.data["side"] == four.ids["job"]


def test_a_note_that_asks_someone_on_file_for_a_message_waits_for_its_side_even_when_no_draft_was_tried(four):
    name = four.store.read().get("person", four.held["job"].person).data["full_name"]
    note = f"Draft a short note to {name} asking for the crate sizes."
    request = hand(four, note)
    todo = {"op": "action.add", "text": "Write to them", "owners": ["me"], "evidence": {"quote": "Draft a short note"}}
    answers(four, request, says(todo))
    assert needs(four, request)["wants"] == note


def to_marco() -> dict:
    return {
        "op": "act.draft",
        "channel": "copy",
        "target": {"kind": "message", "action": "send", "recipients": [{"person": "Marco"}]},
        "parts": {"subject": "Crate sizes", "body": "Which crate sizes do you need, by Monday?"},
    }


def picked(f) -> str:
    """The drafting run queued by picking the job for the note that asks for a message to someone not on file."""
    request = hand(f, ASKED)
    answers(f, request, says({"op": "request.needs_side", "wants": "A note to Marco"}, summary="It waits."))
    pick(f, request, f.ids["job"])
    (queued,) = drafts(f)
    return queued.id


def test_a_draft_to_someone_not_on_file_is_written_once_the_side_is_picked_and_waits_with_who_that_is(four):
    change, seen = answers(four, picked(four), says(to_marco(), summary="Drafted the note."))
    assert len(seen) == 1
    (held,) = change["ops"]
    assert held["status"] == "held" and held["question"]
    asked = four.store.read().get("question", held["question"]).data
    assert "Marco" in f"{asked['title']} {asked.get('text') or ''}"


def test_the_drafting_run_that_writes_nothing_is_asked_once_more_and_its_answer_then_stands(four):
    change, seen = answers(four, picked(four), says(summary="Marco isn't in People."), says(to_marco()))
    assert len(seen) == 2 and "nothing was written" in seen[1]
    assert [o["op"]["op"] for o in change["ops"]] == ["act.draft"]


def test_a_draft_that_can_not_be_written_at_all_is_not_asked_for_again_and_again(four):
    _, seen = answers(four, picked(four), says(summary="There is nothing to write."))
    assert len(seen) == 2


def test_a_note_that_asks_for_no_message_asks_for_no_side(four):
    request = hand(four, CHOICE)
    answers(four, request, says(decision(), summary="Asked you to choose."))
    assert not needs(four, request) and lines(four) == []


# ---- projects at the employer the note names -----------------------------------------------------------------------


def started(f, note: str) -> tuple[str, dict]:
    request = hand(f, note)
    op = {
        "op": "project.add",
        "name": "Spring Exhibit",
        "parent": f.ids["job"],
        "evidence": {"quote": "Spring Exhibit"},
    }
    change, _ = answers(f, request, says(op, summary="Added the project."))
    return request, change["ops"][0]


def side_name(f, side: str) -> str:
    return sides.side_names(f.store.read(), f.cfg)[f.ids[side]]


def test_a_project_the_note_starts_at_a_side_it_names_goes_under_it_at_once(four):
    request, made = started(four, f"At {side_name(four, 'job')} I'm running a new project, the Spring Exhibit.")
    assert made["status"] == "applied" and not needs(four, request)
    (project,) = [p for p in four.store.read().list("project") if p.data["name"] == "Spring Exhibit"]
    assert project.data["parent"] == four.ids["job"]


@pytest.mark.parametrize("named", [(), ("biza",), ("job", "biza")])
def test_a_project_still_waits_for_its_side_when_the_note_names_none_another_or_two(four, named):
    said = " and ".join(side_name(four, s) for s in named)
    request, made = started(four, f"I'm running a new project, the Spring Exhibit. {said}")
    assert made["status"] == "held" and needs(four, request)["proposed"]


# ---- what the line that asks for the side says ---------------------------------------------------------------------


def test_the_line_that_asks_for_the_side_names_the_work_never_a_steps_inside_name(four):
    from engine.ops import OP_MODELS
    from engine.side_needed import step_words

    for name in OP_MODELS:
        bare = {"op": {"op": name}, "label": None}
        assert step_words(bare, {"note": CHOICE}) == CHOICE, name
        assert name not in step_words(bare, {}), name
        said = {**bare, "op": {"op": name, "text": "Send the crates"}}
        assert step_words(said, {"note": CHOICE}) == "Send the crates", name
    request = hand(four, "Send the crates.")
    todo = {"op": "action.add", "text": "Send the crates", "owners": ["me"], "project": four.ids["job"]}
    answers(four, request, says({**todo, "evidence": {"quote": "Send the crates"}}))
    (line,) = lines(four)
    assert "Send the crates" in line.text and "action.add" not in line.text
