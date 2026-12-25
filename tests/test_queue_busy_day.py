"""The busy day of the approved Today design: a decision and the reply that depends on it keep their own lines
(design 7.7).

A reply owed that waits on a decision is not on Today while the decision is open; once the decision is answered it is
its own line, a draft the person still has to approve, with its own act and receipt."""

from __future__ import annotations

from engine import today_queue
from tests.test_day_capacity import _TEST, NOW, build, day, make, me


def _question(store, pm, title, kind, project):
    with store.transaction() as tx:
        return tx.create("question", dict(to=pm, title=title, kind=kind, status="open", projects=[project]), _TEST).id


def _answer(store, question_id):
    with store.transaction() as tx:
        found = store.read().get("question", question_id)
        tx.update(
            "question",
            question_id,
            {"status": "answered", "answer": "Accept Dec 14."},
            _TEST,
            read_version=found.version,
        )


def _reply(store, pm, project, hold_on):
    return make(
        store,
        "action",
        text="Reply to the printer",
        owners=[{"person": pm}],
        status="open",
        reply_owed=True,
        project=project,
        reply="Dec 14 works for us.",
        on_hold={"waiting_for": "the date decision", "since": day(0), "on": hold_on},
    )


def test_a_reply_that_waits_on_a_decision_has_no_line_until_the_decision_is_answered_and_then_needs_its_own_approval(
    tmp_path,
):
    ws, cfg, store = build(tmp_path)
    try:
        pm = me(cfg)
        project = store.read().list("project")[0].id
        decision = _question(store, pm, "Choose whether to accept the revised proof date", "decision", project)
        reply = _reply(store, pm, project, decision)
        before = today_queue.queue(ws, store, cfg, NOW)
        assert [x.key for x in before if x.kind == "reply"] == []
        assert any(x.question == decision for x in before)
        _answer(store, decision)
        after = today_queue.queue(ws, store, cfg, NOW)
        assert not any(x.question == decision for x in after)
        lines = [x for x in after if x.kind == "reply"]
        assert [x.key for x in lines] == [f"reply:{reply}"]
        # Nothing was approved for them, and nothing says who asked: the draft waits for the person to read it first.
        assert lines[0].reply is None and lines[0].reply_unread == "Dec 14 works for us."
        assert lines[0].sender_unsaid is True and lines[0].reply_reviewed is False
        assert lines[0].group == "send"
    finally:
        store.close()
