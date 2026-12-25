"""Mail from a stranger with the name of someone saved without an address (design 6.34, S-1989): nothing in it is taken
as theirs until the person says so, they are asked once, and the answer is kept. Everything here is made up."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from engine import held_copies, titles, today_queue
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.applier import MADE_WAITS, SENDER_WAITS, decline_held, release, undecline_held, unrelease_held
from engine.dispatcher import process
from engine.names import People
from engine.people_forget import forget_person
from engine.storage import StoreError
from tests.test_long_inputs import _MINE, NOW, _watched_request, env  # noqa: F401  (env is a fixture)

NAME = "Orla Quenby"
STRANGER = "orla.q@elsewhere.example.com"
ME = "me"
TO_DO = "Send the Quillfeather proofs to the binder"


@pytest.fixture
def desk(env):  # noqa: F811
    ws, cfg, store = env
    with store.transaction() as tx:
        orla = tx.create("person", {"full_name": NAME}, _MINE).id

    def mail(*ops, address=STRANGER, words="I will send the Quillfeather proofs to the binder."):
        """A mail from that name, read by the assistant with these ops: the change it made."""
        raw = f"From: {NAME} <{address}>\nTo: me@example.com\nSubject: Proofs\n\n{words}\n"
        request = _watched_request(ws, store, raw)
        answer = json.dumps({"summary": "Read it.", "ops": [{**op, "evidence": {"quote": words}} for op in ops]})
        set_responder(lambda task: answer)
        process(ws, store, cfg, Router(cfg, store, env={}), request, now=NOW)
        return store.read().get("request", request).data["changeset"]

    def outcomes(change):
        return store.read().get("changeset", change).data["ops"]

    def asked():
        """The held steps that ask whether the sender is the person on file, over every change."""
        return [
            (c.id, o["index"])
            for c in store.read().list("changeset")
            for o in c.data["ops"]
            if o["status"] == "held" and o["reason"] == SENDER_WAITS
        ]

    def who_is():
        return [q for q in store.read().find("question", {"status": "open"}) if q.data["kind"] == "routing"]

    def owned_by(person):
        return [
            a.data["text"]
            for a in store.read().list("action")
            if person in [o["person"] for o in a.data.get("owners") or []]
        ]

    yield SimpleNamespace(
        ws=ws, cfg=cfg, store=store, orla=orla, mail=mail, outcomes=outcomes, asked=asked, who_is=who_is, owned=owned_by
    )


def to_do(owner=NAME):
    return {"op": "action.add", "text": TO_DO, "owners": [owner], "promised_to": [ME]}


def test_a_strangers_mail_is_never_shown_or_credited_as_the_person_of_that_name(desk):
    people = People(desk.store, desk.cfg)
    assert titles._who_of(f"{NAME} <{STRANGER}>", people) == (None, NAME), "a screen shows the name, never the person"
    found = people.resolve(f"{NAME} <{STRANGER}>")
    assert found.status == "ambiguous" and found.candidates == (desk.orla,)
    desk.mail({"op": "fact", "text": "The proofs go to the binder.", "basis": "said", "said_by": NAME})
    (fact,) = [f for f in desk.store.read().list("fact") if f.data["text"] == "The proofs go to the binder."]
    assert fact.data["basis"] == "said" and fact.data["said_by"] is None


@pytest.mark.parametrize("written", ["the name", "the id"])
def test_a_to_do_in_a_strangers_mail_waits_on_one_question_and_comes_in_with_yes(desk, written):
    change = desk.mail(to_do(NAME if written == "the name" else desk.orla))
    assert desk.owned(desk.orla) == []
    assert len(desk.asked()) == 1 and desk.who_is() == [], "one question, not one for the mail and one for the to-do"
    ((_, index),) = desk.asked()
    release(desk.store, desk.cfg, change, index, now=NOW, ws=desk.ws)
    assert desk.owned(desk.orla) == [TO_DO]
    # Their address is known now, so the next mail is theirs at once.
    desk.mail({**to_do(), "text": "Print the Fennimore labels"}, words="I will print the Fennimore labels.")
    assert "Print the Fennimore labels" in desk.owned(desk.orla) and desk.asked() == []


def test_no_is_kept_as_a_fact_and_never_asked_again_and_the_to_do_isnt_lost(desk):
    change = desk.mail(to_do())
    ((_, index),) = desk.asked()
    decline_held(desk.store, change, index, now=NOW)
    (fact,) = desk.store.read().find("fact", {"about": desk.orla})
    assert STRANGER in fact.data["text"] and NAME in fact.data["text"] and fact.data["basis"] == "person"
    # The to-do still waits, for who the other person is.
    assert desk.owned(desk.orla) == []
    (question,) = desk.who_is()
    assert question.data["resolves"]["name"] == NAME and question.data["options"] == []
    # The next mail isn't asked about, not even when the assistant offers the address itself, and isn't theirs.
    offer = {"op": "person.contact", "person": desk.orla, "kind": "email", "value": STRANGER}
    desk.mail(offer, {**to_do(), "text": "Print the Fennimore labels"}, words="I will print the Fennimore labels.")
    assert desk.asked() == [] and desk.owned(desk.orla) == []
    assert desk.store.read().get("person", desk.orla).data.get("how_to_reach") in (None, {})
    # Another address with that name is another question.
    desk.mail(address="orla@third.example.com")
    assert len(desk.asked()) == 1


def test_taking_a_no_back_asks_again_and_yes_then_brings_the_to_do_in(desk):
    change = desk.mail(to_do())
    ((_, index),) = desk.asked()
    decline_held(desk.store, change, index, now=NOW)
    undecline_held(desk.store, change, index)
    assert desk.asked() == [(change, index)] and desk.who_is() == []
    assert desk.store.read().find("fact", {"about": desk.orla}) == []
    release(desk.store, desk.cfg, change, index, now=NOW, ws=desk.ws)
    assert desk.owned(desk.orla) == [TO_DO]


@pytest.mark.parametrize("answer", ["yes", "no"])
def test_several_mails_before_an_answer_are_settled_by_one_answer(desk, answer):
    first = desk.mail(to_do())
    second = desk.mail({**to_do(), "text": "Print the Fennimore labels"}, words="I will print the Fennimore labels.")
    assert len(desk.asked()) == 2, "it stays until it is answered"
    index = dict(desk.asked())[first]
    assert held_copies.others(desk.store.read(), first, index) == [(second, dict(desk.asked())[second])], "one row"
    if answer == "yes":
        release(desk.store, desk.cfg, first, index, now=NOW, ws=desk.ws)
    else:
        decline_held(desk.store, first, index, now=NOW)
    held_copies.settle_others(desk.store, desk.cfg, first, index, ws=desk.ws)
    assert desk.asked() == []
    assert sorted(desk.owned(desk.orla)) == (["Print the Fennimore labels", TO_DO] if answer == "yes" else [])
    assert len(desk.store.read().find("fact", {"about": desk.orla})) == (0 if answer == "yes" else 1)


def test_taking_a_yes_back_takes_what_came_in_with_it_back_too(desk):
    change = desk.mail(to_do())
    ((_, index),) = desk.asked()
    release(desk.store, desk.cfg, change, index, now=NOW, ws=desk.ws)
    unrelease_held(desk.store, change, index)
    assert desk.asked() == [(change, index)] and desk.owned(desk.orla) == []
    release(desk.store, desk.cfg, change, index, now=NOW, ws=desk.ws)
    assert desk.owned(desk.orla) == [TO_DO]


@pytest.mark.parametrize("answer", ["yes", "no"])
def test_what_would_be_kept_about_the_person_waits_with_the_one_question(desk, answer):
    away = {"op": "person.away", "person": desk.orla, "start": "2026-11-20", "end": "2026-11-24"}
    moved = {"op": "fact", "text": "Orla Quenby moved to Fennimore.", "about": desk.orla}
    change = desk.mail(away, moved, to_do(desk.orla), words="I moved to Fennimore. I am away 2026-11-20 to 2026-11-24.")
    view = desk.store.read()
    assert not view.get("person", desk.orla).data.get("away") and view.find("fact", {"about": desk.orla}) == []
    assert len(desk.asked()) == 1 and desk.who_is() == []
    # Today asks one thing: whether the sender is them. No other question of this change waits beside it.
    rows = [
        line
        for line in today_queue.queue(desk.ws, desk.store, desk.cfg, NOW)
        if line.changeset == change and line.kind != "review"
    ]
    assert [line.held["ask"] for line in rows if line.held] == ["sender"] and len(rows) == 1
    ((_, index),) = desk.asked()
    with pytest.raises(StoreError, match="whether this message is from Orla Quenby"):
        release(desk.store, desk.cfg, change, 0, now=NOW, ws=desk.ws)
    if answer == "yes":
        release(desk.store, desk.cfg, change, index, now=NOW, ws=desk.ws)
        # Their record is the person's own, so a change to it is still theirs to say yes to, now that it is them.
        assert not desk.store.read().get("person", desk.orla).data.get("away")
        assert desk.outcomes(change)[0]["reason"] == MADE_WAITS
        release(desk.store, desk.cfg, change, 0, now=NOW, ws=desk.ws)
        assert desk.store.read().get("person", desk.orla).data["away"]
        assert [f.data["text"] for f in desk.store.read().find("fact", {"about": desk.orla})] == [moved["text"]]
        assert desk.owned(desk.orla) == [TO_DO]
        unrelease_held(desk.store, change, index)
        assert not desk.store.read().get("person", desk.orla).data.get("away") and desk.owned(desk.orla) == []
        assert [desk.outcomes(change)[n]["status"] for n in range(4)] == ["held"] * 4 and len(desk.asked()) == 1
        return
    decline_held(desk.store, change, index, now=NOW)
    assert not desk.store.read().get("person", desk.orla).data.get("away")
    assert [bool(f.data["other_sender"]) for f in desk.store.read().find("fact", {"about": desk.orla})] == [True]
    assert [q.data["title"] for q in desk.who_is()] == [f"Who is “{NAME}”?"], "the to-do isn't lost"
    undecline_held(desk.store, change, index)
    assert [desk.outcomes(change)[n]["status"] for n in (0, 1, 2)] == ["held"] * 3 and len(desk.asked()) == 1


def test_forgetting_the_person_reaches_the_kept_answer(desk):
    change = desk.mail(to_do())
    decline_held(desk.store, change, dict(desk.asked())[change], now=NOW)
    version = desk.store.read().get("person", desk.orla).version
    forget_person(desk.ws, desk.store, desk.cfg, desk.orla, read_version=version, summary="Forgot a person")
    kept = json.dumps([f.data for f in desk.store.read().list("fact")], default=str)
    assert STRANGER in kept and NAME not in kept


def test_a_to_do_a_strangers_mail_says_is_done_is_credited_to_the_person_only_after_a_yes(desk):
    with desk.store.transaction() as tx:
        owned = {"text": TO_DO, "owners": [{"person": desk.orla}], "status": "open"}
        done, later = (tx.create("action", owned | {"text": text}, _MINE).id for text in (TO_DO, "Label the crates"))
    words = "The Quillfeather proofs are with the binder and the crates have labels."
    change = desk.mail(*({"op": "action.close", "id": id} for id in (done, later)), words=words)
    release(desk.store, desk.cfg, change, 0, now=NOW, ws=desk.ws)
    assert desk.store.read().get("action", done).data["reported_by"] is None
    release(desk.store, desk.cfg, change, dict(desk.asked())[change], now=NOW, ws=desk.ws)
    release(desk.store, desk.cfg, change, 1, now=NOW, ws=desk.ws)
    assert desk.store.read().get("action", later).data["reported_by"] == desk.orla


def test_someone_saved_with_an_address_and_the_persons_own_words_are_as_before(desk):
    with desk.store.transaction() as tx:
        person = tx.get("person", desk.orla)
        known = {"how_to_reach": {"email": ["orla@known.example.com"]}}
        tx.update("person", desk.orla, known, _MINE, read_version=person.version)
    desk.mail(to_do(), address="orla@known.example.com")
    assert desk.owned(desk.orla) == [TO_DO] and desk.asked() == []
    assert People(desk.store, desk.cfg).resolve(NAME).person == desk.orla
