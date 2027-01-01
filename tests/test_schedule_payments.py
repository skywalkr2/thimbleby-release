"""One payment, one thing on the schedule (design 7.7, "Timeline"): a bill that two calendars hold, or a calendar and a
saved day, stands once in Day, Week, Month and the Timeline and names both places, while anything less sure stays two;
a saved day has a short title for its lane; and a payment or a deadline is marked as one. All of it is made up."""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest
import yaml
from fastapi.testclient import TestClient

from api.app import create_app
from engine.config import load_config
from engine.config.schema import LanguageFile
from engine.config.yaml_edit import set_key
from engine.day_titles import MOST, short
from engine.schedule import clashes_and_left_out, schedule
from engine.timeline import timeline
from engine.watch import refresh
from engine.workspace import init_workspace
from tests.e2e_just_me import the_person
from tests.test_views import CTX, TOKEN

NOW = datetime(2026, 10, 14, 14, 0, tzinfo=UTC)
DAY = date(2026, 10, 20)
WORDS = SimpleNamespace(language=LanguageFile(), workspace=SimpleNamespace(language="en-US"))


def event(uid, title, day=DAY, at=None):
    """One entry of a calendar file: all day, or an hour from `at`."""
    d = day.strftime("%Y%m%d")
    when = f"DTSTART:{d}T{at:02}0000Z\nDTEND:{d}T{at + 1:02}0000Z" if at else f"DTSTART;VALUE=DATE:{d}"
    return f"BEGIN:VEVENT\nUID:{uid}@example.com\nDTSTAMP:20261001T080000Z\n{when}\nSUMMARY:{title}\nEND:VEVENT\n"


class Made:
    """A workspace with two connected calendars ("home" and "work") and what the test puts in them."""

    def __init__(self, tmp_path):
        self.files = {name: tmp_path / f"{name}.ics" for name in ("home", "work")}
        self.ws = init_workspace(tmp_path / "ws", git=False, you=the_person())
        sources = [
            {"id": n, "connector": "calendar", "label": n, "first_run": "baseline", "settings": {"file": str(f)}}
            for n, f in self.files.items()
        ]
        (self.ws.config_dir / "watch.yaml").write_text(
            yaml.safe_dump({"version": 1, "sources": sources}), encoding="utf-8"
        )
        self.cfg = self.ws.config(env={}, flags={"storage.backups.automatic": False})
        self.app = create_app(self.ws, self.cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
        self.app.state.worker.now = lambda: NOW
        self.store = self.app.state.store

    def hold(self, **calendars):
        for name, file in self.files.items():
            body = "".join(calendars.get(name, []))
            text = f"BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//made up//EN\n{body}END:VCALENDAR\n"
            file.write_text(text, encoding="utf-8")
            assert refresh(self.ws, self.store, self.cfg, name, NOW).outcome in ("ok", "baseline")

    def add(self, kind, data):
        with self.store.transaction() as tx:
            return tx.create(kind, data, CTX).id

    def fact(self, text, kind="bill", **more):
        return self.add("fact", {"text": text, "on": DAY.isoformat(), "on_kind": kind, **more})

    def day(self):
        [found] = schedule(self.store, self.cfg, NOW, DAY, 1)
        return [*found.all_day, *found.timed]

    def titles(self):
        return sorted(e.item.title for e in self.day())

    def lane_items(self):
        return [i for lane in timeline(self.store, self.cfg, NOW).lanes for i in lane.items]


@pytest.fixture
def made(tmp_path):
    found = Made(tmp_path)
    with TestClient(found.app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        found.client = client
        yield found


def test_a_payment_two_calendars_hold_stands_once_in_all_four_views_and_names_both(made):
    made.hold(
        home=[event("a", "Glass Orchard $310")], work=[event("b", "Payment to Glass Orchard for the car loan: $310.00")]
    )
    for start, days in ((DAY, 1), (date(2026, 10, 19), 7), (date(2026, 9, 28), 42)):  # Day, Week, Month
        page = made.client.get("/api/schedule", params={"from": start.isoformat(), "days": days}).json()
        [entry] = [e for d in page["days"] for e in [*d["all_day"], *d["timed"]]]
        assert entry["source"] == "home" and entry["title"] == "Glass Orchard $310"
        assert [(p["kind"], p["source"], p["title"]) for p in entry["also"]] == [
            ("event", "work", "Payment to Glass Orchard for the car loan: $310.00")
        ]
    lanes = made.client.get("/api/schedule/timeline", params={"from": "2026-10-12"}).json()["lanes"]
    [item] = [i for lane in lanes for i in lane["items"]]
    assert item["entry"]["also"][0]["source"] == "work" and item["must"]
    # Nothing in the store was joined: each calendar still has its own.
    assert {r.data["source"] for r in made.store.read().list("event")} == {"home", "work"}


def test_a_payment_in_a_calendar_and_saved_from_a_message_stands_once_as_the_calendars(made):
    made.hold(home=[event("a", "Pay Glass Orchard $42.50")])
    mail = made.add(
        "source",
        {
            "received_at": NOW,
            "kind": "mail",
            "title": "Your bill",
            "content_hash": "0" * 64,
            "trust": "untrusted",
            "sender": "billing@example.com",
        },
    )
    fact = made.fact(
        "The Glass Orchard bill of $42.50 is due on October 20, 2026.",
        source=mail,
        evidence={"source": mail, "quote": "Your bill of $42.50 is due"},
    )
    [entry] = made.day()
    assert entry.kind == "event" and [(p.kind, p.id, p.source, p.quote) for p in entry.also] == [
        ("fact", fact, mail, "Your bill of $42.50 is due")
    ]
    assert made.store.read().get("fact", fact) is not None


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("Glass Orchard $310", "Glass Orchard $301"),  # another amount
        ("Glass Orchard $310", "Glass Orchard €310"),  # another currency
        ("Internet $60", "Phone $60"),  # the same amount for two things
        ("Marlow Housing rent $900", "Marlow Housing deposit $900"),  # each says something the other doesn't
        ("Loan $310", "Car loan $310"),  # no name says whose loan it is
        ("Glass Orchard $40", "Glass Orchard refund $40"),  # one out, one back
        ("Glass Orchard", "Glass Orchard"),  # no amount: no payment
    ],
)
def test_two_payments_that_agree_only_in_part_stay_two(made, first, second):
    made.hold(home=[event("a", first)], work=[event("b", second)])
    assert made.titles() == sorted([first, second])
    assert all(not e.also for e in made.day())


