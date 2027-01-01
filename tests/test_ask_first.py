"""Ask first (S-1278, design 6.7): when the assistant is not sure where something belongs, the to-do is made at once
with that part open, and the person is asked whom it is from and which side they are on; the answers file it, and what
that person sends next is filed with no question. Names and ids come from the fixtures of `tests/test_sides.py`."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
import yaml
from fastapi.testclient import TestClient

from api.app import create_app
from engine import filed_rows, filing, held_ask, notifications, people_to_add, side_needed, sides, suggestions, whose
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.applier import apply_as_person, release, undo
from engine.config.schema import WatchSource
from engine.dispatcher import process
from engine.intake import hand_in
from engine.names import People
from engine.people_forget import forget_person
from engine.storage import StoreError, WriteContext
from engine.today_queue import queue
from engine.unfiled import unfiled
from tests import test_sides as shared
from tests.test_knowledge_records import apply, source
from tests.test_sides import BOTH_PERSON, BUSINESS_ID, NO_SIDE_PERSON, NOW, PERSONAL_ID, WEEK_PERSON

base, env = shared.base, shared.env

NEW = ("Wren Aldous", "wren.aldous@quarryfold.example.com")
WATCH = WriteContext(actor="watcher", trust="untrusted", op="test.mail")


def mail(subject: str, sender: str | None = f"{NEW[0]} <{NEW[1]}>", said: str = "Please send the form back.") -> str:
    head = f"From: {sender}\nTo: {WEEK_PERSON['address']}\nSubject: {subject}\n\n" if sender else ""
    return f"{head}{subject}\n{said}"


def read(env, *texts: str, project: str | None = None, more: dict | None = None):
    """Hand each text in; the stub answers with one to-do that leaves the project empty, as a model does when it can't
    tell. Returns the to-dos made, in order."""
    ws, cfg, store = env
    router = Router(cfg, store, env={})
    made = []
    for text in texts:
        words = text.splitlines()
        subject = next((line[9:] for line in words if line.startswith("Subject: ")), words[0])
        op = {
            "op": "action.add",
            "text": f"Send the form for {subject}",
            "owners": [WEEK_PERSON["name"]],
            "evidence": {"quote": words[-1]},
            **({"project": project} if project else {}),
            **(more or {}),
        }
        set_responder(lambda task, op=op: json.dumps({"ops": [op]}))
        before = {a.id for a in store.read().list("action")}
        process(ws, store, cfg, router, hand_in(ws, store, pasted=text, now=NOW, cfg=cfg).request, now=NOW)
        made += [a.id for a in store.read().list("action") if a.id not in before]
    return made


def of(env, item: str) -> dict:
    return env[2].read().get("action", item).data


def names(env) -> list[str]:
    return [p.data["full_name"] for p in env[2].read().list("person")]


def one(env, about: str) -> whose.Ask:
    (ask,) = whose.asks(env[2], env[1])
    assert ask.about == about
    return ask


# ---- the person's own words, played --------------------------------------------------------------------------------


def test_which_side_someone_new_is_on_is_the_one_question_then_it_knows_where_things_go(env):
    """ "i would hope the first question would be who was this from and which side are they on, and they it would know
    after that where it goes without asking specifically"."""
    ws, cfg, store = env
    (first,) = read(env, mail("The spring booking"))
    # The to-do is there at once, with the doubtful part open and nothing guessed.
    assert of(env, first)["status"] == "open" and of(env, first)["project"] is None
    assert of(env, first).get("filed_by") is None
    ask = one(env, "new")
    assert (ask.name, ask.address) == NEW and [i.id for i in ask.items] == [first]
    assert [line.key for line in queue(ws, store, cfg, NOW) if line.kind in ("whose", "unfiled")] == [
        f"whose:{ask.key}"
    ]
    assert NEW[0] not in names(env)  # the message says who it is, and still nobody is added until they answer

    done = whose.answer(store, cfg, ask.key, on=[BUSINESS_ID], now=NOW)
    assert of(env, first)["project"] == BUSINESS_ID and done.filed == 1
    assert whose.asks(store, cfg) == []

    # A second message from them, about something else, is filed with no question.
    (second,) = read(env, mail("Parking for the visit"))
    assert of(env, second)["project"] == BUSINESS_ID
    assert of(env, second)["filed_by"] == {
        "by": "people",
        "word": None,
        "person": done.person,
        "project": BUSINESS_ID,
        "unsure": False,
        "suggested": None,
    }
    assert whose.asks(store, cfg) == [] and unfiled(store.read()) == []

    # The answer is one record: them, their address and their side.
    view = store.read()
    (them,) = [p for p in view.list("person") if p.data["full_name"] == NEW[0]]
    assert them.data["how_to_reach"]["email"] == [NEW[1]]
    assert sides.person_sides(view, cfg, them.data) == [BUSINESS_ID]


def test_each_answer_is_one_step_with_undo(env):
    _, cfg, store = env
    (item,) = read(env, mail("The spring booking"))
    known = whose.answer(store, cfg, one(env, "new").key, on=[BUSINESS_ID], now=NOW)
    assert of(env, item)["project"] == BUSINESS_ID and NEW[0] in names(env)
    undo(store, known.changeset)
    assert of(env, item)["project"] is None and of(env, item).get("filed_by") is None
    assert not [p for p in store.read().list("person") if p.data["full_name"] == NEW[0]]
    assert one(env, "new").address == NEW[1]  # and it is asked again, on one line
    assert [x.kind for x in queue(env[0], store, cfg, NOW) if x.kind in ("whose", "unfiled")] == ["whose"]


def test_ten_mails_from_one_sender_are_one_question_that_lists_them(env):
    made = read(env, *(mail(f"Room {n}") for n in range(10)))
    assert {i.id for i in one(env, "new").items} == set(made)


@pytest.mark.parametrize(
    "sender",
    ["Wren", "W. Aldous", "Wren A.", "", "Aldous, Wren", "Wren Aldous 24"],
    ids=["first name", "initial", "last initial", "address alone", "turned round", "not a name"],
)
def test_who_it_is_stays_the_first_question_while_the_message_does_not_say(env, sender):
    """Who first, then which side; the second question takes the first one's place on Today."""
    ws, cfg, store = env
    (item,) = read(env, mail("The spring booking", f'"{sender}" <wa@quarryfold.example.com>'))
    ask = one(env, "who")
    with pytest.raises(StoreError):
        whose.answer(store, cfg, ask.key, on=[BUSINESS_ID], now=NOW)
    done = whose.answer(store, cfg, ask.key, name=NEW[0], now=NOW)
    side = one(env, "side")
    assert side.person == done.person and of(env, item)["project"] is None  # still nothing guessed
    (line,) = [line for line in queue(ws, store, cfg, NOW) if line.kind == "whose"]
    assert f"whose:{ask.key}" in line.replaces
    whose.answer(store, cfg, side.key, on=[BUSINESS_ID], now=NOW)
    assert of(env, item)["project"] == BUSINESS_ID


def test_two_names_at_one_address_are_asked_about_as_who_it_is(env):
    """One press must never put another person's mail under the first one's name."""
    read(env, mail("The spring booking"), mail("Parking", f"Tamsin Orrell <{NEW[1]}>"))
    assert len(one(env, "who").items) == 2


def test_a_name_the_later_message_gives_says_who_an_address_is(env):
    read(env, mail("The spring booking", NEW[1]), mail("Parking"))
    ask = one(env, "new")
    assert ask.name == NEW[0] and len(ask.items) == 2


def test_the_persons_own_name_at_an_unknown_address_is_never_added_by_one_press(env):
    read(env, mail("The spring booking", f"{WEEK_PERSON['name']} <someone@quarryfold.example.com>"))
    one(env, "item")


def test_someone_new_can_be_a_business_after_all(env):
    _, cfg, store = env
    (item,) = read(env, mail("The spring booking"))
    before, ask = names(env), one(env, "new")
    done = whose.answer(store, cfg, ask.key, business=True, on=[BUSINESS_ID], now=NOW)
    assert (done.person, done.filed) == (None, 1) and of(env, item)["project"] == BUSINESS_ID
    assert names(env) == before and whose.ruled_side(store.read(), cfg, NEW[1]) == BUSINESS_ID


