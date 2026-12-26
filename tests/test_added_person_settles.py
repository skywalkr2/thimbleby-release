"""Adding a person settles the open question about who their full name is, and the to-dos that waited name them (design
6.7): in the same answer, whichever came first, or from a later note. A name that could be two people is still asked,
and undoing the person asks again. The people and messages are made up."""

from __future__ import annotations

import pytest

from engine.applier import apply_as_person, release, undo
from engine.names import People
from engine.next_steps import NewPersonForm, add_new_person
from tests.test_knowledge_records import apply, source
from tests.test_name_asks import LINK, desk, env  # noqa: F401
from tests.test_open_part import add, asked, made, outcomes, someone, todo
from tests.test_open_part import env as plain  # noqa: F401
from tests.test_sides import BUSINESS_ID, PERSONAL_ID, base  # noqa: F401

NAME = "Wren Harrow"
SEND = f"Send {NAME} the crate dimensions"
NEW = f"{NAME} is the crate builder"


def note(store, cfg, *ops):
    """The person's own note, read by the assistant."""
    raw = ". ".join(dict.fromkeys(op["evidence"]["quote"] for op in ops if "evidence" in op))
    return apply(
        store, cfg, list(ops), origin="input", trust="trusted", source_id=source(store, trust="trusted"), raw=raw
    )


def new_person(name=NAME):
    return {"op": "person.add", "full_name": name}


def promised(store, cfg):
    return add(SEND, People(store, cfg).name(People(store, cfg).pm), promised_to=[NAME])


def on_file(store, name=NAME):
    return [p.id for p in store.read().list("person") if p.data["full_name"] == name]


def test_a_person_added_after_the_to_do_in_one_answer_is_who_it_was_promised_to(plain):  # noqa: F811
    _, cfg, store = plain
    cs, statuses = note(store, cfg, promised(store, cfg), add("Ring about the van", NAME), new_person())
    assert statuses == ["applied"] * 3
    (who,) = on_file(store)
    assert asked(store) == []
    assert todo(store, made(store, cs))["promised_to"] == [who]
    owed = todo(store, made(store, cs, 1))
    assert ([o["person"] for o in owed["owners"]], owed["status"]) == ([who], "open")


def test_a_person_added_by_a_later_note_settles_the_question_and_its_undo_asks_again(plain):  # noqa: F811
    _, cfg, store = plain
    first, _ = note(store, cfg, promised(store, cfg), add("Ring about the van", NAME))
    before = [todo(store, made(store, first, i)) for i in (0, 1)]
    (question,) = asked(store)
    later, _ = note(store, cfg, new_person())
    (who,) = on_file(store)
    assert asked(store) == [] and todo(store, made(store, first))["promised_to"] == [who]
    assert [s for s in store.read().list("signal") if s.data["kind"] == "routed"] == [], "nobody corrected anything"
    report = undo(store, later)
    assert report.restored == [0] and report.skipped == [] and on_file(store) == []
    assert [q.id for q in asked(store)] == [question.id]
    assert [todo(store, made(store, first, i)) for i in (0, 1)] == before
    # It can be answered then, and the to-dos can be taken back as ever.
    release(store, cfg, first, 0, person=someone(store, cfg).id)
    assert asked(store) == []
    assert undo(store, first).skipped == []


def test_undoing_the_whole_answer_takes_the_person_and_the_to_do_back(plain):  # noqa: F811
    _, cfg, store = plain
    cs, _ = note(store, cfg, promised(store, cfg), new_person())
    action = made(store, cs)
    report = undo(store, cs)
    assert report.skipped == [] and sorted(report.restored) == [0, 1]
    assert store.read().get("action", action) is None and on_file(store) == []


def test_undoing_only_the_person_of_an_answer_leaves_the_to_do_and_asks(plain):  # noqa: F811
    _, cfg, store = plain
    cs, _ = note(store, cfg, promised(store, cfg), new_person())
    assert undo(store, cs, [1]).restored == [1]
    assert len(asked(store)) == 1 and not todo(store, made(store, cs)).get("promised_to")
    assert undo(store, cs, [0]).skipped == []


