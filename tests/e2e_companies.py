"""What the browser test of the companies the person deals with is seeded with (`tests/e2e_server.py --companies`),
beside a workspace made as a person with no work makes it: a business added as setup adds it; a company written to at an
address with no gap to break at, put on the list as the app puts it; one of its people on file, who writes from its own
site; the same company again under the name and the site of its counter, with somebody there and something open; and a
to-do and a question from somebody nobody knows, which are on no side."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from engine import companies
from engine.storage import WriteContext

BUSINESS = "Example Lanterns"
COMPANY = "Quarry Stone and Reclaimed Timber Supply Cooperative"
ADDRESS = "orders-and-delivery-questions@quarrystoneandreclaimedtimber.example"
THERE = ("Dana Lark", "dana.lark@quarrystoneandreclaimedtimber.example")
COUNTER = "Reclaimed Oak Counter"
COUNTER_ADDRESS = "hello@reclaimedoak.example"
BEHIND_IT = ("Wren Harrow", "wren.harrow@reclaimedoak.example")
COUNTER_WAITS = "Say when the oak counter opens"
WAITS = "Send the price list for the reclaimed oak"
STRANGER = "Osric Pell <osric.pell@fernfold.example>"
TODOS = ["Send back the form for the hall", "Send back the form for the garden"]
QUESTION = "Which week suits the visit?"
_PM = WriteContext(actor="pm", trust="trusted", op="e2e.companies")
_MAIL = WriteContext(actor="assistant", trust="untrusted", op="e2e.companies")


def seed_companies(client, store, cfg) -> dict:
    """Seed it through the setup route, the store and the app's own start. Returns what the test reads."""
    made = client.post("/api/setup/business", json={"name": BUSINESS, "kind": "business"})
    assert made.status_code == 200, made.text
    side, me = made.json()["project"], cfg.workspace.user.person
    now = datetime.now(UTC)
    due = (now + timedelta(days=30)).date().isoformat()
    with store.transaction() as tx:
        reach = {"how_to_reach": {"email": [ADDRESS]}, "unlisted": True, "added_after": 2, "sides": [side]}
        desk = tx.create("person", {"full_name": COMPANY, **reach}, _MAIL).id
        reach |= {"how_to_reach": {"email": [COUNTER_ADDRESS]}}
        counter = tx.create("person", {"full_name": COUNTER, **reach}, _MAIL).id
        for name, address in (THERE, BEHIND_IT):
            reach = {"how_to_reach": {"email": [address]}, "name_verified": True, "sides": [side]}
            tx.create("person", {"full_name": name, **reach}, _PM)
        waits = {"text": WAITS, "owners": [{"person": desk}], "status": "open", "project": side, "due": due}
        tx.create("action", waits, _MAIL)
        tx.create("action", {**waits, "text": COUNTER_WAITS, "owners": [{"person": counter}]}, _MAIL)
        copied = {"kind": "follow_up", "person": desk, "text": "Could you send the price list?", "at": now.isoformat()}
        tx.create("copy", copied, _PM)
        fields = {
            "received_at": now.isoformat(),
            "kind": "email",
            "title": "The forms",
            "content_hash": "c" * 64,
            "trust": "untrusted",
            "sender": STRANGER,
        }
        mail = tx.create("source", fields, _MAIL).id
        todos = [
            tx.create(
                "action",
                {"text": text, "owners": [{"person": me}], "status": "open", "source": mail, "due": due},
                _MAIL,
            ).id
            for text in TODOS
        ]
        asked = {"to": me, "title": QUESTION, "status": "open", "kind": "decision", "source": mail}
        question = tx.create("question", asked, _MAIL).id
    with store.transaction() as tx:
        org = companies.place(tx, cfg, desk, _MAIL)
        twin = companies.place(tx, cfg, counter, _MAIL)
    assert companies.settle(store, cfg) == 2
    return {
        "business": {"id": side, "name": BUSINESS},
        "company": {"id": org, "name": COMPANY, "address": ADDRESS, "waits": WAITS, "person": THERE[0]},
        "twin": {
            "id": twin,
            "name": COUNTER,
            "address": COUNTER_ADDRESS,
            "waits": COUNTER_WAITS,
            "person": BEHIND_IT[0],
        },
        "todos": [{"id": i, "text": text} for i, text in zip(todos, TODOS, strict=True)],
        "question": {"id": question, "title": QUESTION},
    }
