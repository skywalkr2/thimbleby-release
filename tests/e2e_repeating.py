"""What the repeating meetings' server is seeded with (`tests/e2e_server.py --repeating`), apart from the server so a
test can read it without starting one: a workspace made as a person with no work makes it, with two calendars that are
real calendar files on this computer.

Both files hold one weekly meeting with somebody the person has something open with, first read three days ago and read
again each morning since, with a date of it later today. This morning's read brought a second weekly meeting, sent to
both calendars, and moved a third to another time of day. An appointment two days ahead was read from a mail,
so it is an entry the app keeps itself, on no calendar. Nothing here is read from a real service."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

from engine.storage import WriteContext
from engine.watch import refresh
from tests.repeating_calendar import meeting

CALENDARS = {"repeating-work": "Work calendar", "repeating-home": "Home calendar"}
HELD, SENT, MOVED = "Harbor review", "Paper order", "Ink count"
ORGANIZER = "Tamsin Marlow"
MAILED = "Boiler service"
_PM = WriteContext(actor="pm", trust="trusted", op="e2e.repeating")


def sources(folder) -> list[dict]:
    """The two watched calendars, each a file in `folder`, read again only when the seed reads it."""
    folder.mkdir(parents=True, exist_ok=True)
    return [
        {
            "id": name,
            "connector": "calendar",
            "label": label,
            "every_minutes": 43200,
            "settings": {"file": str(folder / f"{name}.ics")},
        }
        for name, label in CALENDARS.items()
    ]


def seed_repeating(ws, store, cfg, folder):
    """Read the two files on four mornings, the last of them today's. Returns what the browser test reads."""
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    before = store.clock

    def weekly(uid: str, title: str, days: int, clock: int) -> str:
        """A meeting each week from `days` from today on, at `clock` o'clock."""
        start = (now + timedelta(days=days)).replace(hour=clock, minute=0)
        stamp = "%Y%m%dT%H%M%SZ"
        return meeting(
            uid=f"{uid}@calendar.example.com",
            title=title,
            start=start.strftime(stamp),
            end=(start + timedelta(hours=1)).strftime(stamp),
            rule="FREQ=WEEKLY",
            organizer=ORGANIZER,
        )

    def write(*events: str) -> None:
        for name in CALENDARS:
            (folder / f"{name}.ics").write_text(
                "BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//Fictional//Calendar//EN\n"
                + "".join(events)
                + "END:VCALENDAR\n",
                encoding="utf-8",
            )

    def read(moment: datetime) -> None:
        store.clock = lambda: moment.isoformat(timespec="seconds")
        for name in CALENDARS:
            result = refresh(ws, store, cfg, name, moment)
            assert result.problem is None, result.problem

    held, moving = weekly("held", HELD, -7, 15), weekly("moving", MOVED, -5, 10)
    try:
        store.clock = lambda: (now - timedelta(days=9)).isoformat(timespec="seconds")
        with store.transaction() as tx:
            reach = {"email": ORGANIZER.lower().replace(" ", ".") + "@example.com"}
            person = tx.create("person", {"full_name": ORGANIZER, "how_to_reach": reach}, _PM).id
            mine = [{"person": cfg.workspace.user.person}]
            tx.create("action", {"text": "Send the paper sizes", "owners": mine, "promised_to": [person]}, _PM)
            mail = {
                "received_at": store.clock(),
                "kind": "watched:mailbox",
                "title": f"Your {MAILED.lower()}",
                "content_hash": hashlib.sha256(MAILED.encode()).hexdigest(),
                "trust": "untrusted",
                "watched": {"source": "mail", "key": "<boiler@example.com>", "change": "new"},
            }
            day = (now + timedelta(days=2)).replace(hour=9, minute=0)
            booked = {"start": day.isoformat(), "end": (day + timedelta(hours=1)).isoformat(), "trust": "untrusted"}
            booking = tx.create(
                "event", {"title": MAILED, "source": tx.create("source", mail, _PM).id, **booked}, _PM
            ).id
        write(held, moving)
        for days in (3, 2, 1):
            read(now - timedelta(days=days, hours=1))
        write(held, weekly("moving", MOVED, -5, 13), weekly("sent", SENT, 2, 11))
        read(now - timedelta(minutes=5))
    finally:
        store.clock = before
    return {"held": HELD, "sent": SENT, "moved": MOVED, "organizer": ORGANIZER, "mailed": MAILED, "booking": booking}
