"""A mail saved from a mail program and handed in (S-2290): its text starts with who sent it, to whom and when, its
"tomorrow" counts from the day it was sent, and its words stay somebody else's until the person says otherwise."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from email.message import EmailMessage

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine.ai.adapters.stub import set_responder
from engine.extract import fixtures
from engine.intake import source_text
from engine.submission import GivenFile
from tests.test_capture import NOW, workspace
from tests.test_submission import handed, me, questions, run, sheet

SENDER = "Orla Finch <orla@finch.example.com>"
SENT = "Mon, 02 Mar 2026 16:40:00 -0500"
BODY = "Hello,\n\nPlease send the signed form by tomorrow.\n\nOrla\n"
QUOTE = "Please send the signed form by tomorrow."


@pytest.fixture
def opened(tmp_path):
    ws, cfg, store = workspace(tmp_path)
    yield ws, cfg, store
    set_responder(None)
    store.close()


def mail(sender=SENDER, sent=SENT, body=BODY, subject="The signed form", **more):
    message = EmailMessage()
    if sender:
        message["From"] = sender
    message["To"] = "Desk <desk@example.com>"
    message["Cc"] = "Ravi Moss <ravi@example.com>"
    if sent:
        message["Date"] = sent
    if subject:
        message["Subject"] = subject
    for name, value in more.items():
        message[name.replace("_", "-")] = value
    message.set_content(body)
    return message


def given(message, name="The signed form.eml"):
    return GivenFile(name, "message/rfc822", message.as_bytes())


def source_of(opened, done):
    ws, _, store = opened
    return store.read().get("source", done.source), source_text(ws, store, done.source)


def test_a_saved_mail_is_read_with_who_sent_it_to_whom_and_when(opened):
    saved, text = source_of(opened, handed(opened, files=[given(mail())]))
    assert text.splitlines()[:5] == [
        f"From: {SENDER}",
        "To: Desk <desk@example.com>",
        "Cc: Ravi Moss <ravi@example.com>",
        f"Date: {SENT}",
        "Subject: The signed form",
    ]
    assert QUOTE in text
    assert saved.data["sender"] == SENDER and saved.data["trust"] == "untrusted"
    sent = datetime(2026, 3, 2, 21, 40, tzinfo=UTC)
    assert datetime.fromisoformat(saved.data["sent_at"]) == sent
    assert datetime.fromisoformat(saved.data["received_at"]) == sent
    assert not questions(opened[2])


def test_tomorrow_in_a_saved_mail_is_the_day_after_it_was_sent(opened):
    ws, cfg, store = opened
    asked = []

    def answer(task):
        asked.append(task.request)
        op = {
            "op": "action.add",
            "text": "Send the signed form",
            "owners": [cfg.workspace.user.person],
            "due": "2026-03-03",
            "due_words": "by tomorrow",
            "evidence": {"quote": QUOTE},
        }
        return json.dumps({"summary": "One to-do.", "ops": [op]})

    set_responder(answer)
    before = {a.id for a in store.read().list("action")}
    run(opened, handed(opened, files=[given(mail())]).request)
    (made,) = [a for a in store.read().list("action") if a.id not in before]
    assert made.data["due"] == "2026-03-03" and not made.data.get("due_check")
    assert "The input was received on 2026-03-02 (Monday)." in asked[0]
    assert len(asked) == 1, "the day the mail gives is not sent back to be looked at again"


def test_a_note_typed_beside_an_old_mail_keeps_its_own_days(opened):
    """The mail's days count from the mail and the note's from the day it was typed."""
    ws, cfg, store = opened
    note = "Ring the printer by tomorrow."
    due = date(NOW.year, NOW.month, NOW.day + 1)
    asked = []

    def answer(task):
        asked.append(task.request)
        op = {
            "op": "action.add",
            "text": "Ring the printer",
            "owners": [cfg.workspace.user.person],
            "due": due.isoformat(),
            "due_words": "by tomorrow",
            "evidence": {"quote": note},
        }
        return json.dumps({"summary": "One to-do.", "ops": [op]})

    set_responder(answer)
    before = {a.id for a in store.read().list("action")}
    run(opened, handed(opened, note=note, files=[given(mail(body="The form is attached."))]).request)
    (made,) = [a for a in store.read().list("action") if a.id not in before]
    assert made.data["due"] == due.isoformat() and not made.data.get("due_check")
    assert "The input was received on 2026-03-02 (Monday)." in asked[0]
    assert f"The person's note beside it was typed on {NOW.date().isoformat()} ({NOW.strftime('%A')})" in asked[0]


@pytest.mark.parametrize("sent", [None, "some time last week", "Mon, 02 Mar 2099 16:40:00 +0000"])
def test_a_mail_with_no_day_that_can_be_true_counts_from_when_it_was_handed_in(opened, sent):
    saved, text = source_of(opened, handed(opened, files=[given(mail(sent=sent))]))
    assert text.startswith(f"From: {SENDER}")
    assert datetime.fromisoformat(saved.data["received_at"]) == NOW and not saved.data.get("sent_at")


def test_a_mail_handed_in_with_other_things_says_who_sent_it_in_its_own_block(opened):
    """Two parts have two days, so the whole counts from when it was handed in and the mail's own Date line says its."""
    done = handed(opened, files=[given(mail()), GivenFile("plan.docx", "", fixtures.document())])
    saved, text = source_of(opened, done)
    assert f"Attached file: The signed form.eml\nFrom: {SENDER}\n" in text and f"Date: {SENT}" in text
    assert datetime.fromisoformat(saved.data["received_at"]) == NOW and not saved.data.get("sent_at")


