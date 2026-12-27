"""Mail proven to be the person's own is titled as sent, with who it went to, and is never marked as from outside; words
they pasted say so, and only the part of their mail that quotes somebody else is from outside (design 7.14, 12.2). How
the text is treated doesn't change. Names come from the fixtures and the made-up people here."""

from __future__ import annotations

import hashlib

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine.names import People
from engine.origin import whose_words
from engine.titles import title_for
from tests import test_sides as shared
from tests.test_sides import _PM, NOW, PERSONAL_ID

base, env = shared.base, shared.env

ME = "me@example.com"
WREN = "Wren Aldous <wren@example.org>"
ASKED = "When did the harbor proofs go out?"
SAID = "Hi, they went out on December 1."
QUOTE = f"\n\nOn Tue, Dec 1, 2026 at 9:00 AM {WREN} wrote:\n> {ASKED}\n"


@pytest.fixture
def client(env):
    ws, cfg, _ = env
    app = create_app(ws, cfg, "t", start_worker=False)
    app.state.worker.now = lambda: NOW
    return TestClient(app, headers={"Authorization": "Bearer t"})


def mail(to: str = WREN, body: str = SAID, sender: str = ME) -> str:
    return f"New in Mail: Harbor proofs\n\nFrom: {sender}\nTo: {to}\nSubject: Harbor proofs\n\n{body}"


def came_in(env, text: str, *, by_you: bool, ops: list | None = None) -> tuple[str, str]:
    """One mail a connected mailbox brought in, read by the assistant: its request and its source."""
    ws, cfg, store = env
    digest = hashlib.sha256(text.encode()).hexdigest()
    ws.sources_dir.mkdir(parents=True, exist_ok=True)
    (ws.sources_dir / f"{digest}.txt").write_text(text, encoding="utf-8")
    sender = ME if by_you else WREN
    with store.transaction() as tx:
        watched = {"source": "mail", "key": "<m@example.com>", "change": "new", "author": sender, "by_you": by_you}
        source = tx.create(
            "source",
            {
                "received_at": NOW.isoformat(),
                "kind": "watched:mailbox",
                "title": "Harbor proofs",
                "content_hash": digest,
                "trust": "untrusted",
                "watched": watched,
            },
            _PM,
        ).id
        message = {"sender": sender, "received": NOW.isoformat(), "participants": [WREN if by_you else ME]}
        kept = {"source": "mail", "key": "<m@example.com>", "title": "Harbor proofs", "content_hash": digest}
        tx.create("snapshot", {**kept, "seen_at": NOW.isoformat(), "message": message}, _PM)
        fields = {"task": "notes", "origin": "input", "state": "running", "created_at": NOW.isoformat()}
        request = tx.create("request", {**fields, "source": source}, _PM).id
    from engine.applier import Context, Inputs, apply_changeset
    from engine.ops import CHANGESET

    inputs = Inputs(request, source, text, "", "untrusted")
    ctx = Context(store, cfg, People(store, cfg), tuple(store.plugins.ops), inputs)
    changeset = CHANGESET.validate_python({"ops": ops or []}, context={"op_models": store.plugins.ops})
    made = apply_changeset(changeset, [], ctx, run=None, now=NOW)
    with store.transaction() as tx:
        held = tx.get("request", request)
        tx.update("request", request, {"state": "done", "changeset": made}, _PM, read_version=held.version)
    return request, source


FACT = {"op": "fact", "text": "The harbor proofs went out on December 1.", "project": PERSONAL_ID}


def fact() -> dict:
    return {**FACT, "evidence": {"quote": SAID}}


def test_mail_the_person_sent_is_titled_by_who_it_went_to_and_never_marked_as_from_outside(env, client):
    request, source = came_in(env, mail(), by_you=True, ops=[fact()])
    listed = next(c for c in client.get("/api/changes").json() if c["id"] == request)
    opened = client.get(f"/api/changes/{request}").json()
    for change in (listed, opened):
        title = change["title"]
        assert (title["kind"], title["sender"], title["topic"]) == ("email_sent", "Wren Aldous", "Harbor proofs")
        assert change["changeset"]["words"] == "own"
    saved = client.get(f"/api/sources/{source}").json()
    assert (saved["words"], saved["sent"]["kind"], saved["sent"]["sender"]) == ("own", "email_sent", "Wren Aldous")
    # Nothing in how its words are treated changes.
    assert opened["changeset"]["trust"] == saved["trust"] == "untrusted"


def test_only_the_quoted_part_of_a_reply_the_person_sent_is_from_outside(env, client):
    request, source = came_in(env, mail(body=SAID + QUOTE), by_you=True, ops=[fact()])
    assert client.get(f"/api/changes/{request}").json()["changeset"]["words"] == "own_quoting"
    assert client.get(f"/api/sources/{source}").json()["words"] == "own_quoting"


def test_mail_from_somebody_else_keeps_its_mark_whatever_it_says(env, client):
    request, source = came_in(env, mail(to=ME, sender=ME), by_you=False, ops=[fact()])
    found = client.get(f"/api/changes/{request}").json()
    assert (found["title"]["kind"], found["changeset"]["words"]) == ("email", "outside")
    assert client.get(f"/api/sources/{source}").json()["words"] == "outside"


def test_mail_the_person_sent_with_nothing_to_do_is_listed_by_who_it_went_to(env, client):
    request, _ = came_in(env, mail(), by_you=True)
    groups = client.get("/api/handled?tab=read").json()["groups"]
    (row,) = [r for g in groups for r in g["items"] if r["request"] == request]
    assert row["sent_to"] == "Wren Aldous"


@pytest.mark.parametrize(
    ("source", "text", "words"),
    [
        ({"trust": "untrusted", "kind": "pasted"}, "From: Wren Aldous", "pasted"),
        ({"trust": "untrusted", "kind": "pasted"}, "Attached file: minutes.docx\nThe proofs are late.", "outside"),
        ({"trust": "trusted", "kind": "note:typed"}, "Call Wren", "own"),
        (None, "", "outside"),
    ],
    ids=["pasted", "a file", "typed", "no input"],
)
def test_words_the_person_pasted_say_so_and_a_file_they_handed_in_is_from_outside(source, text, words):
    assert whose_words(source, text) == words


def test_a_mail_sent_to_several_names_one_and_counts_the_rest_and_passes_the_person_over(env):
    ws, cfg, store = env
    source = {"title": "Harbor proofs", "trust": "untrusted", "watched": {"by_you": True, "author": ME}}
    people = People(store, cfg)
    head = mail(to=f"{WREN}, Ode Farrow <ode@example.org>")
    title = title_for({}, source, None, people=people, skip=[], head=head, watched_kind="email")
    assert (title.kind, title.sender, title.others) == ("email_sent", "Wren Aldous", 1)
    # One whose recipients can't be read says only that they sent it.
    title = title_for({}, source, None, people=people, skip=[], head="", watched_kind="email")
    assert (title.kind, title.person, title.sender) == ("email_sent", None, None)
