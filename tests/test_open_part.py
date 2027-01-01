"""A to-do with a part nobody could place is made at once with that part open, and one question asks for it (design
6.7, "Act, or ask one thing"; S-1975). Who does what, read from a message, is asked only when a to-do has nobody to do
it (S-1996). Names come from the fixtures; the messages are made up."""

from __future__ import annotations

import contextlib
from datetime import UTC, date, datetime

import pytest

from engine import held_lapse, proposals, record_page, today_queue
from engine.applier import apply_as_person, pick_owner, release, undo
from engine.contact_tally import Contact
from engine.names import People
from engine.open_items import open_actions
from engine.storage import Store, StoreError
from engine.unfiled import unfiled
from engine.workspace import init_workspace
from tests.conftest import DEMO_B
from tests.test_knowledge_records import _TEST, apply, source

NAME = "Wren Harrow"
TODAY = date(2026, 10, 9)


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    yield ws, cfg, store
    store.close()


def outcomes(store, cs_id):
    return store.read().get("changeset", cs_id).data["ops"]


def add(text, *owners, **more):
    return {"op": "action.add", "text": text, "owners": list(owners), "evidence": {"quote": text}, **more}


def read(store, cfg, *ops):
    raw = ". ".join(dict.fromkeys(op["evidence"]["quote"] if "evidence" in op else op["full_name"] for op in ops))
    return apply(store, cfg, list(ops), origin="input", trust="untrusted", source_id=source(store), raw=raw)


def made(store, cs_id, index=0):
    return next(r["id"] for r in outcomes(store, cs_id)[index]["records"] if r["kind"] == "action")


def todo(store, action_id):
    return store.read().get("action", action_id).data


def asked(store):
    """The open questions about who someone is or who owes something, oldest first."""
    found = [q for q in store.read().list("question") if q.data["status"] == "open" and q.data["kind"] == "routing"]
    return [q for q in found if (q.data.get("resolves") or {}).get("kind") in ("held-op", "owner")]


def someone(store, cfg, n=0):
    """A person on file, other than the person, whose name is only theirs."""
    people = People(store, cfg)
    known = [p for p in store.read().list("person") if p.id != people.pm]
    return [p for p in known if people.resolve(p.data["full_name"]).status == "ok"][n]


def lines(ws, store, cfg):
    split = today_queue.queue_split(ws, store, cfg, datetime.now(UTC))
    return [*split.shown, *split.digest]


def on_today(ws, store, cfg, question):
    return [line for line in lines(ws, store, cfg) if line.question == question]


def test_a_to_do_for_a_name_nobody_knows_is_made_at_once_with_one_question_about_the_name(env):
    ws, cfg, store = env
    cs_id, statuses = read(store, cfg, add("Order the lanterns", NAME, due="2026-11-05", due_words="2026-11-05"))
    assert statuses == ["applied"]
    action = made(store, cs_id)
    assert (todo(store, action)["owners"], todo(store, action)["status"]) == ([], "held")
    (question,) = asked(store)
    assert question.data["title"] == f"Who is “{NAME}”?"
    assert [line.kind for line in on_today(ws, store, cfg, question.id)] == ["who_is"]
    who = someone(store, cfg).id
    release(store, cfg, cs_id, 0, person=who)
    assert ([o["person"] for o in todo(store, action)["owners"]], todo(store, action)["status"]) == ([who], "open")
    assert asked(store) == []


def _said_of(store, cfg, action):
    """What the To-dos list and the to-do's own page say of a name in it that the app is asking about."""
    row = next(r for r in open_actions(store, cfg, TODAY) if r.id == action)
    shown = record_page.page(store, "action", action, pm=cfg.workspace.user.person, today=TODAY, cfg=cfg)
    assert shown["asked_who"] == row.asked_who
    return row.asked_who


def test_a_to_do_whose_owner_is_asked_about_says_the_name_and_the_question_until_it_is_answered(env):
    """S-3137: who a to-do waits for stands on its page and its row, with the question that settles it."""
    _, cfg, store = env
    cs_id, _ = read(store, cfg, add("Order the lanterns", NAME), add("Hang the banner", NAME))
    (question,) = asked(store)
    for index in (0, 1):
        said = _said_of(store, cfg, made(store, cs_id, index))
        assert said == {"question": question.id, "name": NAME, "part": "owner", "options": []}
    release(store, cfg, cs_id, 0, person=someone(store, cfg).id)
    assert _said_of(store, cfg, made(store, cs_id)) is None