@pytest.mark.parametrize("where", ["on its own row", "on Today"])
def test_a_side_given_in_one_place_answers_it_in_every_place_and_undo_asks_in_all_again(env, where):
    """S-3214: a to-do's own row and the list on Projects read `/api/unfiled`, Today asks in its line; one answer in any
    of them is the answer in all."""
    ws, cfg, store = env
    (item,) = read(env, mail("The spring booking"))
    client = TestClient(create_app(ws, cfg, "test-token-value"), headers={"Authorization": "Bearer test-token-value"})

    def asked() -> tuple[list[str], list[str]]:
        listed = [i["id"] for i in client.get("/api/unfiled").json()["items"]]
        return listed, [x.key for x in queue(ws, store, cfg, NOW) if x.kind in ("whose", "unfiled")]

    before = asked()
    assert before[0] == [item] and len(before[1]) == 1
    if where == "on Today":
        whose.answer(store, cfg, one(env, "new").key, on=[BUSINESS_ID], now=NOW)
        assert of(env, item)["project"] == BUSINESS_ID and asked() == ([], [])
        return
    body = {"project": BUSINESS_ID, "items": [{"kind": "action", "id": item}]}
    done = client.post("/api/unfiled/file", json=body).json()
    assert of(env, item)["project"] == BUSINESS_ID and asked() == ([], [])
    client.post(f"/api/changesets/{done['changeset']}/undo", json={}).raise_for_status()
    assert asked() == before


@pytest.mark.parametrize("known", [shared.BUSINESS_PEOPLE[0], NO_SIDE_PERSON], ids=["on a side", "on none"])
def test_someone_new_can_be_someone_they_know_whose_record_gets_the_address(env, known):
    _, cfg, store = env
    (item,) = read(env, mail("The spring booking"))
    before = names(env)
    whose.answer(store, cfg, one(env, "new").key, person=known["id"], now=NOW)
    assert names(env) == before
    assert NEW[1] in store.read().get("person", known["id"]).data["how_to_reach"]["email"]
    if known is NO_SIDE_PERSON:
        assert one(env, "side").person == known["id"] and of(env, item)["project"] is None
    else:
        assert whose.asks(store, cfg) == [] and of(env, item)["project"] == BUSINESS_ID


def test_someone_new_on_more_than_one_side_is_added_to_each_and_the_item_is_asked_about(env):
    _, cfg, store = env
    (item,) = read(env, mail("The spring booking"))
    done = whose.answer(store, cfg, one(env, "new").key, on=[PERSONAL_ID, BUSINESS_ID], now=NOW)
    them = store.read().get("person", done.person).data
    assert set(sides.person_sides(store.read(), cfg, them)) == {PERSONAL_ID, BUSINESS_ID}
    assert of(env, item)["project"] is None and one(env, "item").person == done.person


# ---- the person is built up, never copied --------------------------------------------------------------------------


def test_a_second_address_of_someone_on_file_is_asked_once_and_kept_on_their_one_record(env):
    ws, cfg, store = env
    known = shared.BUSINESS_PEOPLE[0]
    name, people = known["full_name"], len(store.read().list("person"))
    other = f"{name} <second.address@elsewhere.example.org>"
    (first,) = read(env, mail("The spring booking", other))
    assert of(env, first)["project"] is None  # their name alone is not proof that it is them
    ask = one(env, "who")
    assert (ask.candidates[0].person, ask.candidates[0].why) == (known["id"], "name")
    done = whose.answer(store, cfg, ask.key, person=known["id"], now=NOW)
    assert done.filed == 1 and of(env, first)["project"] == BUSINESS_ID  # they have a side, so nothing else is asked
    reached = store.read().get("person", known["id"]).data["how_to_reach"]["email"]
    assert reached == [shared.address(known), "second.address@elsewhere.example.org"]
    (third,) = read(env, mail("Parking for the visit", other))
    assert of(env, third)["project"] == BUSINESS_ID and whose.asks(store, cfg) == []
    assert len(store.read().list("person")) == people
    undo(store, done.changeset)  # Undo takes the address off again too
    assert store.read().get("person", known["id"]).data["how_to_reach"]["email"] == [shared.address(known)]


def test_people_who_write_from_the_same_company_are_offered_as_who_it_may_be(env):
    """One of them is on no side, so the company's address says no side by itself and who it is from is asked."""
    _, cfg, store = env
    there = [(COLLEAGUE, "bindery"), (NO_SIDE_PERSON, "archive")]
    for person, local in there:
        reach = {"kind": "email", "value": f"{local}@quarryfold.example.com"}
        on_page(env, {"op": "person.contact", "person": person["id"], **reach})
    (item,) = read(env, mail("The spring booking", "wa@quarryfold.example.com"))
    ask = one(env, "who")
    offered = [(p["id"], p["full_name"], "domain") for p, _ in sorted(there, key=lambda t: t[1])]
    assert [(c.person, c.name, c.why) for c in ask.candidates] == offered
    assert of(env, item)["project"] is None  # offered, never taken
    whose.answer(store, cfg, ask.key, person=COLLEAGUE["id"], now=NOW)
    assert of(env, item)["project"] == BUSINESS_ID


def test_someone_new_is_not_offered_again_in_the_people_to_add(env):
    _, cfg, store = env
    read(env, mail("The spring booking"))
    # The same run also held an add of them: a name only outside content gives waits in the list of people to add.
    (change,) = store.read().list("changeset")
    held = {"op": {"op": "person.add", "full_name": NEW[0]}, "status": "held", "index": 1, "records": []}
    with store.transaction() as tx:
        tx.update("changeset", change.id, {"ops": [*change.data["ops"], held]}, WATCH, read_version=change.version)
    assert NEW[0] in [r.name for r in people_to_add.rows(store, cfg)]
    whose.answer(store, cfg, one(env, "new").key, name=NEW[0], on=[PERSONAL_ID], now=NOW)
    assert NEW[0] not in [r.name for r in people_to_add.rows(store, cfg)]
    assert len([p for p in store.read().list("person") if p.data["full_name"] == NEW[0]]) == 1


def test_mail_from_someone_on_file_never_asks_who(env):
    sender = shared.address(NO_SIDE_PERSON)
    read(env, mail("The spring booking", f"{NO_SIDE_PERSON['full_name']} <{sender}>"))
    assert one(env, "side").person == NO_SIDE_PERSON["id"]


def test_a_hand_in_that_names_nobody_keeps_whom_the_person_said(env):
    _, cfg, store = env
    (item,) = read(env, mail("The spring booking", None))
    ask = one(env, "who")
    assert (ask.name, ask.address) == ("", "")
    whose.answer(store, cfg, ask.key, person=shared.BUSINESS_PEOPLE[0]["id"], now=NOW)
    assert of(env, item)["project"] == BUSINESS_ID
    source = store.read().get("source", of(env, item)["source"])
    assert source.data["from_person"] == shared.BUSINESS_PEOPLE[0]["id"]


@pytest.mark.parametrize("sender", ["named", "nobody"])
def test_forgetting_someone_takes_whom_a_message_was_from_with_them(env, sender):
    ws, cfg, store = env
    (item,) = read(env, mail("The spring booking", None if sender == "nobody" else f"{NEW[0]} <{NEW[1]}>"))
    key = one(env, "who" if sender == "nobody" else "new").key
    who = whose.answer(store, cfg, key, name=NEW[0], on=[BUSINESS_ID], now=NOW).person
    source_id = of(env, item)["source"]
    kept = store.read().get("source", source_id).data
    assert (kept.get("from_person") == who) if sender == "nobody" else (NEW[1] in kept["sender"])
    version = store.read().get("person", who).version
    forget_person(ws, store, cfg, who, read_version=version, summary="Forgot them")
    left = store.read().get("source", source_id, include_deleted=True)
    assert left is None or not (left.data.get("from_person") or left.data.get("sender"))


# ---- the item itself, last -----------------------------------------------------------------------------------------


def test_only_someone_on_several_sides_is_asked_about_item_by_item(env):
    _, cfg, store = env
    sender = f"{BOTH_PERSON['full_name']} <{shared.address(BOTH_PERSON)}>"
    first, second = read(env, mail("The spring booking", sender), mail("Parking for the visit", sender))
    asked = whose.asks(store, cfg)
    assert [a.about for a in asked] == ["item", "item"]
    whose.answer(store, cfg, asked[0].key, on=[PERSONAL_ID], now=NOW)
    assert (of(env, first)["project"], of(env, second)["project"]) == (PERSONAL_ID, None)
    both = store.read().get("person", BOTH_PERSON["id"]).data
    assert set(sides.person_sides(store.read(), cfg, both)) == {PERSONAL_ID, BUSINESS_ID}  # nothing was learned


def test_a_machine_is_asked_about_once_by_its_address_and_never_as_a_person(env):
    _, cfg, store = env
    sender = "Harbor Notices <no-reply@harbor.example.com>"
    (first,) = read(env, mail("The spring booking", sender))
    ask = one(env, "sender")
    people = len(store.read().list("person"))
    whose.answer(store, cfg, ask.key, on=[BUSINESS_ID], now=NOW)
    (second,) = read(env, mail("Parking for the visit", sender))
    assert [of(env, i)["project"] for i in (first, second)] == [BUSINESS_ID, BUSINESS_ID]
    assert whose.asks(store, cfg) == [] and len(store.read().list("person")) == people


