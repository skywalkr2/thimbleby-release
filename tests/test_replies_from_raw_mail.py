"""Who a reply goes to, from the raw bytes of the message it answers (design 6.32): everyone on the message is there
however their names are written, a reply goes where the message asks for it, automatic mail never makes a reply owed,
and a draft to someone the records don't know waits to be read. Each message is read by the core's mailbox connector and
taken in by a read of its source."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine import audience, reply_lines, reply_recipients
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.channels import FakeChannel
from engine.connectors.mailbox import message_text
from engine.dispatcher import process
from engine.intake import hand_in
from engine.names import People
from engine.today_queue import queue
from tests import raw_mail
from tests import test_reply_lines as base
from tests.raw_mail import hours_before
from tests.test_publisher import api  # noqa: F401  (the API fixture)
from tests.test_reply_lines import _TEST, ASKER, DRAFT, MY_ADDRESS, NOW, address_of, me

env = base.env  # the reply tests' workspace: the person's own address is on their record

NO_REPLY = "no-reply@booking.example.com"
REAL = "front.desk@booking.example.com"
ASK = "Can you send them?"
ASKED, ANSWERED = hours_before(NOW, 5), hours_before(NOW, 1)
EVERYONE = {
    "sender": '"Lee, Kim" <kim.lee@example.com>',
    "to": f'"Person, The" <{MY_ADDRESS}>, "Smith, Ann" <ann.smith@example.com>',
    "cc": '"Jones, Bo" <bo.jones@example.com>, Cy Day <cy.day@example.com>',
}


@pytest.fixture
def mailbox(env, monkeypatch):
    ws, cfg, store = env

    def take(*messages: bytes, source: str = raw_mail.INBOX) -> list[str]:
        return raw_mail.arrive(ws, cfg, store, monkeypatch, *messages, now=NOW, source=source)

    return take


def going(env, source: str, action: str) -> list[tuple[str, str]]:
    ws, cfg, store = env
    return [(r["address"], r["role"]) for r in reply_recipients.of_message(ws, store.read(), cfg, source, action)]


def owe(env, source: str, *, asker: str | None = None, **more) -> str:
    """A reply owed for a saved message, as the assistant's own run leaves it."""
    _, cfg, store = env
    data = {
        "text": "Send the proofs",
        "owners": [{"person": me(cfg)}],
        "reply_owed": True,
        "replies_to": source,
        "asker": asker,
        "reply": DRAFT,
        "source": source,
        **more,
    }
    with store.transaction() as tx:
        return tx.create("action", data, _TEST).id


def line_of(env, action: str):
    ws, cfg, store = env
    (line,) = [x for x in queue(ws, store, cfg, NOW) if x.kind == "reply" and action in x.actions]
    return line


def queued(env, source: str) -> str:
    return next(r.id for r in env[2].read().list("request") if r.data.get("source") == source)


def ask(**more) -> bytes:
    return raw_mail.raw(**{"at": ASKED, "body": ASK, **EVERYONE, **more})


# ---- names written "Last, First" ------------------------------------------------------------------------------------


def test_reply_to_all_reaches_everyone_whose_name_is_written_last_first(env, mailbox):
    (source,) = mailbox(ask())
    assert going(env, source, "reply_all") == [
        ("kim.lee@example.com", "to"),
        ("ann.smith@example.com", "to"),
        ("bo.jones@example.com", "cc"),
        ("cy.day@example.com", "cc"),
    ]
    assert going(env, source, "reply") == [("kim.lee@example.com", "to")]


@pytest.mark.parametrize(
    "to",
    [
        '"Smith, Ann \\"Annie\\"" <ann.smith@example.com>',
        "=?utf-8?q?Smith=2C_Ann?= <ann.smith@example.com>",
        '"Smith, Ann (Print; Proofs)" <ann.smith@example.com>',
        "The proof group: ann.smith@example.com;",
        "<ann.smith@example.com>",
    ],
    ids=["a quoted nickname", "an encoded name", "a name with marks", "a group", "no name"],
)
def test_reply_to_all_reaches_a_person_however_their_name_is_written(env, mailbox, to):
    (source,) = mailbox(ask(to=to, cc=None))
    assert going(env, source, "reply_all") == [("kim.lee@example.com", "to"), ("ann.smith@example.com", "to")]


