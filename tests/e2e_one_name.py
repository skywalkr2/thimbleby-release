"""What the browser test of one name in two messages is seeded with (`tests/e2e_server.py --one-name`), beside a
workspace made as a person with no work makes it: a business added as setup adds it, two people on file who share a
first name, and mails that ask something of a name, one on each side each time: of that first name alone, of a first and
a last name nobody knows, and of a last name behind a title. Mails from senders nobody knows come last, whose questions
stand under one row."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from engine.storage import WriteContext
from tests.test_knowledge_records import apply, source

FIRST = "Osric"
PEOPLE = [f"{FIRST} Pell", f"{FIRST} Vantam"]
BUSINESS = "Example Lanterns"
#: What each side's mail asks of the first name.
ASKED = {"business": "Order the lanterns for the shop", "personal": "Collect the children at five"}
#: A first and a last name, asked about once for both sides' mails, and a last name behind a title, asked on each side.
FULL, TITLED = "Bram Tolliver", "Mr Harrow"
NAMED = [
    (FULL, "business", "Send the price list for the lamps"),
    (FULL, "personal", "Bring the folding chairs back"),
    (TITLED, "business", "Fix the broken till"),
    (TITLED, "personal", "Sign the school form"),
]
STRANGERS = ["Wren Aldous", "Tamsin Orrell", "Linnet Farrow", "Corin Haske"]
_PM = WriteContext(actor="pm", trust="trusted", op="e2e.one-name")
_MAIL = WriteContext(actor="assistant", trust="untrusted", op="e2e.one-name")


def seed_one_name(client, store, cfg) -> dict:
    """Seed it through the setup route and the applier, as the running app would. Returns what the test reads."""
    made = client.post("/api/setup/business", json={"name": BUSINESS, "kind": "business"})
    assert made.status_code == 200, made.text
    sides = {"business": made.json()["project"], "personal": cfg.workspace.project.personal}
    now = datetime.now(UTC)
    with store.transaction() as tx:
        people = {name: tx.create("person", {"full_name": name}, _PM).id for name in PEOPLE}
    changes = {}
    mails = [(side, FIRST, text) for side, text in ASKED.items()] + [(side, name, text) for name, side, text in NAMED]
    for minutes, (side, name, text) in enumerate(mails, start=1):
        at = (now - timedelta(minutes=minutes)).isoformat()
        step = {
            "op": "action.add",
            "text": text,
            "owners": [name],
            "project": sides[side],
            "evidence": {"quote": text},
        }
        key = f"<{side}-{minutes}@example.com>"
        watched = {"source": "mail", "key": key, "change": "new", "author": "a@example.com"}
        mail = source(store, title=text, received_at=at, kind="watched:mailbox", watched=watched)
        changes[text], _ = apply(store, cfg, [step], origin="input", trust="untrusted", source_id=mail, raw=text)
        with store.transaction() as tx:
            asked = tx.get("request", tx.get("changeset", changes[text]).data["request"])
            tx.update("request", asked.id, {"changeset": changes[text]}, _MAIL, read_version=asked.version)
    with store.transaction() as tx:
        for minutes, name in enumerate(STRANGERS, start=9):
            sender = f"{name} <{name.lower().replace(' ', '.')}@quarryfold.example.com>"
            fields = {
                "received_at": (now - timedelta(minutes=minutes)).isoformat(),
                "kind": "email",
                "title": f"A form from {name}",
                "content_hash": f"{minutes:064d}",
                "trust": "untrusted",
                "sender": sender,
            }
            mail = tx.create("source", fields, _MAIL).id
            todo = {
                "text": f"Send {name} the form",
                "owners": [{"person": cfg.workspace.user.person}],
                "status": "open",
            }
            tx.create("action", {**todo, "source": mail}, _MAIL)
    return {
        "first": FIRST,
        "people": people,
        "business": BUSINESS,
        "full": {"name": FULL, **{side: text for name, side, text in NAMED if name == FULL}},
        "titled": {"name": TITLED, **{side: text for name, side, text in NAMED if name == TITLED}},
        "asked": ASKED,
        "strangers": STRANGERS,
    }