def test_a_person_a_to_do_was_changed_for_since_stays_and_everything_with_them(plain):  # noqa: F811
    _, cfg, store = plain
    first, _ = note(store, cfg, add("Ring about the van", NAME))
    later, _ = note(store, cfg, new_person())
    other = someone(store, cfg).id
    apply_as_person(store, cfg, [{"op": "action.owners", "id": made(store, first), "owners": [other]}], "Other")
    before = outcomes(store, first)
    assert undo(store, later).skipped
    assert len(on_file(store)) == 1 and asked(store) == [] and outcomes(store, first) == before


def test_a_person_the_person_says_yes_to_settles_the_earlier_question_and_no_brings_it_back(plain):  # noqa: F811
    _, cfg, store = plain
    first, _ = note(store, cfg, promised(store, cfg))
    mail = apply(
        store, cfg, [add("Bring the keys", NAME)], trust="untrusted", source_id=source(store), raw="Bring the keys"
    )[0]
    assert len(asked(store)) == 2
    added = apply_as_person(store, cfg, [{"op": "person.add", "full_name": NAME}], "Added")
    (who,) = on_file(store)
    assert asked(store) == [] and todo(store, made(store, mail))["owners"][0]["person"] == who
    undo(store, added)
    assert len(asked(store)) == 2 and todo(store, made(store, first)).get("promised_to") in (None, [])


def test_a_question_to_somebody_goes_once_they_are_on_file_and_waits_again_when_they_are_not(desk):  # noqa: F811
    text = "When do the lamps come?"
    setting = {"what": "setting", "setting": "ui.today.stale_after_days"}
    ask = {"op": "question.add", "title": text, "to": NAME, "links": [LINK], "would_change": setting}
    ask["matters_for"] = desk.store.read().list("action")[0].id
    waits, statuses = apply(desk.store, desk.cfg, [ask], origin="input", source_id=source(desk.store, trust="trusted"))
    assert statuses == ["held"] and desk.step(waits)["question"]
    before = desk.everything()
    added = apply_as_person(desk.store, desk.cfg, [{"op": "person.add", "full_name": NAME}], "Added")
    step = desk.step(waits)
    assert step["status"] == "applied" and desk.asked() == []
    sent = desk.store.read().get("question", next(r["id"] for r in step["records"] if r["kind"] == "question"))
    assert sent.data["to"] in on_file(desk.store)
    assert undo(desk.store, added).skipped == []
    assert {k: v for k, v in desk.everything().items() if k != ("changeset", added)} == before


def test_a_step_held_for_a_yes_as_well_still_waits_for_it(desk):  # noqa: F811
    """Knowing who it is for is no yes to what else it was held for."""
    waits = desk.mail("When do the lamps come?", NAME, BUSINESS_ID, op="question.add")
    before = desk.everything()
    added = apply_as_person(desk.store, desk.cfg, [{"op": "person.add", "full_name": NAME}], "Added")
    step = desk.step(waits)
    assert (step["status"], step["question"], desk.asked()) == ("held", None, [])
    assert step["op"]["to"] in on_file(desk.store) and "names nothing its answer would change" in step["reason"]
    undo(desk.store, added)
    assert {k: v for k, v in desk.everything().items() if k != ("changeset", added)} == before


def test_somebody_added_on_one_side_never_answers_for_another_sides_message(desk):  # noqa: F811
    work = desk.mail("Send the invoice", NAME, BUSINESS_ID)
    family = desk.mail("Fill in the form", NAME, PERSONAL_ID)
    apply(desk.store, desk.cfg, [new_person()], origin="input", about={"project": BUSINESS_ID})
    (who,) = on_file(desk.store)
    assert desk.store.read().get("person", who).data["sides"] == [BUSINESS_ID]
    assert desk.owners(work) == [who] and desk.owners(family) == [] and desk.asked() == [family]


@pytest.mark.parametrize("there", [NAME, "Wren Harrowby"])
def test_a_name_that_could_be_two_people_is_still_asked(plain, there):  # noqa: F811
    _, cfg, store = plain
    first, _ = note(store, cfg, add("Ring about the van", "Wren"))
    if there == NAME:
        note(store, cfg, add("Order the crates", NAME))
        with store.transaction() as tx:
            from tests.test_name_asks import ME

            tx.create("person", {"full_name": NAME}, ME)
    open_before = len(asked(store))
    apply_as_person(store, cfg, [{"op": "person.add", "full_name": NAME, "not_same_as": on_file(store)}], "Added")
    assert len(asked(store)) == open_before, "a first name says nobody, and nor does a name two people have"


