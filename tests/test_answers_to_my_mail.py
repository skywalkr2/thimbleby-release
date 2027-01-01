"""A message on a conversation the person has sent mail in is always read (S-2952): it may be the answer a to-do waits
for, however much its subject, its sender's address or its bulk marks look like a notice."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
import yaml

from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.config import load_config
from engine.dispatcher import process
from engine.storage import Store, WriteContext
from engine.watch import due, refresh
from engine.workspace import init_workspace
from tests.conftest import DEMO_B
from tests.test_set_aside import NOW, mail

ME, ORDERS_AT = "avery@example.com", "no-reply@supplier.example.com"
SORTINGS = pytest.mark.parametrize("sorting", ["ai", "rules"])
QUESTION = "Can you send the lamp again? The first one came broken."
ANSWER = "The new lamp was sent to you today."
BY_HAND = WriteContext("pm", "trusted", "test")
MADE = WriteContext("assistant", "trusted", "test")


class Box:
    """An inbox and the sent mail of one mailbox, read when the test says so, with a stand-in assistant that sorts
    every message it is shown as sales."""

    def __init__(self, tmp_path, sorting="rules", **watch):
        self.ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
        self.items, self.watch = {"inbox": [], "sent": []}, {"sorting": sorting, **watch}
        self.now, self.sorted, self.packet = NOW, [], ""
        self.write()
        self.store = Store(self.ws.db_path, cfg=self.cfg)

    def write(self):
        sources = [
            {
                "id": name,
                "connector": "fake",
                "label": name.title(),
                "first_run": "all",
                "settings": {"items": items},
                **({"role": "sent"} if name == "sent" else {}),
            }
            for name, items in self.items.items()
        ]
        path = self.ws.config_dir / "watch.yaml"
        path.write_text(yaml.safe_dump({"version": 1, "sources": sources, **self.watch}), encoding="utf-8")
        self.cfg = load_config(self.ws.config_dir, env={})

    @property
    def me(self):
        return self.cfg.workspace.user.person

    def puts(self, source, key, sender, subject, body, hours, **header):
        item = mail(key, sender, subject=subject, body=body, hours=hours)
        item["message"] |= {"message_id": f"<{key}@example.com>", **header}
        if to := header.get("participants"):
            item["text"] = item["text"].replace("\nSubject:", f"\nTo: {', '.join(to)}\nSubject:", 1)
        self.items[source].append(item)
        self.write()

    def asks_the_supplier(self, hours=30, **header):
        to = {"participants": [f"Orders <{ORDERS_AT}>"], **header}
        self.puts("sent", "q1", ME, "The lamp", QUESTION, hours, **to)

    def is_answered(self, subject="Order confirmation 4471", hours=5, body=ANSWER, **header):
        marks = {"bulk": True, "categories": ["promotions"], "references": ["<q1@example.com>"], **header}
        self.puts("inbox", "a1", ORDERS_AT, subject, body, hours, **marks)

    def read(self, source, *ops):
        """Read a source, and let the assistant answer each message it is handed with these steps. What became of
        them; None when nothing was handed in."""
        self.now += timedelta(minutes=5)
        before = {r.id for r in self.store.read().list("request")}

        def respond(task):
            if task.kind != "notes":
                rows = [json.loads(line) for line in task.request.splitlines() if line.startswith("{")]
                self.sorted += [r["subject"] for r in rows]
                return json.dumps({"answers": [{"id": r["id"], "answer": "sales"} for r in rows]})
            self.packet = f"{task.request}\n{task.stable}"
            return json.dumps({"summary": "Read it.", "ops": list(ops)})

        set_responder(respond)
        try:
            refresh(self.ws, self.store, self.cfg, source, self.now)
            handed = [
                r for r in self.store.read().list("request") if r.id not in before and r.data["state"] == "queued"
            ]
            done = None
            for request in handed:
                router = Router(self.cfg, self.store, env={})
                change = process(self.ws, self.store, self.cfg, router, request.id, now=self.now)
                done = self.store.read().get("changeset", change).data["ops"]
            return done
        finally:
            set_responder(None)

    def waits(self):
        """The to-do the person's question makes, on hold until it is answered."""
        op = {"op": "action.add", "text": "Get the lamp sent again", "owners": [self.me]}
        done = self.read("sent", {**op, "waiting_for": "the new lamp", "evidence": {"quote": QUESTION}})
        return done[0]["records"][0]["id"]

    def todo(self, record_id):
        return self.store.read().get("action", record_id).data

    def aside(self):
        return [s.data["title"] for s in self.store.read().list("snapshot") if s.data.get("set_aside")]


