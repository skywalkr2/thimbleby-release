"""What the browser test of the one schedule is seeded with (`tests/e2e_server.py --one-schedule`), beside a workspace
made as a person with no work makes it: a business, and three weeks ahead. In the first nothing has a time, only to-dos,
a project's target day and saved days a message told of; the second is empty; the third has meetings at set times beside
the same kinds of thing. Today has a to-do past due."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

from engine.storage import WriteContext
from engine.today import zone

BUSINESS = "Example Lanterns"
QUOTE = "renews on its own every year"
MAIL = f"Thank you for being with us. Your plan {QUOTE}. There is nothing for you to do."
_PM = WriteContext(actor="pm", trust="trusted", op="e2e.one-schedule")


def seed_one_schedule(client, ws, store, cfg) -> dict:
    """Seed it through the setup route and the store. Returns the first day of each week and what the test looks for."""
    made = client.post("/api/setup/business", json={"name": BUSINESS, "kind": "business"})
    assert made.status_code == 200, made.text
    side, me = made.json()["project"], cfg.workspace.user.person
    today = datetime.now(UTC).astimezone(zone(cfg)).date()
    quiet = today - timedelta(days=today.weekday()) + timedelta(days=7)
    full = quiet + timedelta(days=14)
    digest = hashlib.sha256(MAIL.encode("utf-8")).hexdigest()
    ws.sources_dir.mkdir(parents=True, exist_ok=True)
    (ws.sources_dir / f"{digest}.txt").write_text(MAIL, encoding="utf-8")

    with store.transaction() as tx:

        def on(monday, n: int) -> str:
            return (monday + timedelta(days=n)).isoformat()

        def todo(text: str, due: str, **more) -> str:
            owners = more.pop("owners", [{"person": me}])
            return tx.create("action", {"text": text, "owners": owners, "due": due, **more}, _PM).id

        def event(title: str, start: str, end: str | None = None) -> str:
            return tx.create("event", {"title": title, "start": start, "end": end, "project": side}, _PM).id

        gideon = tx.create("person", {"full_name": "Gideon", "sides": [side]}, _PM).id
        mail = tx.create(
            "source",
            {
                "received_at": datetime.now(UTC).isoformat(),
                "kind": "email",
                "title": "Your plan",
                "content_hash": digest,
                "trust": "untrusted",
                "sender": "Dana Lark <dana.lark@example.com>",
            },
            _PM,
        ).id
        told = {"source": mail, "evidence": {"source": mail, "quote": QUOTE}, "on_asks": "nothing"}
        todo("Send the invoice for the spring lanterns", on(today, -9))
        for monday in (quiet, full):
            renewal = {"text": "The lantern plan renews", "on": on(monday, 1), "on_kind": "renewal", "project": side}
            tx.create("fact", {**renewal, **told}, _PM)
            tx.create("fact", {"text": "The workshop lease ends", "on": on(monday, 3), "on_kind": "expiry"}, _PM)
            todo("Send the quote for the harbor lights", on(monday, 1), project=side)
            todo("Check the drawings", on(monday, 2), owners=[{"person": gideon}], project=side)
            todo("Order the glass", on(monday, 0), status="done")
        target = {"name": "Harbor lights", "parent": side, "target": on(quiet, 2)}
        harbor = tx.create("project", target, _PM).id
        # A day with more than its column shows at once.
        for n in range(4):
            todo(f"Pack box {n + 1} for the market", on(full, 4))
        event("Meet about the harbor lights", f"{on(full, 1)}T10:00:00", f"{on(full, 1)}T11:00:00")
        event("Visit the workshop", f"{on(full, 3)}T14:00:00", f"{on(full, 3)}T15:30:00")
        event("Lantern fair", on(full, 2))
    return {
        "today": today.isoformat(),
        "quiet": quiet.isoformat(),
        "empty": (quiet + timedelta(days=7)).isoformat(),
        "full": full.isoformat(),
        "quote": QUOTE,
        "project": harbor,
    }