def test_the_rest_of_a_conversation_goes_where_it_already_is_with_no_question(env):
    _, cfg, store = env
    sender = f"{BOTH_PERSON['full_name']} <{shared.address(BOTH_PERSON)}>"  # on both sides, so they can't tell

    def came(key: str, message: str, before: list[str]) -> str:
        with store.transaction() as tx:
            found = {"message_id": message, "references": before, "sender": sender}
            snap = {"source": "mail", "key": key, "title": key, "seen_at": NOW.isoformat(), "content_hash": "0" * 64}
            tx.create("snapshot", {**snap, "message": found}, WATCH)
        return source(store, watched={"source": "mail", "key": key, "change": "new"})

    first, reply, other = came("1", "<a@x>", []), came("2", "<b@x>", ["<a@x>"]), came("3", "<c@x>", [])
    with store.transaction() as tx:
        owner = {"person": People(store, cfg).pm}
        data = {"text": "Send the form", "owners": [owner], "status": "open", "source": first, "project": BUSINESS_ID}
        reason = {"by": "given", "project": BUSINESS_ID}
        ctx = WriteContext(actor="assistant", trust="untrusted", op="action.add")
        tx.create("action", {**data, "filed_by": reason}, ctx)
    view = store.read()
    assert [whose.conversation_side(view, cfg, s) for s in (reply, other)] == [BUSINESS_ID, None]
    (got,) = sides.file_by_people(
        [shared.new_op(text="Call about it")],
        view,
        cfg,
        People(store, cfg),
        BOTH_PERSON["id"],
        thread=lambda: whose.conversation_side(view, cfg, reply),
    )
    assert (got.project, got.filed_by.by) == (BUSINESS_ID, "thread")


# ---- what never teaches or crosses ---------------------------------------------------------------------------------


def forge(store, item: str) -> None:
    """Mark the message a to-do came from as one the receiving mail service found forged."""
    with store.transaction() as tx:
        source = tx.get("source", tx.get("action", item).data["source"])
        watched = {"source": "mail", "key": source.id, "change": "new", "sender_verified": False}
        tx.update("source", source.id, {"watched": watched}, WATCH, read_version=source.version)


def test_an_answer_about_a_forged_message_teaches_nothing_about_whom_it_claims_to_be(env):
    _, cfg, store = env
    known = NO_SIDE_PERSON
    (item,) = read(env, mail("The spring booking", f"{known['full_name']} <{shared.address(known)}>"))
    forge(store, item)
    before = store.read().get("person", known["id"]).data
    ask = one(env, "item")
    assert ask.forged and ask.person is None
    with pytest.raises(StoreError):
        whose.answer(store, cfg, ask.key, business=True, on=[BUSINESS_ID], now=NOW)
    whose.answer(store, cfg, ask.key, on=[BUSINESS_ID], now=NOW)
    assert of(env, item)["project"] == BUSINESS_ID
    assert store.read().get("person", known["id"]).data == before
    assert not [r for r in store.read().list("rule") if shared.address(known) in str(r.data.get("text"))]


def test_a_forged_sender_never_files_anything(env):
    _, cfg, store = env
    known = shared.BUSINESS_PEOPLE[0]
    (got,) = sides.file_by_people(
        [shared.new_op(text="Call about it")], store.read(), cfg, People(store, cfg), known["id"], forged=True
    )
    assert got.project is None


def test_what_is_kept_about_one_sender_reaches_no_other(env):
    _, cfg, store = env
    read(env, mail("The spring booking"))
    whose.answer(store, cfg, one(env, "new").key, name=NEW[0], on=[BUSINESS_ID], now=NOW)
    (item,) = read(env, mail("Parking", "Tamsin Orrell <tamsin@quarryfold.example.com>"))
    assert of(env, item)["project"] is None and one(env, "new").address == "tamsin@quarryfold.example.com"


def test_an_item_whose_people_are_on_another_side_is_not_filed_by_the_answer(env):
    _, cfg, store = env
    owner = shared.PERSONAL_PEOPLE[0]["full_name"]
    (plain,) = read(env, mail("The spring booking"))
    (named,) = read(env, mail("Parking", said=f"{owner} has the form."), more={"owners": [owner]})
    assert of(env, named)["project"] == PERSONAL_ID  # who it is for says it, so nothing is asked about it
    whose.answer(store, cfg, one(env, "new").key, name=NEW[0], on=[BUSINESS_ID], now=NOW)
    assert (of(env, plain)["project"], of(env, named)["project"]) == (BUSINESS_ID, PERSONAL_ID)


# ---- "That's wrong" ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("sender", ["person", "machine"])
def test_thats_wrong_takes_it_back_corrects_the_fact_and_asks_again(env, sender):
    _, cfg, store = env
    entry = f"{NEW[0]} <{NEW[1]}>" if sender == "person" else "Harbor Notices <no-reply@harbor.example.com>"
    (first,) = read(env, mail("The spring booking", entry))
    (ask,) = whose.asks(store, cfg)
    whose.answer(store, cfg, ask.key, on=[BUSINESS_ID], now=NOW, **({"name": NEW[0]} if sender == "person" else {}))
    (second,) = read(env, mail("Parking for the visit", entry))
    # It shows in Handled for you, with whose side filed it.
    row = next(r for r in filed_rows.rows(store, cfg, NOW) if r.id == second)
    assert (row.how, row.by, row.again) == ("known", "people" if sender == "person" else "sender", True)
    assert row.word == (NEW[0] if sender == "person" else "no-reply@harbor.example.com")
    change = whose.ask_again(store, cfg, "action", second, now=NOW)
    assert [of(env, i)["project"] for i in (first, second)] == [None, None]
    (again,) = whose.asks(store, cfg)
    # The same question as before, about the same sender, now with both.
    assert (again.about, again.key) == (ask.about, ask.key) and len(again.items) == 2
    ask = again
    assert [x.kind for x in queue(env[0], store, cfg, NOW) if x.kind in ("whose", "unfiled")] == ["whose"]
    whose.answer(store, cfg, ask.key, on=[PERSONAL_ID], now=NOW)
    (third,) = read(env, mail("Lunch", entry))
    assert of(env, third)["project"] == PERSONAL_ID
    assert change


COLLEAGUE = shared.BUSINESS_PEOPLE[0]


def of_person(env, person: str) -> dict:
    return env[2].read().get("person", person).data


def on_page(env, *ops: dict, person: str = COLLEAGUE["id"]) -> None:
    """What the person changes on someone's page. An op with only `fields` is an edit of the record as it is now."""
    _, cfg, store = env
    for op in ops:
        if "op" not in op:
            version = store.read().get("person", person).version
            op = {"op": "record.edit", "record": {"kind": "person", "id": person}, "read_version": version, **op}
        apply_as_person(store, cfg, [op], "Their page")


@pytest.fixture
def mistaken(env):
    """A stranger's mail answered as a colleague by mistake. The colleague has a role on their side and mail of their
    own there. Gives the colleague as they were, their own to-do, the stranger's and the question that was answered."""
    _, cfg, store = env
    role = {"roles": [{"name": "Print buyer"}]}
    on_page(env, {"fields": {"sides": [BUSINESS_ID]}})
    on_page(env, {"op": "person.membership", "id": COLLEAGUE["id"], "side": BUSINESS_ID, "fields": role})
    (own,) = read(env, mail("The paper order", f"{COLLEAGUE['full_name']} <{shared.address(COLLEAGUE)}>"))
    assert of(env, own)["project"] == BUSINESS_ID
    before = of_person(env, COLLEAGUE["id"])
    (theirs,) = read(env, mail("The spring booking"))
    ask = one(env, "new")
    done = whose.answer(store, cfg, ask.key, person=COLLEAGUE["id"], now=NOW)
    assert of(env, theirs)["project"] == BUSINESS_ID
    return before, own, theirs, ask, done


def older(env, change: str) -> None:
    """The answer's record as an earlier version kept it: every side the person was on, and nothing of what it added."""
    store = env[2]
    (record,) = [s for s in store.read().list("signal") if s.data.get("changeset") == change]
    note = json.loads(record.data["note"])
    note = {k: note[k] for k in ("kind", "about", "person", "side")} | {"sides": [BUSINESS_ID]}
    with store.transaction() as tx:
        tx.update("signal", record.id, {"note": json.dumps(note)}, WATCH, read_version=record.version)


