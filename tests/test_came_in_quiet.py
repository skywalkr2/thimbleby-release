"""Came in lists the mail that matters (S-2751, design 7.7): automatic mail that was read and gave the person nothing is
only counted, on one line that opens exactly those messages; and some mail is always listed, whatever its marks."""

from __future__ import annotations

import subprocess
import sys
from datetime import timedelta

import pytest

from engine.storage import WriteContext
from engine.today import arrived
from tests import test_came_in_totals as shared
from tests.test_came_in_totals import NOW, WATCH
from tests.test_sides import PERSONAL_ID

mailboxes, base, env = shared.mailboxes, shared.base, shared.env

PM = WriteContext(actor="pm", trust="trusted", op="test.mail")
SERVICE = "News <no-reply@example.com>"


class Box:
    def __init__(self, mailboxes):
        _, self.cfg, self.store = mailboxes
        self.count = 0

    def came(self, title="This week in review", *, ops=(), read=True, mail_kind=None, source="home", ago=60, **message):
        """One message of a mailbox, and what reading it gave."""
        self.count += 1
        key, at = f"m{self.count}", (NOW - timedelta(minutes=ago)).isoformat()
        marks = {"sender": SERVICE, "bulk": True, "categories": ["updates"], "participants": [], **message}
        snap = {"source": source, "key": key, "title": title, "seen_at": at, "content_hash": "0" * 64}
        with self.store.transaction() as tx:
            tx.create("snapshot", {**snap, "message": {"received": at, **marks}}, WATCH)
            watched = {"source": source, "key": key, "change": "new", "by_you": False}
            held = {"kind": "watched:fake", "title": title, "content_hash": "0" * 64, "trust": "untrusted"}
            saved = tx.create("source", {**held, "received_at": at, "watched": watched}, WATCH).id
            asked = {"task": "notes", "origin": "input", "source": saved, "created_at": at, "mail_kind": mail_kind}
            if not read:
                tx.create("request", {**asked, "state": "queued"}, WATCH)
                return key
            request = tx.create("request", {**asked, "state": "done"}, WATCH)
            made = {"summary": "Read it.", "request": request.id, "status": "applied", "trust": "untrusted"}
            change = tx.create("changeset", {**made, "ops": list(ops), "created_at": at}, WATCH).id
            tx.update("request", request.id, {"changeset": change}, WATCH, read_version=request.version)
        return key

    def listed(self, **asked):
        return arrived(self.store, self.cfg, NOW, **asked)


@pytest.fixture
def box(mailboxes):
    return Box(mailboxes)


MADE = {"index": 0, "op": {"op": "fact", "text": "The office is shut on Friday."}, "status": "applied", "group": "op0"}


def test_automatic_mail_that_gave_nothing_is_counted_and_the_line_opens_exactly_it(box):
    box.came("A letter", sender="Ana <ana@example.com>", bulk=None, categories=[])
    box.came("This week in review")
    box.came("New in the app", source="shop")
    inbox = box.listed()
    assert [i.title for i in inbox.items] == ["A letter"]
    assert (inbox.total, inbox.quiet, inbox.mailboxes) == (1, 2, {"home": 1})
    opened = box.listed(quiet=True)
    assert sorted(i.title for i in opened.items) == ["New in the app", "This week in review"]
    assert opened.total == opened.quiet == 2


def test_the_count_and_what_it_opens_follow_the_side_and_hold_every_one(box):
    box.cfg.ui.today.mail_max = 1
    for _ in range(3):
        box.came()
    box.came(source="shop")
    assert box.listed(side=PERSONAL_ID).quiet == 3
    assert len(box.listed(side=PERSONAL_ID, quiet=True).items) == 3, "never cut at the most the list holds"


@pytest.mark.parametrize(
    "message",
    [
        {"ops": [MADE]},
        {"read": False},
        {"mail_kind": "bill"},
        {"title": "New sign-in to your account"},
        {"title": "Your payment didn't go through"},
        {"title": "Final notice: respond by Friday"},
        {"title": "Your class was canceled"},
        {"title": "Couldn't deliver your message", "bulk": None, "automatic": "bounce"},
        {"bulk": None, "sender": "Hello <hello@example.net>"},
    ],
    ids=["it made something", "not read yet", "a bill", "a sign-in", "money", "an official notice", "a cancellation"]
    + ["my own mail came back", "the first one from a sender, to me alone"],
)
def test_what_is_always_listed_whatever_its_marks(box, message):
    box.came(**message)
    inbox = box.listed()
    assert (inbox.total, inbox.quiet) == (1, 0)


def test_mail_from_a_person_on_file_and_in_a_conversation_i_wrote_in_is_listed(box):
    with box.store.transaction() as tx:
        tx.create("person", {"full_name": "Riley Quinn", "how_to_reach": {"email": "riley@example.com"}}, PM)
    box.came("Out until Monday", sender="riley@example.com", bulk=None, automatic="auto_reply")
    mine = {"sender": "Me <me@example.com>", "message_id": "<mine@example.com>", "in_sent": True}
    box.came("A question", ago=3000, bulk=None, categories=[], **mine)
    box.came("Ticket 41 received", references=["<mine@example.com>"])
    inbox = box.listed()
    assert sorted(i.title for i in inbox.items) == ["Out until Monday", "Ticket 41 received"] and inbox.quiet == 0


def test_a_senders_second_message_to_me_alone_is_no_longer_its_first(box):
    box.came("Welcome", ago=3000, bulk=None)
    box.came("A tip for you", bulk=None)
    assert box.listed().quiet == 1


def test_what_a_message_says_of_itself_never_takes_it_out(box):
    box.came(
        "This is an automatic message, please ignore it", sender="Osric <osric@example.com>", bulk=None, categories=[]
    )
    assert (box.listed().total, box.listed().quiet) == (1, 0)


def test_the_rule_can_be_read_whichever_part_of_the_app_starts_first():
    """The AI layer, the day's lists and this rule read one another; none may need another to have been read before."""
    for first in ("engine.ai.router", "engine.came_in_quiet", "engine.late_cancellation"):
        done = subprocess.run(
            [sys.executable, "-c", f"import {first}"], capture_output=True, text=True, encoding="utf-8"
        )
        assert done.returncode == 0, done.stderr[-500:]
