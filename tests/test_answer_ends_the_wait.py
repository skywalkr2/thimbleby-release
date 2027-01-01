"""A to-do never waits for an answer that has already come (S-2953), nor for work the person still has to do themselves
(S-3171)."""

from __future__ import annotations

import json
from datetime import date

import pytest

from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.blocked import standing_hold
from engine.watch import refresh
from engine.worker import Events, Worker
from tests.test_answers_to_my_mail import ANSWER, BY_HAND, ME, QUESTION, box  # noqa: F401 - the mailbox fixture

ASKER = "maud.orrin@example.net"
ASKED = "Please send us the drawings when they're done."


def reads(box, *sources, answer):  # noqa: F811
    """Read these mailboxes and work what waits, as the app does, with an assistant that answers by `answer`."""
    seen = []

    def respond(task):
        seen.append(task)
        return json.dumps({"summary": "Read it.", "ops": answer(task)})

    set_responder(respond)
    try:
        for source in sources:
            refresh(box.ws, box.store, box.cfg, source, box.now)
        router = lambda: Router(box.cfg, box.store, env={}, now=lambda: box.now)  # noqa: E731
        Worker(box.ws, box.store, box.cfg, Events(), router_factory=router, now=lambda: box.now).run_pending()
    finally:
        set_responder(None)
    return seen


def todos(box):  # noqa: F811
    return [a for a in box.store.read().list("action") if a.data["text"] == "Get the lamp sent again"]


def reading(task):
    """The message a run is to read: it stands last, after the others of its conversation."""
    return max((QUESTION, ANSWER, "The hall is booked."), key=task.request.rfind)


def careful(box):  # noqa: F811
    """An assistant that holds the to-do for the answer unless the answer is before it or the hold was sent back, and
    that ends the hold when it reads the answer."""

    def answer(task):
        if reading(task) == QUESTION:
            waits = {} if ANSWER in task.request else {"waiting_for": "the new lamp"}
            owner = {"owners": [box.me], "evidence": {"quote": QUESTION}}
            return [{"op": "action.add", "text": "Get the lamp sent again", **owner, **waits}]
        return [
            {"op": "action.unhold", "id": a.id, "evidence": {"quote": ANSWER}}
            for a in todos(box)
            if a.data.get("on_hold")
        ]

    return answer


@pytest.mark.parametrize("order", [("sent",), ("inbox",), ("inbox", "sent"), ("sent", "inbox")], ids="-".join)
@pytest.mark.parametrize("subject", ["Re: The lamp", "Order confirmation 4471"])
def test_the_two_messages_give_the_same_end_in_whichever_order_they_are_read(box, order, subject):  # noqa: F811
    box = box()
    box.asks_the_supplier()
    box.is_answered(subject=subject)
    reads(box, *order, answer=careful(box))
    reads(box, *({"inbox", "sent"} - set(order)), answer=careful(box))
    (todo,) = todos(box)
    assert todo.data["status"] == "open" and not todo.data.get("on_hold")


def test_a_conversation_that_came_in_newest_first_is_worked_oldest_first(box):  # noqa: F811
    box = box()
    box.asks_the_supplier()
    box.is_answered(hours=5)
    box.puts("inbox", "n1", "riley.quinn@example.net", "The hall", "The hall is booked.", 40)
    seen = reads(box, "inbox", "sent", answer=lambda task: [])
    said = [reading(t) for t in seen]
    assert said.index(QUESTION) < said.index(ANSWER) and len(said) == 3


@pytest.mark.parametrize("insists", [False, True])
def test_a_hold_for_an_answer_that_is_here_goes_back_once(box, insists):  # noqa: F811
    box = box()
    box.asks_the_supplier()
    box.is_answered()
    reads(box, "inbox", answer=lambda task: [])
    held = {"op": "action.add", "text": "Get the lamp sent again", "owners": [box.me], "evidence": {"quote": QUESTION}}
    asked = []

    def answer(task):
        asked.append(task)
        return [{**held, "waiting_for": "the new lamp"} if insists or len(asked) == 1 else held]

    reads(box, "sent", answer=answer)
    (todo,) = todos(box)
    assert len(asked) == 2 and bool(todo.data.get("on_hold")) is insists


@pytest.mark.parametrize("why", ["nobody answered", "an automatic reply"])
def test_a_hold_for_an_answer_that_has_not_come_stands_at_once(box, why):  # noqa: F811
    box = box()
    box.asks_the_supplier()
    if why == "an automatic reply":
        box.is_answered(subject="Re: The lamp", body="We answer within two days.", automatic="auto_reply")
        reads(box, "inbox", answer=lambda task: [])
    seen = reads(box, "sent", answer=careful(box))
    assert len(seen) == 1 and todos(box)[0].data["on_hold"]["waiting_for"] == "the new lamp"