def test_a_name_that_holds_an_address_never_becomes_someone_the_reply_goes_to(env, mailbox):
    (source,) = mailbox(ask(sender='"Lee, other@example.net" <kim.lee@example.com>', to=MY_ADDRESS, cc=None))
    assert going(env, source, "reply_all") == [("kim.lee@example.com", "to")]


def test_the_people_on_a_message_are_known_however_their_names_are_written(env, mailbox):
    """The people a message was between may be told what it says; one left out is held back from it later."""
    ws, cfg, store = env
    (source,) = mailbox(ask())
    read = reply_lines.read_source(ws, store.read().get("source", source))
    assert [a.email for a in (*read.to, *read.cc)] == [
        MY_ADDRESS,
        "ann.smith@example.com",
        "bo.jones@example.com",
        "cy.day@example.com",
    ]
    text = (ws.sources_dir / f"{store.read().get('source', source).data['content_hash']}.txt").read_text(
        encoding="utf-8"
    )
    on_it = audience.people_of(text, People(store, cfg))
    assert {"ann.smith@example.com", "bo.jones@example.com"} <= set(on_it)


# ---- where the message asks for replies -----------------------------------------------------------------------------


def test_a_reply_goes_where_the_message_asks_for_it_and_not_to_the_no_reply_address(env, mailbox):
    (source,) = mailbox(ask(sender=f"Booking <{NO_REPLY}>", headers=(f'Reply-To: "Desk, Front" <{REAL}>',)))
    assert going(env, source, "reply") == [(REAL, "to")]
    everyone = going(env, source, "reply_all")
    assert everyone[0] == (REAL, "to") and NO_REPLY not in dict(everyone)
    assert {a for a, _ in everyone[1:]} == {"ann.smith@example.com", "bo.jones@example.com", "cy.day@example.com"}


def test_the_line_says_where_the_reply_goes_when_the_message_asks_for_it_elsewhere(env, mailbox):
    asker = f"{ASKER['full_name']} <{address_of(ASKER)}>"
    elsewhere, same, plain = mailbox(
        ask(sender=asker, headers=(f"Reply-To: {REAL}",), key="elsewhere", subject="One"),
        ask(sender=asker, headers=(f"Reply-To: {address_of(ASKER)}",), key="same", subject="Two"),
        ask(sender=asker, key="plain", subject="Three"),
    )
    assert line_of(env, owe(env, elsewhere, asker=ASKER["id"])).reply_address == REAL
    for source in (same, plain):
        assert line_of(env, owe(env, source, asker=ASKER["id"])).reply_address is None


def test_a_reply_never_goes_to_the_persons_own_address_named_as_the_reply_address(env, mailbox):
    (source,) = mailbox(ask(headers=(f"Reply-To: {MY_ADDRESS}",)))
    assert going(env, source, "reply") == [("kim.lee@example.com", "to")]
    assert line_of(env, owe(env, source)).reply_address is None


def test_words_in_the_body_that_look_like_a_reply_address_line_change_nothing(env, mailbox):
    (source,) = mailbox(ask(body=f"Reply-To: other@example.net\n\n{ASK}"))
    assert going(env, source, "reply") == [("kim.lee@example.com", "to")]


# ---- what the person sees and approves ------------------------------------------------------------------------------


@pytest.fixture
def screen(api, monkeypatch):  # noqa: F811
    """The act tests' workspace, whose mailbox takes a message in and whose stand-in channel carries the reply."""
    from engine.workspace import Workspace

    ws = Workspace(Path(api.store.path).parent)
    api.cfg.workspace.user.accounts.append(MY_ADDRESS)
    api.cfg.watch.acting.append(f"mailbox:{raw_mail.INBOX}")
    api.fake = FakeChannel(accounts=("mailbox",))
    api.store.plugins.core_channels["fake"] = api.fake.registration()
    api.store.plugins.core_channels.pop("mailbox")

    def drafted(message: bytes, action: str) -> dict:
        (source,) = raw_mail.arrive(ws, api.cfg, api.store, monkeypatch, message, now=NOW)
        body = {"kind": "message", "action": action, "in_reply_to": source, "parts": {"subject": "Re", "body": "Yes."}}
        made = api.post("/api/acts", json=body)
        assert made.status_code == 200, made.text
        return made.json()

    api.drafted = drafted
    return api


