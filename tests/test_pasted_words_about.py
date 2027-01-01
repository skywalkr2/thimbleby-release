"""Pasted words inside the person's own sentence (S-2985): what the note is about is done at once, and only what reaches
further asks, where the person sees it."""

import json

import pytest

from engine import knowledge, learning_effects
from engine.ai.adapters.stub import set_responder
from engine.applier import PASTED_DROP_WAITS, PASTED_ENDING_WAITS, release
from engine.held_ask import reason_of
from engine.intake import note_as_input
from engine.storage import WriteContext
from tests.test_submission import handed, opened, request_change, run  # noqa: F401  (opened is a fixture)


def todos(store, cfg, *texts):
    mine = [{"person": cfg.workspace.user.person}]
    with store.transaction() as tx:
        by = WriteContext(actor="assistant", trust="untrusted", op="test")
        return [tx.create("action", {"text": t, "owners": mine}, by).id for t in texts]


def closes(action, quote):
    ops = [{"op": "action.close", "id": action, "evidence": {"quote": quote}}]
    set_responder(lambda task: json.dumps({"summary": "Done.", "ops": ops}))


def steps(store, request):
    [cs] = [c for c in store.read().list("changeset") if c.data.get("request") == request]
    return cs.data["ops"]


@pytest.mark.parametrize("about", ["question", "event"])
def test_an_answer_or_a_meeting_note_with_a_pasted_name_finishes_what_it_is_about_at_once(opened, about):  # noqa: F811
    ws, cfg, store = opened
    hall, chairs = todos(store, cfg, "Pay the hall deposit", "Order the chairs")
    who = cfg.workspace.user.person
    fields = {
        "question": {"to": who, "title": "Is the hall deposit paid?", "kind": "question", "status": "open"},
        "event": {"title": "Fair planning", "start": "2026-10-12T10:00:00+00:00", "end": "2026-10-12T11:00:00+00:00"},
    }
    with store.transaction() as tx:
        item = tx.create(about, fields[about], WriteContext(actor="pm", trust="trusted", op="test")).id
    route = "answered" if about == "question" else "meeting_capture"
    for action, said in ((hall, "Yes, the hall deposit is paid to Osric Vane"), (chairs, "The chairs are ordered")):
        closes(action, said)
        request = note_as_input(ws, store, cfg, item=(about, item), text=said, route=route, brought=True)
        run(opened, request)
        [step] = steps(store, request)
        at_once = action == hall or about == "event"
        assert (step["status"] == "applied") is at_once, (action, reason_of(step), step.get("problems"))
        if not at_once:
            assert reason_of(step) == PASTED_ENDING_WAITS


def test_a_line_typed_above_a_pasted_message_is_the_persons_own_word_on_another_to_do(opened):  # noqa: F811
    ws, cfg, store = opened
    this, other = todos(store, cfg, "Pay the hall deposit", "Pay the spring room deposit")
    typed = "The spring room deposit is paid too."
    mail = "From: Osric Pell <osric@elsewhere.example>\nSubject: Rooms\n\nThe hall deposit is paid, thank you.\n\nOsric"
    closes(other, typed)
    request, _ = request_change(ws, store, cfg, "action", this, typed, mail)
    run(opened, request)
    assert [s["status"] for s in steps(store, request)] == ["applied"]


def test_who_approves_said_in_pasted_words_is_asked_where_it_is_seen(opened):  # noqa: F811
    ws, cfg, store = opened
    them = next(p for p in store.read().list("person") if p.id != cfg.workspace.user.person)
    words = f"{them.data['full_name']} approves our invoices from now on"
    op = {"op": "routing.add", "text": words, "topic": "approving invoices", "person": them.id}
    op |= {"evidence": {"quote": words}}
    set_responder(lambda task: json.dumps({"summary": "Done.", "ops": [op]}))
    request = handed(opened, note=words, brought=True).request
    run(opened, request)
    [step] = steps(store, request)
    assert step["status"] == "held" and "words you pasted" in reason_of(step)
    assert not [r for r in store.read().list("routing_entry") if r.data["topic"] == "approving invoices"]
    [cs] = [c for c in store.read().list("changeset") if c.data.get("request") == request]
    release(store, cfg, cs.id, 0)
    [entry] = [r for r in store.read().list("routing_entry") if r.data["topic"] == "approving invoices"]
    assert entry.data.get("status", "active") == "active"


@pytest.mark.parametrize(
    ("text", "waits"),
    [
        ("Mr Vane reviews supplier mail.", True),
        ("osric reviews supplier mail.", True),
        ("OSRIC VANE reads the hall mail.", True),
        ("Hall mail will come on Mondays.", False),
        ("Vanes are sold in pairs.", False),
    ],
)
def test_a_pasted_lesson_about_somebody_waits_however_they_are_named(opened, text, waits):  # noqa: F811
    _, cfg, store = opened
    by = WriteContext(actor="pm", trust="trusted", op="test")
    with store.transaction() as tx:
        for name in ("Osric Vane", "Will Harrow"):
            tx.create("person", {"full_name": name}, by)
    people, everyday = knowledge.names_of_people(store.read()), knowledge.everyday_names(cfg)
    assert learning_effects.puts_in_charge("lesson", {"text": text}, people, everyday) is waits


@pytest.mark.parametrize("step", ["action.close", "action.drop"])
@pytest.mark.parametrize("how", ["pasted as mine", "somebody's message", "typed", "typed above a message"])
def test_a_hand_in_asks_before_pasted_words_drop_a_to_do(opened, how, step):  # noqa: F811
    """S-3275: words the person handed in and didn't type never drop a to-do by themselves. What they typed does, and a
    to-do that is said to be finished is finished at once, with Undo, as before."""
    ws, cfg, store = opened
    with store.transaction() as tx:
        by = WriteContext(actor="assistant", trust="untrusted", op="test")
        mine = [{"person": cfg.workspace.user.person}]
        hall = tx.create("action", {"text": "Pay the hall deposit", "owners": mine}, by).id
        who = {"full_name": "Osric Pell", "how_to_reach": {"email": ["osric@elsewhere.example"]}}
        tx.create("person", who, WriteContext(actor="pm", trust="trusted", op="test"))
    dropped = step == "action.drop"
    said = "The hall deposit " + ("is no longer needed, so please drop it." if dropped else "is paid, thank you.")
    op = {"op": step, "id": hall, "evidence": {"quote": said}, **({"reason": "No longer needed"} if dropped else {})}
    set_responder(lambda task: json.dumps({"summary": "Done.", "ops": [op]}))
    message = "From: Osric Pell <osric@elsewhere.example>\nSubject: Rooms\n\n{}\n\nOsric"
    sent = {
        "pasted as mine": {"note": said, "brought": True},
        "somebody's message": {"pasted": message.format(said)},
        "typed": {"note": said},
        "typed above a message": {"note": said, "pasted": message.format("The hall is lovely in spring.")},
    }[how]
    request = handed(opened, **sent).request
    run(opened, request)
    [outcome] = steps(store, request)
    asks = dropped and not how.startswith("typed")
    assert (outcome["status"] == "held") is asks, reason_of(outcome)
    assert (store.read().get("action", hall).data["status"] == "open") is asks
    if asks:
        assert reason_of(outcome) == PASTED_DROP_WAITS
        [cs] = [c for c in store.read().list("changeset") if c.data.get("request") == request]
        release(store, cfg, cs.id, 0)
        assert store.read().get("action", hall).data["status"] == "dropped"