def test_the_persons_own_next_message_is_no_answer_to_their_first(box):  # noqa: F811
    """Somebody at the company they share is asked twice: the second message is still the person's own."""
    box, more = box(), "It was the one for the hall."
    box.asks_the_supplier(participants=["Riley <riley@example.com>"])
    marks = {"references": ["<q1@example.com>"], "participants": ["Riley <riley@example.com>"]}
    box.puts("sent", "q2", ME, "Which lamp", more, 5, **marks)
    first = []

    def answer(task):
        if task.request.rfind(more) > task.request.rfind(QUESTION):
            return []
        first.append(task)
        held = {"op": "action.add", "text": "Get the lamp sent again", "owners": [box.me]}
        return [{**held, "waiting_for": "the new lamp", "evidence": {"quote": QUESTION}}]

    reads(box, "sent", answer=answer)
    (todo,) = todos(box)
    assert len(first) == 1 and todo.data["on_hold"]["waiting_for"] == "the new lamp"


# ---- the person's own work is no reason to hold ----------------------------------------------------------------------


def asked_for_drawings(box, **step):  # noqa: F811
    box.puts("inbox", "d1", ASKER, "The drawings", ASKED, 30, participants=[ME])
    op = {"op": "action.add", "text": "Send Maud the drawings", "owners": [box.me], "evidence": {"quote": ASKED}}
    return reads(box, "inbox", answer=lambda task: [{**op, **step}])


def drawings(box):  # noqa: F811
    (found,) = [a for a in box.store.read().list("action") if a.data["text"] == "Send Maud the drawings"]
    return found


def test_the_check_on_a_vague_day_asks_for_no_hold_when_the_wait_is_the_persons_own_work(box):  # noqa: F811
    box = box()
    seen = asked_for_drawings(box, due_words="when they're done")
    assert "unless all it waits for is the user's own work" in seen[-1].request + seen[-1].stable
    assert not drawings(box).data.get("on_hold") and drawings(box).data["due_words"] == "when they're done"


DAY = "We need the drawings by 2026-10-26."


@pytest.mark.parametrize("step", ["action.move", "record.set"])
@pytest.mark.parametrize("then", ["taken off", "kept on hold"])
def test_a_to_do_on_hold_that_is_given_a_day_comes_off_or_says_until_when(box, then, step):  # noqa: F811
    box = box()
    asked_for_drawings(box, waiting_for="the drawings to be done")
    todo = drawings(box)
    assert todo.data.get("on_hold")
    header = {"references": ["<d1@example.com>"], "participants": [ME]}
    box.puts("inbox", "d2", ASKER, "Re: The drawings", DAY, 5, **header)
    day = {"due": "2026-10-26"} if step == "action.move" else {"kind": "action", "field": "due", "value": "2026-10-26"}
    move = {"op": step, "id": todo.id, "evidence": {"quote": DAY}, **day}
    off = {"op": "action.unhold", "id": todo.id, "due": "2026-10-26", "evidence": {"quote": DAY}}
    asked = []

    def answer(task):
        asked.append(task)
        return [off] if then == "taken off" and len(asked) == 2 else [move]

    reads(box, "inbox", answer=answer)
    data = drawings(box).data
    assert len(asked) == 2 and str(data["due"]) == "2026-10-26"
    if then == "kept on hold":
        assert str(data["on_hold"]["until"]).startswith("2026-10-26"), "its day reminds, and the hold says so"
        assert standing_hold(box.store.read(), data, today=date(2026, 10, 25)) is not None
        assert standing_hold(box.store.read(), data, today=date(2026, 10, 26)) is None
    else:
        assert not data.get("on_hold")


def test_a_day_from_somebody_else_does_not_end_the_hold_without_a_question(box):  # noqa: F811
    box = box()
    asked_for_drawings(box, waiting_for="the drawings to be done")
    todo = drawings(box)
    box.puts("inbox", "d2", "wren.harrow@elsewhere.example.net", "The drawings", DAY, 5, participants=[ME])
    off = {"op": "action.unhold", "id": todo.id, "due": "2026-10-26", "evidence": {"quote": DAY}}
    reads(box, "inbox", answer=lambda task: [off])
    assert drawings(box).data["on_hold"] and not drawings(box).data.get("due")


def test_a_hold_the_person_set_by_hand_keeps_as_they_set_it_when_a_day_is_given(box):  # noqa: F811
    box = box()
    asked_for_drawings(box)
    todo = drawings(box)
    with box.store.transaction() as tx:
        hold = {"waiting_for": "the frame", "since": "2026-10-01"}
        tx.update("action", todo.id, {"on_hold": hold}, BY_HAND, read_version=tx.get("action", todo.id).version)
    box.puts("inbox", "d2", ASKER, "Re: The drawings", DAY, 5, references=["<d1@example.com>"])
    move = {"op": "action.move", "id": todo.id, "due": "2026-10-26", "evidence": {"quote": DAY}}
    assert len(reads(box, "inbox", answer=lambda task: [move])) == 1
    assert "until" not in drawings(box).data["on_hold"]