def test_a_saved_mail_with_long_or_broken_header_lines_is_still_read(opened):
    long = (
        b"From: a@example.com\r\nTo: " + b"b@example.com, " * 40_000 + b"\r\nSubject: Rota\r\n\r\nThe rota is out.\r\n"
    )
    _, text = source_of(opened, handed(opened, files=[GivenFile("rota.eml", "", long)]))
    assert "not read, as one of them is too long to read" in text and "The rota is out." in text
    _, text = source_of(opened, handed(opened, files=[GivenFile("bare.eml", "", b"\r\nOnly words here.\r\n")]))
    assert "Only words here." in text


def test_every_part_of_a_saved_mail_is_read_or_named(opened):
    message = mail()
    message.add_attachment(
        fixtures.document(body="The attached form."),
        maintype="application",
        subtype="vnd.openxmlformats-officedocument.wordprocessingml.document",
        filename="form.docx",
    )
    footer = EmailMessage()
    footer.set_content("Sent through the made-up list.")
    message.attach(footer)
    _, text = source_of(opened, handed(opened, files=[given(message)]))
    assert "Attached file: form.docx" in text and "The attached form." in text
    assert "Sent through the made-up list." in text


def test_a_saved_mail_with_nothing_in_it_is_kept_and_named(opened):
    empty = GivenFile("empty.eml", "message/rfc822", b"From: a@example.com\r\nDate: " + SENT.encode() + b"\r\n\r\n")
    done = handed(opened, files=[empty])
    assert done.request is None and done.parts[0]["reason"] == "the message has no text in it"


# ---- whose words -----------------------------------------------------------------------------------------------------


def test_a_saved_mail_that_names_the_person_is_asked_about_and_never_assumed_theirs(opened):
    ws, cfg, store = opened
    from engine import document_author

    done = handed(opened, files=[given(mail(sender=f"{me(cfg, store)} <new-address@example.com>"))])
    saved, _ = source_of(opened, done)
    assert saved.data["trust"] == "untrusted"
    (question,) = questions(store)
    assert question.data["title"] == 'Did you write "The signed form.eml"? It has your name in it.'
    document_author.answer(ws, store, cfg, question.id, True, now=NOW)
    assert store.read().get("source", done.source).data["trust"] == "trusted"


@pytest.mark.parametrize("sender", [SENDER, "stranger@example.com", None])
def test_a_saved_mail_from_anyone_else_is_outside_content_with_nothing_asked(opened, sender):
    saved, _ = source_of(opened, handed(opened, files=[given(mail(sender=sender))]))
    assert saved.data["trust"] == "untrusted" and not questions(opened[2])


def test_what_the_person_says_of_a_saved_mail_settles_whose_it_is(opened):
    _, cfg, store = opened
    ours = mail(sender=f"{me(cfg, store)} <new-address@example.com>")

    def trust(**what):
        return source_of(opened, handed(opened, **what))[0].data["trust"]

    assert trust(files=[given(ours)], mine=True) == "trusted"
    assert trust(files=[given(ours)], note="I wrote this") == "trusted"
    assert trust(files=[given(ours)], note="This came from the supplier.") == "untrusted"
    assert not questions(store)


def test_a_saved_mail_can_still_change_what_was_made_as_anything_handed_in_can(opened):
    """The sender of a watched mail is doubted before its words change a record; what the person handed in is not."""
    from types import SimpleNamespace

    from engine.applier import _sender_has_a_say

    _, _, store = opened
    done = handed(opened, files=[given(mail())])
    ctx = SimpleNamespace(inputs=SimpleNamespace(source=done.source))
    assert _sender_has_a_say(store.read(), ctx, None)


# ---- the other ways in -----------------------------------------------------------------------------------------------


def test_the_file_route_the_sheet_and_a_conversation_all_keep_who_and_when(opened, tmp_path):
    ws, cfg, store = opened
    app = create_app(ws, cfg, "mail-token", ui_dist=tmp_path / "no-ui", start_worker=False)
    data, kind = mail().as_bytes(), {"Content-Type": "message/rfc822"}
    project = store.read().list("project")[0].id
    with TestClient(app, headers={"Authorization": "Bearer mail-token"}) as http:
        answers = [
            http.post("/api/handin/file?name=form.eml", content=data, headers=kind),
            http.post("/api/handin/sheet", content=sheet([("form.eml", "message/rfc822", data)])),
            http.post(f"/api/records/project/{project}/conversation/attach?name=form.eml", content=data, headers=kind),
        ]
        assert [a.status_code for a in answers] == [200, 200, 200], [a.text for a in answers]
        saved = app.state.store.read().list("source")[-3:]
        assert len({s.id for s in saved}) == 3
        for source in saved:
            assert source.data["sender"] == SENDER and source.data["trust"] == "untrusted"
            assert datetime.fromisoformat(source.data["sent_at"]) == datetime(2026, 3, 2, 21, 40, tzinfo=UTC)