@pytest.fixture
def box(tmp_path):
    made = []

    def make(**options):
        made.append(Box(tmp_path, **options))
        return made[-1]

    yield make
    for each in made:
        each.store.close()


@SORTINGS
def test_an_answer_that_looks_like_an_order_notice_takes_the_to_do_off_hold(box, sorting):
    box = box(sorting=sorting)
    box.asks_the_supplier()
    todo = box.waits()
    assert box.todo(todo).get("on_hold")
    box.is_answered()
    done = box.read("inbox", {"op": "action.unhold", "id": todo, "evidence": {"quote": ANSWER}})
    assert done is not None and done[0]["status"] == "applied", done and done[0]["reason"]
    assert not box.todo(todo).get("on_hold")
    assert "a conversation the user has sent mail in" in box.packet
    assert 0 < box.packet.find(QUESTION) < box.packet.find(ANSWER), "what it answers is shown before it"
    assert box.sorted == [] and box.aside() == []


@SORTINGS
@pytest.mark.parametrize(
    "header",
    [{"references": ["<other@example.com>"]}, {"references": []}],
    ids=["another conversation", "none it names"],
)
def test_the_same_notice_on_no_conversation_of_theirs_is_set_aside_as_before(box, sorting, header):
    box = box(sorting=sorting)
    box.asks_the_supplier()
    box.waits()
    box.is_answered(subject="Summer sale", **header)
    assert box.read("inbox") is None and box.aside() == ["Summer sale"]


@SORTINGS
@pytest.mark.parametrize(
    "asked, answered",
    [
        ({"references": ["<first@example.com>"]}, {"references": ["<first@example.com>", "<between@example.com>"]}),
        ({}, {"references": [], "subject": "Re: The lamp"}),
    ],
    ids=["both follow the first message", "a header that names none"],
)
def test_a_message_further_on_or_without_a_reference_is_read_too(box, sorting, asked, answered):
    box = box(sorting=sorting)
    box.asks_the_supplier(**asked)
    box.waits()
    box.is_answered(**answered)
    assert box.read("inbox") is not None and box.aside() == []


@pytest.mark.parametrize("subject, sender", [("The lamp", ORDERS_AT), ("Re: The lamp", "deals@example.net")])
def test_a_subject_alone_makes_no_conversation(box, subject, sender):
    """A notice that only bears the subject, or an answer from somebody who was never written to."""
    box = box()
    box.asks_the_supplier()
    box.waits()
    box.puts(
        "inbox",
        "a1",
        sender,
        subject,
        "Everything must go.",
        5,
        bulk=True,
        participants=["All <all@example.net>", "Sales <s@example.net>"],
    )
    assert box.read("inbox") is None and box.aside() == [subject]


@SORTINGS
def test_the_persons_own_rule_still_wins(box, sorting):
    rule = {"kind": "sender-rule", "params": {"senders": [ORDERS_AT]}, "name": "Supplier", "set_aside": "notices"}
    box = box(sorting=sorting, triage=[rule])
    box.asks_the_supplier()
    box.waits()
    box.is_answered()
    assert box.read("inbox") is None and box.aside() == ["Order confirmation 4471"]