def test_a_name_that_could_be_people_on_file_offers_each_by_their_name(env):
    _, cfg, store = env
    with store.transaction() as tx:
        both = [tx.create("person", {"full_name": f"Wren {last}"}, _TEST).id for last in ("Harrow", "Example")]
    cs_id, _ = read(store, cfg, add("Order the lanterns", "Wren"))
    said = _said_of(store, cfg, made(store, cs_id))
    assert said["name"] == "Wren"
    assert {(o["id"], o["name"]) for o in said["options"]} == set(
        zip(both, ("Wren Harrow", "Wren Example"), strict=True)
    )


def test_a_to_do_for_somebody_asked_about_says_it_is_for_them(env):
    _, cfg, store = env
    who = People(store, cfg)
    mine = store.read().get("person", who.pm).data["full_name"]
    cs_id, statuses = read(store, cfg, add("Order the lanterns", mine, promised_to=[NAME]))
    assert statuses == ["applied"]
    said = _said_of(store, cfg, made(store, cs_id))
    assert (said["name"], said["part"]) == (NAME, "to")


def test_a_question_that_asks_for_an_open_part_is_never_filing_work_as_well(env):
    _, cfg, store = env
    before = {i.id for i in unfiled(store.read())}
    read(store, cfg, add("Order the lanterns", NAME))
    (question,) = asked(store)
    assert question.data["projects"] == [] and question.id not in {i.id for i in unfiled(store.read())} - before


def test_several_to_dos_for_one_unknown_name_ask_once_and_one_answer_fills_them_all(env):
    _, cfg, store = env
    first, first_statuses = read(store, cfg, add("Order the lanterns", NAME), add("Hang the banner", NAME))
    second, _ = read(store, cfg, add("Book the van", NAME))
    assert first_statuses == ["applied", "applied"]
    assert len(asked(store)) == 2, "one for each message"
    who = someone(store, cfg).id
    release(store, cfg, first, 0, person=who)
    for action in (made(store, first), made(store, first, 1), made(store, second)):
        assert [o["person"] for o in todo(store, action)["owners"]] == [who]
    assert asked(store) == []


def test_a_name_beside_a_known_one_leaves_the_to_do_open_with_the_known_one(env):
    _, cfg, store = env
    known = someone(store, cfg)
    text = f"{known.data['full_name']} and {NAME} order the lanterns"
    owed = add(f"Bring {NAME} the keys", known.data["full_name"], promised_to=[NAME])
    cs_id, statuses = read(store, cfg, add(text, known.data["full_name"], NAME), owed)
    assert statuses == ["applied", "applied"] and len(asked(store)) == 1
    action = made(store, cs_id)
    assert ([o["person"] for o in todo(store, action)["owners"]], todo(store, action)["status"]) == ([known.id], "open")
    other = someone(store, cfg, 1).id
    release(store, cfg, cs_id, 0, person=other)
    assert [o["person"] for o in todo(store, action)["owners"]] == [known.id, other]
    assert todo(store, made(store, cs_id, 1))["promised_to"] == [other]


def test_a_name_that_is_a_business_goes_and_the_to_do_then_asks_who_does_it(env):
    _, cfg, store = env
    cs_id, _ = read(store, cfg, add("Order the lanterns", NAME))
    release(store, cfg, cs_id, 0, business=True)
    (question,) = asked(store)
    assert question.data["resolves"]["kind"] == "owner"
    who = someone(store, cfg).id
    pick_owner(store, question.id, who)
    assert [o["person"] for o in todo(store, made(store, cs_id))["owners"]] == [who]


def test_the_question_goes_when_the_person_gives_the_owner_themselves_ends_the_to_do_or_takes_it_back(env):
    ws, cfg, store = env
    known = someone(store, cfg)
    cs_id, _ = read(store, cfg, add("Order the lanterns", NAME))
    apply_as_person(
        store, cfg, [{"op": "action.owners", "id": made(store, cs_id), "owners": [known.data["full_name"]]}], "Owner"
    )
    assert asked(store) == []
    cs_id, _ = read(store, cfg, add("Hang the banner", NAME))
    (question,) = asked(store)
    apply_as_person(store, cfg, [{"op": "action.drop", "id": made(store, cs_id), "reason": "Not needed"}], "Dropped")
    assert on_today(ws, store, cfg, question.id) == []
    cs_id, _ = read(store, cfg, add("Book the van", NAME))
    question = asked(store)[-1]
    assert on_today(ws, store, cfg, question.id)
    undo(store, cs_id)
    assert store.read().get("action", made(store, cs_id)) is None
    assert on_today(ws, store, cfg, question.id) == []