@pytest.mark.parametrize("kept_by", ["this version", "an earlier version"])
def test_thats_wrong_on_a_strangers_mail_leaves_the_colleague_as_they_were_and_asks_who_again(env, mistaken, kept_by):
    ws, cfg, store = env
    before, own, theirs, ask, done = mistaken
    (later,) = read(env, mail("Parking for the visit"))
    assert of(env, later)["project"] == BUSINESS_ID
    if kept_by == "an earlier version":
        older(env, done.changeset)
    change = whose.ask_again(store, cfg, "action", later, now=NOW)
    # The colleague keeps their side, their role there and their own mail; only the stranger's address is off them.
    now = of_person(env, COLLEAGUE["id"])
    assert now["how_to_reach"] == before["how_to_reach"]
    assert now["memberships"] == before["memberships"] and now["sides"] == before["sides"]
    assert of(env, own)["project"] == BUSINESS_ID and of(env, own)["filed_by"]["person"] == COLLEAGUE["id"]
    # What the stranger sent waits again, under the question it was answered from.
    again = one(env, "new")
    assert (again.key, again.name, again.address) == (ask.key, *NEW) and {i.id for i in again.items} == {theirs, later}
    assert [x.key for x in queue(ws, store, cfg, NOW) if x.kind == "whose"] == [f"whose:{ask.key}"]
    # Undo puts all of it back, and the answer can be taken back again.
    assert not undo(store, change).skipped
    assert NEW[1] in of_person(env, COLLEAGUE["id"])["how_to_reach"]["email"] and whose.asks(store, cfg) == []
    assert [of(env, i)["project"] for i in (theirs, later)] == [BUSINESS_ID, BUSINESS_ID]
    whose.ask_again(store, cfg, "action", theirs, now=NOW)
    assert of_person(env, COLLEAGUE["id"])["how_to_reach"] == before["how_to_reach"]


def test_the_answers_record_says_what_it_was_about_and_what_it_added(env, mistaken):
    _, cfg, store = env

    def kept(change: str) -> dict:
        (note,) = [json.loads(s.data["note"]) for s in store.read().list("signal") if s.data["changeset"] == change]
        return {k: note[k] for k in ("said", "address", "sides")}

    assert kept(mistaken[-1].changeset) == {"said": "who", "address": NEW[1], "sides": []}
    read(env, mail("Lunch", f"{NO_SIDE_PERSON['full_name']} <{shared.address(NO_SIDE_PERSON)}>"))
    side = whose.answer(store, cfg, one(env, "side").key, on=[PERSONAL_ID], now=NOW)
    assert kept(side.changeset) == {"said": "side", "address": "", "sides": [PERSONAL_ID]}
    read(env, mail("Tea", "Tamsin Orrell <tamsin@quarryfold.example.com>"))
    both = whose.answer(store, cfg, one(env, "new").key, on=[PERSONAL_ID, BUSINESS_ID], now=NOW)
    said = {"said": "both", "address": "tamsin@quarryfold.example.com", "sides": [PERSONAL_ID, BUSINESS_ID]}
    assert kept(both.changeset) == said


def test_a_colleagues_own_mail_is_no_answer_to_take_back(env, mistaken):
    _, cfg, store = env
    _, own, theirs, _, _ = mistaken
    rows = {r.id: r.again for r in filed_rows.rows(store, cfg, NOW)}
    assert rows == {own: False, theirs: True}
    with pytest.raises(StoreError):
        whose.ask_again(store, cfg, "action", own, now=NOW)
    assert of(env, own)["project"] == BUSINESS_ID


def test_what_the_person_changed_since_the_answer_stays(env, mistaken):
    _, cfg, store = env
    _, own, theirs, _, _ = mistaken
    (moved,) = read(env, mail("Parking for the visit"))
    on_page(
        env, {"fields": {"relation": "my printer"}}, {"op": "person.join", "id": COLLEAGUE["id"], "side": PERSONAL_ID}
    )
    edit = {"op": "record.edit", "record": {"kind": "action", "id": moved}, "fields": {"project": PERSONAL_ID}}
    apply_as_person(store, cfg, [{**edit, "read_version": store.read().get("action", moved).version}], "Moved")
    whose.ask_again(store, cfg, "action", theirs, now=NOW)
    now = of_person(env, COLLEAGUE["id"])
    assert now["relation"] == "my printer" and set(now["sides"]) == {BUSINESS_ID, PERSONAL_ID}
    assert now["how_to_reach"]["email"] == [shared.address(COLLEAGUE)]
    assert [of(env, i)["project"] for i in (own, moved, theirs)] == [BUSINESS_ID, PERSONAL_ID, None]


def test_an_address_the_person_put_on_someone_themselves_is_not_the_answers_to_take(env, mistaken):
    """They took the address off and wrote it back on the page: it is their own word now."""
    _, cfg, store = env
    theirs = mistaken[2]
    reach = of_person(env, COLLEAGUE["id"])["how_to_reach"]
    on_page(env, {"fields": {"how_to_reach": mistaken[0]["how_to_reach"]}}, {"fields": {"how_to_reach": reach}})
    assert not whose.can_ask_again(store.read(), cfg, of(env, theirs))


def test_thats_wrong_removes_someone_only_that_answer_made_and_undo_brings_them_back(env):
    _, cfg, store = env
    (item,) = read(env, mail("The spring booking"))
    key = one(env, "new").key
    done = whose.answer(store, cfg, key, on=[BUSINESS_ID], now=NOW)
    change = whose.ask_again(store, cfg, "action", item, now=NOW)
    assert NEW[0] not in names(env) and one(env, "new").key == key
    assert not undo(store, change).skipped
    them = of_person(env, done.person)
    assert (them["full_name"], them["how_to_reach"]["email"], them["sides"]) == (NEW[0], [NEW[1]], [BUSINESS_ID])
    assert of(env, item)["project"] == BUSINESS_ID and whose.asks(store, cfg) == []


@pytest.mark.parametrize("since", ["used", "edited", "given a role"])
def test_someone_an_answer_made_stays_when_something_else_uses_them_or_the_person_changed_them(env, since):
    _, cfg, store = env
    (item,) = read(env, mail("The spring booking"))
    who = whose.answer(store, cfg, one(env, "new").key, on=[BUSINESS_ID], now=NOW).person
    if since == "used":
        ctx = WriteContext(actor="pm", trust="trusted", op="action.add")
        with store.transaction() as tx:
            tx.create("action", {"text": "Call back", "owners": [{"person": who}], "status": "open"}, ctx)
    elif since == "edited":
        on_page(env, {"fields": {"relation": "my neighbor"}}, person=who)
    else:
        role = {"roles": [{"name": "Binder"}]}
        on_page(env, {"op": "person.membership", "id": who, "side": BUSINESS_ID, "fields": role}, person=who)
    whose.ask_again(store, cfg, "action", item, now=NOW)
    them = of_person(env, who)
    assert not (them.get("how_to_reach") or {}).get("email") and of(env, item)["project"] is None
    assert them["sides"] == ([BUSINESS_ID] if since == "given a role" else [])
    assert one(env, "who").address == NEW[1]  # they are on file by name now, so it asks whether it is them


def test_thats_wrong_on_a_side_takes_back_only_the_side(env):
    """Who they are was known before; only which side they are on was the answer."""
    _, cfg, store = env
    sender = f"{NO_SIDE_PERSON['full_name']} <{shared.address(NO_SIDE_PERSON)}>"
    (item,) = read(env, mail("The spring booking", sender))
    before = of_person(env, NO_SIDE_PERSON["id"])
    ask = one(env, "side")
    whose.answer(store, cfg, ask.key, on=[BUSINESS_ID], now=NOW)
    whose.ask_again(store, cfg, "action", item, now=NOW)
    now = of_person(env, NO_SIDE_PERSON["id"])
    assert now["how_to_reach"] == before["how_to_reach"] and not now["sides"]
    assert one(env, "side").key == ask.key


def wrong_pick_then_their_side(env) -> tuple[dict, str, whose.Ask]:
    """A stranger's mail answered as someone on file with no side, and then the question about that person's side
    answered too. Gives that person as they were, the stranger's to-do and the question about who it is from."""
    _, cfg, store = env
    before = of_person(env, NO_SIDE_PERSON["id"])
    (theirs,) = read(env, mail("The spring booking"))
    who = one(env, "new")
    whose.answer(store, cfg, who.key, person=NO_SIDE_PERSON["id"], now=NOW)
    assert of(env, theirs)["project"] is None, "nothing is filed while their side is open"
    whose.answer(store, cfg, one(env, "side").key, on=[BUSINESS_ID], now=NOW)
    assert of(env, theirs)["project"] == BUSINESS_ID
    return before, theirs, who


