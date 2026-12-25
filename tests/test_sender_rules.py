"""A rule about a sender (S-2422, design 6.32): it is found by the address and the side's id, never by its sentence, so
renaming a side, rewording the rule or taking it out and answering again all leave the next message where the person
said. Names and ids come from the fixtures of `tests/test_sides.py`."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest

from engine import filing, organizations, people_forget, sender_rules, sides, whose
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.applier import apply_as_person, undo
from engine.dispatcher import process
from engine.intake import hand_in
from engine.ops import RuleAddOp
from engine.storage import StoreError, WriteContext
from tests import test_sides as shared
from tests.test_ask_first import mail, of, read
from tests.test_filing_unsure import mail_item
from tests.test_many_sides import add_side
from tests.test_sides import BUSINESS_ID, NOW, PERSONAL_ID

base, env = shared.base, shared.env

ADDRESS = "no-reply@harbor.example.com"
MACHINE = f"Harbor Notices <{ADDRESS}>"
RENAMED = "Alder and Finch"


def answered(env, side: str = BUSINESS_ID, subject: str = "The spring booking") -> str:
    """The person is asked whose side the machine's mail is on and answers; returns the item filed by it."""
    _, cfg, store = env
    (item,) = read(env, mail(subject, MACHINE))
    (ask,) = whose.asks(store, cfg)
    assert ask.about == "sender"
    whose.answer(store, cfg, ask.key, on=[side], now=NOW)
    assert of(env, item)["project"] == side
    return item


def rules(env) -> list:
    return env[2].read().list("rule")


def edit(env, kind: str, record_id: str, **fields) -> str:
    _, cfg, store = env
    found = store.read().get(kind, record_id)
    op = {"op": "record.edit", "record": {"kind": kind, "id": record_id}, "fields": fields}
    return apply_as_person(store, cfg, [{**op, "read_version": found.version}], "Changed on screen")


def before_the_fields(env, **changes) -> str:
    """A rule as an earlier version stored it: with its name and its sentence, and no field for either."""
    _, cfg, store = env
    data = {
        "name": f"filing-no-reply-harbor.example.com-{BUSINESS_ID.lower()}",
        "text": sender_rules.words(cfg, ADDRESS, sides.side_names(store.read(), cfg)[BUSINESS_ID]),
        "origin": "person",
        "status": "active",
        **changes,
    }
    with store.transaction() as tx:
        return tx.create("rule", data, WriteContext(actor="pm", trust="trusted", op="rule.add")).id


def test_renaming_a_side_keeps_its_senders_and_the_rule_says_the_new_name(env):
    _, cfg, store = env
    first = answered(env)
    (rule,) = rules(env)
    assert (rule.data["sender"], rule.data["side"]) == (ADDRESS, BUSINESS_ID)
    was = rule.data["text"]
    change = edit(env, "project", BUSINESS_ID, name=RENAMED)
    (rule,) = rules(env)
    assert rule.data["text"] == sender_rules.words(cfg, ADDRESS, RENAMED) != was
    (second,) = read(env, mail("Parking for the visit", MACHINE))
    assert of(env, second)["project"] == BUSINESS_ID and whose.asks(store, cfg) == []
    # "That's wrong" is still there for both, and takes the answer back.
    assert all(whose.can_ask_again(store.read(), cfg, of(env, i)) for i in (first, second))
    again = whose.ask_again(store, cfg, "action", second, now=NOW)
    assert [r.data["status"] for r in rules(env)] == ["retired"]
    undo(store, again)
    undo(store, change)
    assert rules(env)[0].data["text"] == was


def test_renaming_the_sides_organization_renames_it_in_the_rule_too(env):
    _, cfg, store = env
    organizations.link_sides(store, cfg)
    answered(env)
    edit(env, "organization", store.read().get("project", BUSINESS_ID).data["organization"], name=RENAMED)
    assert rules(env)[0].data["text"] == sender_rules.words(cfg, ADDRESS, RENAMED)


def test_a_rule_the_person_worded_again_still_files_that_senders_mail(env):
    _, cfg, store = env
    answered(env)
    name = sides.side_names(store.read(), cfg)[BUSINESS_ID]
    edit(env, "rule", rules(env)[0].id, text=f"What {ADDRESS} sends is {name}'s, always.")
    (second,) = read(env, mail("Parking for the visit", MACHINE))
    assert of(env, second)["project"] == BUSINESS_ID
    edit(env, "project", BUSINESS_ID, name=RENAMED)
    assert rules(env)[0].data["text"] == f"What {ADDRESS} sends is {RENAMED}'s, always."


