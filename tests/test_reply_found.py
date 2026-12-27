"""A drafted reply is easy to find and its sender is named (design 6.7, 6.35, 7.7): it stands above what is only
suggested, right under the question of who it is from while that is asked, opens from the change that drafted it and
from its own to-do, and a pasted message is read as one also when no empty line follows its header. Names and ids come
from the fixtures and from the made-up sender here."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import whose
from engine.names import People
from engine.reply_lines import header_lines, leading_headers, plan, read_message
from engine.storage import WriteContext
from engine.today_queue import GROUPS, KINDS, Line, _rank
from tests import test_sides as shared
from tests.test_ask_first import mail, read
from tests.test_sides import NOW

base, env = shared.base, shared.env
WRITE = WriteContext("engine", "trusted", "test.reply-found")

SENDER = "Wren Aldous"
ASK = "Hi, when did the harbor proofs go to the printer?"
TO_DO = "Reply to Wren Aldous about when the harbor proofs went out"
DRAFT = "They went out on December 1."
OWED = {"text": TO_DO, "reply_owed": True, "reply": DRAFT}
PASTES = {
    "no empty line": f"From: {SENDER}\nSubject: Harbor proofs\n{ASK}",
    "no subject": f"From: {SENDER}\n{ASK}",
    "an empty line": f"From: {SENDER}\nSubject: Harbor proofs\n\n{ASK}",
}


@pytest.fixture
def client(env):
    ws, cfg, _ = env
    app = create_app(ws, cfg, "t", start_worker=False)
    app.state.worker.now = lambda: NOW
    return TestClient(app, headers={"Authorization": "Bearer t"})


@pytest.mark.parametrize("text", PASTES.values(), ids=PASTES)
def test_a_pasted_message_with_a_name_and_no_address_is_asked_about_by_that_name_and_its_reply_names_them(env, text):
    ws, cfg, store = env
    (made,) = read(env, text, more=OWED)
    (ask,) = whose.asks(store, cfg)
    assert (ask.about, ask.name, [i.id for i in ask.items]) == ("who", SENDER, [made])
    (owed,) = plan(ws, store.read(), NOW, People(store, cfg))
    assert (owed.sender, owed.unsaid) == (SENDER, False)
    assert owed.reply_unread == DRAFT
    assert "From:" not in owed.subject and owed.subject


def test_the_question_of_who_it_is_from_and_its_reply_stand_together_and_say_which_draft_can_be_read(env, client):
    (made,) = read(env, PASTES["no empty line"], more=OWED)
    lines = client.get("/api/today/queue").json()
    at = next(n for n, line in enumerate(lines) if line["kind"] == "whose")
    assert lines[at]["reply_actions"] == [made]
    assert (lines[at + 1]["kind"], lines[at + 1]["actions"]) == ("reply", [made])
    assert lines[at + 1]["reply_unread"] == DRAFT
    assert lines[at + 1]["ahead_of_undated_risk"] == lines[at]["ahead_of_undated_risk"]


def test_a_reply_owed_stands_above_everything_only_suggested(env):
    def rank(kind: str, group: str):
        return _rank(Line(key=kind, group=group, kind=kind, since=""), None, 0.0)

    reply = rank("reply", "send")
    for kind, group in (
        ("area", "review"),
        ("unfiled", "review"),
        ("people_offers", "review"),
        ("needs_date", "review"),
        ("pattern", "review"),
        ("draft_offer", "decide"),
    ):
        assert reply < rank(kind, group), kind
    # Work that is overdue and what the person must decide still come first.
    assert rank("decision", "decide") < reply and rank("overdue", "risk") < reply


def test_the_change_that_drafted_a_reply_leads_to_it_and_the_to_dos_own_page_shows_it(env, client):
    ws, cfg, store = env
    (made,) = read(env, mail("Harbor proofs", said=ASK), more={**OWED, "evidence": {"quote": ASK}})
    (change,) = [c for c in client.get("/api/changes").json() if (c["changeset"] or {}).get("made")]
    (link,) = change["changeset"]["made"]
    assert (link["kind"], link["label"], link["record"]) == ("reply", TO_DO, {"kind": "action", "id": made})
    line = client.get(f"/api/actions/{made}/reply").json()["line"]
    assert (line["kind"], line["actions"], line["reply_unread"]) == ("reply", [made], DRAFT)
    # A reply that is done with has nothing left to open.
    client.post(f"/api/actions/{made}/status", json={"status": "done"})
    assert client.get(f"/api/actions/{made}/reply").json()["line"] is None


def test_where_the_answer_comes_from_stands_beside_the_draft_and_what_is_missing_under_the_to_do(env, client):
    ws, cfg, store = env
    said = "The harbor proofs went out on December 1."
    with store.transaction() as tx:
        fact = tx.create("fact", {"text": said}, WRITE).id
    drafted = {**OWED, "evidence": {"quote": ASK}, "reply_from": [fact, "FACT-900"], "reply_needs": "the date"}
    (made,) = read(env, mail("Harbor proofs", said=ASK), more=drafted)
    line = client.get(f"/api/actions/{made}/reply").json()["line"]
    assert line["reply_from"] == [{"id": fact, "text": said}] and said not in line["reply_unread"]
    assert line["reply_needs"] is None, "a reply with an answer lacks nothing"

    other = "When does the cover go to the printer?"
    unknown = {"text": "Reply to Wren Aldous about the cover", "reply_owed": True, "reply_needs": "the date it goes."}
    (bare,) = read(env, mail("Cover", said=other), more={**unknown, "evidence": {"quote": other}})
    line = client.get(f"/api/actions/{bare}/reply").json()["line"]
    assert (line["text"], line["reply_needs"], line["reply_from"]) == (unknown["text"], "the date it goes", [])
    # Once the person has written the reply, nothing is said to be missing.
    client.post(f"/api/actions/{bare}/reply", json={"text": "It goes on Friday."})
    assert client.get(f"/api/actions/{bare}/reply").json()["line"]["reply_needs"] is None


@pytest.mark.parametrize(
    ("text", "headers", "body"),
    [
        (f"From: {SENDER}\n{ASK}", {"from": SENDER}, ASK),
        (f"From: {SENDER}\nSent: Monday\nNote: it is late\n\nBye", {"from": SENDER, "sent": "Monday"}, None),
        (f"From: {SENDER}\nQuestion: when does it ship?", {"from": SENDER}, "Question: when does it ship?"),
    ],
)
def test_a_header_with_no_empty_line_after_it_ends_at_the_first_line_that_is_no_field_of_a_message(text, headers, body):
    found = leading_headers(text)
    assert found is not None
    if body is not None:
        assert found == (headers, body)
        assert header_lines(text) == len(headers)


@pytest.mark.parametrize(
    "text", ["Milk: two pints\nand some bread", f"Hello there\nFrom: {SENDER}\n{ASK}", "Subject: only this\nhello"]
)
def test_words_that_only_look_like_a_header_are_no_message(text):
    assert read_message(text) is None


def test_every_group_a_kind_is_ordered_with_exists():
    assert {row.among for row in KINDS.values()} - {None} <= set(GROUPS)
