"""An answer about a message reads that message again (design 6.8, 6.35; S-3232): the person's path through the API,
from the question the assistant asked about a mail to the reply owed to whoever sent it. The mail is read as it really
arrives; names and addresses are made up or come from the fixtures."""

from __future__ import annotations

import json

import pytest

from engine import answer_about_mail, reversal
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.dispatcher import process
from engine.packet import build
from engine.today_queue import queue
from tests import raw_mail
from tests.test_reply_lines import _TEST, ASKER, MY_ADDRESS, NOW, address_of, api  # noqa: F401

ASK = "Can you send me the signed proofs by Friday?"
QUESTION = "Is this email really from you?"


class Asked:
    """A mail the assistant read and only asked the person about."""

    def __init__(self, api, monkeypatch):  # noqa: F811
        self.api, self.store, self.cfg, self.ws = api, api.store, api.cfg, api.ws
        self.patch, self.sent_to_ai = monkeypatch, []
        self.pm = self.cfg.workspace.user.person
        with self.store.transaction() as tx:
            me = tx.get("person", self.pm)
            reach = {**(me.data.get("how_to_reach") or {}), "email": MY_ADDRESS}
            tx.update("person", me.id, {"how_to_reach": reach}, _TEST, read_version=me.version)
        self.mail = self.arrives("ask-1")
        self.first = self.request_of(self.mail)

    def arrives(self, key: str, body: str = ASK) -> str:
        message = raw_mail.raw(
            sender=f"{ASKER['full_name']} <{address_of(ASKER)}>",
            to=f'"Person, The" <{MY_ADDRESS}>',
            at=raw_mail.hours_before(NOW, 5),
            body=body,
            key=key,
        )
        (source,) = raw_mail.arrive(self.ws, self.cfg, self.store, self.patch, message, now=NOW)
        return source

    def request_of(self, source: str) -> str:
        return next(r.id for r in self.store.read().list("request") if r.data.get("source") == source)

    def reads(self, request: str, *ops: dict) -> list[dict]:
        def answer(task):
            self.sent_to_ai.append(task.request)
            return json.dumps({"summary": "Read the mail.", "ops": list(ops)})

        set_responder(answer)
        router = Router(self.cfg, self.store, env={})
        made = process(self.ws, self.store, self.cfg, router, request, now=NOW)
        assert made is not None, str({k: v for k, v in self.store.read().get("request", request).data.items() if v})
        return self.store.read().get("changeset", made).data["ops"]

    def question(self, title: str = QUESTION, **more) -> dict:
        return {"op": "question.add", "to": self.pm, "title": title, "asks_about": "sender", **more}

    def asks(self, *others: dict, **more) -> str:
        """The assistant reads the mail and asks; returns the question."""
        outcomes = self.reads(self.first, self.question(**more), *others)
        assert {o["status"] for o in outcomes} == {"applied"}, [(o["status"], o["reason"]) for o in outcomes]
        return outcomes[0]["records"][0]["id"]

    def answers(self, question: str, text: str = "Yes, that's them.") -> dict:
        return self.api.post(f"/api/questions/{question}/answer", json={"text": text}).json()

    def reply_owed(self, **more) -> dict:
        return {
            "op": "action.add",
            "text": f"Send {ASKER['full_name']} the signed proofs",
            "owners": [self.pm],
            "reply_owed": True,
            "reply_needs": "the signed proofs",
            "evidence": {"quote": ASK},
            **more,
        }

    def data(self, question: str) -> dict:
        return self.store.read().get("question", question).data

    def readings(self) -> list:
        """Every request that reads the mail, but those set aside."""
        rows = self.store.read().list("request")
        return [r for r in rows if r.data.get("source") == self.mail and not r.data.get("dismissed")]

    def owed(self) -> list:
        return [a for a in self.store.read().list("action") if a.data.get("replies_to") == self.mail]


@pytest.fixture
def asked(api, monkeypatch):  # noqa: F811
    return Asked(api, monkeypatch)


def test_the_answer_has_the_mail_itself_read_again_with_the_question_beside_it(asked):
    question = asked.asks()
    done = asked.answers(question, "Yes, that's my cousin.")
    request = asked.store.read().get("request", done["request"]).data
    assert done["reads_again"] and request["source"] == asked.mail and request["note"] == "Yes, that's my cousin."
    packet = build(asked.ws, asked.store, asked.cfg, done["request"], NOW.date()).task.request
    assert "<note>\nYes, that's my cousin.\n</note>" in packet and QUESTION in packet
    outside = packet[packet.rindex("<untrusted") :]
    assert ASK in outside and "my cousin" not in outside  # the mail's words stay outside, the person's are theirs
    kinds = [s.data["kind"] for s in asked.store.read().list("source")]
    assert "note:answered" not in kinds  # read once: not as a note of its own beside it


