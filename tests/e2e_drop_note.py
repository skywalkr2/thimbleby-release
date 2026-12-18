"""What the drop-and-note journey's server is seeded with (`tests/e2e_server.py --drop-note`), apart from the server so
a test can read it without starting one: the stand-in channel serving a plain mailbox with acting on, a person with an
address and three to-dos that person was told about (dropped from the row's menu). Every address is on example.com."""

from __future__ import annotations

from datetime import UTC, datetime

from engine.storage import WriteContext
from tests.conftest import DEMO_B, fixture_records

SOURCE = "e2e-note-mail"
ACCOUNT = f"mailbox:{SOURCE}"
ADDRESS = "drop.note.recipient@example.com"


def seed_drop_note(store, cfg):
    """Returns the stand-in channel and what the browser test reads: the person told and three to-dos they were
    told about, one for each path dropped from the row's menu. The held drop on Today is the demo's own."""
    from engine.channels import FakeChannel

    channel = FakeChannel(accounts=("mailbox",))
    store.plugins.core_channels.pop("mailbox", None)
    store.plugins.core_channels["fake"] = channel.registration()
    pm = cfg.workspace.user.person
    guest = next(p for p in fixture_records(DEMO_B, "person") if p["id"] != pm)
    ctx = WriteContext(actor="pm", trust="trusted", op="e2e.drop-note")
    today = datetime.now(UTC).date().isoformat()
    with store.transaction() as tx:
        found = tx.get("person", guest["id"])
        reach = {**(found.data.get("how_to_reach") or {}), "email": ADDRESS}
        tx.update("person", guest["id"], {"how_to_reach": reach}, ctx, read_version=found.version)

    def told(text: str) -> str:
        with store.transaction() as tx:
            return tx.create(
                "action", {"text": text, "owners": [{"person": guest["id"]}], "told": {guest["id"]: today}}, ctx
            ).id

    return channel, {
        "guest": {"id": guest["id"], "name": guest["full_name"]},
        "row": {"id": told("Send the signed release form"), "text": "Send the signed release form"},
        "edited": {"id": told("Return the corrected index pages"), "text": "Return the corrected index pages"},
        "approved": {"id": told("Book the hall for the launch"), "text": "Book the hall for the launch"},
    }
