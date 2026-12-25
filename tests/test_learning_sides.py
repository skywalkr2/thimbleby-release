"""Learning from a correction reads only the side of what was corrected (design 6.18, 6.22): the lessons, people,
projects, items and inputs of another side stay out of the request, whatever way the person corrected the work. Each
correction is made as the person makes it. The four sides and their words come from the fixture."""

from __future__ import annotations

import json
import re

import pytest

from engine import packet as packets
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.applier import apply_as_person
from engine.corrections import request_change
from engine.dispatcher import process, send_back, undo_changeset
from engine.intake import hand_in
from engine.learn import learn_request
from tests.test_sides import base, env  # noqa: F401
from tests.test_trust_boundaries import text_of
from tests.trust_fixture import GENERAL_TOKEN, TODAY, TOKENS, four, make, other_tokens  # noqa: F401


@pytest.fixture(autouse=True)
def _no_responder():
    yield
    set_responder(None)


def newest_learning(f):
    """The packet of the learning request the newest correction queued."""
    signals = sorted(f.store.read().list("signal"), key=lambda s: int(s.id.rpartition("-")[2]))
    request = learn_request(f.store.read(), signals[-1].id)
    assert request is not None, signals[-1].data
    return packets.build(f.ws, f.store, f.cfg, request.id, TODAY)


def holds_only(f, packet, side: str) -> None:
    """The packet holds the side's own words and what the person wrote for no side, and nothing of another side: no
    words, and no person or project of theirs."""
    text = text_of(packet)
    assert TOKENS[side] in text and GENERAL_TOKEN in text
    assert not [t for t in other_tokens(side) if t in text]
    for other in TOKENS:
        for record in (f.held[other].person, f.held[other].project) if other != side else ():
            assert not re.search(rf"\b{re.escape(record)}\b", text), (other, record)


@pytest.mark.parametrize("side", ["job", "personal"])
def test_a_change_asked_for_on_a_to_do_learns_from_its_side_only(four, side):  # noqa: F811
    request_change(four.ws, four.store, four.cfg, "action", four.held[side].action, "Say who it is for each time")
    holds_only(four, newest_learning(four), side)


def test_dropping_a_question_with_a_reason_learns_from_its_side_only(four):  # noqa: F811
    drop = {"op": "question.drop", "id": four.held["job"].question, "reason": "Never ask me about the rota"}
    apply_as_person(four.store, four.cfg, [drop], "Dropped a question")
    holds_only(four, newest_learning(four), "job")


def mixed_note(f, *sides: str | None) -> str:
    """The person's own note about two things, read by the assistant: one to-do for each, on no side until the person
    puts each on one of `sides` (None leaves it there). Returns the change."""
    note = "Send the rota to the crew. Book the dentist PRIVATE-WORDS."
    ops = [
        {"op": "action.add", "text": text, "owners": [f.me], "evidence": {"quote": text}}
        for text in ("Send the rota to the crew", "Book the dentist PRIVATE-WORDS")
    ]
    set_responder(lambda task: json.dumps({"summary": "Added the rota and the dentist PRIVATE-WORDS.", "ops": ops}))
    handed = hand_in(f.ws, f.store, note=note, cfg=f.cfg)
    changeset = process(f.ws, f.store, f.cfg, Router(f.cfg, f.store, env={}), handed.request)
    outcomes = f.store.read().get("changeset", changeset).data["ops"]
    assert [o["status"] for o in outcomes] == ["applied", "applied"]
    for side, outcome in zip(sides, outcomes, strict=True):
        if side is None:
            continue
        made = f.store.read().get("action", outcome["records"][0]["id"])
        # What saving the item's own edit form sends.
        filed = {
            "op": "record.edit",
            "record": {"kind": "action", "id": made.id},
            "fields": {"project": f.held[side].project},
            "read_version": made.version,
        }
        apply_as_person(f.store, f.cfg, [filed], "Put it on its side")
    return changeset


def corrected_by_send_back(f, changeset):
    send_back(f.store, changeset, "Name the crew", ops=[0])


def corrected_by_change(f, changeset):
    made = f.store.read().get("changeset", changeset).data["ops"][0]["records"][0]["id"]
    request_change(f.ws, f.store, f.cfg, "action", made, "Name the crew")


@pytest.mark.parametrize("correct", [corrected_by_send_back, corrected_by_change])
def test_correcting_one_item_of_a_note_about_two_sides_learns_from_that_items_side(four, correct):  # noqa: F811
    changeset = mixed_note(four, "job", "personal")
    correct(four, changeset)
    packet = newest_learning(four)
    holds_only(four, packet, "job")
    text = text_of(packet)
    assert "Send the rota to the crew" in text  # the item corrected is still what it learns from
    assert "PRIVATE-WORDS" not in text


def test_undoing_one_item_still_on_no_side_brings_nothing_of_the_one_the_person_filed(four):  # noqa: F811
    changeset = mixed_note(four, None, "personal")
    undo_changeset(four.store, changeset, [0])
    text = text_of(newest_learning(four))
    assert "Send the rota to the crew" in text and GENERAL_TOKEN in text
    assert "PRIVATE-WORDS" not in text
    assert not [t for t in TOKENS.values() if t in text]


def test_a_correction_that_names_nothing_still_reads_what_the_person_said(four):  # noqa: F811
    from engine.corrections import missed_one

    missed_one(four.ws, four.store, four.cfg, "You missed the invoice in the last mail")
    text = text_of(newest_learning(four))
    assert "You missed the invoice in the last mail" in text and GENERAL_TOKEN in text


def test_a_correction_of_an_item_on_no_side_brings_no_sides_lessons_or_people(four):  # noqa: F811
    loose = make(four.store, "action", text="Call them back", owners=[{"person": four.me}])
    request_change(four.ws, four.store, four.cfg, "action", loose, "Say who it is for each time")
    text = text_of(newest_learning(four))
    assert "Call them back" in text and GENERAL_TOKEN in text
    assert not [t for t in TOKENS.values() if t in text]