def test_thats_wrong_after_a_wrong_pick_and_that_persons_side_takes_back_both_and_asks_who_again(env):
    _, cfg, store = env
    before, theirs, who = wrong_pick_then_their_side(env)
    change = whose.ask_again(store, cfg, "action", theirs, now=NOW)
    now = of_person(env, NO_SIDE_PERSON["id"])
    assert now["how_to_reach"] == before["how_to_reach"], "the stranger's address never stays on them"
    assert not now["sides"] and of(env, theirs)["project"] is None
    again = one(env, "new")
    assert (again.key, again.address) == (who.key, NEW[1]) and [i.id for i in again.items] == [theirs]
    # One Undo puts both answers back, and both can be taken back again.
    assert not undo(store, change).skipped
    back = of_person(env, NO_SIDE_PERSON["id"])
    assert NEW[1] in back["how_to_reach"]["email"] and back["sides"] == [BUSINESS_ID]
    assert of(env, theirs)["project"] == BUSINESS_ID and whose.asks(store, cfg) == []
    whose.ask_again(store, cfg, "action", theirs, now=NOW)
    assert of_person(env, NO_SIDE_PERSON["id"])["how_to_reach"] == before["how_to_reach"]


def test_thats_wrong_on_their_own_mail_leaves_who_the_strangers_is_from(env):
    """Their own mail never rested on the wrong pick: only the side is taken back, and it is asked for both."""
    _, cfg, store = env
    _, theirs, _ = wrong_pick_then_their_side(env)
    (own,) = read(env, mail("Lunch", f"{NO_SIDE_PERSON['full_name']} <{shared.address(NO_SIDE_PERSON)}>"))
    assert of(env, own)["project"] == BUSINESS_ID
    whose.ask_again(store, cfg, "action", own, now=NOW)
    now = of_person(env, NO_SIDE_PERSON["id"])
    assert NEW[1] in now["how_to_reach"]["email"] and not now["sides"]
    assert {i.id for i in one(env, "side").items} == {own, theirs}


def test_thats_wrong_on_a_pick_made_after_their_side_was_said_leaves_the_side(env):
    _, cfg, store = env
    own = f"{NO_SIDE_PERSON['full_name']} <{shared.address(NO_SIDE_PERSON)}>"
    (first,) = read(env, mail("Lunch", own))
    whose.answer(store, cfg, one(env, "side").key, on=[BUSINESS_ID], now=NOW)
    (theirs,) = read(env, mail("The spring booking"))
    whose.answer(store, cfg, one(env, "new").key, person=NO_SIDE_PERSON["id"], now=NOW)
    whose.ask_again(store, cfg, "action", theirs, now=NOW)
    now = of_person(env, NO_SIDE_PERSON["id"])
    assert now["sides"] == [BUSINESS_ID] and NEW[1] not in now["how_to_reach"]["email"]
    assert [of(env, i)["project"] for i in (first, theirs)] == [BUSINESS_ID, None]


def test_thats_wrong_takes_away_someone_made_by_one_answer_and_put_on_a_side_by_the_next(env):
    _, cfg, store = env
    (item,) = read(env, mail("The spring booking"))
    who = one(env, "new")
    whose.answer(store, cfg, who.key, name=NEW[0], now=NOW)
    whose.answer(store, cfg, one(env, "side").key, on=[BUSINESS_ID], now=NOW)
    whose.ask_again(store, cfg, "action", item, now=NOW)
    assert NEW[0] not in names(env) and one(env, "new").key == who.key


def test_thats_wrong_about_a_message_that_named_nobody_asks_who_it_is_from_again(env):
    _, cfg, store = env
    (item,) = read(env, mail("The spring booking", None))
    ask, before = one(env, "who"), of_person(env, COLLEAGUE["id"])
    whose.answer(store, cfg, ask.key, person=COLLEAGUE["id"], now=NOW)
    whose.ask_again(store, cfg, "action", item, now=NOW)
    assert not store.read().get("source", of(env, item)["source"]).data.get("from_person")
    assert one(env, "who").key == ask.key and of_person(env, COLLEAGUE["id"]) == before


def test_another_spelling_an_answer_put_on_someone_comes_off_with_it(env):
    _, cfg, store = env
    (item,) = read(env, mail("The spring booking", "Wren A."))
    ask = one(env, "who")
    whose.answer(store, cfg, ask.key, person=COLLEAGUE["id"], now=NOW)
    assert "Wren A." in of_person(env, COLLEAGUE["id"])["aliases"]
    whose.ask_again(store, cfg, "action", item, now=NOW)
    assert "Wren A." not in (of_person(env, COLLEAGUE["id"]).get("aliases") or [])
    assert one(env, "who").key == ask.key


def test_someone_who_waited_on_the_list_of_people_to_add_waits_there_again(env):
    _, cfg, store = env
    (item,) = read(env, mail("The spring booking"))
    offer = {"name": NEW[0], "address": NEW[1], "why": "Writes to you.", "offered_at": NOW.isoformat()}
    with store.transaction() as tx:
        offered = tx.create("person_offer", offer, WATCH).id
    who = whose.answer(store, cfg, one(env, "new").key, on=[BUSINESS_ID], now=NOW).person
    assert store.read().get("person_offer", offered).data["person"] == who
    whose.ask_again(store, cfg, "action", item, now=NOW)
    left = store.read().get("person_offer", offered).data
    assert (left["status"], left.get("person")) == ("offered", None) and NEW[0] not in names(env)


# ---- what becomes known another way, and what an earlier version left ----------------------------------------------


def test_a_side_set_on_their_page_files_what_waited(env):
    _, cfg, store = env
    (item,) = read(env, mail("The spring booking"))
    done = whose.answer(store, cfg, one(env, "new").key, name=NEW[0], now=NOW)
    apply_as_person(store, cfg, [{"op": "person.join", "id": done.person, "side": BUSINESS_ID}], "Their page")
    assert whose.asks(store, cfg) == []
    assert whose.settle(store, cfg) == 1 and of(env, item)["project"] == BUSINESS_ID
    # What the person takes off its project stays off.
    edit = {
        "op": "record.edit",
        "record": {"kind": "action", "id": item},
        "fields": {"project": None},
        "read_version": store.read().get("action", item).version,
    }
    apply_as_person(store, cfg, [edit], "Off it")
    assert whose.settle(store, cfg) == 0 and of(env, item)["project"] is None
    # Nor is it asked about, even once their side is not known any more.
    apply_as_person(store, cfg, [{"op": "person.leave", "id": done.person, "side": BUSINESS_ID}], "Their page")
    assert whose.asks(store, cfg) == []


def test_an_item_an_earlier_version_filed_on_a_guess_stays_and_is_still_offered(env):
    _, cfg, store = env
    with store.transaction() as tx:
        data = {
            "text": "Call about it",
            "owners": [{"person": shared.BUSINESS_PEOPLE[0]["id"]}],
            "status": "open",
            "project": PERSONAL_ID,
        }
        ctx = WriteContext(actor="assistant", trust="untrusted", op="action.add")
        old = tx.create("action", data, ctx).id
    assert [i.id for q in filing.questions(store.read(), cfg, NOW + timedelta(days=1)) for i in q.items] == [old]
    assert whose.asks(store, cfg) == []


def test_what_the_assistant_put_under_personal_itself_is_never_asked_about(env):
    _, cfg, store = env
    (item,) = read(env, mail("The spring booking"), project=PERSONAL_ID)
    assert of(env, item)["filed_by"]["by"] == "given"
    assert filing.questions(store.read(), cfg, NOW + timedelta(days=1)) == [] and whose.asks(store, cfg) == []


# ---- only when it is in doubt --------------------------------------------------------------------------------------


def test_with_one_side_nothing_is_ever_asked(env):
    ws, _, store = env
    cfg = shared.without(ws, "business")
    read((ws, cfg, store), mail("The spring booking"))
    assert whose.asks(store, cfg) == []


def test_an_answer_that_came_too_late_is_refused_in_words(env):
    _, cfg, store = env
    read(env, mail("The spring booking"))
    key = one(env, "new").key
    whose.answer(store, cfg, key, name=NEW[0], on=[BUSINESS_ID], now=NOW)
    with pytest.raises(StoreError, match="answered already"):
        whose.answer(store, cfg, key, name=NEW[0], now=NOW)
    assert side_needed.waiting(store.read(), cfg) == []


# ---- a date the person set, and Not now ----------------------------------------------------------------------------