@pytest.mark.parametrize("wording", ["as the app words it", "in their own words"])
def test_new_words_for_a_rule_move_that_senders_mail_and_one_undo_puts_all_of_it_back(env, wording):
    _, cfg, store = env
    answered(env)
    (rule,) = rules(env)
    names = sides.side_names(store.read(), cfg)
    text = f"Whatever {ADDRESS} sends is {names[PERSONAL_ID]}, for good."
    if wording == "as the app words it":
        text = sender_rules.words(cfg, ADDRESS, names[PERSONAL_ID])
    change = edit(env, "rule", rule.id, text=text)
    (now,) = rules(env)
    assert (now.data["text"], now.data["sender"], now.data["side"]) == (text, ADDRESS, PERSONAL_ID)
    (item,) = read(env, mail("Parking for the visit", MACHINE))
    assert of(env, item)["project"] == PERSONAL_ID
    undo(store, change)
    (back,) = rules(env)
    assert {k: back.data[k] for k in ("text", "sender", "side")} == {
        k: rule.data[k] for k in ("text", "sender", "side")
    }


def test_new_words_for_a_rule_that_name_another_address_are_about_that_one(env):
    """Two rules in use never send one address's mail two ways: the one worded last is the one that holds."""
    _, cfg, store = env
    answered(env)
    (rule,) = rules(env)
    names = sides.side_names(store.read(), cfg)
    other = "bookings@harbor.example.com"
    text = sender_rules.words(cfg, other, names[PERSONAL_ID])
    apply_as_person(store, cfg, [{"op": "rule.add", "text": text}], "A rule of mine")
    change = edit(env, "rule", rule.id, text=sender_rules.words(cfg, other, names[BUSINESS_ID]))
    view = store.read()
    assert sender_rules.side_of(view, cfg, other) == BUSINESS_ID
    assert sender_rules.side_of(view, cfg, ADDRESS) is None
    undo(store, change)
    view = store.read()
    assert sender_rules.side_of(view, cfg, other) == PERSONAL_ID
    assert sender_rules.side_of(view, cfg, ADDRESS) == BUSINESS_ID


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("The harbor's notices are {business}'s, always.", "must name one address"),
        ("Mail from {sender} and pier@harbor.example.com goes to {business}.", "must name one address"),
        ("Mail from {sender} goes to the attic.", "must name one place"),
        ("Mail from {sender} goes to {business}, or to {personal}.", "must name one place"),
    ],
)
def test_new_words_that_name_no_one_address_or_side_are_said_so_and_change_nothing(env, text, said):
    _, cfg, store = env
    answered(env)
    (rule,) = rules(env)
    names = sides.side_names(store.read(), cfg)
    words = text.format(sender=ADDRESS, business=names[BUSINESS_ID], personal=names[PERSONAL_ID])
    with pytest.raises(StoreError, match=said):
        edit(env, "rule", rule.id, text=words)
    assert rules(env)[0].data == rule.data


def test_a_rule_reworded_into_one_about_a_sender_says_where_their_mail_goes(env):
    _, cfg, store = env
    apply_as_person(store, cfg, [{"op": "rule.add", "text": "Always answer the harbor within a day."}], "A rule")
    name = sides.side_names(store.read(), cfg)[BUSINESS_ID]
    edit(env, "rule", rules(env)[0].id, text=sender_rules.words(cfg, ADDRESS, name))
    assert whose.ruled_side(store.read(), cfg, ADDRESS) == BUSINESS_ID


@pytest.mark.parametrize("ended", ["retired", "discarded"])
def test_the_persons_own_answer_puts_back_a_rule_they_took_out(env, ended):
    """They took the rule out, were asked again and gave the same answer: the next message is filed with no question."""
    _, cfg, store = env
    answered(env)
    (rule,) = rules(env)
    if ended == "retired":
        apply_as_person(store, cfg, [{"op": "rule.retire", "id": rule.id}], "Stopped it")
    else:
        edit(env, "rule", rule.id, status="discarded")
    answered(env, subject="Parking for the visit")
    assert [r.data["status"] for r in rules(env)] == ["active"]
    (third,) = read(env, mail("Lunch", MACHINE))
    assert of(env, third)["project"] == BUSINESS_ID and whose.asks(store, cfg) == []


