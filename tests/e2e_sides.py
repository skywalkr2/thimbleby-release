"""What the side filter's server is seeded with (`tests/e2e_server.py --sides`), apart from the server so a test can
read it without starting one: a workspace made as a person with no work makes it, then a job and a business added as
setup adds them, so there are three sides (Personal, the job, the business). Each side holds a to-do of the person's
own and a promise of someone else's; two calendars (one for each of the job and the business) are watched with the
side each serves, and two meetings on the business calendar clash. One to-do names no project, so it is on no side and
shows under every choice. Nothing here is read from a real service."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from engine.storage import WriteContext
from tests.conftest import DEMO_B, fixture_records

#: The ids the job and the business get: Personal is the first project a workspace made with no template holds, then the
#: two sides in the order they are added. The calendars' settings name them before the app runs.
JOB_ID = "PRJ-2"
BUSINESS_ID = "PRJ-3"
JOB_CALENDAR = "job-calendar"
BUSINESS_CALENDAR = "business-calendar"

#: What each side's to-do and the other person's promise say, by side; plain words the test reads back from here.
TODOS = {
    "personal": "Book the dentist",
    "job": "Send the headcount",
    "business": "Order the fabric samples",
    "none": "Renew the parking permit",
}
QUESTIONS = {
    "personal": "Which week suits the dentist?",
    "job": "Who covers the front desk?",
    "business": "Which fabric do you want first?",
}
PROMISES = {
    "personal": "Return the borrowed ladder",
    "job": "Share the rota",
    "business": "Confirm the print run",
}
MEETINGS = {
    "business": ("Supplier call", "Fitting appointment"),
    "job": ("Team planning",),
}


def names() -> tuple[str, str]:
    """The job's and the business's names, from the fixture's organizations."""
    orgs = fixture_records(DEMO_B, "organization")
    return orgs[0]["name"], orgs[2]["name"]


def calendar_sources() -> list[dict]:
    """The two calendars, each serving one side; never read (nothing here reaches a real service)."""
    return [
        {
            "id": JOB_CALENDAR,
            "connector": "calendar",
            "label": "Job calendar",
            "enabled": False,
            "every_minutes": 43200,
            "sides": [JOB_ID],
        },
        {
            "id": BUSINESS_CALENDAR,
            "connector": "calendar",
            "label": "Business calendar",
            "enabled": False,
            "every_minutes": 43200,
            "sides": [BUSINESS_ID],
        },
    ]


#: What the views' browser test reads: a project of the job side that is in two of the person's views, with a to-do
#: under it, and a second project that is in the first view only.
VIEWS = {
    "project": "Shared rota",
    "todo": "Draft the shared rota",
    "only_project": "Portfolio audit",
    "only_todo": "Review the portfolio audit",
    "first": "Manager's portfolio",
    "second": "My projects",
}


def _due() -> str:
    """A day a month ahead: every to-do has a date, so each lists as a row with its menu, not under Needs a date."""
    return (date.today() + timedelta(days=30)).isoformat()


def seed_views(store, cfg, seeded):
    """Two views of the job side, one project in both and one in the first only, each with a to-do, made as the person
    makes them (`view.add`, with Undo). Adds what the browser test reads to `seeded` and returns it."""
    from engine.applier import apply_as_person

    job = seeded["sides"]["job"]["id"]
    me = cfg.workspace.user.person
    ctx = WriteContext(actor="pm", trust="trusted", op="e2e.views")
    with store.transaction() as tx:
        both = tx.create("project", {"name": VIEWS["project"], "parent": job}, ctx).id
        only = tx.create("project", {"name": VIEWS["only_project"], "parent": job}, ctx).id
        tx.create("action", {"text": VIEWS["todo"], "owners": [{"person": me}], "project": both, "due": _due()}, ctx)
        tx.create(
            "action", {"text": VIEWS["only_todo"], "owners": [{"person": me}], "project": only, "due": _due()}, ctx
        )
    for name, projects in ((VIEWS["first"], [both, only]), (VIEWS["second"], [both])):
        apply_as_person(
            store, cfg, [{"op": "view.add", "name": name, "side": job, "projects": projects}], "Added a view"
        )
    return {**seeded, "views": VIEWS}


#: What the week ahead's browser test reads: one calendar entry on each side's project and one on none.
WEEK_ENTRIES = {"job": "Quarterly planning day", "business": "Supplier tasting", "none": "Dentist visit"}


def _seed_week(store, cfg, homes, ctx):
    """One entry of the person's own calendar for each home (the job, the business, none), on a day of this week that is
    neither today nor tomorrow (so Today's and the day footer's counts stay as they are). Returns the entries'
    titles."""
    from engine.week_ahead import week_of

    today = date.today()
    first, last = week_of(cfg, today)
    days = [first + timedelta(days=n) for n in range(7)]
    day = [d for d in days if d not in (today, today + timedelta(days=1))][-1]
    with store.transaction() as tx:
        for hour, (key, home) in zip((9, 11, 13), homes.items(), strict=True):  # one after another: no clash
            data = {
                "title": WEEK_ENTRIES[key],
                "start": f"{day.isoformat()}T{hour:02d}:00:00+00:00",
                "end": f"{day.isoformat()}T{hour + 1:02d}:00:00+00:00",
                "trust": "trusted",
            }
            if home:
                data["project"] = home
            tx.create("event", data, ctx)
    return WEEK_ENTRIES