def test_two_entries_of_one_calendar_and_two_days_stay_two(made):
    made.hold(
        home=[event("a", "Glass Orchard $310"), event("b", "Glass Orchard $310")],
        work=[event("c", "Glass Orchard $310", day=date(2026, 10, 21))],
    )
    assert len(made.day()) == 2 and len(made.lane_items()) == 3


def test_one_payment_with_a_time_in_each_calendar_is_no_clash_with_itself(made):
    made.hold(
        home=[event("a", "Glass Orchard $310", at=15), event("m", "Review", at=15)],
        work=[event("b", "Pay Glass Orchard $310", at=15)],
    )
    assert made.titles() == ["Glass Orchard $310", "Review"]
    found, left = clashes_and_left_out(made.store, made.cfg, NOW, DAY, 1)
    assert [{f.first.item.title, f.second.item.title} for f in found] == [{"Glass Orchard $310", "Review"}]
    assert left == []


def test_a_payment_of_a_side_and_of_no_side_is_on_that_sides_lane(made):
    side = made.add("project", {"name": "Glass Orchard account"})
    made.hold(home=[event("a", "Glass Orchard $42.50")])
    made.fact("The Glass Orchard bill of $42.50 is due on October 20, 2026.", project=side)
    lanes = timeline(made.store, made.cfg, NOW).lanes
    assert [(lane.project, len(lane.items)) for lane in lanes] == [(side, 1)]


def test_payments_and_deadlines_are_marked_and_nothing_else_is(made):
    made.hold(
        home=[event("a", "Tidemark $12.00"), event("b", "Lunch"), event("c", "Forms due"), event("d", "Bill's party")]
    )
    made.fact("The studio lease ends", "expiry")
    made.fact("The grant form is due", "deadline")
    made.add("event", {"title": "Kettle $30", "start": DAY.isoformat(), "delivery": {"order": "O-1", "dated": True}})
    must = {i.title for i in made.lane_items() if i.must}
    assert must == {"Tidemark $12.00", "Forms due", "The grant form is due"}