@SORTINGS
def test_an_automatic_reply_is_read_and_still_known_as_one(box, sorting):
    box = box(sorting=sorting)
    box.asks_the_supplier()
    todo = box.waits()
    box.is_answered(subject="We got your message", body="We answer within two days.", automatic="auto_reply")
    assert box.read("inbox") == []
    assert "an automatic reply to mail the user sent" in box.packet
    (saved,) = [s for s in box.store.read().list("source") if s.data["title"] == "We got your message"]
    assert saved.data["watched"]["automatic"] == "auto_reply" and box.todo(todo).get("on_hold")


def test_sent_mail_is_read_first_so_an_answer_read_in_the_same_pass_is_known(box):
    box = box()
    assert [s.id for s in box.cfg.watch.sources] == ["inbox", "sent"]
    assert due(box.store, box.cfg, box.now) == ["sent", "inbox"]


@pytest.mark.parametrize("why", ["forged", "somebody else", "put on hold by hand"])
def test_only_the_one_they_asked_ends_the_wait_without_a_question(box, why):
    box = box()
    box.asks_the_supplier()
    todo = box.waits()
    if why == "put on hold by hand":
        with box.store.transaction() as tx:
            hold = {**box.todo(todo)["on_hold"], "waiting_for": "the new lamp and its bill"}
            tx.update("action", todo, {"on_hold": hold}, BY_HAND, read_version=tx.get("action", todo).version)
    box.is_answered(**({"sender_verified": False} if why == "forged" else {}))
    if why == "somebody else":
        sender = "desk@elsewhere.example.net"
        box.items["inbox"][-1] |= {"author": f"Someone <{sender}>"}
        box.items["inbox"][-1]["message"]["sender"] = f"Someone <{sender}>"
        box.write()
    done = box.read("inbox", {"op": "action.unhold", "id": todo, "evidence": {"quote": ANSWER}})
    assert done[0]["status"] == "held" and box.todo(todo).get("on_hold")


@SORTINGS
@pytest.mark.parametrize("subject", ["[#4521] Re: The lamp", "Re: [Ticket 4521] The lamp", "[Case 4521] The lamp"])
def test_a_help_desks_answer_with_its_own_number_in_the_subject_is_read(box, sorting, subject):
    """S-3268: marked as bulk, and with no reference to what it answers."""
    box = box(sorting=sorting)
    box.asks_the_supplier()
    todo = box.waits()
    box.is_answered(subject=subject, references=[])
    done = box.read("inbox", {"op": "action.unhold", "id": todo, "evidence": {"quote": ANSWER}})
    assert done is not None and done[0]["status"] == "applied", done and done[0]["reason"]
    assert box.aside() == []


def test_an_answer_to_a_subject_with_the_persons_own_number_is_read(box):
    """S-3278: the number in brackets is the person's, so it stands in both subjects."""
    box = box()
    box.puts("sent", "q1", ME, "[PO 4521] The lamp", QUESTION, 30, participants=[f"Orders <{ORDERS_AT}>"])
    todo = box.waits()
    box.is_answered(subject="Re: [PO 4521] The lamp", references=[])
    done = box.read("inbox", {"op": "action.unhold", "id": todo, "evidence": {"quote": ANSWER}})
    assert done is not None and done[0]["status"] == "applied", done and done[0]["reason"]


@pytest.mark.parametrize("subject", ["[Lamps] The lamp", "The lamp", "[#4521] Another lamp"])
def test_a_tag_with_no_number_or_another_subject_is_no_answer(box, subject):
    """S-3268"""
    box = box()
    box.asks_the_supplier()
    box.waits()
    box.is_answered(subject=subject, references=[])
    assert box.read("inbox") is None and box.aside() == [subject]


