"""What `tests/e2e_server.py --mac-screens` adds to the worst-case workspace (`tests/e2e_worst_case.py`), for the walk
of the main screens in the engine of the Mac app's window. Made up throughout.

- projects inside one side, one of them with nothing but a name, and one inside another;
- paused to-dos whose reasons are long and name a person, the person's own and one they wait on, and one with a short
  reason;
- a week with ten deliveries, some of them arrived, several with the shop's name first and long.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from engine.storage import WriteContext
from engine.today import zone
from tests.e2e_worst_case import monday

#: What each delivery is called, the day of the week it is on (Monday is 0; every day has one, so a day opened on
#: any date shows one) and whether it has arrived.
DELIVERIES = (
    ("Lantern Goods delivery: a reading lamp", 0, True),
    ("Lantern Goods delivery: two shades", 0, True),
    ("Harborview Garden Supply delivery: seed trays and a hose", 1, True),
    ("Fern and Barrow delivery: watering cans", 1, False),
    ("Delivery: a box of envelopes", 2, True),
    ("Harborview Garden Supply delivery: potting mix", 2, False),
    ("Paperhouse delivery: account books", 3, False),
    ("Fern and Barrow delivery: a trellis", 4, False),
    ("Paperhouse delivery: labels", 5, False),
    ("Lantern Goods delivery: spare bulbs", 6, False),
)
LONG_REASON = (
    "word from {name} in writing that the hall is ours for the whole of the second weekend, with the keys, the alarm "
    "code and the name of whoever locks up on Sunday evening"
)


def seed_mac_screens(store, cfg, sides: list[str], people: list[str]) -> dict:
    """Adds the records above; `sides` and `people` are the worst case's own. Returns what a test reads."""
    ctx = WriteContext(actor="pm", trust="trusted", op="e2e.mac-screens")
    mail = WriteContext(actor="assistant", trust="untrusted", op="event.add")
    me = cfg.workspace.user.person
    today = datetime.now(UTC).astimezone(zone(cfg)).date()
    home = sides[0]
    with store.transaction() as tx:

        def project(name: str, parent: str | None, **more) -> str:
            data = {"name": name, **more}
            if parent:
                data["parent"] = parent
            return tx.create("project", data, ctx).id

        # A person named in the words themselves, who is a link in the mark; the other to-do is held on a person.
        reason = LONG_REASON.format(name=tx.get("person", people[0]).data["full_name"])
        held_by = tx.get("person", people[1]).data["full_name"]
        bare = project("Spring plant sale", home)
        fair = project("Autumn harvest fair", home, summary="The fair in the second weekend of October.")
        projects = [bare, fair, project("Stalls and tents", fair), project("Reading room repairs", None)]
        for n, into in enumerate((bare, bare, fair, projects[2])):
            due = (today + timedelta(days=n)).isoformat()
            tx.create(
                "action", {"text": f"Order part {n + 1}", "owners": [{"person": me}], "project": into, "due": due}, ctx
            )
        paused = [
            tx.create(
                "action",
                {
                    "text": text,
                    "owners": [{"person": who}],
                    "project": bare,
                    "on_hold": {"waiting_for": words, "since": today.isoformat(), **on},
                },
                ctx,
            ).id
            for text, who, words, on in (
                ("Book the hall", me, reason, {}),
                ("Print the posters", me, "the final date", {"on": people[1]}),
                ("Measure the hall", people[1], reason, {}),
            )
        ]
        begins = monday(cfg)
        for title, day, arrived in DELIVERIES:
            tx.create(
                "event",
                {
                    "title": title,
                    "start": (begins + timedelta(days=day)).isoformat(),
                    "trust": "untrusted",
                    "delivery": {"order": f"MS-{day}{len(title)}", "status": "arrived" if arrived else "on_its_way"},
                },
                mail,
            )
    return {
        "side": home,
        "bare": bare,
        "projects": projects,
        "paused": paused,
        "reason": reason,
        "people": people[:2],
        "waits_on": held_by,
        "deliveries": len(DELIVERIES),
    }
