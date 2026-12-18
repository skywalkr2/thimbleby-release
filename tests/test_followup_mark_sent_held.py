# ruff: noqa: F811
"""Mark sent on a copied follow-up marks what the copied message held, and nothing that came after (design 6.10, 6.35).

The person copies a message, sends it in their own mail program, and comes back to say so. In between, the assistant
may have added a question for the same person, or changed one the message held. What arrived after the copy never went
out, so it stays to send. What changed after the copy is put to the person: did it go as copied? Neither is an edit the
person made to the draft, so neither teaches the assistant anything about its wording.

The screen's path is followed through the API: read the follow-ups (what the screen shows and copies), then mark sent
with what that message held. Names and ids come from the fixtures."""

from __future__ import annotations

from typing import Any

from engine.followups import Held, mark_sent, sections
from tests.test_sent_version import (  # noqa: F401  (the fixtures)
    _TEST,
    EDITOR,
    NOW,
    api,
    copies,
    edited_signals,
    env,
)

WHO = EDITOR["id"]
LATER = "Which paper stock does the insert use?"


def shown(api) -> dict[str, Any]:
    """The editor's follow-up as the screen has it."""
    return next(s for s in api.get("/api/followups").json() if s["person"] == WHO)


def copied(section: dict[str, Any]) -> dict[str, Any]:
    """What the screen keeps when the person copies the message: each item to send with its version, the words and
    what the copy was bound to."""
    return {
        "copied_text": section["message"],
        "copy_basis": section["copy_basis"],
        "questions": [{"id": q["id"], "version": q["version"]} for q in section["questions"] if q["status"] == "open"],
        "actions": [{"id": a["id"], "version": a["version"]} for a in section["actions"] if a["to_send"]],
        "message": section["message"],
    }


def add_question(store, title: str = LATER) -> str:
    with store.transaction() as tx:
        return tx.create("question", {"to": WHO, "title": title, "text": f"About: {title}"}, _TEST).id


def reword(store, question_id: str, title: str) -> None:
    with store.transaction() as tx:
        found = tx.get("question", question_id)
        tx.update("question", question_id, {"title": title}, _TEST, read_version=found.version)


def status_of(store, question_id: str) -> str:
    return store.read().get("question", question_id).data["status"]


def mark(api, section: dict[str, Any], held: dict[str, Any], **more: Any) -> dict[str, Any]:
    sent = api.post(f"/api/followups/{WHO}/mark-sent", json={"text": section["message"], "held": {**held, **more}})
    assert sent.status_code == 200, sent.text
    return sent.json()


def test_an_item_that_arrived_after_the_copy_stays_to_send_and_teaches_nothing(api):
    before = shown(api)
    held = copied(before)
    assert held["questions"], "the fixture gives the editor questions to send"
    late = add_question(api.store)  # the assistant adds one while the person is in their mail program
    assert shown(api)["message"] != before["message"]  # the draft on screen has moved on; what was sent has not

    counts = mark(api, before, held)

    assert sorted(counts["question_ids"]) == sorted(q["id"] for q in held["questions"])
    assert late not in counts["question_ids"] and status_of(api.store, late) == "open"
    assert counts["arrived"] == 1 and counts["changed"] == []
    assert edited_signals(api.store) == []  # the person changed nothing: no lesson about the draft's wording
    (kept,) = copies(api.store)
    assert kept.data["text"] == before["message"] and late not in kept.data["questions"]
    assert [q["id"] for q in shown(api)["questions"] if q["status"] == "open"] == [late]  # still there to send


def test_an_item_that_changed_after_the_copy_is_put_to_the_person_not_marked_and_not_learned_from(api):
    before = shown(api)
    held = copied(before)
    changed, *rest = [q["id"] for q in held["questions"]]
    reword(api.store, changed, "Which proof is the final one, the second or the third?")

    counts = mark(api, before, held)

    assert counts["changed"] == [
        {"kind": "question", "id": changed, "text": "Which proof is the final one, the second or the third?"}
    ]
    assert changed not in counts["question_ids"] and status_of(api.store, changed) == "open"
    assert sorted(counts["question_ids"]) == sorted(rest) and all(status_of(api.store, q) == "sent" for q in rest)
    assert edited_signals(api.store) == []

    # The person's answer: it went as I copied it. It joins the same message's copy; there is still nothing learned.
    answer = mark(
        api,
        before,
        {
            "questions": [{"id": changed, "version": 0}],
            "actions": [],
            "copied_text": held["copied_text"],
            "copy_basis": held["copy_basis"],
        },
        as_copied=True,
    )
    assert answer["question_ids"] == [changed] and answer["changed"] == [] and status_of(api.store, changed) == "sent"
    assert edited_signals(api.store) == []
    (kept,) = copies(api.store)
    assert sorted(kept.data["questions"]) == sorted([changed, *rest])

    # Undo of that answer reopens only that item, and the copy stops covering it.
    undone = api.post(f"/api/followups/{WHO}/unmark-sent", json={"question_ids": [changed], "action_ids": []})
    assert undone.status_code == 200 and status_of(api.store, changed) == "open"
    assert all(status_of(api.store, q) == "sent" for q in rest)
    (kept,) = copies(api.store)
    assert sorted(kept.data["questions"]) == sorted(rest)