def test_the_persons_date_stands_until_they_answer_whoever_the_message_is_from(env):
    """A change to a date they set is never made from a message, however sure its sender is (S-1975): it waits as one
    question beside this one, and the date and the place both stay as they are until each is answered."""
    ws, cfg, store = env
    known = shared.BUSINESS_PEOPLE[0]
    data = {"text": "Send the plan", "owners": [{"person": known["id"]}], "status": "open", "project": BUSINESS_ID}
    with store.transaction() as tx:
        mine = tx.create("action", data, WriteContext(actor="assistant", trust="trusted", op="action.add")).id
    edit = {"op": "record.edit", "record": {"kind": "action", "id": mine}, "fields": {"due": "2099-03-05"}}
    apply_as_person(store, cfg, [{**edit, "read_version": 1}], "Their date")
    due = of(env, mine)["due"]
    text = mail("The plan", said="We need the plan by 2099-03-09.")
    ops = [{"op": "action.move", "id": mine, "due_words": "2099-03-09", "evidence": {"quote": text.splitlines()[-1]}}]
    ops += [{**ops[0], "op": "action.add", "text": "Print the plan", "owners": [WEEK_PERSON["name"]]}]
    ops[1] = {k: v for k, v in ops[1].items() if k not in ("id", "due_words")}
    set_responder(lambda task: json.dumps({"ops": ops}))
    process(
        ws, store, cfg, Router(cfg, store, env={}), hand_in(ws, store, pasted=text, now=NOW, cfg=cfg).request, now=NOW
    )
    (line,) = [q for q in queue(ws, store, cfg, NOW) if q.kind == "held"]
    assert of(env, mine)["due"] == due
    whose.answer(store, cfg, one(env, "new").key, name=NEW[0], on=[BUSINESS_ID], now=NOW)
    assert of(env, mine)["due"] == due  # knowing who asked is no yes to the date
    release(store, cfg, line.changeset, line.op)
    assert of(env, mine)["due"] != due


def lines(env, now=NOW):
    ws, cfg, store = env
    return [line.key for line in queue(ws, store, cfg, now) if line.kind in ("whose", "held")]


def test_not_now_takes_a_question_off_today_and_it_comes_back_by_itself_once(env):
    _, cfg, store = env
    (item,) = read(env, mail("The spring booking"))
    (key,) = lines(env)
    before = of(env, item)
    days = cfg.steward.attention.question_again_days
    day = NOW.date() + timedelta(days=days)
    held = suggestions.snooze(store, cfg, key, [], day, NOW)
    assert lines(env) == [] and lines(env, NOW + timedelta(days=days - 1)) == []
    assert lines(env, NOW + timedelta(days=days)) == [key]
    assert of(env, item) == before and [a.key for a in whose.asks(store, cfg)] == [key.removeprefix("whose:")]
    assert suggestions.take_back(store, held) and lines(env) == [key]


# ---- the other ways a place is known, and the screens' own path ----------------------------------------------------


def test_the_persons_own_words_that_say_no_side_are_asked_about_as_the_item(env):
    _, cfg, store = env
    note = source(store, kind="pasted", trust="trusted")
    with store.transaction() as tx:
        data = {
            "text": "Pick up the keys",
            "owners": [{"person": People(store, cfg).pm}],
            "status": "open",
            "source": note,
        }
        item = tx.create("action", data, WriteContext(actor="assistant", trust="trusted", op="action.add")).id
    ask = one(env, "item")
    assert (ask.name, ask.person, [i.id for i in ask.items]) == ("", None, [item])
    whose.answer(store, cfg, ask.key, on=[PERSONAL_ID], now=NOW)
    assert of(env, item)["project"] == PERSONAL_ID and whose.asks(store, cfg) == []


CALL = (
    "Call with Dana Lark about the office move. She will send me the floor plan by Thursday. I promised her the budget."
)


def typed(env, *, known: bool = False) -> tuple[list[str], str]:
    """A note the person typed about someone new, which gives a to-do each way; the to-dos and the change they are in.
    `known` adds the person in the same step."""
    ws, cfg, store = env
    me = store.read().get("person", People(store, cfg).pm).data["full_name"]
    theirs = {"text": "Send the floor plan", "owners": ["Dana Lark"], "promised_to": [me]}
    mine = {"text": "Send Dana Lark the budget", "owners": [me], "promised_to": ["Dana Lark"]}
    quotes = ("She will send me the floor plan by Thursday.", "I promised her the budget.")
    ops = [{"op": "action.add", **op, "evidence": {"quote": q}} for op, q in zip((theirs, mine), quotes, strict=True)]
    if known:
        ops.insert(0, {"op": "person.add", "full_name": "Dana Lark", "evidence": {"quote": "Call with Dana Lark"}})
    set_responder(lambda task: json.dumps({"ops": ops}))
    before = {a.id for a in store.read().list("action")}
    process(
        ws, store, cfg, Router(cfg, store, env={}), hand_in(ws, store, note=CALL, now=NOW, cfg=cfg).request, now=NOW
    )
    made = [a.id for a in store.read().list("action") if a.id not in before]
    assert len(made) == 2 and unfiled(store.read())
    return made, store.read().ledger(kind="action", record_id=made[0])[0]["changeset"]


def test_a_typed_note_about_someone_new_asks_who_they_are_then_their_side_and_files_everything_from_it(env):
    ws, cfg, store = env
    made, change = typed(env)
    # Who it is comes first, alone: nothing asks where each to-do goes.
    assert whose.asks(store, cfg) == []
    asked = [line for line in queue(ws, store, cfg, NOW) if line.kind in ("whose", "who_is")]
    assert [line.kind for line in asked] == ["who_is"]
    apply_as_person(store, cfg, [{"op": "person.add", "full_name": "Dana Lark"}], "Their page")
    who = next(p.id for p in store.read().list("person") if p.data["full_name"] == "Dana Lark")
    release(store, cfg, change, 0, person=who, now=NOW)
    # Then the one thing still open: their side, which settles both to-dos.
    ask = one(env, "side")
    assert ask.person == who and sorted(i.id for i in ask.items) == sorted(made)
    whose.answer(store, cfg, ask.key, on=[BUSINESS_ID], now=NOW)
    assert [of(env, m)["project"] for m in made] == [BUSINESS_ID] * 2 and whose.asks(store, cfg) == []


def test_a_typed_note_about_someone_whose_side_becomes_known_is_filed_with_no_question(env):
    _, cfg, store = env
    made, _ = typed(env, known=True)
    ask = one(env, "side")
    apply_as_person(store, cfg, [{"op": "person.join", "id": ask.person, "side": BUSINESS_ID}], "Their page")
    assert whose.asks(store, cfg) == [] and whose.settle(store, cfg) == 2
    assert [of(env, m)["project"] for m in made] == [BUSINESS_ID] * 2


def test_what_a_message_gives_waits_for_the_yes_to_the_project_the_same_message_starts(env):
    _, cfg, store = env
    made, change = typed(env, known=True)
    found = store.read().get("changeset", change)
    start = {"op": {"op": "project.add", "name": "The garden wall"}, "status": "held", "index": len(found.data["ops"])}

    def keep(status: str) -> None:
        now = store.read().get("changeset", change)
        ops = [*found.data["ops"], {**start, "status": status}]
        with store.transaction() as tx:
            tx.update("changeset", change, {"ops": ops}, whose._ENGINE, read_version=now.version)

    keep("held")
    apply_as_person(
        store, cfg, [{"op": "person.join", "id": one(env, "side").person, "side": BUSINESS_ID}], "Their page"
    )
    assert whose.settle(store, cfg) == 0 and not any(of(env, m).get("project") for m in made)
    view = store.read()
    held = held_ask.of_outcome(
        view, People(store, cfg), start, cfg=cfg, outcomes=view.get("changeset", change).data["ops"]
    )
    assert set(held["todos"]) == set(made), "the question about the project names what waits for it (S-3166)"
    keep("declined")  # the project was turned down, so their side says where it goes
    assert whose.settle(store, cfg) == 2


def test_a_typed_note_that_names_nobody_is_one_question_for_all_of_it(env):
    ws, cfg, store = env
    me = store.read().get("person", People(store, cfg).pm).data["full_name"]
    words = ("Pick up the keys.", "Return the ladder.")
    ops = [{"op": "action.add", "text": w[:-1], "owners": [me], "evidence": {"quote": w}} for w in words]
    set_responder(lambda task: json.dumps({"ops": ops}))
    asked = hand_in(ws, store, note=" ".join(words), now=NOW, cfg=cfg).request
    process(ws, store, cfg, Router(cfg, store, env={}), asked, now=NOW)
    ask = one(env, "item")
    assert len(ask.items) == 2
    whose.answer(store, cfg, ask.key, on=[PERSONAL_ID], now=NOW)
    assert whose.asks(store, cfg) == []