def test_the_person_sees_everyone_and_the_reply_address_before_the_yes_and_it_goes_to_exactly_them(screen):
    message = ask(sender=f'"Desk, Booking" <{NO_REPLY}>', headers=(f"Reply-To: {REAL}",))
    shown = screen.drafted(message, "reply_all")
    everyone = [REAL, "ann.smith@example.com", "bo.jones@example.com", "cy.day@example.com"]
    assert [r["address"] for r in shown["recipients"]] == everyone
    assert (shown["reply_from"], shown["reply_address"]) == (NO_REPLY, REAL)
    assert all("untrusted" in r["reasons"] or r["reasons"] for r in shown["recipients"])  # each needs a look first
    unseen = screen.post(f"/api/acts/{shown['id']}/send", json={"fingerprint": shown["fingerprint"]})
    assert unseen.status_code == 409 and screen.fake.delivered == []
    keys = [r["key"] for r in shown["recipients"]]
    sent = screen.post(
        f"/api/acts/{shown['id']}/send", json={"fingerprint": shown["fingerprint"], "acknowledged": keys}
    )
    assert sent.status_code == 200 and sent.json()["status"] == "sent"
    ((act, _),) = screen.fake.delivered
    assert [r.address for r in act.recipients] == everyone


@pytest.mark.parametrize("headers", [(), ("Reply-To: KIM.LEE@example.com",)], ids=["none", "the sender's own"])
def test_nothing_is_said_of_a_reply_address_when_the_reply_goes_to_the_sender(screen, headers):
    shown = screen.drafted(ask(headers=headers), "reply")
    assert [r["address"].casefold() for r in shown["recipients"]] == ["kim.lee@example.com"]
    assert shown["reply_from"] is None and shown["reply_address"] is None


# ---- an address that can't be read (S-2427) --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "written"),
    [
        ("{}, Cy Day <cy.day@example.com>", "Dana Cole <dana.cole>"),
        ("{}, Cy Day <cy.day@example.com>", "Dana Cole <dana.cole at example.com>"),
        ("{}, Cy Day <cy.day@example.com>", "Cole <dana@@example.com>"),
        ("{}, Cy Day <cy.day@example.com>", "dana.cole@"),
        ("Cy Day <cy.day@example.com>, {}", "Dana Cole"),
    ],
)
def test_a_reply_to_everyone_says_who_it_leaves_out_before_the_yes(screen, line, written):
    """The one whose address can't be read is named as the mail wrote them; the others still get the reply."""
    shown = screen.drafted(ask(cc=line.format(written)), "reply_all")
    assert [r["address"] for r in shown["recipients"]] == [
        "kim.lee@example.com",
        "ann.smith@example.com",
        "cy.day@example.com",
    ]
    assert shown["left_out"] == [written]


def test_nobody_is_said_to_be_left_out_of_a_reply_that_reaches_them_all(screen):
    assert screen.drafted(ask(), "reply_all")["left_out"] == []
    assert screen.drafted(ask(cc="Dana Cole <dana.cole>", key="ask-2"), "reply")["left_out"] == []
    assert screen.drafted(ask(cc="undisclosed-recipients:;", key="ask-3"), "reply_all")["left_out"] == []


def test_todays_reply_line_says_who_a_reply_to_everyone_would_leave_out(env, mailbox):
    odd, plain = mailbox(ask(cc="Dana Cole <dana.cole>"), ask(key="ask-2"))
    assert line_of(env, owe(env, odd, asker=ASKER["id"])).reply_leaves_out == ["Dana Cole <dana.cole>"]
    assert line_of(env, owe(env, plain, asker=ASKER["id"])).reply_leaves_out == []