def test_adding_them_from_one_question_answers_the_others_about_them(plain):  # noqa: F811
    """The person's own answer to one question is theirs, and what else waited on the name goes with them on file."""
    ws, cfg, store = plain
    first, _ = note(store, cfg, add("Ring about the van", NAME))
    second, _ = note(store, cfg, add("Post the crate labels", NAME))
    before = {q.id for q in asked(store)}
    question = next(o["question"] for o in outcomes(store, first) if o["question"])
    done = add_new_person(store, cfg, ws, question, NewPersonForm(full_name=NAME))
    assert before and asked(store) == []
    assert [[o["person"] for o in todo(store, made(store, c))["owners"]] for c in (first, second)] == [
        [done.person]
    ] * 2


BUILDER, PAINTER = "Wendel Tavener", "Ysolde Brack"


@pytest.mark.parametrize("order", [(BUILDER, PAINTER), (PAINTER, BUILDER)])
@pytest.mark.parametrize("later", [False, True], ids=["one answer", "a later note"])
def test_two_people_a_to_do_names_who_are_added_together_are_both_put_on_it(plain, order, later):  # noqa: F811
    _, cfg, store = plain
    both = add(f"{BUILDER} will carry the crates for {PAINTER}", BUILDER, promised_to=[PAINTER])
    owed = add(f"{BUILDER} and {PAINTER} will paint the crates", BUILDER, PAINTER)
    people = [new_person(n) for n in order]
    first, _ = note(store, cfg, both, owed, *([] if later else people))
    if later:
        before = [todo(store, made(store, first, i)) for i in (0, 1)]
        added, _ = note(store, cfg, *people)
    ids = [on_file(store, n)[0] for n in (BUILDER, PAINTER)]
    carried, painted = (todo(store, made(store, first, i)) for i in (0, 1))
    assert ([o["person"] for o in carried["owners"]], carried["promised_to"]) == (ids[:1], ids[1:])
    assert sorted(o["person"] for o in painted["owners"]) == sorted(ids) and asked(store) == []
    if later:
        assert undo(store, added).skipped == [] and len(asked(store)) >= 1
        assert [todo(store, made(store, first, i)) for i in (0, 1)] == before


def test_a_name_on_file_by_another_way_is_put_on_a_to_do_when_the_last_name_on_it_is_settled(plain):  # noqa: F811
    _, cfg, store = plain
    first, _ = note(store, cfg, add(f"{BUILDER} will carry the crates for {PAINTER}", BUILDER, promised_to=[PAINTER]))
    note(store, cfg, new_person(PAINTER))  # the question is still who the builder is
    assert not todo(store, made(store, first)).get("promised_to") and len(asked(store)) == 1
    note(store, cfg, new_person(BUILDER))
    carried = todo(store, made(store, first))
    assert carried["promised_to"] == on_file(store, PAINTER) and asked(store) == []
    assert [o["person"] for o in carried["owners"]] == on_file(store, BUILDER)


def test_somebody_taken_off_a_to_do_is_not_put_back_when_another_name_on_it_is_settled(plain):  # noqa: F811
    _, cfg, store = plain
    apply_as_person(store, cfg, [new_person(BUILDER)], "Added")
    said = f"Paint the crates for {BUILDER} and {PAINTER}"
    me = People(store, cfg).name(People(store, cfg).pm)
    first, _ = note(store, cfg, add(said, me, promised_to=[BUILDER, PAINTER]))
    action = made(store, first)
    assert todo(store, action)["promised_to"] == on_file(store, BUILDER)
    fields = {"op": "record.edit", "record": {"kind": "action", "id": action}, "fields": {"promised_to": []}}
    apply_as_person(store, cfg, [{**fields, "read_version": store.read().get("action", action).version}], "Taken off")
    note(store, cfg, new_person(PAINTER))
    assert todo(store, action)["promised_to"] == on_file(store, PAINTER)