# ---- who does what, read from a message (S-1996) --------------------------------------------------------------


def routing(who, topic="printing"):
    text = f"{who.data['full_name']} looks after {topic}"
    return {"op": "routing.add", "text": text, "topic": topic, "person": who.id, "evidence": {"quote": text}}


def test_a_message_that_says_who_does_what_asks_nothing_and_is_never_used(env):
    ws, cfg, store = env
    before = len(lines(ws, store, cfg))
    who = someone(store, cfg)
    for topic in ("printing", "the catering", "parking"):
        _, statuses = read(store, cfg, routing(who, topic))
        assert statuses == ["applied"]
    entries = [e for e in store.read().list("routing_entry") if e.data.get("person") == who.id]
    kept = [e for e in entries if e.data.get("discard_reason") == proposals.MENTIONED_REASON]
    assert len(kept) == 3 and all(e.data["status"] == "discarded" and e.data["evidence"]["source"] for e in kept)
    assert len(lines(ws, store, cfg)) == before
    read(store, cfg, routing(who))
    assert len([e for e in store.read().list("routing_entry") if e.data.get("topic") == "printing"]) == 1


def test_a_to_do_with_nobody_to_do_it_asks_one_question_that_offers_who_the_message_named(env):
    ws, cfg, store = env
    who = someone(store, cfg)
    read(store, cfg, routing(who))
    cs_id, statuses = read(store, cfg, add("Do the printing for the fair"))
    assert statuses == ["applied"]
    (question,) = asked(store)
    (line,) = on_today(ws, store, cfg, question.id)
    assert line.kind == "owner" and line.suggestion["person"] == who.id
    assert line.suggestion["why"] == f"{who.data['full_name']} looks after printing"


# ---- people a message names -----------------------------------------------------------------------------------


def dealt_with(monkeypatch, *contacts):
    monkeypatch.setattr("engine.contact_tally.tally", lambda store, cfg: list(contacts))


def contact(name, address, *, to_them, side=()):
    return Contact(address, name, name, 3, to_them, None, None, side)


def new_person(name=NAME):
    return {"op": "person.add", "full_name": name, "role": "Florist"}


def on_file(store, name=NAME):
    return [p for p in store.read().list("person") if p.data["full_name"] == name]


def test_someone_the_person_writes_with_is_added_with_their_address_and_undo_takes_them_off(env, monkeypatch):
    _, cfg, store = env
    dealt_with(monkeypatch, contact(NAME, "wren@example.com", to_them=2))
    cs_id, statuses = read(store, cfg, new_person(), add("Order the lanterns", NAME))
    assert statuses == ["applied", "applied"] and asked(store) == []
    (person,) = on_file(store)
    assert [v for vs in person.data["how_to_reach"].values() for v in vs] == ["wren@example.com"]
    assert person.data["name_verified"] is False
    assert [o["person"] for o in todo(store, made(store, cs_id, 1))["owners"]] == [person.id]
    undo(store, cs_id)
    assert on_file(store) == []


@pytest.mark.parametrize("wrote", [0, 2])
def test_someone_the_person_never_wrote_to_is_not_added_and_not_asked_about(env, monkeypatch, wrote):
    """Two addresses under one name are nobody in particular either."""
    ws, cfg, store = env
    two = [contact(NAME, "wren@example.com", to_them=wrote), contact(NAME, "wren@elsewhere.example", to_them=0)]
    dealt_with(monkeypatch, *(two if wrote else two[:1]))
    before = {line.key for line in lines(ws, store, cfg)}
    cs_id, statuses = read(store, cfg, new_person())
    assert statuses == ["undone"] and on_file(store) == []
    assert outcomes(store, cs_id)[0]["reason"] == held_lapse.NOT_WRITTEN
    assert {line.key for line in lines(ws, store, cfg)} == before


