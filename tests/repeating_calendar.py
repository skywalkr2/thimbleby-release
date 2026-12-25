"""A workspace whose calendars are real calendar files, read again on each day a test says (design 6.32). Tests about
meetings that repeat start here, so what they check is what a connected calendar keeps, not entries made by hand."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import yaml

from engine.storage import Store, WriteContext
from engine.watch import refresh
from engine.workspace import init_workspace
from tests.conftest import DEMO_B

TEST = WriteContext(actor="test", trust="trusted", op="test")
#: A Thursday, eleven days before the first Monday most tests use.
START = datetime(2030, 3, 7, 6, 0, tzinfo=UTC)


def meeting(
    uid="weekly@calendar.example.com",
    title="Harbor review",
    start="20300311T090000Z",
    end="20300311T100000Z",
    rule="FREQ=WEEKLY;BYDAY=MO",
    skipped=(),
    changed=(),
    organizer="Tamsin Marlow",
    guest="Dara Keene",
    more="",
):
    """One event of a calendar file: repeating by `rule`, without the `skipped` dates, and with each of the `changed`
    ones (its original start, and its new start and end) at another time."""

    def people() -> str:
        def address(name: str) -> str:
            return name.lower().replace(" ", ".") + "@example.com"

        return (
            f"ORGANIZER;CN={organizer}:mailto:{address(organizer)}\n"
            f"ATTENDEE;CN={guest};PARTSTAT=ACCEPTED:mailto:{address(guest)}\n"
        )

    head = f"BEGIN:VEVENT\nUID:{uid}\nDTSTAMP:20300301T080000Z\n"
    text = head + f"DTSTART:{start}\nDTEND:{end}\n" + (f"RRULE:{rule}\n" if rule else "")
    text += "".join(f"EXDATE:{day}\n" for day in skipped) + f"SUMMARY:{title}\n" + people() + more + "END:VEVENT\n"
    for was, new_start, new_end in changed:
        text += head + f"RECURRENCE-ID:{was}\nDTSTART:{new_start}\nDTEND:{new_end}\nSUMMARY:{title}\n"
        text += people() + "END:VEVENT\n"
    return text


class Calendars:
    """The workspace: `write` changes what a calendar's file holds, `read` reads it as of a moment."""

    def __init__(self, tmp_path, *names):
        self.ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
        self.files = {name: tmp_path / f"{name}.ics" for name in names}
        sources = []
        for name, file in self.files.items():
            source = {"id": name, "connector": "calendar", "label": name.title(), "settings": {"file": str(file)}}
            sources.append(source)
            self.write(name)
        (self.ws.config_dir / "watch.yaml").write_text(
            yaml.safe_dump({"version": 1, "sources": sources}), encoding="utf-8"
        )
        self.cfg = self.ws.config(env={"COCKPIT__WORKSPACE__USER__TIMEZONE": "UTC"})
        self.now = START
        self.store = Store(self.ws.db_path, cfg=self.cfg, clock=lambda: self.now.isoformat())

    def write(self, name, *events) -> None:
        self.files[name].write_text(
            "BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//Fictional//Calendar//EN\n" + "".join(events) + "END:VCALENDAR\n",
            encoding="utf-8",
        )

    def read(self, now, *names) -> None:
        self.now = now
        for name in names or self.files:
            result = refresh(self.ws, self.store, self.cfg, name, now)
            assert result.problem is None, result.problem

    def read_each_morning(self, first, days) -> None:
        for n in range(days):
            self.read(first + timedelta(days=n))

    def person(self, name) -> str:
        """Somebody the workspace knows, by the address the calendar has for them."""
        address = name.lower().replace(" ", ".") + "@example.com"
        with self.store.transaction() as tx:
            return tx.create("person", {"full_name": name, "how_to_reach": {"email": address}}, TEST).id

    def entries(self) -> list:
        return [e for e in self.store.read().list("event") if e.data.get("source") in self.files]
