"""What the briefing's side-scope server is seeded with (`tests/e2e_server.py --brief-scope`), apart from the server
so a test can read it without starting one: a workspace made as a person with no work makes it, then a job added as
setup adds it, so there are two sides (Personal and the job), on a morning with the morning brief due.

Three sources are watched: the job's mail (read a minute ago), a calendar that serves Personal and a spare source that
serves no side. The two that serve Personal or nothing wait for a retry time far ahead, so the running worker leaves
them alone and each shows as waiting. Both sides hold a meeting that an invitation moved overnight; the job's now
overlaps a Personal entry. Nothing here is read from a real service."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from engine.storage import WriteContext
from tests.conftest import DEMO_B, fixture_records

#: The job's id: Personal is the first project a workspace made with no template holds, the job is added after it. The
#: sources' settings name both before the app runs.
PERSONAL_ID = "PRJ-1"
JOB_ID = "PRJ-2"
MAIL = "scope-mail"
CALENDAR = "scope-calendar"
SPARE = "scope-spare"
LABELS = {MAIL: "Job mail", CALENDAR: "Home calendar", SPARE: "Spare folder"}
#: What each meeting is called, by whose it is.
MEETINGS = {"job": "Print call", "personal": "School concert", "dentist": "Dentist"}

_RULE = WriteContext(actor="engine", trust="untrusted", op="calendar.keep")
_PM = WriteContext(actor="pm", trust="trusted", op="e2e.brief-scope")


def sources() -> list[dict]:
    """The three watched sources: the mail serves the job, the calendar serves Personal, the spare serves no side."""
    return [
        {
            "id": MAIL,
            "connector": "mailbox",
            "label": LABELS[MAIL],
            "every_minutes": 43200,
            "sides": [JOB_ID],
            "settings": {"host": "mail.example.com", "user": "rowan@example.com", "password": "env:SCOPE_PASSWORD"},
        },
        {
            "id": CALENDAR,
            "connector": "calendar",
            "label": LABELS[CALENDAR],
            "every_minutes": 43200,
            "sides": [PERSONAL_ID],
            "settings": {"address": "env:SCOPE_CALENDAR"},
        },
        {
            "id": SPARE,
            "connector": "mailbox",
            "label": LABELS[SPARE],
            "every_minutes": 43200,
            "settings": {"host": "mail.example.com", "user": "sam@example.com", "password": "env:SCOPE_SPARE"},
        },
    ]


def seed_brief_scope(client, store, cfg):
    """The job, the three sources' runs and the meetings above, once the job is made through the setup route (as setup
    makes it). `client` is a test client of the running app. Returns what the browser test reads."""
    made = client.post("/api/setup/business", json={"name": job_name(), "kind": "job"})
    assert made.status_code == 200, made.text
    job = made.json()["project"]
    personal = cfg.workspace.project.personal
    assert (personal, job) == (PERSONAL_ID, JOB_ID), "the sources' settings name the sides by these ids"
    now = datetime.now(UTC)
    today = now.date().isoformat()

    def at(clock: str) -> str:
        return f"{today}T{clock}:00+00:00"

    def create(kind, ctx, **data):
        with store.transaction() as tx:
            return tx.create(kind, data, ctx).id

    def invited(title, start, end, project):
        return create(
            "event",
            _RULE,
            title=title,
            start=start,
            end=end,
            invitation=True,
            organizer={"address": "organizer@example.com", "name": "Quinn Fictional"},
            project=project,
        )

    def moved(event, start, end):
        with store.transaction() as tx:
            found = tx.get("event", event)
            tx.update("event", event, {"start": start, "end": end}, _RULE, read_version=found.version)

    before = store.clock
    try:
        create(
            "event",
            _PM,
            title=MEETINGS["dentist"],
            start=at("10:00"),
            end=at("11:00"),
            project=personal,
            trust="trusted",
        )
        store.clock = lambda: (now - timedelta(days=3)).isoformat(timespec="seconds")
        print_call = invited(MEETINGS["job"], at("14:00"), at("15:00"), job)
        concert = invited(MEETINGS["personal"], at("18:00"), at("19:00"), personal)
        # Both moved in the early hours of today: the job's now overlaps the dentist, Personal's clashes with nothing.
        store.clock = lambda: (now - timedelta(hours=3)).isoformat(timespec="seconds")
        moved(print_call, at("10:30"), at("11:30"))
        moved(concert, at("19:00"), at("20:00"))
        # The job's mail was read a minute ago. The other two are held for a retry a month ahead: never read, and the
        # worker leaves them alone, so each stays waiting.
        later = (now + timedelta(days=30)).isoformat()
        store.clock = lambda: (now - timedelta(minutes=1)).isoformat(timespec="seconds")
        create("watch_run", _RULE, source=MAIL, started_at=store.clock(), outcome="ok")
        for source in (CALENDAR, SPARE):
            create("watch_run", _RULE, source=source, started_at=store.clock(), outcome="throttled", retry_at=later)
    finally:
        store.clock = before
    return {
        "sides": {"personal": {"id": personal, "name": "Personal"}, "job": {"id": job, "name": job_name()}},
        "meetings": MEETINGS,
        "sources": LABELS,
        "events": {"job": print_call, "personal": concert},
    }


def job_name() -> str:
    """The job's name, from the fixture's organizations."""
    return fixture_records(DEMO_B, "organization")[0]["name"]