def test_a_rule_they_took_out_stays_out_when_only_their_moves_say_it(env):
    """The app works that rule out by itself from a second move, so it doesn't come back, also under another name."""
    _, cfg, store = env
    ids = [mail_item(store, ADDRESS, f"m{n}", f"Item {n}") for n in range(3)]
    filing.move(store, cfg, BUSINESS_ID, [("action", ids[0], None)], NOW)
    rule = filing.move(store, cfg, BUSINESS_ID, [("action", ids[1], None)], NOW + timedelta(hours=1)).rule
    apply_as_person(store, cfg, [{"op": "rule.retire", "id": rule}], "Stopped it")
    edit(env, "project", BUSINESS_ID, name=RENAMED)
    assert filing.move(store, cfg, BUSINESS_ID, [("action", ids[2], None)], NOW + timedelta(hours=2)).rule is None
    assert whose.ruled_side(store.read(), cfg, ADDRESS) is None


def test_moving_a_senders_mail_to_another_side_twice_replaces_the_rule(env):
    """Two rules that send the same mail to different sides would leave every message a question."""
    _, cfg, store = env
    other = add_side(env, RENAMED)
    answered(env)
    ids = [mail_item(store, ADDRESS, f"m{n}", f"Item {n}") for n in range(2)]
    filing.move(store, cfg, other, [("action", ids[0], None)], NOW)
    moved = filing.move(store, cfg, other, [("action", ids[1], None)], NOW + timedelta(hours=1))
    assert store.read().get("rule", moved.rule).data["side"] == other
    assert whose.ruled_side(store.read(), cfg, ADDRESS) == other
    undo(store, moved.changeset)
    assert whose.ruled_side(store.read(), cfg, ADDRESS) == BUSINESS_ID


@pytest.mark.parametrize("told_by", ["name", "sentence"])
def test_a_rule_from_before_gets_its_address_and_side_once(env, told_by):
    """Also when the side was renamed since, which had left the rule finding nothing."""
    _, cfg, store = env
    rule = before_the_fields(env, **({"name": "rule-1"} if told_by == "sentence" else {}))
    with store.transaction() as tx:  # a rename by an earlier version changed no rule
        side = tx.get("project", BUSINESS_ID)
        tx.update(
            "project",
            BUSINESS_ID,
            {"name": RENAMED},
            WriteContext(actor="pm", trust="trusted", op="record.edit"),
            read_version=side.version,
        )
    assert whose.ruled_side(store.read(), cfg, ADDRESS) is None
    assert sender_rules.move_stored(store, cfg) == 1
    data = store.read().get("rule", rule).data
    assert (data["sender"], data["side"]) == (ADDRESS, BUSINESS_ID)
    assert data["text"] == sender_rules.words(cfg, ADDRESS, RENAMED)
    assert whose.ruled_side(store.read(), cfg, ADDRESS) == BUSINESS_ID
    assert sender_rules.move_stored(store, cfg) == 0


def test_another_rule_that_names_an_address_is_left_alone(env):
    _, cfg, store = env
    rule = before_the_fields(env, name="ask-first", text=f"Always ask me before anything goes to {ADDRESS}.")
    assert sender_rules.move_stored(store, cfg) == 0
    assert store.read().get("rule", rule).data.get("sender") is None


def test_a_sentence_the_person_typed_that_says_where_mail_goes_does_so(env):
    _, cfg, store = env
    text = sender_rules.words(cfg, ADDRESS, sides.side_names(store.read(), cfg)[PERSONAL_ID])
    apply_as_person(store, cfg, [{"op": "rule.add", "text": text}], "A rule of mine")
    assert whose.ruled_side(store.read(), cfg, ADDRESS) == PERSONAL_ID


def test_the_assistant_never_says_whose_mail_a_rule_is_about(env):
    """The two fields aren't among what it is offered, and one it makes up beside the person's words is not kept."""
    ws, cfg, store = env
    assert not {"sender", "side"} & RuleAddOp.model_json_schema()["properties"].keys()
    text = "Always answer the harbor within a day."
    op = {"op": "rule.add", "text": text, "sender": ADDRESS, "side": BUSINESS_ID, "evidence": {"quote": text}}
    set_responder(lambda task: json.dumps({"ops": [op]}))
    process(
        ws, store, cfg, Router(cfg, store, env={}), hand_in(ws, store, note=text, now=NOW, cfg=cfg).request, now=NOW
    )
    assert [(r.data["text"], r.data["sender"], r.data["side"]) for r in rules(env)] == [(text, None, None)]


def test_forgetting_someone_leaves_no_rule_with_their_address(env):
    _, cfg, store = env
    answered(env)
    with store.transaction() as tx:
        person = tx.create(
            "person",
            {"full_name": "Wren Aldous", "how_to_reach": {"email": [ADDRESS]}},
            WriteContext(actor="pm", trust="trusted", op="person.add"),
        ).id
    people_forget.forget_person(env[0], store, cfg, person, read_version=1, summary="Forgotten")
    assert not [r for r in store.read().list("rule", include_deleted=True) if ADDRESS in str(r.data)]