def seed_sides(client, store, cfg):
    """The to-dos, promises and meetings above, once the two sides are made through the setup route (as setup makes
    them). `client` is a test client of the running app. Returns what the browser test reads."""
    job_name, business_name = names()
    made = [
        client.post("/api/setup/business", json={"name": n, "kind": k})
        for n, k in ((job_name, "job"), (business_name, "business"))
    ]
    assert all(m.status_code == 200 for m in made), [m.text for m in made]
    job, business = (m.json()["project"] for m in made)
    assert (job, business) == (JOB_ID, BUSINESS_ID), "the calendars' settings name the sides by these ids"
    me = cfg.workspace.user.person
    personal = cfg.workspace.project.personal
    homes = {"personal": personal, "job": job, "business": business}
    people = [p for p in fixture_records(DEMO_B, "person") if p["id"] != me]
    ctx = WriteContext(actor="pm", trust="trusted", op="e2e.sides")
    with store.transaction() as tx:
        for side, home in homes.items():
            tx.create("action", {"text": TODOS[side], "owners": [{"person": me}], "project": home, "due": _due()}, ctx)
        tx.create("action", {"text": TODOS["none"], "owners": [{"person": me}], "due": _due()}, ctx)
        for side, home in homes.items():
            tx.create("question", {"to": me, "title": QUESTIONS[side], "kind": "decision", "projects": [home]}, ctx)
        owed_by = {}
        for number, (side, home) in enumerate(homes.items()):
            owed_by[side] = f"{people[number]['full_name']} (side {number + 1})"
            other = tx.create("person", {"full_name": owed_by[side]}, ctx).id
            tx.create(
                "action",
                {
                    "text": PROMISES[side],
                    "owners": [{"person": other}],
                    "promised_to": [me],
                    "basis": "said",
                    "project": home,
                },
                ctx,
            )
        # Tomorrow around midday, whatever zone the person is in: two meetings of the business calendar that overlap,
        # and one of the job calendar that clashes with nothing.
        noon = (datetime.now(UTC) + timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
        slots = [
            (BUSINESS_CALENDAR, "supplier", MEETINGS["business"][0], noon, noon + timedelta(hours=1)),
            (
                BUSINESS_CALENDAR,
                "fitting",
                MEETINGS["business"][1],
                noon + timedelta(minutes=30),
                noon + timedelta(hours=1, minutes=30),
            ),
            (JOB_CALENDAR, "planning", MEETINGS["job"][0], noon + timedelta(hours=3), noon + timedelta(hours=4)),
        ]
        for source, key, title, start, end in slots:
            tx.create(
                "snapshot",
                {
                    "source": source,
                    "key": key,
                    "title": title,
                    "content_hash": key,
                    "seen_at": datetime.now(UTC).isoformat(),
                    "event": {"start": start.isoformat(), "end": end.isoformat()},
                },
                ctx,
            )
    week = _seed_week(store, cfg, {"job": job, "business": business, "none": None}, ctx)
    return {
        "week": week,
        "sides": {
            "personal": {"id": personal, "name": "Personal"},
            "job": {"id": job, "name": job_name},
            "business": {"id": business, "name": business_name},
        },
        "todos": TODOS,
        "questions": QUESTIONS,
        "promises": PROMISES,
        "owed_by": owed_by,
        "meetings": MEETINGS,
        "day": (noon).date().isoformat(),
    }


#: What `seed_more_clashes` adds: one pair for each day after tomorrow, on the business calendar.
MORE_MEETINGS = (("Printer visit", "Stock count"), ("Courier pickup", "Market stall"))
#: And a meeting of each calendar early tomorrow that overlap: a clash on both sides, which no one side's
#: briefing holds, so it leads Today's list and the business side's own clashes fold under it.
CROSS_MEETINGS = ("Opening sync", "Dock inspection")


def seed_more_clashes(store) -> dict:
    """More clashes, so Today holds four clashes at risk under the business side and folds all but the first: a clash
    across the job and the business, early tomorrow, and a pair of the business calendar on each of the next two days
    (besides the pair `seed_sides` makes at midday tomorrow). Returns the titles."""
    ctx = WriteContext(actor="pm", trust="trusted", op="e2e.sides")
    day = datetime.now(UTC).replace(hour=9, minute=0, second=0, microsecond=0)
    slots = [
        (JOB_CALENDAR, "cross-0", CROSS_MEETINGS[0], day + timedelta(days=1)),
        (BUSINESS_CALENDAR, "cross-1", CROSS_MEETINGS[1], day + timedelta(days=1, minutes=30)),
    ]
    for number, titles in enumerate(MORE_MEETINGS, start=2):
        for part, title in enumerate(titles):
            slots.append(
                (
                    BUSINESS_CALENDAR,
                    f"more-{number}-{part}",
                    title,
                    day + timedelta(days=number, hours=3, minutes=30 * part),
                )
            )
    with store.transaction() as tx:
        for source, key, title, start in slots:
            tx.create(
                "snapshot",
                {
                    "source": source,
                    "key": key,
                    "title": title,
                    "content_hash": key,
                    "seen_at": datetime.now(UTC).isoformat(),
                    "event": {"start": start.isoformat(), "end": (start + timedelta(hours=1)).isoformat()},
                },
                ctx,
            )
    return {"cross": list(CROSS_MEETINGS), "later": [list(titles) for titles in MORE_MEETINGS]}
