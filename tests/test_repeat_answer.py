"""The same answer twice (design 6.22): the learning request for an answer the person has now given twice to
questions of one kind about one project is told so and asked for the routing entry or rule they imply, once. A
different answer, a first answer, another project, an entry already waiting or active, and a declined one all leave
the request as it was. Names and ids come from the fixtures."""

from __future__ import annotations

from datetime import date

import pytest

from engine import repeat_answer
from engine.applier import pick_owner
from engine.learn import learn_request
from engine.packet import build
from engine.storage import WriteContext
from tests import test_corrections
from tests.test_corrections import PROJECT, other_of
from tests.test_knowledge_records import apply, source
from tests.test_learn_input import api  # noqa: F401

env = test_corrections.env

TODAY = date(2026, 10, 14)
_TEST = WriteContext(actor="pm", trust="trusted", op="test.repeat")


def held(store, cfg, text, project=PROJECT["id"]):
    """A to-do waiting for an owner in a project, and the question asking who."""
    op = {"op": "action.add", "text": text, "project": project, "evidence": {"quote": text}}
    cs_id, result = apply(store, cfg, [op], origin="input", trust="untrusted", source_id=source(store), raw=text)
    assert result == ["applied"]
    outcome = store.read().get("changeset", cs_id).data["ops"][0]
    return outcome["question"]


def answered(store, cfg, text, person, project=PROJECT["id"]):
    question = held(store, cfg, text, project)
    pick_owner(store, question, person)
    return question


def learning_packet(ws, store, cfg, question):
    signal = next(s for s in store.read().list("signal") if s.data["kind"] == "routed" and question in s.data["refs"])
    request = learn_request(store.read(), signal.id)
    assert request is not None
    return build(ws, store, cfg, request.id, TODAY).task.request


def test_the_second_same_answer_makes_the_request_ask_for_the_entry_the_first_does_not(env):
    ws, cfg, store = env
    ana = other_of(cfg)
    first = answered(store, cfg, "Confirm the proof slot with the printer", ana)
    assert "# The same answer again" not in learning_packet(ws, store, cfg, first)
    second = answered(store, cfg, "Confirm the plate date with the printer", ana)
    packet = learning_packet(ws, store, cfg, second)
    assert "# The same answer again" in packet and "routing entry or the standing rule" in packet
    assert "2 routing questions" in packet and PROJECT["name"] in packet
    assert "Pick an owner: Confirm the proof slot with the printer" in packet


def test_a_different_answer_or_another_project_or_kind_is_no_repeat(env):
    ws, cfg, store = env
    ana = other_of(cfg)
    bea = other_of(cfg, skip=(ana,))
    answered(store, cfg, "Confirm the proof slot with the printer", ana)
    different = answered(store, cfg, "Confirm the plate date with the printer", bea)
    assert repeat_answer.find(store.read(), different) is None
    with store.transaction() as tx:
        elsewhere = tx.create("project", {"name": "Some other project"}, _TEST).id
    other_project = answered(store, cfg, "Confirm the cover files with the printer", ana, elsewhere)
    assert repeat_answer.find(store.read(), other_project) is None
    assert repeat_answer.find(store.read(), "Q-9999") is None


@pytest.mark.parametrize("status", ["proposed", "active", "discarded"])
def test_an_entry_already_waiting_active_or_declined_for_the_project_is_not_offered_again(env, status):
    ws, cfg, store = env
    ana = other_of(cfg)
    answered(store, cfg, "Confirm the proof slot with the printer", ana)
    with store.transaction() as tx:
        tx.create(
            "routing_entry",
            {
                "text": "Printer questions go to the production lead.",
                "topic": "printer questions",
                "person": ana,
                "origin": "assistant",
                "trust": "trusted",
                "learned_at": "2026-10-01T09:00:00+00:00",
                "status": status,
                **({"kept_by": ana, "kept_at": "2026-10-02T09:00:00+00:00"} if status == "active" else {}),
                "applies_to": {"projects": [PROJECT["id"]]},
            },
            _TEST,
        )
    second = answered(store, cfg, "Confirm the plate date with the printer", ana)
    assert repeat_answer.find(store.read(), second) is None
    assert "# The same answer again" not in learning_packet(ws, store, cfg, second)


def test_an_entry_for_another_project_does_not_stop_the_offer(env):
    ws, cfg, store = env
    ana = other_of(cfg)
    answered(store, cfg, "Confirm the proof slot with the printer", ana)
    with store.transaction() as tx:
        elsewhere = tx.create("project", {"name": "Some other project"}, _TEST).id
        tx.create(
            "routing_entry",
            {
                "text": "Printer questions go to the production lead.",
                "topic": "printer questions",
                "person": ana,
                "origin": "assistant",
                "trust": "trusted",
                "learned_at": "2026-10-01T09:00:00+00:00",
                "status": "discarded",
                "applies_to": {"projects": [elsewhere]},
            },
            _TEST,
        )
    second = answered(store, cfg, "Confirm the plate date with the printer", ana)
    assert repeat_answer.find(store.read(), second) is not None


def typed(client, store, cfg, title, words):
    """A question about the project the person answers in words, on its own row. Returns its signal and its id."""
    with store.transaction() as tx:
        fields = {"to": cfg.workspace.user.person, "title": title, "kind": "decision", "projects": [PROJECT["id"]]}
        question = tx.create("question", fields, _TEST).id
    done = client.post(f"/api/questions/{question}/answer", json={"text": words})
    assert done.status_code == 200, done.text
    signal = next(s for s in store.read().list("signal") if question in (s.data.get("refs") or []))
    return signal, question


@pytest.mark.parametrize("words", ["Yes", "Yes, go ahead", "Friday", "I will", "No, not this time"])
def test_two_questions_answered_alike_with_no_name_teach_no_standing_rule(api, words):  # noqa: F811
    client, store, cfg, ws = api
    typed(client, store, cfg, "Is the blue cover fine?", words)
    signal, question = typed(client, store, cfg, "Shall we book the hall for the launch?", words)
    assert (
        "# The same answer again"
        not in build(ws, store, cfg, learn_request(store.read(), signal.id).id, TODAY).task.request
    )
    assert repeat_answer.find(store.read(), question) is None


def test_two_questions_answered_with_the_same_person_or_team_are_still_a_repeat(api):  # noqa: F811
    client, store, cfg, ws = api
    named = store.read().get("person", other_of(cfg)).data
    with store.transaction() as tx:
        tx.create("team", {"name": "Bindery crew"}, _TEST)
    for words in (f"Ask {named['full_name']}", named["full_name"].split()[0].lower(), "The Bindery crew decides that"):
        typed(client, store, cfg, "Who signs off the cover?", words)
        signal, question = typed(client, store, cfg, "Who signs off the spine?", words)
        assert repeat_answer.find(store.read(), question) is not None, words
        packet = build(ws, store, cfg, learn_request(store.read(), signal.id).id, TODAY)
        assert "# The same answer again" in packet.task.request
