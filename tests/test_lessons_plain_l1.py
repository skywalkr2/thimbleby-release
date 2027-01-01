"""What Reginald learned reads right and goes the right way (S-0580, S-0581): a correction's lesson rests on the
person's words or the message's, never on the app's own reason; a value from one item is never a lesson; a note the
person typed is theirs; near-identical lessons are one. Names and ids come from the fixtures; the AI is the stub."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from engine import knowledge, learn, proposals, set_aside
from engine import packet as packets
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.dispatcher import process, signal
from engine.intake import hand_in
from engine.ops import LessonAddOp
from engine.records import Scope
from engine.storage import Store, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, fixture_records

NOW = datetime(2026, 10, 9, 14, 0, tzinfo=UTC)
_TEST = WriteContext(actor="pm", trust="trusted", op="test.l1")
PROJECT = fixture_records(DEMO_B, "project")[0]
ALERT = "From: Site Alerts <alerts@example.com>\n\n12 pages now return an error when a search service visits them."
REASON = "your mail service files it under updates"
TRACKING = "Parcel tracking number: 9400111899223197428490"


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path)
    yield ws, cfg, store
    store.close()
    set_responder(None)


def answers(*bodies: dict) -> list:
    asked: list = []
    queue = [json.dumps(b) for b in bodies]

    def responder(task):
        asked.append(task)
        return queue.pop(0) if len(queue) > 1 else queue[0]

    set_responder(responder)
    return asked


def lesson(text: str, quote: str | None = None, **more) -> dict:
    op = {"op": "lesson.add", "text": text, "guard": "Make a to-do of each.", **more}
    if quote:
        op["evidence"] = {"quote": quote}
    return {"summary": "A lesson.", "topic": "website alerts", "ops": [op]}


def corrected(env, note: str) -> tuple[str, str]:
    """An alert handed in and read, then the person's correction with this note. Returns the learning request."""
    ws, cfg, store = env
    handed = hand_in(ws, store, pasted=ALERT, now=NOW)
    answers({"summary": "Noted.", "ops": []})
    process(ws, store, cfg, Router(cfg, store, env={}), handed.request, now=NOW)
    signal(store, "pulled_back", [handed.request], note, now=NOW)
    (queued,) = [r for r in store.read().list("request") if r.data["task"] == learn.TASK]
    return queued.id, handed.request


# ---- S-0580: a correction's lesson is the correction's way round, and rests on no app wording -----------------------


def test_the_note_of_bringing_a_message_in_says_what_the_person_did_and_never_why_it_was_set_aside(env):
    _, _, store = env
    view = store.read()
    side = PROJECT["id"]
    assert set_aside.bring_in_note(view, personal=False, project=side) == (
        f"The person marked this message as work for {PROJECT['name']}."
    )
    assert set_aside.bring_in_note(view, personal=False) == "The person marked this message as work."
    assert set_aside.bring_in_note(view, personal=True) == "The person marked this message as personal."


def test_the_packet_of_a_message_brought_in_says_the_direction_and_marks_the_app_note_as_no_source(env):
    ws, cfg, store = env
    queued, _ = corrected(env, set_aside.bring_in_note(store.read(), personal=False, project=PROJECT["id"]))
    request = packets.build(ws, store, cfg, queued, NOW.date()).task.request
    assert f"The person marked this message as work for {PROJECT['name']}." in request
    assert "never a source to quote" in request
    assert "teach that this kind of item is work" in request and "never the reverse" in request
    assert "<untrusted" in request and "12 pages now return an error" in request, "the message is outside content"


def test_a_lesson_whose_evidence_is_the_apps_own_reason_is_refused_and_one_quoting_the_message_is_taken(env):
    ws, cfg, store = env
    queued, _ = corrected(env, f"Set aside: {REASON}")  # a correction recorded before the note stated the act
    wrong = lesson("Automated notices that the mail service files under updates need no note.", REASON)
    right = lesson(
        "Alerts like this about the website are work for this project, so make each one a to-do.",
        "12 pages now return an error",
    )
    asked = answers(wrong, right)
    process(ws, store, cfg, Router(cfg, store, env={}), queued, now=NOW)
    assert len(asked) == 2, "the first answer was sent back"
    assert "the app's own wording" in asked[1].request
    (made,) = store.read().list("lesson")
    assert made.data["evidence"]["quote"] == "12 pages now return an error"
    # It only describes, and it restates the person's own correction, so it is in use at once.
    assert (made.data["status"], made.data["activated"], made.data["kept_by"]) == ("active", "correction", None)


def test_a_lesson_from_a_changed_field_never_quotes_the_apps_record_of_it_and_may_quote_what_the_person_typed(env):
    """What a lesson quotes is shown to the person under it, so the record's form and its ids are never quoted."""
    ws, cfg, store = env
    moved = f"project: was None, now {PROJECT['id']!r}; text: was 'Pay it', now 'Pay the yearly boat fee'; "
    moved += "minutes: was 30, now 45; due: was 2026-11-02, now 2026-11-05; on_hold: was False, now True"
    signal(store, "edited", [], moved, now=NOW)
    (queued,) = [r for r in store.read().list("request") if r.data["task"] == learn.TASK]
    request = packets.build(ws, store, cfg, queued.id, NOW.date()).task.request
    assert "Quote only words the person typed into" in request
    text = "Boat fees are part of this project, so file a to-do about one there."
    asked = answers(lesson(text, f"project: was None, now {PROJECT['id']!r}"), lesson(text, "Pay the yearly boat fee"))
    process(ws, store, cfg, Router(cfg, store, env={}), queued.id, now=NOW)
    assert len(asked) == 2 and "the app's own wording" in asked[1].request
    (made,) = store.read().list("lesson")
    assert made.data["evidence"]["quote"] == "Pay the yearly boat fee"
    bare = ("was 30, now 45", "was 2026-11-02, now 2026-11-05", "was False, now True", "was 30, now")
    refused = (*bare, "was None, now", f"now {PROJECT['id']!r}", PROJECT["id"], "text: was 'Pay it'")
    for quote in refused:
        op = LessonAddOp(op="lesson.add", text=text, evidence={"quote": quote})
        assert learn.evidence_is_app_words(store.read(), queued.data, op), quote


