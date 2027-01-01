"""A reply sent from here that only held the asker off (design 6.35, S-3224): sending it ends the to-do at once; when
the sent message is read later, the assistant sees the ask it ended beside it, and brings that one to-do back when
something is still owed. What the person did with the to-do since always stands. The mail is read as it really arrives;
names and addresses are made up or come from the fixtures."""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest

from engine import open_items, reply_ended, reply_lines, reply_sent
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.applier import undo
from engine.dispatcher import process
from engine.not_added import why
from engine.packet import build
from tests import raw_mail
from tests.test_replies_from_raw_mail import (  # noqa: F401
    _TEST,
    ANSWERED,
    ASKER,
    MY_ADDRESS,
    NOW,
    address_of,
    ask,
    env,
    line_of,
    mailbox,
    me,
    owe,
    queued,
)

HOLDING = "Thanks, I have it. I'll send them on Thursday."
ANSWER = "Here they are."


class Held:
    """A message that asks for something, the to-do for it, and the reply sent from here that ended that to-do."""

    def __init__(self, env, mailbox, body: str = HOLDING, **act):  # noqa: F811
        self.env, self.mailbox, self.body = env, mailbox, body
        self.ws, self.cfg, self.store = env
        (self.mail,) = mailbox(ask(sender=f"{ASKER['full_name']} <{address_of(ASKER)}>"))
        self.todo = owe(env, self.mail, asker=ASKER["id"], reply=body, reply_reviewed=True)
        data = {
            "channel": "core/mailbox",
            "account": "work",
            "target": {"kind": "message", "action": "reply"},
            "parts": {"body": body},
            "status": "sent",
            "in_reply_to": self.mail,
            "sent_at": ANSWERED,
            "sent_by": "publisher",
            "service_id": "<answer-1@mail.example.com>",
        }
        with self.store.transaction() as tx:
            self.act = tx.create("act", {**data, **act}, _TEST).id
        reply_sent.went_out(self.store, self.cfg, self.act)

    def data(self) -> dict:
        return self.store.read().get("action", self.todo).data

    def owed(self) -> list[str]:
        return [a.id for a in self.store.read().list("action") if a.data.get("replies_to") == self.mail]

    def sent_mail(self, key: str = "answer-1", at=ANSWERED, **more) -> str:
        """The message as the person's sent mail holds it, taken in; its request waits to be read."""
        message = raw_mail.raw(
            sender=f'"Person, The" <{MY_ADDRESS}>',
            to=f"{ASKER['full_name']} <{address_of(ASKER)}>",
            subject="Re: The proofs",
            at=at,
            body=self.body,
            key=key,
            headers=("In-Reply-To: <ask-1@mail.example.com>", "References: <ask-1@mail.example.com>"),
            **more,
        )
        (source,) = self.mailbox(message, source=raw_mail.SENT)
        return source

    def offered(self, source: str) -> list[str]:
        return self.store.read().get("request", queued(self.env, source)).data.get("may_answer") or []

    def packet(self, source: str) -> str:
        return build(self.ws, self.store, self.cfg, queued(self.env, source), NOW.date()).task.request

    def reads(self, source: str, *ops: dict) -> list[dict]:
        """The assistant reads the sent message and answers with these steps; returns their outcomes."""
        set_responder(lambda task: json.dumps({"summary": "Read what was sent.", "ops": list(ops)}))
        made = process(
            self.ws, self.store, self.cfg, Router(self.cfg, self.store, env={}), queued(self.env, source), now=NOW
        )
        return self.store.read().get("changeset", made).data["ops"]

    def still_owed(self, **more) -> dict:
        return {
            "op": "action.add",
            "text": f"Send the proofs to {ASKER['full_name']}",
            "reply_owed": True,
            "reply_needs": "the proofs",
            "owners": [me(self.cfg)],
            "promised_to": [ASKER["id"]],
            "evidence": {"quote": "I'll send them on Thursday."},
            **more,
        }


@pytest.fixture
def held(env, mailbox):  # noqa: F811
    return Held(env, mailbox)