# ---- a message attached to a message, or handed in as a file --------------------------------------------------------


def test_a_message_handed_in_as_a_file_keeps_its_reply_address_and_its_automatic_mark(env):
    ws, cfg, store = env
    text = message_text(ask(sender=f"Booking <{NO_REPLY}>", headers=(f'Reply-To: "Desk, Front" <{REAL}>',)))
    handed = hand_in(ws, store, pasted=text, now=NOW)
    assert going(env, handed.source, "reply") == [(REAL, "to")]
    away = message_text(ask(headers=("Auto-Submitted: auto-replied",), subject="Away until Monday"))
    assert "no reply is owed" in reply_lines.refusal(store.read(), cfg, away, NOW)


# ---- automatic mail -------------------------------------------------------------------------------------------------


def hand_back_a_reply(env, source: str) -> dict:
    """Let the assistant read the message's own request and answer that a reply is owed; returns the op's outcome."""
    ws, cfg, store = env
    op = {
        "op": "action.add",
        "text": "Send the proofs",
        "reply": DRAFT,
        "reply_owed": True,
        "owners": [me(cfg)],
        "evidence": {"quote": ASK},
    }
    set_responder(lambda task: json.dumps({"summary": "A reply is owed.", "ops": [op]}))
    changeset = process(ws, store, cfg, Router(cfg, store, env={}), queued(env, source), now=NOW)
    (outcome,) = store.read().get("changeset", changeset).data["ops"]
    return outcome


@pytest.mark.parametrize(
    "mark",
    [("Auto-Submitted: auto-replied",), ("X-Autoreply: yes",), ("Auto-Submitted: auto-generated",)],
    ids=["an out-of-office answer", "a service's own mark", "a program's own mail"],
)
def test_automatic_mail_never_becomes_a_reply_owed(env, mailbox, mark):
    (source,) = mailbox(ask(headers=mark, subject="Away until Monday"))
    outcome = hand_back_a_reply(env, source)
    assert outcome["status"] == "applied"  # what it asks for is kept as a plain to-do
    assert not [a for a in env[2].read().list("action") if a.data.get("reply_owed")]


@pytest.mark.parametrize(
    "mark",
    [("Auto-Submitted: no",), ("Auto-Submitted: auto-generated", f"Reply-To: {REAL}")],
    ids=["marked as written by a person", "a form a person filled in"],
)
def test_mail_a_person_wrote_can_still_be_a_reply_owed(env, mailbox, mark):
    (source,) = mailbox(ask(headers=mark))
    assert hand_back_a_reply(env, source)["status"] == "applied"


# ---- a blind copy, and an asker nobody knows ------------------------------------------------------------------------


def test_a_blind_copy_is_read_and_a_strangers_draft_waits_and_names_them(env, mailbox):
    (source,) = mailbox(ask(to=None, cc=None))
    line = line_of(env, owe(env, source))
    assert (line.sender, line.sender_unsaid) == ("Lee, Kim", None)
    assert line.reply is None and line.reply_unread == DRAFT
    assert going(env, source, "reply") == [("kim.lee@example.com", "to")]


def test_a_blind_copy_from_someone_known_keeps_its_draft_ready(env, mailbox):
    (source,) = mailbox(ask(sender=f"{ASKER['full_name']} <{address_of(ASKER)}>", to=None, cc=None))
    line = line_of(env, owe(env, source, asker=ASKER["id"]))
    assert line.reply == DRAFT and line.reply_unread is None and line.sender_unsaid is None


@pytest.mark.parametrize("sender", [None, ""], ids=["no From line", "an empty From line"])
def test_a_message_that_names_nobody_holds_its_draft_and_says_so(env, mailbox, sender):
    (source,) = mailbox(ask(sender=sender))
    line = line_of(env, owe(env, source))
    assert line.reply is None and line.reply_unread == DRAFT
    assert line.sender is None and line.sender_unsaid is True


def test_a_saved_input_that_is_no_message_holds_its_draft_and_says_so(env, mailbox):
    ws, _, store = env
    (source,) = mailbox(ask())
    digest = store.read().get("source", source).data["content_hash"]
    (ws.sources_dir / f"{digest}.txt").write_text("Only some words, with no header lines.", encoding="utf-8")
    line = line_of(env, owe(env, source))
    assert line.reply is None and line.reply_unread == DRAFT and line.sender_unsaid is True