def test_the_apps_words_are_its_note_for_a_pulled_back_correction_and_its_reason_on_the_records_it_names(env):
    _, _, store = env
    with store.transaction() as tx:
        shelved = tx.create(
            "request",
            {
                "task": "notes",
                "origin": "input",
                "state": "done",
                "created_at": NOW.isoformat(),
                "waiting": f"Set aside: {REASON}",
            },
            _TEST,
        ).id
    signal(store, "pulled_back", [shelved], "The person marked this message as work.", now=NOW)
    (made,) = store.read().list("signal")
    said = learn.app_words(store.read(), made.data)
    assert "The person marked this message as work." in said and REASON in said
    own = signal(store, "sent_back", [shelved], "These alerts are my work.", now=NOW)
    assert learn.app_words(store.read(), store.read().get("signal", own).data)[0] == REASON, "their note is theirs"


# ---- S-0581 (1): a value from one item is never a lesson -------------------------------------------


def test_a_value_from_one_item_is_not_a_lesson_while_dates_and_plain_words_are():
    assert proposals.single_value(TRACKING)
    assert proposals.single_value("Order 1Z999AA10123456784 shipped")
    assert not proposals.single_value("Mail due 2026-11-16 goes to the printer by the 16th.")
    assert not proposals.single_value("Alerts like this about the website are work for this project.")


def test_a_lesson_that_is_a_tracking_number_is_sent_back_and_never_kept(env):
    ws, cfg, store = env
    handed = hand_in(ws, store, pasted=ALERT, now=NOW)
    answers({"summary": "Noted.", "ops": []})
    process(ws, store, cfg, Router(cfg, store, env={}), handed.request, now=NOW)
    signal(store, "sent_back", [handed.request], "Keep the parcel details.", now=NOW)
    (queued,) = [r for r in store.read().list("request") if r.data["task"] == learn.TASK]
    asked = answers(lesson(TRACKING, "12 pages now return an error"), {"summary": "x", "topic": "x", "ops": []})
    process(ws, store, cfg, Router(cfg, store, env={}), queued.id, now=NOW)
    assert store.read().list("lesson") == [] and len(asked) >= 2
    assert "not a lesson" in asked[1].request


# ---- S-0581 (2): a note the person typed is theirs and in use ----------------------------------------------


def term(quote: str) -> dict:
    return {
        "summary": "A term from the note.",
        "topic": "website alerts",
        "ops": [
            {
                "op": "glossary.add",
                "text": "Website alert: work, so make each one a to-do for a fix.",
                "term": "Website alert",
                "meaning": "work, so make each one a to-do for a fix",
                "evidence": {"quote": quote},
            }
        ],
    }


def test_a_note_the_person_typed_beside_outside_content_is_marked_theirs_and_in_use(env):
    ws, cfg, store = env
    note = "Any email coming in about the website should be created as to-dos for fixes."
    handed = hand_in(ws, store, note=note, pasted=ALERT, now=NOW)
    said = term("should be created as to-dos for fixes")
    said["ops"][0] |= {  # worded from the note, so the words are the person's
        "text": note,
        "term": "email about the website",
        "meaning": "should be created as to-dos for fixes",
    }
    answers(said)
    process(ws, store, cfg, Router(cfg, store, env={}), handed.request, now=NOW)
    (made,) = store.read().list("glossary_entry")
    assert (made.data["origin"], made.data["trust"], made.data["status"]) == ("person", "trusted", "active")
    assert made.data["activated"] == "person_note", "the person's own typed words apply at once, with no Keep"


def test_the_same_words_quoted_from_the_outside_content_stay_outside(env):
    ws, cfg, store = env
    handed = hand_in(ws, store, note="Look at this.", pasted=ALERT, now=NOW)
    answers(term("12 pages now return an error"))
    process(ws, store, cfg, Router(cfg, store, env={}), handed.request, now=NOW)
    (made,) = store.read().list("glossary_entry")
    assert (made.data["origin"], made.data["trust"]) == ("input", "untrusted")


# ---- S-0581 (5): near-identical lessons are one --------------------------------------------------------------------


def test_two_near_identical_lessons_are_one_entry_and_a_third_that_differs_is_another(env):
    _, _, store = env
    scope = Scope(scope="projects", projects=[PROJECT["id"]])
    texts = [
        "Website alerts about pages returning errors are work for this project, one to-do for each page.",
        "Website alerts about pages returning errors are work for this project, one to-do each page.",
        "The printer works from the production lead's list.",
    ]
    standing = knowledge.Standing(False, None, "input", "untrusted", None, None, NOW.isoformat(), alike=0.8)
    with store.transaction() as tx:
        made = [knowledge.apply(tx, LessonAddOp(text=t, applies_to=scope), _TEST, standing)[0]["id"] for t in texts]
    assert made[0] == made[1] != made[2], "a near-identical one merges when it is made"
    assert [x.data["text"] for x in store.read().list("lesson")] == [texts[0], texts[2]]
