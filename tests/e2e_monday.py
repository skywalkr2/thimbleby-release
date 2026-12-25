"""What the Monday journey's server is seeded with (`tests/e2e_server.py --monday`), apart from the server so a test can
read it without starting one: a job beside the person's own life, someone on it the person reports to, with an
address, and the words the stand-in assistant drafts the week's message in. The account that sends and the stand-in
channel are the act journey's (`--acts`)."""

from __future__ import annotations

from engine.storage import WriteContext

JOB = "Weekday job"
MANAGER = "Lena Fictional"
ADDRESS = "lena.fictional@example.com"
DRAFT = "Hello,\n\nThe proof shipped. The print order closes Thursday.\n\nThank you.\n"

_PM = WriteContext(actor="pm", trust="trusted", op="e2e.monday")


def seed_monday(client, store) -> dict:
    """The job, made through the setup route as setup makes it, and the person's manager on it. `client` is a test
    client of the running app. Returns what the browser test reads."""
    made = client.post("/api/setup/business", json={"name": JOB, "kind": "job"})
    assert made.status_code == 200, made.text
    job = made.json()["project"]
    with store.transaction() as tx:
        manager = tx.create(
            "person",
            {"full_name": MANAGER, "stance": "report_to", "sides": [job], "how_to_reach": {"email": ADDRESS}},
            _PM,
        ).id
    return {"job": job, "manager": {"id": manager, "name": MANAGER, "address": ADDRESS}, "draft": DRAFT}