def test_a_draft_the_person_has_read_stays_ready_whoever_asked(env, mailbox):
    (source,) = mailbox(ask(to=None, cc=None))
    line = line_of(env, owe(env, source, reply_reviewed=True))
    assert line.reply == DRAFT and line.reply_unread is None


# ---- matching what the person sent ----------------------------------------------------------------------------------


def answer(to: str, *, subject="Re: The proofs", at=ANSWERED, key="answer-1", headers=()) -> bytes:
    sender = f'"Person, The" <{MY_ADDRESS}>'
    return raw_mail.raw(
        sender=sender, to=to, subject=subject, at=at, body="They are on their way.", key=key, headers=headers
    )


def may_answer(env, source: str) -> list[str]:
    request = env[2].read().get("request", queued(env, source))
    return list(request.data.get("may_answer") or [])


def match(env) -> int:
    ws, cfg, store = env
    return reply_lines.mark_candidates(ws, store, cfg)


@pytest.mark.parametrize(
    "to",
    ['"Lee, Kim" <kim.lee@example.com>', "kim.lee@example.com", "KIM.LEE@Example.com"],
    ids=["named", "bare", "case"],
)
def test_what_the_person_sent_to_somebody_not_on_file_is_matched_by_the_messages_own_address(env, mailbox, to):
    (source,) = mailbox(ask())
    action = owe(env, source)
    (sent,) = mailbox(answer(to), source=raw_mail.SENT)
    assert may_answer(env, sent) == [action]
    assert env[2].read().get("action", action).data["status"] == "open"  # the assistant reads it; no rule closes it


def test_what_the_person_sent_to_the_reply_address_is_matched(env, mailbox):
    (source,) = mailbox(ask(sender=f"Booking <{NO_REPLY}>", headers=(f"Reply-To: {REAL}",)))
    action = owe(env, source)
    (sent,) = mailbox(answer(REAL), source=raw_mail.SENT)
    assert may_answer(env, sent) == [action]


@pytest.mark.parametrize(
    "message",
    [
        answer("someone.else@example.com"),
        answer(MY_ADDRESS),
        answer("kim.lee@example.com", at=hours_before(NOW, 9)),
        answer("kim.lee@example.com", subject="Lunch on Friday"),
    ],
    ids=["to someone else", "to the person themselves", "sent before the ask", "about something else"],
)
def test_other_mail_the_person_sent_is_not_matched(env, mailbox, message):
    (source,) = mailbox(ask())
    owe(env, source)
    (sent,) = mailbox(message, source=raw_mail.SENT)
    assert may_answer(env, sent) == []


def test_each_waiting_sent_message_is_opened_once_and_one_already_read_not_at_all(env, mailbox, monkeypatch):
    _, _, store = env
    asks = mailbox(*(ask(key=f"ask-{n}", subject=f"Proof {n}") for n in range(4)))
    for source in asks:
        owe(env, source)
    sent = mailbox(
        *(answer("kim.lee@example.com", key=f"answer-{n}", subject=f"Re: Proof {n}") for n in range(3)),
        source=raw_mail.SENT,
    )
    read_already = queued(env, sent[0])
    with store.transaction() as tx:
        found = tx.get("request", read_already)
        tx.update("request", read_already, {"state": "done"}, _TEST, read_version=found.version)
    opened: list[str] = []
    real = reply_lines._read_source
    monkeypatch.setattr(reply_lines, "_read_source", lambda ws, source: opened.append(source.id) or real(ws, source))
    match(env)
    assert sorted(opened) == sorted([*asks, *sent[1:]])


def test_with_nothing_the_person_sent_waiting_no_message_is_opened(env, mailbox, monkeypatch):
    (source,) = mailbox(ask())
    owe(env, source)
    monkeypatch.setattr(reply_lines, "_read_source", lambda ws, source: pytest.fail("a message was opened"))
    assert match(env) == 0