def test_an_ask_in_the_mail_then_makes_a_reply_owed_to_its_sender(asked):
    question = asked.asks()
    (outcome,) = asked.reads(asked.answers(question)["request"], asked.reply_owed())
    assert outcome["status"] == "applied", (outcome["reason"], outcome["problems"])
    (owed,) = asked.owed()
    assert owed.data["asker"] == ASKER["id"] and owed.data["status"] == "open"
    line = next(x for x in queue(asked.ws, asked.store, asked.cfg, NOW) if owed.id in x.actions)
    assert line.kind == "reply"
    assert asked.data(question)["status"] == "answered"  # settled, though the run never closed it itself
    from engine.answer_state import answer_states

    assert question not in answer_states(asked.store.read())


def test_a_second_question_to_the_person_is_refused(asked):
    question = asked.asks()
    again = asked.answers(question)["request"]
    outcomes = asked.reads(again, asked.question("Should it be answered, or ignored?"), asked.reply_owed())
    assert [o["status"] for o in outcomes] == ["refused", "applied"]
    assert len([q for q in asked.store.read().list("question") if q.data.get("source") == asked.mail]) == 1


def test_nothing_is_made_when_the_assistant_reads_that_it_is_not_from_them(asked):
    question = asked.asks()
    before = len(asked.sent_to_ai)
    again = asked.answers(question, "No, that's not them.")["request"]
    assert asked.reads(again) == []
    assert len(asked.sent_to_ai) == before + 1  # one reading: nothing to do is an answer, never sent back for more
    assert asked.owed() == [] and asked.data(question)["status"] == "answered"
    assert asked.store.read().get("request", again).data["state"] == "done"
    assert not [x for x in queue(asked.ws, asked.store, asked.cfg, NOW) if x.request == again]


def test_an_answer_that_cannot_be_told_has_the_same_question_reworded(asked):
    question = asked.asks()
    again = asked.answers(question, "Hmm.")["request"]
    reword = {"op": "question.update", "id": question, "title": "Do you know who sent this?"}
    (outcome,) = asked.reads(again, reword)
    assert outcome["status"] == "applied", (outcome["reason"], outcome["problems"])
    assert asked.data(question)["status"] == "open" and asked.data(question)["title"] == reword["title"]


def test_pressing_twice_reads_and_teaches_once(asked):
    question = asked.asks()
    one, two = asked.answers(question), asked.answers(question)
    assert one["request"] == two["request"] and len(asked.readings()) == 2  # the first reading and this one
    signals = [s for s in asked.store.read().list("signal") if s.data["kind"] == "answered_assistant"]
    assert len(signals) == 1
    asked.reads(one["request"], asked.reply_owed())
    assert asked.answers(question)["request"] == one["request"] and len(asked.owed()) == 1


def test_an_answer_changed_before_it_is_read_replaces_the_first(asked):
    question = asked.asks()
    one, two = asked.answers(question), asked.answers(question, "No, it isn't.")
    assert one["request"] != two["request"]
    assert [r.data["note"] for r in asked.readings() if r.id != asked.first] == ["No, it isn't."]


@pytest.mark.parametrize("read", [False, True], ids=["before it was read", "after it was read"])
def test_undo_of_the_answer_takes_back_what_came_of_it(asked, read):
    question = asked.asks()
    again = asked.answers(question)["request"]
    if read:
        asked.reads(again, asked.reply_owed())
    assert asked.api.post(f"/api/questions/{question}/answer/undo", json={}).status_code == 200
    assert asked.data(question)["status"] == "open" and asked.data(question)["answer"] is None
    assert asked.owed() == [] and [r.id for r in asked.readings()] == [asked.first]
    # What the answer said of the assistant's work teaches nothing any more.
    (said,) = [s for s in asked.store.read().list("signal") if s.data["kind"] == "answered_assistant"]
    assert said.data["note"] == reversal.TAKEN_BACK
    assert asked.api.post(f"/api/questions/{question}/answer/undo", json={}).status_code == 409
    # And it can be answered again.
    assert asked.answers(question)["request"] not in (None, again)