def test_an_edit_the_person_says_they_sent_is_still_learned_from_when_something_arrived_since(api):
    before = shown(api)
    held = copied(before)
    add_question(api.store)
    own = before["message"] + "\n\nThanks for turning these around before Friday."
    sent = api.post(f"/api/followups/{WHO}/mark-sent", json={"text": own, "held": held, "reconciled": True})
    assert sent.status_code == 200
    (signal,) = edited_signals(api.store)
    assert signal.data["note"] == own  # measured against the message as it was copied


# ---- a Copy is bound to the exact words and what they were for ----------------------------------------------------

CHANGED = "This message has changed since you copied it. Copy the updated message before marking it sent."


def untouched(api) -> None:
    """Nothing was marked, kept as a copy or learned from."""
    assert all(q.data["status"] == "open" for q in api.store.read().list("question") if q.data["to"] == WHO)
    assert copies(api.store) == [] and edited_signals(api.store) == []


def test_text_edited_after_the_copy_is_refused_with_the_owners_words_and_nothing_is_marked(api):
    before = shown(api)
    held = copied(before)
    sent = api.post(
        f"/api/followups/{WHO}/mark-sent", json={"text": before["message"] + " PS: by Friday.", "held": held}
    )
    assert sent.status_code == 409 and sent.json()["detail"] == CHANGED
    assert sent.headers["X-Cockpit-Needs"] == "copy-again"
    untouched(api)


def test_line_endings_trailing_spaces_and_runs_of_spaces_do_not_void_a_copy_but_case_does(api):
    before = shown(api)
    held = copied(before)
    spaced = before["message"].replace("\n", "  \r\n").replace(" ", "  ", 1)
    assert api.post(f"/api/followups/{WHO}/mark-sent", json={"text": spaced, "held": held}).status_code == 200
    again = shown(api)
    assert again["questions"] == [] or all(q["status"] != "open" for q in again["questions"])


def test_a_change_of_case_is_material(api):
    before = shown(api)
    held = copied(before)
    sent = api.post(f"/api/followups/{WHO}/mark-sent", json={"text": before["message"].upper(), "held": held})
    assert sent.status_code == 409 and sent.json()["detail"] == CHANGED
    untouched(api)


def test_saying_what_was_actually_sent_records_exactly_that_and_keeps_the_signal(api):
    before = shown(api)
    held = copied(before)
    own = before["message"] + "\n\nSent from my phone instead: thanks."
    sent = api.post(f"/api/followups/{WHO}/mark-sent", json={"text": own, "held": held, "reconciled": True})
    assert sent.status_code == 200, sent.text
    (kept,) = copies(api.store)
    assert kept.data["text"] == own  # what the person says went out, never the draft
    (signal,) = edited_signals(api.store)
    assert signal.data["note"] == own


def test_reconciling_needs_the_words_that_were_sent(api):
    before = shown(api)
    sent = api.post(f"/api/followups/{WHO}/mark-sent", json={"text": " ", "held": copied(before), "reconciled": True})
    assert sent.status_code == 409
    untouched(api)


def test_a_changed_address_after_the_copy_is_refused(api):
    before = shown(api)
    held = copied(before)
    with api.store.transaction() as tx:
        found = tx.get("person", WHO)
        tx.update(
            "person", WHO, {"how_to_reach": {"email": "someone.else@example.com"}}, _TEST, read_version=found.version
        )
    assert shown(api)["copy_basis"] != before["copy_basis"]
    sent = api.post(f"/api/followups/{WHO}/mark-sent", json={"text": before["message"], "held": held})
    assert sent.status_code == 409 and sent.json()["detail"] == CHANGED
    untouched(api)


def test_a_changed_scope_after_the_copy_changes_what_the_copy_is_bound_to(api):
    before = shown(api)
    (first, *_) = [q["id"] for q in before["questions"] if q["status"] == "open"]
    with api.store.transaction() as tx:
        found = tx.get("question", first)
        tx.update("question", first, {"sides_unknown": True}, _TEST, read_version=found.version)
    after = shown(api)
    assert after["copy_basis"] != before["copy_basis"]
    sent = api.post(f"/api/followups/{WHO}/mark-sent", json={"text": before["message"], "held": copied(before)})
    assert sent.status_code == 409  # refused: by the sides' own check or by the changed scope, never marked
    untouched(api)


def test_neither_a_copy_nor_a_reconciliation_is_refused(api):
    before = shown(api)
    for body in (
        {"text": before["message"]},
        {"text": before["message"], "held": {k: v for k, v in copied(before).items() if k != "copied_text"}},
        {"text": before["message"], "held": {k: v for k, v in copied(before).items() if k != "copy_basis"}},
    ):
        sent = api.post(f"/api/followups/{WHO}/mark-sent", json=body)
        assert sent.status_code == 409, body
    untouched(api)


# ---- the same for the follow-up chase ----------------------------------------------------------------------------