@pytest.mark.parametrize(
    "automatic, body, told",
    [
        ("generated", "We received your request.", "a program sent it"),
        ("auto_reply", "We received your request.", "an automatic reply to mail the user sent"),
        ("bounce", "Your message wasn't delivered.", "mail the user sent did not arrive"),
    ],
)
def test_what_a_program_sends_ends_no_wait_by_itself(box, automatic, body, told):
    """S-3268"""
    box = box()
    box.asks_the_supplier()
    todo = box.waits()
    box.is_answered(subject="Re: The lamp", body=body, automatic=automatic)
    done = box.read("inbox", {"op": "action.unhold", "id": todo, "evidence": {"quote": body}})
    assert told in " ".join(box.packet.split())
    assert done[0]["status"] == "held" and box.todo(todo).get("on_hold")


FROM_ELSEWHERE = "from an address the user did not write to"


def test_an_answer_from_another_address_read_before_the_persons_own_mail_is_told_of(box):
    """S-3268: the assistant is shown it and told to ask, so the wait doesn't stand without a word."""
    box = box()
    box.asks_the_supplier()
    box.puts("inbox", "a1", "sam.example@gmail.com", "Re: The lamp", ANSWER, 5, references=["<q1@example.com>"])
    box.read("inbox")
    todo = {"op": "action.add", "text": "Get the lamp sent again", "owners": [box.me], "waiting_for": "the new lamp"}
    ask = {
        "op": "question.add",
        "to": "me",
        "title": "Is the message from sam.example@gmail.com the answer?",
        "text": "A message from sam.example@gmail.com came after you asked for the lamp. Is it the answer?",
        "asks_about": "other",
        "would_change": {"what": "field", "record": "$new:0", "field": "notes"},
    }
    done = box.read("sent", {**todo, "evidence": {"quote": QUESTION}}, ask)
    told = " ".join(box.packet.split())
    assert FROM_ELSEWHERE in told and ANSWER in told and "sam.example@gmail.com" in told
    assert "ask the user one question" in told and '"to": "me"' in told
    assert [step["status"] for step in done] == ["applied", "applied"]


@pytest.mark.parametrize(
    "sender, header",
    [
        (ORDERS_AT, {"references": ["<q1@example.com>"]}),
        ("sam.example@gmail.com", {"references": ["<q1@example.com>"], "automatic": "generated"}),
        ("sam.example@gmail.com", {"references": ["<another@example.com>"]}),
        (ME, {"references": ["<q1@example.com>"], "in_sent": True}),
    ],
    ids=["the one they wrote to", "a program", "another conversation", "the person"],
)
def test_no_other_message_is_shown_as_from_an_address_they_did_not_write_to(box, sender, header):
    """S-3268"""
    box = box()
    box.asks_the_supplier()
    box.puts("inbox", "a1", sender, "Re: The lamp", ANSWER, 5, **header)
    box.read("inbox")
    box.waits()
    assert FROM_ELSEWHERE not in " ".join(box.packet.split())


@pytest.mark.parametrize("word", ["No", "ok"])
def test_a_mail_that_says_only_a_short_word_answers_the_question_it_replies_to(box, word):
    """S-3272: two letters are quoted when they are all the sender wrote."""
    box = box()
    who = next(p for p in box.store.read().list("person") if p.id != box.me and p.data.get("how_to_reach"))
    address = next(iter(who.data["how_to_reach"].values()))
    address = address if isinstance(address, str) else address[0]
    with box.store.transaction() as tx:
        asked = tx.create("question", {"to": who.id, "title": "Is the lamp paid for?", "projects": ["PRJ-1"]}, MADE).id
    box.puts("sent", "q1", ME, "The lamp", "Is the lamp paid for?", 30, participants=[address])
    box.read("sent")
    box.puts("inbox", "a1", address, "Re: The lamp", f"{word}.", 5, references=["<q1@example.com>"])
    done = box.read("inbox", {"op": "question.done", "id": asked, "answer": f"{word}.", "evidence": {"quote": word}})
    assert done is not None and done[0]["status"] == "applied", done and (done[0]["reason"], done[0]["problems"])
    assert box.store.read().get("question", asked).data["status"] == "answered"