def test_the_screen_asks_answers_and_puts_off_through_its_own_addresses(env):
    ws, cfg, store = env
    (item,) = read(env, mail("The spring booking"))
    app = create_app(ws, cfg, "t", start_worker=False)
    client = TestClient(app, headers={"Authorization": "Bearer t"})
    asked = client.get("/api/whose").json()
    (q,) = asked["questions"]
    assert (q["about"], q["name"], [i["id"] for i in q["items"]]) == ("new", NEW[0], [item])
    assert [s["side"] for s in asked["sides"]] == [PERSONAL_ID, BUSINESS_ID]
    put = client.post("/api/suggestions/not-now", json={"key": f"whose:{q['key']}"}).json()
    assert put["until"] and not [x for x in client.get("/api/today/queue").json() if x["kind"] == "whose"]
    assert client.post(f"/api/suggestions/not-now/{put['signal']}/undo").status_code == 200
    (line,) = [x for x in client.get("/api/today/queue").json() if x["kind"] == "whose"]
    assert (line["state"], line["subject"], line["count"]) == ("new", NEW[0], 1)
    assert client.post("/api/whose/answer", json={"key": q["key"]}).status_code == 409
    body = {"key": q["key"], "sides": [BUSINESS_ID]}
    done = client.post("/api/whose/answer", json=body).json()
    assert (done["person_name"], done["count"]) == (NEW[0], 1) and done["side"]
    (row,) = client.get("/api/handled/filed").json()["items"]
    assert (row["how"], row["by"], row["word"], row["again"]) == ("known", "people", NEW[0], True)
    assert client.post("/api/whose/wrong", json={"kind": "action", "id": item}).status_code == 200
    assert of(env, item)["project"] is None


def test_the_side_picked_for_a_question_puts_it_on_the_project_that_was_left_off(env):
    _, cfg, store = env
    data = {"title": "Which one?", "kind": "question", "status": "open", "to": shared.BUSINESS_PEOPLE[0]["id"]}
    with store.transaction() as tx:
        made = tx.create("question", data, WriteContext(actor="assistant", trust="untrusted", op="question.add")).id
    outcome = {"records": [{"kind": "question", "id": made}], "side_open": {"project": BUSINESS_ID}}
    assert side_needed._still_open(store.read(), outcome)
    assert side_needed._put_on(store, cfg, outcome, BUSINESS_ID) == "applied"
    assert not side_needed._still_open(store.read(), outcome)
    assert store.read().get("question", made).data["projects"] == [BUSINESS_ID]


# ---- a busy week ---------------------------------------------------------------------------------------------------

WEEK_NAMES = [
    f"{first} {last}" for last in ("Aldous", "Orrell", "Venn", "Pask") for first in ("Wren", "Tamsin", "Idris")
]


def from_new(name: str, subject: str = "The spring booking") -> str:
    return mail(f"{subject} of {name}", f"{name} <{name.lower().replace(' ', '.')}@quarryfold.example.com>")


def on_today(env, now=NOW) -> list[str]:
    """Whom Today asks about, in its order."""
    return [line.subject for line in queue(env[0], env[2], env[1], now) if line.kind == "whose"]


def answer_one(env, name: str, now=NOW) -> str:
    key = next(a.key for a in whose.asks(env[2], env[1]) if a.name == name)
    return whose.answer(env[2], env[1], key, on=[BUSINESS_ID], now=now).changeset


def test_every_new_sender_is_asked_about_at_once_and_stays_until_answered(env):
    ws, cfg, store = env
    read(env, *(from_new(n) for n in WEEK_NAMES))
    assert sorted(on_today(env)) == sorted(WEEK_NAMES)
    assert sorted(on_today(env, NOW + timedelta(days=6))) == sorted(WEEK_NAMES)
    # Each is a line of its own wherever Today is counted, so putting them in one group on the screen hides none.
    client = TestClient(create_app(ws, cfg, "t", start_worker=False), headers={"Authorization": "Bearer t"})
    lines = [x for x in client.get("/api/today/queue").json() if x["kind"] == "whose"]
    assert len(lines) == len(WEEK_NAMES) and all(x["state"] == "new" and x["group"] == "decide" for x in lines)
    told = notifications.decide_keys(ws, store, cfg, NOW)
    assert {x["key"] for x in lines} <= set(told)


def test_the_senders_with_the_most_waiting_come_first_then_the_oldest(env):
    for n, text in enumerate([*(from_new(n) for n in WEEK_NAMES[:5]), from_new(WEEK_NAMES[4], "Parking")]):
        env[2].clock = lambda n=n: (datetime.now(UTC) + timedelta(minutes=n)).isoformat()
        read(env, text)
    assert on_today(env) == [WEEK_NAMES[4], *WEEK_NAMES[:4]]


def test_an_answered_question_goes_and_one_taken_back_is_there_again_in_its_place(env):
    read(env, *(from_new(n) for n in WEEK_NAMES[:5]))
    first = on_today(env)
    change = answer_one(env, first[1])
    assert on_today(env) == [first[0], *first[2:]]
    undo(env[2], change)
    assert on_today(env) == first


def test_an_answer_about_one_person_leaves_the_question_about_another_with_the_same_first_name(env):
    read(env, from_new("Ottoline Pask"), from_new("Ottoline Venn"))
    answer_one(env, "Ottoline Pask")
    left = [a for a in whose.asks(env[2], env[1]) if a.name == "Ottoline Venn"]
    assert [(a.about, a.candidates) for a in left] == [("new", [])]  # still which side, never who it is
    # A surname cut short may be hers.
    read(env, from_new("Ottoline P."))
    short = next(a for a in whose.asks(env[2], env[1]) if a.name == "Ottoline P.")
    assert [c.name for c in short.candidates] == ["Ottoline Pask"]


def test_thats_wrong_asks_again_at_once_beside_all_the_others(env):
    ws, cfg, store = env
    (item, *_) = read(env, *(from_new(n) for n in WEEK_NAMES[:5]))
    before = on_today(env)
    answer_one(env, WEEK_NAMES[0])
    client = TestClient(create_app(ws, cfg, "t", start_worker=False), headers={"Authorization": "Bearer t"})
    assert client.post("/api/whose/wrong", json={"kind": "action", "id": item}).status_code == 200
    assert len(on_today(env)) == len(before)


def test_the_side_question_takes_the_place_of_who_someone_is(env):
    _, cfg, store = env
    read(env, *(mail(f"Room {n}", f"Wren <wren.{n}@quarryfold.example.com>") for n in range(4)))
    key = next(x.key for x in queue(env[0], store, cfg, NOW) if x.kind == "whose")
    whose.answer(store, cfg, key.removeprefix("whose:"), name=NEW[0], now=NOW)
    asked = [x for x in queue(env[0], store, cfg, NOW) if x.kind == "whose"]
    assert sorted(x.state for x in asked) == ["side", "who", "who", "who"]
    assert next(x for x in asked if x.state == "side").replaces == [key]


def test_a_workspace_that_still_holds_the_days_limit_and_its_file_opens_and_asks_everything(env):
    """An earlier version limited the new questions of a day, and kept which it had shown in a file."""
    ws, _, store = env
    path = ws.config_dir / "steward.yaml"
    said = path.read_text(encoding="utf-8") if path.exists() else ""
    held = yaml.safe_load(said) or {}
    held.setdefault("attention", {})["new_questions_per_day"] = 3
    path.write_text(yaml.safe_dump(held), encoding="utf-8")
    ws.private_dir.mkdir(parents=True, exist_ok=True)
    (ws.private_dir / "questions-shown.json").write_text(
        '{"shown":{"0":["2026-12-22",true]},"all":""}', encoding="utf-8"
    )
    cfg = ws.config(env={})
    assert "steward.attention.new_questions_per_day" in cfg.retired
    assert not hasattr(cfg.steward.attention, "new_questions_per_day")
    read((ws, cfg, store), *(from_new(n) for n in WEEK_NAMES[:5]))
    assert len(on_today((ws, cfg, store))) == 5


def test_mail_in_a_watched_mailbox_from_a_known_name_at_an_unknown_address_is_asked_about(env):
    """The same as a message handed in: a name alone is no proof that it is them."""
    _, cfg, store = env
    name = shared.BUSINESS_PEOPLE[0]["full_name"]
    entry = f"{name} <second.address@elsewhere.example.org>"
    with store.transaction() as tx:
        seen = {"source": "mail", "key": "m-1", "seen_at": NOW, "title": "The banners", "author": name}
        tx.create("snapshot", {**seen, "content_hash": "0" * 64, "message": {"sender": entry}}, WATCH)
    watched = {"source": "mail", "key": "m-1", "change": "new", "author": name}
    words = "Please send back the form for the banners."
    add = {
        "op": "action.add",
        "text": "Send back the form",
        "owners": [WEEK_PERSON["name"]],
        "evidence": {"quote": words},
    }
    made_from = source(store, kind="watched:mail", watched=watched)
    apply(store, cfg, [add], origin="input", trust="untrusted", source_id=made_from, raw=f"From: {entry}\n\n{words}")
    (item,) = [a for a in store.read().list("action") if a.data.get("source") == made_from]
    assert item.data["project"] is None and one(env, "who").address == "second.address@elsewhere.example.org"