@pytest.mark.parametrize(
    ("text", "title"),
    [
        ("The refund for Glass Orchard ends on October 20, 2026.", "Glass Orchard refund ends"),
        (
            "The refund window for your Glass Orchard ends on Tuesday, October 20, 2026 at 5 pm, and none is made.",
            "Glass Orchard refund window ends",
        ),
        ("The offer from Glass Orchard expires Oct 20, 2026", "Glass Orchard offer expires"),
        ("Glass Orchard bill of $42.50 is due on October 20, 2026", "Glass Orchard bill of $42.50 is due"),
        ("Payment of $42 is due October 20 to Glass Orchard", "Payment of $42 is due to Glass Orchard"),
        ("On October 20, 2026 the lease on the studio ends", "Lease on the studio ends"),
        ("The licence renews", "Licence renews"),
        # Words that don't fit the pattern are left in their order.
        ("The warranty on the Halden kettle ends 2026-10-20", "Warranty on the Halden kettle ends"),
    ],
)
def test_a_saved_day_has_a_short_title_from_its_own_words(text, title):
    assert short(WORDS, text, DAY) == title


@pytest.mark.parametrize(
    "text",
    [
        # Another day is named, the day taken off leaves the sentence hanging, or it is long with nothing to take off.
        "Bought March 1, 2026, the Halden kettle's warranty runs until October 20, 2026",
        "The coupon from Glass Orchard is good in every one of its shops until October 20, 2026",
        "Marlow Housing holds the back room for the spring fair's second weekend and the days around it",
    ],
)
def test_words_with_no_sure_short_form_stay_and_are_cut_at_a_word(text):
    found = short(WORDS, text, DAY)
    assert found.endswith("…") and len(found) <= MOST + 1
    assert text.startswith(found[:-1]) and text[len(found) - 1] in " ,"


def test_the_everyday_words_are_used_only_while_the_sentence_backs_them():
    text = "The refund window for order 1041 placed with Glass Orchard in March closes on October 20, 2026."
    assert short(WORDS, text, DAY, "The refund for Glass Orchard ends") == "Glass Orchard refund ends"
    assert "Marlow" not in short(WORDS, text, DAY, "The refund for Marlow ends")


def test_a_lane_gets_the_short_title_and_the_details_the_whole_sentence(made):
    made.hold()
    text = "The refund for Glass Orchard ends on October 20, 2026."
    made.fact(text, "deadline")
    [item] = made.lane_items()
    assert (item.short, item.title) == ("Glass Orchard refund ends", text)


def two_sides(made):
    """A side for each of the two calendars, as the person would have set them."""
    path = made.ws.config_dir / "workspace.yaml"
    ids = [made.add("project", {"name": name}) for name in ("Glass Orchard account", "Loom Guild account")]
    entries = [{"project": p, "kind": "job"} for p in ids]
    path.write_text(set_key(path.read_text(encoding="utf-8"), ["project", "sides"], entries), encoding="utf-8")
    made.cfg.files["workspace"] = load_config(made.ws.config_dir, env={}).files["workspace"]
    for source, side in zip(made.cfg.watch.sources, ids, strict=True):
        source.sides = [side]
    return ids


def test_the_same_payment_on_two_sides_stays_two_and_no_side_shows_the_others_words(made):
    one, two = two_sides(made)
    made.hold(
        home=[event("a", "Glass Orchard $310", at=15)], work=[event("b", "Glass Orchard private loan $310", at=15)]
    )
    made.fact("The Glass Orchard bill of $310 is due on October 20, 2026.", project=one)
    found = {(e.side, e.item.title): [p.title for p in e.also] for e in made.day()}
    # The calendar and the saved day of one side are still one payment; the other side's is its own.
    assert found == {
        (one, "Glass Orchard $310"): ["The Glass Orchard bill of $310 is due on October 20, 2026."],
        (two, "Glass Orchard private loan $310"): [],
    }
    lanes = {lane.project: [i.title for i in lane.items] for lane in timeline(made.store, made.cfg, NOW).lanes}
    assert lanes[one] == ["Glass Orchard $310"] and lanes[two] == ["Glass Orchard private loan $310"]
    # Two things at one time on two sides are a clash, as the schedule draws them.
    clashes, _ = clashes_and_left_out(made.store, made.cfg, NOW, DAY, 1)
    assert len(clashes) == 1


def test_a_bill_saved_from_one_sides_mail_never_joins_the_other_sides_calendar(made):
    one, _ = two_sides(made)
    made.hold(work=[event("b", "Glass Orchard $310")])
    mail = made.add(
        "source",
        {"received_at": NOW, "title": "A bill", "kind": "mail", "content_hash": "c" * 64, "trust": "untrusted"}
        | {"projects": [one]},
    )
    made.fact("The Glass Orchard bill of $310 is due on October 20, 2026.", source=mail)
    assert len(made.day()) == 2 and all(not e.also for e in made.day())
