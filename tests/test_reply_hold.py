"""A reply that waits on a decision is held at the server, not only left off Today (design 6.8, 7.7).

While the decision it waits on is open, a direct request to approve the reply, reword it or copy it is refused: the
reply's approval stays as it was, its words don't change, and no copy (the receipt a sent message is matched against)
is kept. Once the decision is answered the reply is free for its own explicit approval and its own copy, which keeps
the exact words as approved."""

from __future__ import annotations

from datetime import timedelta

from tests.test_reply_lines import make_reply, me
from tests.test_sent_version import DRAFT, NOW, api, copies  # noqa: F401 - `api` is the shared fixture


def _decision(client) -> str:
    from engine.storage import WriteContext

    with client.store.transaction() as tx:
        return tx.create(
            "question",
            {
                "to": me(client.cfg),
                "title": "Accept the printer's revised proof date?",
                "kind": "decision",
                "status": "open",
            },
            WriteContext(actor="pm", trust="trusted", op="test.reply-hold"),
        ).id


def _answer(client, qid: str) -> None:
    from engine.storage import WriteContext

    found = client.store.read().get("question", qid)
    with client.store.transaction() as tx:
        tx.update(
            "question",
            qid,
            {"status": "answered", "answer": "Accept Dec 14."},
            WriteContext(actor="pm", trust="trusted", op="test.reply-hold"),
            read_version=found.version,
        )


def _held_reply(client, qid: str) -> str:
    env = (client.ws, client.cfg, client.store)
    return make_reply(
        env,
        received=NOW - timedelta(hours=9),
        subject="Revised proof date",
        on_hold={"waiting_for": "the proof-date decision", "since": NOW.date().isoformat(), "on": qid},
    )


def _state(client, action: str) -> tuple:
    d = client.store.read().get("action", action).data
    return d.get("reply"), bool(d.get("reply_reviewed")), len(copies(client.store))


def test_while_the_decision_is_open_approving_rewording_or_copying_the_held_reply_is_refused_and_changes_nothing(api):  # noqa: F811
    qid = _decision(api)
    action = _held_reply(api, qid)
    before = _state(api, action)
    assert before == (DRAFT, False, 0)

    approve = api.post(f"/api/actions/{action}/reply", json={})
    assert approve.status_code in (409, 422), approve.text
    reword = api.post(f"/api/actions/{action}/reply", json={"text": "Dec 14 works for us."})
    assert reword.status_code in (409, 422), reword.text
    copied = api.post(f"/api/replies/{action}/copied")
    assert copied.status_code == 409, copied.text

    # Its approval, its words and the receipts are exactly as they were.
    assert _state(api, action) == before


def test_once_the_decision_is_answered_the_reply_takes_its_own_explicit_approval_and_its_copy_keeps_the_exact_words(
    api,  # noqa: F811
):
    qid = _decision(api)
    action = _held_reply(api, qid)
    _answer(api, qid)

    # Released, the reply is still unapproved: answering the decision approves nothing.
    assert _state(api, action) == (DRAFT, False, 0)
    approved = api.post(f"/api/actions/{action}/reply", json={})
    assert approved.status_code == 200, approved.text
    assert _state(api, action) == (DRAFT, True, 0)

    copied = api.post(f"/api/replies/{action}/copied")
    assert copied.status_code == 200, copied.text
    (kept,) = copies(api.store)
    assert (kept.id, kept.data["kind"], kept.data["actions"], kept.data["text"]) == (
        copied.json()["id"],
        "reply",
        [action],
        DRAFT,
    )
