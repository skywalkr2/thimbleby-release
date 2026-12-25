"""Who a reply goes to (S-1285): the address a message asks replies to when it has one, else its sender; a reply to
everyone adds the others on the message, never the person's own addresses. Addresses are generated."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine import reply_recipients
from engine.config.schema import WatchSource
from engine.workspace import init_workspace
from tests.conftest import DEMO_B

MINE = "me@example.com"
SENDER = "no-reply@example.com"
REAL = "pat.real@example.com"
OTHER = "kim.other@example.com"


class View:
    def __init__(self, hash_: str):
        self.hash_ = hash_

    def get(self, kind, ident):
        return SimpleNamespace(data={"content_hash": self.hash_}) if kind == "source" else None


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    cfg.workspace.user.accounts = [MINE]
    return ws, cfg


def saved(env, headers: str) -> View:
    ws, _ = env
    (ws.sources_dir / "h1.txt").write_text(f"{headers}\n\nCan you tell me when it ships?\n", encoding="utf-8")
    return View("h1")


def addresses(env, headers: str, action: str) -> list[tuple[str, str]]:
    ws, cfg = env
    view = saved(env, headers)
    return [(r["address"], r["role"]) for r in reply_recipients.of_message(ws, view, cfg, "s1", action)]


BASE = f"From: Booking System <{SENDER}>\nTo: {MINE}\nSubject: A question\n"


def test_a_reply_goes_to_the_reply_to_address_when_the_message_has_one(env):
    assert addresses(env, BASE + f"Reply-To: Pat Real <{REAL}>\n", "reply") == [(REAL, "to")]


def test_without_a_reply_to_the_reply_goes_to_the_sender(env):
    assert addresses(env, BASE, "reply") == [(SENDER, "to")]


def test_a_reply_to_that_is_the_persons_own_address_falls_back_to_the_sender(env):
    assert addresses(env, BASE + f"Reply-To: {MINE}\n", "reply") == [(SENDER, "to")]


def test_reply_to_everyone_takes_the_reply_to_in_place_of_the_sender_and_keeps_the_others(env):
    head = f"From: Booking System <{SENDER}>\nTo: {MINE}, {OTHER}\nCc: {SENDER}\nReply-To: {REAL}\nSubject: Q\n"
    assert addresses(env, head, "reply_all") == [(REAL, "to"), (OTHER, "to"), (SENDER, "cc")]


def test_a_reply_to_with_no_readable_address_is_ignored(env):
    assert addresses(env, BASE + "Reply-To: nobody at all\n", "reply") == [(SENDER, "to")]


def test_a_reply_to_a_message_the_person_sent_goes_to_its_original_to(env):
    head = f"From: Me <{MINE}>\nTo: Pat Real <{REAL}>, {MINE}\nCc: {OTHER}\nSubject: Q\n"
    assert addresses(env, head, "reply") == [(REAL, "to")]
    assert addresses(env, head, "reply_all") == [(REAL, "to"), (OTHER, "cc")]


def test_a_reply_to_the_persons_own_message_never_goes_to_where_they_asked_replies_to_go(env):
    head = f"From: Me <{MINE}>\nTo: {REAL}\nReply-To: {OTHER}\nSubject: Q\n"
    assert addresses(env, head, "reply") == [(REAL, "to")]


def test_a_reply_to_a_note_the_person_sent_only_to_themselves_names_nobody(env):
    assert addresses(env, f"From: {MINE}\nTo: {MINE}\nSubject: Q\n", "reply") == []


@pytest.mark.parametrize(
    "settings", [{"user": MINE}, {"user": "me-as-they-know-me", "from_address": MINE}], ids=["user", "from address"]
)
def test_an_address_the_person_reads_mail_at_is_theirs_though_nothing_else_says_so(env, settings):
    """Setup saves the person's name and nothing more: the mailbox they connected says which address is theirs."""
    _, cfg = env
    cfg.workspace.user.accounts = []
    head = f"From: Me <{MINE}>\nTo: Pat Real <{REAL}>, {MINE}\nCc: {OTHER}\nSubject: Q\n"
    assert addresses(env, head, "reply") == [(MINE, "to")]  # nothing yet says it is theirs
    cfg.watch.sources.append(WatchSource(id="work-mail", connector="mailbox", settings=settings))
    assert addresses(env, head, "reply") == [(REAL, "to")]
    assert addresses(env, head, "reply_all") == [(REAL, "to"), (OTHER, "cc")]
    assert addresses(env, BASE + f"Cc: {OTHER}\n", "reply_all") == [(SENDER, "to"), (OTHER, "cc")]
