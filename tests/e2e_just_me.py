"""What the "Just me" journey's server is seeded with (`tests/e2e_server.py --just-me`), apart from the server so a test
can read it without starting one: a workspace made as a person with no work makes it (no template, no side beside
Personal), holding an area of life, a person with their relation and how to reach them, a to-do and a question on
Personal."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from engine.storage import WriteContext
from tests.conftest import DEMO_B, fixture_records

#: The area, the relation and the address a person is given: ordinary words of a personal life.
AREA = "Home"
RELATION = "my sister"
ADDRESS = "family.member@example.com"
TODO = "Book the dentist"
QUESTION = "Which week suits the dentist?"


def the_person() -> str:
    """The full name of the workspace's own person, read from the fixture."""
    return fixture_records(DEMO_B, "person")[0]["full_name"]


def seed_just_me(store, cfg):
    """An area under Personal, a person who is somebody to the person (with an address), and an open to-do and an open
    question on Personal. Returns what the browser test reads."""
    me = cfg.workspace.user.person
    personal = cfg.workspace.project.personal
    relative = fixture_records(DEMO_B, "person")[1]["full_name"]
    ctx = WriteContext(actor="pm", trust="trusted", op="e2e.just-me")
    # Every to-do has a date: a month ahead, so it lists as a row with its menu and not under Needs a date.
    due = (date.today() + timedelta(days=30)).isoformat()
    with store.transaction() as tx:
        area = tx.create("project", {"name": AREA, "parent": personal, "area": True}, ctx).id
        person = tx.create(
            "person",
            {"full_name": relative, "relation": RELATION, "how_to_reach": {"email": ADDRESS}},
            ctx,
        ).id
        todo = tx.create("action", {"text": TODO, "owners": [{"person": me}], "project": area, "due": due}, ctx).id
        question = tx.create(
            "question", {"to": me, "title": QUESTION, "kind": "decision", "projects": [personal]}, ctx
        ).id
    return {
        "personal": personal,
        "area": {"id": area, "name": AREA},
        "person": {"id": person, "name": relative, "relation": RELATION, "address": ADDRESS},
        "todo": {"id": todo, "text": TODO},
        "question": {"id": question, "title": QUESTION},
    }


def seed_first_go(store) -> str:
    """One run held for the person's first go, as a first read leaves it, so Today has the line that offers the go.
    Nothing else is made: the rest of the workspace is what a person has on the first day. Returns the request's id."""
    from engine.dispatcher import FIRST_GO

    ctx = WriteContext(actor="pm", trust="trusted", op="e2e.first-day")
    with store.transaction() as tx:
        return tx.create(
            "request",
            {
                "task": "notes",
                "origin": "input",
                "state": "needs_you",
                "waiting": FIRST_GO,
                "approval": "required",
                "estimate_usd": 0.3,
                "created_at": datetime.now(UTC).isoformat(),
            },
            ctx,
        ).id


#: The title of the question `seed_personal_evening` leaves on Personal.
EVENING_QUESTION = "Which day should the family trip start?"


def seed_personal_evening(store, cfg) -> str:
    """One decision the assistant raised, ten minutes before the server's clock, from a message that came in then, on
    the Personal project: what a person with no work side finds on a Friday evening. Returns the question's id."""
    at = (datetime.fromisoformat(store.clock()) - timedelta(minutes=10)).isoformat()
    ctx = WriteContext(actor="pm", trust="trusted", op="e2e.personal-evening")
    with store.transaction() as tx:
        origin = tx.create(
            "source",
            {
                "received_at": at,
                "kind": "watched:mailbox",
                "title": "A message",
                "content_hash": "0" * 64,
                "trust": "untrusted",
            },
            ctx,
        ).id
        return tx.create(
            "question",
            {
                "to": cfg.workspace.user.person,
                "title": EVENING_QUESTION,
                "text": EVENING_QUESTION,
                "kind": "decision",
                "source": origin,
                "projects": [cfg.workspace.project.personal],
            },
            ctx,
        ).id