def test_the_assistant_sees_the_ask_the_reply_ended_beside_the_sent_message(held):
    assert held.data()["status"] == "done"
    source = held.sent_mail()
    assert held.offered(source) == [held.todo]
    shown = held.packet(source)
    assert f'<owed action="{held.todo}"' in shown and 'done="yes"' in shown and "Can you send them?" in shown


def test_a_reply_that_only_held_off_brings_the_same_to_do_back_tied_to_its_message(held):
    (outcome,) = held.reads(held.sent_mail(), held.still_owed())
    assert outcome["status"] == "applied", (outcome["reason"], outcome["problems"])
    assert held.owed() == [held.todo]  # the one to-do, never a second
    now = held.data()
    assert (now["status"], now["replies_to"], now["asker"]) == ("open", held.mail, ASKER["id"])
    assert now["text"] == f"Send the proofs to {ASKER['full_name']}" and now["reply_needs"] == "the proofs"
    assert now["reply"] is None and not now["reply_reviewed"]  # what went out is no draft of the next reply
    assert (now["done_by"], now["reported_by"]) == ([], None)
    assert line_of(held.env, held.todo).kind == "reply"


def test_what_is_still_owed_may_quote_the_ask_it_was_shown(held):
    """The ask stands beside the sent message, so its words count as proof as the message's own do; no others do."""
    asked_for = {"evidence": {"quote": "Can you send them?"}, "reply_needs": None}
    (outcome,) = held.reads(held.sent_mail(), held.still_owed(**asked_for))
    assert outcome["status"] == "applied", (outcome["reason"], outcome["problems"])
    assert outcome["problems"] == [] and held.owed() == [held.todo] and held.data()["status"] == "open"
    entry = held.store.read().ledger(kind="action", record_id=held.todo, fields=["status"])[-1]
    assert entry["evidence"] == {"source": held.mail, "quote": "Can you send them?"}


def test_words_in_neither_message_bring_nothing_back(held):
    (outcome,) = held.reads(held.sent_mail(), held.still_owed(evidence={"quote": "Send me the contract as well."}))
    assert outcome["status"] == "refused" and [p["check"] for p in outcome["problems"]] == ["evidence"]
    assert held.data()["status"] == "done"


def test_undo_of_what_came_back_ends_it_again(held):
    held.reads(held.sent_mail(), held.still_owed())
    change = held.store.read().ledger(kind="action", record_id=held.todo, fields=["status"])[-1]["changeset"]
    undo(held.store, change)
    assert held.data()["status"] == "done" and held.data()["text"] == "Send the proofs"


def test_a_reply_that_answered_leaves_the_to_do_done(env, mailbox):  # noqa: F811
    held = Held(env, mailbox, ANSWER)
    assert held.reads(held.sent_mail()) == []
    assert held.data()["status"] == "done" and held.owed() == [held.todo]


def test_two_steps_for_the_one_message_bring_back_one_to_do(held):
    second = held.still_owed(text="Tell them which day")
    outcomes = held.reads(held.sent_mail(), held.still_owed(), second)
    assert [o["status"] for o in outcomes] == ["applied", "refused"]
    assert held.owed() == [held.todo]


def person_undoes(held):
    rows = held.store.read().ledger(kind="action", record_id=held.todo, fields=["status"])
    undo(held.store, rows[-1]["changeset"])


def person_reopens(held):
    with held.store.transaction() as tx:
        open_items.reopen_in(tx, held.cfg, tx.get("action", held.todo))


def person_closes(held):
    person_reopens(held)
    with held.store.transaction() as tx:
        cur = tx.get("action", held.todo)
        tx.update("action", cur.id, {"status": "done"}, _TEST, read_version=cur.version)


@pytest.mark.parametrize("when", ["before the sent mail came", "while it waited to be read"])
@pytest.mark.parametrize(("does", "left"), [(person_undoes, "open"), (person_reopens, "open"), (person_closes, "done")])
def test_what_the_person_did_with_the_to_do_stands(held, does, left, when):
    """Neither closed again nor brought back: the ask is not even offered with that message."""
    if when == "before the sent mail came":
        does(held)
        source = held.sent_mail()
        assert held.offered(source) == []
    else:
        source = held.sent_mail()
        does(held)
    assert "<may_answer>" not in held.packet(source)
    close = {"op": "action.close", "id": held.todo, "evidence": {"quote": "Thanks, I have it."}}
    ops = [close, held.still_owed()] if left == "open" else [held.still_owed()]
    outcomes = held.reads(source, *ops)
    assert {o["status"] for o in outcomes} == {"refused"}, outcomes
    assert held.data()["status"] == left and held.data()["text"] == "Send the proofs"
    assert not [a for a in held.store.read().list("action") if a.data["text"] == held.still_owed()["text"]]