def test_undo_is_refused_whole_when_the_reply_was_worked_on_since(asked):
    question = asked.asks()
    asked.reads(asked.answers(question)["request"], asked.reply_owed())
    (owed,) = asked.owed()
    with asked.store.transaction() as tx:
        tx.update("action", owed.id, {"text": "Send two proofs"}, _TEST, read_version=owed.version)
    assert asked.api.post(f"/api/questions/{question}/answer/undo", json={}).status_code == 409
    assert asked.data(question)["status"] == "answered" and asked.owed()[0].data["text"] == "Send two proofs"


def test_a_question_that_was_all_that_came_of_the_mail_needs_no_mark(asked):
    question = asked.asks(title="Is this one of yours?", asks_about="other")
    assert asked.answers(question)["reads_again"]


def test_a_marked_question_reads_the_mail_again_whatever_else_was_recorded(asked):
    fact = {"op": "fact", "text": "The proofs were asked for", "evidence": {"quote": ASK}}
    assert asked.answers(asked.asks(fact))["reads_again"]


def test_any_other_question_of_a_mail_that_gave_more_is_answered_as_a_note(asked):
    fact = {"op": "fact", "text": "The proofs were asked for", "evidence": {"quote": ASK}}
    question = asked.asks(fact, title="Which proofs are meant?", asks_about="other")
    done = asked.answers(question, "The second set")
    assert not done["reads_again"]
    source = asked.store.read().get("request", done["request"]).data["source"]
    assert asked.store.read().get("source", source).data["kind"] == "note:answered"


def test_text_pasted_with_the_answer_is_read_as_a_note_beside_outside_words(asked):
    question = asked.asks()
    body = {"text": "See below", "pasted": "From: someone else\n\nHello"}
    done = asked.api.post(f"/api/questions/{question}/answer", json=body).json()
    assert not done["reads_again"] and done["request"]


def test_a_reading_that_fails_leaves_the_answer_waiting_and_can_be_taken_back(asked):
    question = asked.asks()
    again = asked.answers(question)["request"]
    from engine.answer_state import answer_states

    with asked.store.transaction() as tx:
        cur = tx.get("request", again)
        tx.update("request", again, {"state": "failed", "waiting": "No answer"}, _TEST, read_version=cur.version)
    assert answer_states(asked.store.read())[question].state == "waiting"
    answer_about_mail.take_back(asked.store, question)
    assert asked.data(question)["status"] == "open"


def test_undo_takes_a_changed_answer_that_waits_to_be_read_with_it(asked):
    question = asked.asks()
    asked.reads(asked.answers(question)["request"], asked.reply_owed())
    changed = asked.answers(question, "No, I looked again, it isn't.")["request"]
    assert asked.store.read().get("request", changed).data["state"] == "queued"
    assert asked.api.post(f"/api/questions/{question}/answer/undo", json={}).status_code == 200
    assert asked.store.read().get("request", changed).data["dismissed"]
    assert asked.data(question)["status"] == "open" and asked.owed() == []
    said = [s for s in asked.store.read().list("signal") if s.data["kind"] == "answered_assistant"]
    assert {s.data["note"] for s in said} == {reversal.TAKEN_BACK}


@pytest.mark.parametrize("said", ["I don't know", "Spam", "Not mine", "No, that's not them."])
def test_an_answer_with_no_yes_in_it_has_what_is_recorded_put_back_once(asked, said):
    """What the answer means is the assistant's to say: it is asked once whether the answer really lets the mail in."""
    question = asked.asks()
    again = asked.answers(question, said)["request"]
    turns = iter([[asked.reply_owed()], []])
    sent = []

    def answer(task):
        sent.append(task.request)
        return json.dumps({"summary": "Read the mail.", "ops": next(turns)})

    set_responder(answer)
    made = process(asked.ws, asked.store, asked.cfg, Router(asked.cfg, asked.store, env={}), again, now=NOW)
    assert len(sent) == 2 and "record nothing from it" in sent[1]
    assert asked.store.read().get("changeset", made).data["ops"] == [] and asked.owed() == []


@pytest.mark.parametrize("said", ["Yes, that's them.", "That's my cousin"])
def test_a_plain_yes_is_never_asked_about_again(asked, said):
    asked.reads(asked.answers(asked.asks(), said)["request"], asked.reply_owed())
    assert not [sent for sent in asked.sent_to_ai if "record nothing from it" in sent] and len(asked.owed()) == 1