def _from_a_calendar(env, owner: str) -> str:
    """A to-do made from an entry of the person's own on a watched calendar: nothing in it says who sent it."""
    _, cfg, store = env
    if not any(s.id == "diary" for s in cfg.watch.sources):
        cfg.watch.sources.append(WatchSource(id="diary", label="Diary", connector="folder", settings={}))
    words = "Pay the maintenance"
    with store.transaction() as tx:
        seen = {"source": "diary", "key": "e-1", "seen_at": NOW, "title": words, "content_hash": "0" * 64}
        tx.create("snapshot", {**seen, "event": {"start": "2026-10-20", "end": "2026-10-21", "all_day": True}}, WATCH)
    made_from = source(store, kind="watched:diary", watched={"source": "diary", "key": "e-1", "change": "new"})
    add = {"op": "action.add", "text": words, "owners": [owner], "evidence": {"quote": words}}
    apply(store, cfg, [add], origin="input", trust="untrusted", source_id=made_from, raw=words)
    (item,) = [a for a in store.read().list("action") if a.data.get("source") == made_from]
    return item.id


def test_an_entry_of_ones_own_calendar_is_asked_for_its_side_never_who_sent_it(env):
    item = _from_a_calendar(env, WEEK_PERSON["name"])
    ask = one(env, "item")
    assert [i.id for i in ask.items] == [item] and not ask.unknown


def test_an_entry_of_a_calendar_for_one_side_goes_there_with_no_question(env):
    _, cfg, store = env
    item = _from_a_calendar(env, WEEK_PERSON["name"])
    cfg.watch.sources[-1].sides = [PERSONAL_ID]  # said in setup after the calendar was first read
    assert whose.asks(store, cfg) == []
    assert whose.settle(store, cfg) == 1
    filed = of(env, item)
    assert filed["project"] == PERSONAL_ID and filed["filed_by"]["by"] == "source"
    assert whose.settle(store, cfg) == 0


def test_saying_whose_calendar_it_is_in_settings_files_what_waited_at_once(env):
    """S-3162: nothing else has to be written first."""
    from engine.worker import Events, Worker
    from tests.test_join_by_id import save_changes

    ws, cfg, store = env
    diary = {"id": "diary", "label": "Diary", "connector": "folder", "settings": {}}
    sources = [s.model_dump(mode="json", exclude_defaults=True) for s in cfg.watch.sources]
    save_changes(ws, cfg, store, {"watch.sources": [*sources, diary]})
    cfg = ws.config(env={})
    item = _from_a_calendar((ws, cfg, store), WEEK_PERSON["name"])
    worker = Worker(ws, store, cfg, Events())
    assert worker.settle_questions_if_due() == 0 and of(env, item)["project"] is None
    save_changes(ws, cfg, store, {"watch.sources": [*sources, {**diary, "sides": [PERSONAL_ID]}]})
    assert worker.apply_live() and worker.settle_questions_if_due() == 1
    assert of(env, item)["project"] == PERSONAL_ID


def test_an_entry_that_names_someone_of_another_side_goes_to_theirs_whatever_its_calendar_is_for(env):
    _, cfg, store = env
    item = _from_a_calendar(env, shared.BUSINESS_PEOPLE[0]["full_name"])
    cfg.watch.sources[-1].sides = [PERSONAL_ID]
    assert whose.settle(store, cfg) == 0 and whose.asks(store, cfg) == []
    assert of(env, item)["project"] == BUSINESS_ID


def test_editing_what_refers_to_someone_in_the_same_change_never_lets_them_be_deleted_while_it_still_does(env):
    _, cfg, store = env
    who = NO_SIDE_PERSON["id"]
    with store.transaction() as tx:
        todo = tx.create(
            "action",
            {"text": "Bring the lamps", "owners": [{"person": BOTH_PERSON["id"]}], "promised_to": [who]},
            WATCH,
        )
    record = store.read().get("person", who)
    gone = {"op": "record.delete", "record": {"kind": "person", "id": who}, "read_version": record.version}
    edit = {"op": "record.edit", "record": {"kind": "action", "id": todo.id}, "read_version": todo.version}
    with pytest.raises(StoreError, match="still referred to"):
        apply_as_person(store, cfg, [{**edit, "fields": {"text": "Bring the lanterns"}}, gone], "Both")
    assert store.read().get("person", who) and store.read().get("action", todo.id).version == todo.version
    apply_as_person(store, cfg, [{**edit, "fields": {"promised_to": []}}, gone], "Both")
    assert store.read().get("person", who) is None


# ---- a mailbox several people share ---------------------------------------------------------------------------------


HOME = "home@quarryfold.example.com"


def share(env, *sides_of) -> tuple[str, str]:
    """Two people the person keeps apart, reached at one address, each on the sides given."""
    with env[2].transaction() as tx:
        made = []
        for full_name, on in zip(("Sela Abara", "Tom Abara"), sides_of, strict=True):
            data = {"full_name": full_name, "how_to_reach": {"email": [HOME]}, "sides": on, "not_same_as": made[:]}
            made.append(tx.create("person", data, WriteContext(actor="pm", trust="trusted", op="test.make")).id)
    return made[0], made[1]


def test_mail_from_a_shared_mailbox_asks_who_wrote_it_and_the_next_one_asks_again(env):
    """The later of the two entries was taken for the sender of everything the mailbox sent."""
    from engine import shared_mailbox

    _, cfg, store = env
    sela, tom = share(env, [BUSINESS_ID], [PERSONAL_ID])
    people = People(store, cfg)
    assert people.match_entries([HOME]) == people.match_entries([f"The house <{HOME}>"]) == set()
    assert people.resolve(HOME).candidates == tuple(sorted([sela, tom]))
    (item,) = read(env, mail("The spring booking", HOME))
    assert of(env, item)["project"] is None
    ask = one(env, "who")
    assert ask.address == HOME

    done = shared_mailbox.answer(store, cfg, ask.key, person=sela, now=NOW)
    assert (done.person, done.filed, done.side) == (sela, 1, BUSINESS_ID)
    assert of(env, item)["project"] == BUSINESS_ID and whose.asks(store, cfg) == []
    (again,) = read(env, mail("Parking for the visit", HOME))
    assert of(env, again)["project"] is None and one(env, "who").items[0].id == again

    undo(store, done.changeset)
    assert of(env, item)["project"] is None
    assert {i.id for i in one(env, "who").items} == {item, again}


def test_the_name_beside_a_shared_address_says_who_wrote(env):
    _, cfg, store = env
    sela, tom = share(env, [BUSINESS_ID], [PERSONAL_ID])
    people = People(store, cfg)
    assert people.match_entries([f"Sela Abara <{HOME}>"]) == {sela}
    assert people.match_entries([f"Tom <{HOME}>"]) == {tom}
    (item,) = read(env, mail("The spring booking", f"Sela Abara <{HOME}>"))
    assert of(env, item)["project"] == BUSINESS_ID and whose.asks(store, cfg) == []


def test_an_answer_about_a_shared_mailbox_is_kept_when_they_are_on_several_sides(env):
    """Nothing to keep on the person, whose address it is already: the message says who it is from, so the question of
    who isn't asked a second time; which side it is for is."""
    from engine import shared_mailbox

    _, cfg, store = env
    sela, _ = share(env, [BUSINESS_ID, PERSONAL_ID], [PERSONAL_ID])
    read(env, mail("The spring booking", HOME))
    shared_mailbox.answer(store, cfg, one(env, "who").key, person=sela, now=NOW)
    assert one(env, "item").person == sela


def test_someone_new_who_writes_from_a_shared_mailbox_is_added_with_it(env):
    from engine import shared_mailbox

    _, cfg, store = env
    share(env, [BUSINESS_ID], [PERSONAL_ID])
    (item,) = read(env, mail("The spring booking", HOME))
    done = shared_mailbox.answer(store, cfg, one(env, "who").key, name="Ada Abara", on=[BUSINESS_ID], now=NOW)
    assert store.read().get("person", done.person).data["how_to_reach"]["email"] == [HOME]
    assert of(env, item)["project"] == BUSINESS_ID and whose.asks(store, cfg) == []


def test_the_screens_answer_goes_the_same_way(env):
    ws, cfg, store = env
    sela, _ = share(env, [BUSINESS_ID, PERSONAL_ID], [PERSONAL_ID])
    read(env, mail("The spring booking", HOME))
    client = TestClient(create_app(ws, cfg, "t", start_worker=False), headers={"Authorization": "Bearer t"})
    asked = client.get("/api/whose").json()["questions"]
    assert [q["about"] for q in asked] == ["who"]
    said = client.post("/api/whose/answer", json={"key": asked[0]["key"], "person": sela})
    assert said.status_code == 200, said.text
    assert [q["about"] for q in client.get("/api/whose").json()["questions"]] == ["item"]
