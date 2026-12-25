"""What the put-off journey's server is seeded with (`tests/e2e_server.py --waiting`), apart from the server so a
test can read it without starting one."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta

from engine.storage import WriteContext
from engine.today import zone
from tests.conftest import DEMO_B, fixture_records


def seed_waiting(store, cfg):
    """Something sent to another person long enough ago that a follow-up is due: a to-do they were told about and a
    question marked sent. Returns what the browser test reads."""
    pm = cfg.workspace.user.person
    guest = next(p for p in fixture_records(DEMO_B, "person") if p["id"] != pm)
    ctx = WriteContext(actor="pm", trust="trusted", op="e2e.waiting")
    today = datetime.now(UTC).astimezone(zone(cfg)).date()
    wait = max(cfg.ui.followups.undated_after_days, cfg.ui.followups.question_after_days) + 6
    told = (today - timedelta(days=wait)).isoformat()
    sent = datetime.combine(today - timedelta(days=wait), time(12), tzinfo=zone(cfg)).astimezone(UTC).isoformat()
    with store.transaction() as tx:
        action = tx.create(
            "action",
            {"text": "Send the signed release form", "owners": [{"person": guest["id"]}], "told": {guest["id"]: told}},
            ctx,
        ).id
        question = tx.create(
            "question",
            {"to": guest["id"], "title": "Which paper stock does the insert use?", "status": "sent", "sent_at": sent},
            ctx,
        ).id
    return {
        "guest": {"id": guest["id"], "name": guest["full_name"]},
        "action": {"id": action, "text": "Send the signed release form"},
        "question": {"id": question, "title": "Which paper stock does the insert use?"},
    }


NEWS = "The form is with my manager and I will send it signed next week."


def news_arrives(ws, store, cfg, seeded):
    """The guest's message about the to-do is read, as the assistant reads any message of theirs: what it says is kept
    as news on the to-do. Returns the change's id."""
    from tests.test_since_yesterday import apply_at

    op = {"op": "action.news", "id": seeded["action"]["id"], "text": NEWS, "reply": False, "evidence": {"quote": NEWS}}
    now = datetime.now(UTC)
    return apply_at((ws, cfg, store), [op], now, quote_in=NEWS, author=seeded["guest"]["name"], key="e2e-news")