STRANGER = {"full_name": "Wren Harrow", "address": "wren.harrow@example.com"}


@pytest.fixture
def from_stranger(asked, monkeypatch):
    message = raw_mail.raw(
        sender=f"{STRANGER['full_name']} <{STRANGER['address']}>",
        to=f'"Person, The" <{MY_ADDRESS}>',
        at=raw_mail.hours_before(NOW, 4),
        body=ASK,
        key="ask-2",
    )
    (asked.mail,) = raw_mail.arrive(asked.ws, asked.cfg, asked.store, monkeypatch, message, now=NOW)
    asked.first = asked.request_of(asked.mail)
    return asked


def people_named(asked, name: str) -> list:
    return [p for p in asked.store.read().list("person") if p.data["full_name"] == name]


def test_a_sender_the_person_vouches_for_is_put_on_people_with_the_address_they_wrote_from(from_stranger):
    add = {"op": "person.add", "full_name": STRANGER["full_name"], "evidence": {"quote": "That's Wren Harrow"}}
    again = from_stranger.answers(from_stranger.asks(), "Yes. That's Wren Harrow, my cousin.")["request"]
    (outcome,) = from_stranger.reads(again, add)
    assert outcome["status"] == "applied", (outcome["reason"], outcome["problems"])
    (person,) = people_named(from_stranger, STRANGER["full_name"])
    assert STRANGER["address"] in str(person.data["how_to_reach"])


@pytest.mark.parametrize("said", ["Spam", "Maybe", "Yes, maybe that's Wren Harrow"])
def test_nobody_is_put_on_people_by_an_answer_that_is_no_plain_yes(from_stranger, said):
    """S-3274: however often the assistant insists."""
    add = {"op": "person.add", "full_name": STRANGER["full_name"], "evidence": {"quote": ASK}}
    again = from_stranger.answers(from_stranger.asks(), said)["request"]
    from_stranger.reads(again, add)
    assert people_named(from_stranger, STRANGER["full_name"]) == []


def test_nobody_is_put_on_people_when_the_answer_says_no(from_stranger):
    add = {"op": "person.add", "full_name": STRANGER["full_name"], "evidence": {"quote": ASK}}
    again = from_stranger.answers(from_stranger.asks(), "No, I don't know them")["request"]
    from_stranger.reads(again, add)
    assert people_named(from_stranger, STRANGER["full_name"]) == []


def test_what_the_answer_itself_says_is_the_persons_and_what_the_mail_says_is_not(asked):
    """One to-do is worded from the answer, the other from the mail though it quotes the answer."""
    from engine.origin import made_by_person

    again = asked.answers(asked.asks(), "Yes, that's them. Call the framer about the proofs.")["request"]
    mine = {"op": "action.add", "text": "Call the framer about the proofs", "owners": [asked.pm]}
    theirs = {"op": "action.add", "text": "Send the signed papers by Friday", "owners": [asked.pm]}
    outcomes = asked.reads(
        again,
        {**mine, "evidence": {"quote": "Call the framer about the proofs."}},
        {**theirs, "evidence": {"quote": "Yes, that's them."}},
    )
    view = asked.store.read()
    made = [view.get("action", o["records"][0]["id"]) for o in outcomes]
    assert [made_by_person(view, a) for a in made] == [True, False]
    assert [view.ledger(kind="action", record_id=a.id)[0]["trust"] for a in made] == ["trusted", "untrusted"]


def test_a_to_do_ended_by_the_second_reading_is_told_since_yesterday(asked):
    from engine import since_yesterday
    from engine.names import People

    here = "Booking the hall is done."
    asked.mail = asked.arrives("ask-3", here)
    asked.first = asked.request_of(asked.mail)
    book = {"op": "action.add", "text": "Book the hall", "owners": [asked.pm], "evidence": {"quote": here}}
    question = asked.asks(book)
    (todo,) = [a for a in asked.store.read().list("action") if a.data["text"] == "Book the hall"]
    again = asked.answers(question)["request"]
    close = {"op": "action.close", "id": todo.id, "evidence": {"quote": here}}
    (outcome,) = asked.reads(again, close)
    assert outcome["status"] == "applied", (outcome["reason"], outcome["problems"])
    plan = since_yesterday.listed(asked.ws, asked.store.read(), asked.cfg, People(asked.store, asked.cfg), NOW)
    assert todo.id in [e.record[1] for e in plan.to_look_over if e.record and e.act == "closed"]