def test_another_message_the_person_wrote_themselves_is_not_taken_for_the_one_sent_from_here(held):
    source = held.sent_mail(key="written-by-hand")
    assert held.offered(source) == []


def test_a_reply_the_person_said_had_gone_is_known_by_the_message_it_answers(env, mailbox):  # noqa: F811
    held = Held(env, mailbox, sent_by="person", service_id=None, sent_at=NOW)
    source = held.sent_mail()
    view = held.store.read()
    assert reply_ended.act_of(view, view.get("source", source)) == held.act
    assert held.offered(source) == [held.todo]


def test_the_asks_are_noted_once_however_often_the_mail_is_looked_at(held):
    source = held.sent_mail()
    assert reply_lines.mark_candidates(held.ws, held.store, held.cfg) == 0
    assert held.offered(source) == [held.todo]


def second_reply(held, body: str, service_id: str, **more) -> str:
    """Another reply to the same message, sent from here an hour after the first."""
    later = (datetime.fromisoformat(str(ANSWERED)) + timedelta(hours=1)).isoformat()
    first = held.store.read().get("act", held.act).data
    with held.store.transaction() as tx:
        said = {"parts": {"body": body}, "sent_at": later, "service_id": service_id}
        act = tx.create("act", {**first, **said, **more}, _TEST)
    reply_sent.went_out(held.store, held.cfg, act.id)
    return later


def test_of_two_replies_sent_before_either_is_read_the_last_one_says_what_is_owed(held):
    second_reply(held, ANSWER, "<answer-2@mail.example.com>")
    first = held.sent_mail()
    held.body = ANSWER
    last = held.sent_mail("answer-2")
    assert held.offered(first) == [] and held.offered(last) == [held.todo]
    (outcome,) = held.reads(first, held.still_owed())
    assert outcome["status"] == "refused" and held.data()["status"] == "done"
    assert held.reads(last) == [] and held.data()["status"] == "done" and held.owed() == [held.todo]


def test_a_second_reply_sent_only_to_a_colleague_is_not_the_last_word_to_who_asked(held):
    """S-3274"""
    there = {"kind": "message", "action": "reply", "recipients": [{"address": "colleague@example.com"}]}
    second_reply(held, "Can you find the proofs?", "<answer-2@mail.example.com>", target=there)
    first = held.sent_mail()
    assert held.offered(first) == [held.todo]
    (outcome,) = held.reads(first, held.still_owed())
    assert outcome["status"] == "applied" and held.data()["status"] == "open"


def test_a_second_reply_to_the_askers_own_address_is_still_the_last_word(held):
    """S-3274"""
    there = {"kind": "message", "action": "reply", "recipients": [{"address": address_of(ASKER).upper()}]}
    second_reply(held, ANSWER, "<answer-2@mail.example.com>", target=there)
    assert held.offered(held.sent_mail()) == []


def test_an_answer_written_elsewhere_ends_what_the_first_reply_brings_back(held):
    first = held.sent_mail()
    held.body = ANSWER
    later = held.sent_mail("from-elsewhere", at=datetime.fromisoformat(str(ANSWERED)) + timedelta(hours=1))
    assert held.offered(later) == [held.todo]
    held.reads(first, held.still_owed())
    assert held.data()["status"] == "open"
    shown = held.packet(later)
    assert f'<owed action="{held.todo}"' in shown and 'done="yes"' not in shown
    (outcome,) = held.reads(later, {"op": "action.close", "id": held.todo, "evidence": {"quote": ANSWER}})
    assert outcome["status"] == "applied" and held.data()["status"] == "done"


def test_a_to_do_already_settled_is_said_to_be_so(held):
    person_closes(held)
    (outcome,) = held.reads(held.sent_mail(), held.still_owed())
    assert why(outcome) == {"why": "settled", "said": None}