def test_a_to_do_for_someone_not_added_is_made_and_asks_who_they_are(env):
    _, cfg, store = env
    cs_id, statuses = read(store, cfg, new_person(), add("Order the lanterns", "$new:0"))
    assert statuses == ["undone", "applied"]
    (question,) = asked(store)
    assert question.data["resolves"]["name"] == NAME
    who = someone(store, cfg).id
    release(store, cfg, cs_id, 1, person=who)
    assert [o["person"] for o in todo(store, made(store, cs_id, 1))["owners"]] == [who]


def test_a_way_to_reach_someone_that_is_already_kept_asks_nothing_and_another_one_asks(env):
    """A mail that repeats the number the person has for someone changes nothing, so there is nothing to ask."""
    ws, cfg, store = env
    person = someone(store, cfg)

    def number(value):
        said = f"{person.data['full_name']} is on {value}"
        op = {"op": "person.contact", "person": person.id, "kind": "phone", "value": value, "evidence": {"quote": said}}
        return read(store, cfg, op)[1][0]

    apply_as_person(
        store, cfg, [{"op": "person.contact", "person": person.id, "kind": "phone", "value": "555 0141"}], ""
    )
    kept, before = store.read().get("person", person.id).data["how_to_reach"], {i.key for i in lines(ws, store, cfg)}
    assert number("555 0141") == "applied"
    assert store.read().get("person", person.id).data["how_to_reach"] == kept
    assert {i.key for i in lines(ws, store, cfg)} == before
    assert number("555 0142") == "held"
    assert store.read().get("person", person.id).data["how_to_reach"] == kept


# ---- what the person changed on it since stays as they left it (S-2849) ----------------------------------------


SECOND = "Ona Fell"


def two_new(store, cfg, one=NAME, other=SECOND):
    """A to-do for two names nobody knows, the first of whom has been said to be somebody on file."""
    cs_id, _ = read(store, cfg, add(f"{one} and {other} order the lanterns", one, other))
    release(store, cfg, cs_id, 0, person=someone(store, cfg).id)
    return cs_id, made(store, cs_id)


def owners(store, action):
    return [o["person"] for o in todo(store, action)["owners"]]


def give(store, cfg, action, *people):
    version = store.read().get("action", action).version
    fields = {"owners": [{"person": p} for p in people]}
    edit = {"op": "record.edit", "record": {"kind": "action", "id": action}, "fields": fields, "read_version": version}
    apply_as_person(store, cfg, [edit], "Owner")


def answer_second(store, cfg, cs_id):
    second = someone(store, cfg, 1).id
    release(store, cfg, cs_id, 0, person=second)
    return second


def test_somebody_the_person_took_off_is_not_put_back_when_the_other_name_is_answered(env):
    _, cfg, store = env
    cs_id, action = two_new(store, cfg)
    third = someone(store, cfg, 2).id
    give(store, cfg, action, someone(store, cfg).id, third)
    give(store, cfg, action, third)
    with contextlib.suppress(StoreError):
        answer_second(store, cfg, cs_id)
    assert owners(store, action) == [third]


def test_a_to_do_the_person_gave_to_one_person_alone_stays_theirs(env):
    _, cfg, store = env
    cs_id, action = two_new(store, cfg)
    third = someone(store, cfg, 2).id
    give(store, cfg, action, third)
    with contextlib.suppress(StoreError):
        answer_second(store, cfg, cs_id)
    assert owners(store, action) == [third]


def test_a_name_the_person_never_touched_is_still_filled_in(env):
    _, cfg, store = env
    first = someone(store, cfg).id
    cs_id, action = two_new(store, cfg)
    third = someone(store, cfg, 2).id
    give(store, cfg, action, first, third)
    second = answer_second(store, cfg, cs_id)
    assert owners(store, action) == [first, third, second]


def test_the_same_holds_when_the_other_is_added_to_people(env):
    _, cfg, store = env
    _, action = two_new(store, cfg)
    apply_as_person(store, cfg, [{"op": "person.add", "full_name": SECOND}], "Added")
    first, (second,) = someone(store, cfg).id, on_file(store, SECOND)
    assert owners(store, action) == [first, second.id], "untouched, so it is filled in as before"
    _, action = two_new(store, cfg, "Lise Marrow", "Tobin Ashe")
    third = someone(store, cfg, 2).id
    give(store, cfg, action, third)
    apply_as_person(store, cfg, [{"op": "person.add", "full_name": "Tobin Ashe"}], "Added")
    assert owners(store, action) == [third]