def a_chase(api) -> dict[str, Any]:
    """The editor's questions were sent long ago, so a chase is due: returns the section as the screen has it."""
    from datetime import timedelta

    long_ago = NOW - timedelta(days=api.cfg.ui.followups.question_after_days + 5)
    section = next(s for s in sections(api.store, api.cfg, long_ago.date()) if s.person == WHO)
    mark_sent(api.store, api.cfg, WHO, sent_text=section.message, now=long_ago)
    found = shown(api)
    assert found["nudge"] and found["nudge"]["question_ids"], "a chase is due"
    return found


def chase_copy(found: dict[str, Any]) -> dict[str, Any]:
    nudge = found["nudge"]
    held = {
        "questions": [
            {"id": q["id"], "version": q["version"]} for q in found["questions"] if q["id"] in nudge["question_ids"]
        ],
        "actions": [
            {"id": a["id"], "version": a["version"]} for a in found["actions"] if a["id"] in nudge["action_ids"]
        ],
        "copied_text": nudge["text"],
        "copy_basis": nudge["copy_basis"],
    }
    return {"question_ids": nudge["question_ids"], "action_ids": nudge["action_ids"], "held": held}


def chased(api, found: dict[str, Any]) -> bool:
    ids = found["nudge"]["question_ids"]
    return any(q.data.get("followed_up") for q in api.store.read().list("question") if q.id in ids)


def test_a_chase_copied_and_sent_as_copied_is_recorded(api):
    found = a_chase(api)
    done = api.post(f"/api/followups/{WHO}/followed-up", json={"text": found["nudge"]["text"], **chase_copy(found)})
    assert done.status_code == 200, done.text
    assert chased(api, found)


def test_a_chase_edited_after_the_copy_is_refused_and_nothing_is_chased(api):
    found = a_chase(api)
    sent = api.post(
        f"/api/followups/{WHO}/followed-up", json={"text": found["nudge"]["text"] + " PS", **chase_copy(found)}
    )
    assert sent.status_code == 409 and sent.json()["detail"] == CHANGED
    assert sent.headers["X-Cockpit-Needs"] == "copy-again"
    assert not chased(api, found) and edited_signals(api.store) == []


def test_a_chase_reconciled_records_what_was_sent_and_keeps_the_signal(api):
    found = a_chase(api)
    own = found["nudge"]["text"] + "\n\nSent from my phone instead."
    done = api.post(f"/api/followups/{WHO}/followed-up", json={"text": own, "reconciled": True, **chase_copy(found)})
    assert done.status_code == 200, done.text
    assert chased(api, found) and [s.data["note"] for s in edited_signals(api.store)] == [own]


def test_a_chase_after_a_changed_address_is_refused(api):
    found = a_chase(api)
    with api.store.transaction() as tx:
        person = tx.get("person", WHO)
        tx.update(
            "person", WHO, {"how_to_reach": {"email": "someone.else@example.com"}}, _TEST, read_version=person.version
        )
    sent = api.post(f"/api/followups/{WHO}/followed-up", json={"text": found["nudge"]["text"], **chase_copy(found)})
    assert sent.status_code == 409 and sent.json()["detail"] == CHANGED
    assert not chased(api, found)


def test_a_chase_with_neither_a_copy_nor_a_reconciliation_is_refused(api):
    found = a_chase(api)
    nudge = found["nudge"]
    for body in (
        {"text": nudge["text"], "question_ids": nudge["question_ids"], "action_ids": nudge["action_ids"]},
        {"text": nudge["text"], **{**chase_copy(found), "held": None}},
    ):
        assert api.post(f"/api/followups/{WHO}/followed-up", json=body).status_code == 409
    assert not chased(api, found)


def test_a_chase_whose_item_changed_after_the_copy_is_refused(api):
    found = a_chase(api)
    copy = chase_copy(found)
    first = found["nudge"]["question_ids"][0]
    reword(api.store, first, "Which proof is the final one, the second or the third?")
    sent = api.post(f"/api/followups/{WHO}/followed-up", json={"text": found["nudge"]["text"], **copy})
    assert sent.status_code == 409
    assert not chased(api, found)


def test_without_what_the_message_held_everything_to_send_now_is_marked(env):
    _, cfg, store = env
    section = next(s for s in sections(store, cfg, NOW.date()) if s.person == WHO)
    to_send = [q["id"] for q in section.questions if q["status"] == "open"]
    counts = mark_sent(store, cfg, WHO, sent_text=section.message, now=NOW)
    assert sorted(counts["question_ids"]) == sorted(to_send) and counts["arrived"] == 0 and counts["changed"] == []


def test_an_item_the_message_held_that_is_gone_since_is_passed_over(env):
    _, cfg, store = env
    section = next(s for s in sections(store, cfg, NOW.date()) if s.person == WHO)
    held = Held(questions={**{q["id"]: q["version"] for q in section.questions}, "Q-GONE": 1}, message=section.message)
    counts = mark_sent(store, cfg, WHO, sent_text=section.message, now=NOW, held=held)
    assert "Q-GONE" not in counts["question_ids"] and counts["changed"] == [] and counts["questions"] > 0
