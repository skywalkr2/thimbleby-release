"""Only a cancelled meeting comes off the schedule (design 6.4, "Calendars"). A calendar that lists only what is ahead,
lists its next few events, is in another time zone or is read over a shorter window loses nothing real (S-1902). One
read's removals are one piece of work, found in a time in line with the calendar's size (S-1903). A one-off event made
weekly is on the schedule once (S-1904). Read through a source's own read, with no network and no AI."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

import pytest
import yaml

from engine.applier import apply_as_person
from engine.config import load_config
from engine.storage import Store, WriteContext
from engine.watch import confirm_removals, refresh, removal_hold
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, fixture_records

NOW = datetime(2030, 3, 4, 9, 0, tzinfo=UTC)
_TEST = WriteContext("pm", "trusted", "test")
ME = fixture_records(DEMO_B, "person")[0]["id"]


def calendar_of(*events: str, zone: str | None = None) -> str:
    named = f"X-WR-TIMEZONE:{zone}\n" if zone else ""
    return (
        f"BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//Fictional//Calendar//EN\n{named}"
        + "".join(events)
        + "END:VCALENDAR\n"
    )


def event(uid: str, title: str, start: datetime, *, hours: float = 1, rule: str = "", more: str = "") -> str:
    ends = start + timedelta(hours=hours)
    repeats = f"RRULE:{rule}\n" if rule else ""
    return (
        f"BEGIN:VEVENT\nUID:{uid}\nDTSTAMP:20300301T080000Z\nDTSTART:{start:%Y%m%dT%H%M%SZ}\n"
        f"DTEND:{ends:%Y%m%dT%H%M%SZ}\n{repeats}{more}SUMMARY:{title}\nEND:VEVENT\n"
    )


def all_day(uid: str, title: str, day: int) -> str:
    return (
        f"BEGIN:VEVENT\nUID:{uid}\nDTSTAMP:20300301T080000Z\nDTSTART;VALUE=DATE:203003{day:02}\n"
        f"DTEND;VALUE=DATE:203003{day + 1:02}\nSUMMARY:{title}\nEND:VEVENT\n"
    )


def at(day: int, hour: int = 10, minute: int = 0) -> datetime:
    return datetime(2030, 3, day, hour, minute, tzinfo=UTC)


SUPPLIER = event("supplier-1@example.com", "Supplier call", at(5))
BUDGET = event("budget-1@example.com", "Budget review", at(6))
DENTIST = event("dentist-1@example.com", "Dentist", at(7))
DEMO = event("demo-1@example.com", "Product demo", at(8))
BOARD = event("board-1@example.com", "Board prep", at(11))
FAR = event("far-1@example.com", "Quarter end", at(29))


class Calendar:
    """One watched calendar file and the workspace that reads it."""

    def __init__(self, tmp_path, zone: str, **settings):
        self.path = tmp_path / "work.ics"
        self.ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
        self.zone = zone
        self.store = None
        self.settings(**settings)

    def settings(self, **settings):
        """The source's settings from now on, as the person saves them."""
        if self.store is not None:
            self.store.close()
        source = {
            "id": "calendar",
            "connector": "calendar",
            "label": "Work calendar",
            "first_run": "baseline",
            "settings": {"file": str(self.path), "days_ahead": 30, "expand_days": 60, **settings},
        }
        (self.ws.config_dir / "watch.yaml").write_text(
            yaml.safe_dump({"version": 1, "sources": [source]}), encoding="utf-8"
        )
        self.cfg = load_config(self.ws.config_dir, env={}, flags={"workspace.user.timezone": self.zone})
        self.store = Store(self.ws.db_path, cfg=self.cfg)

    def read(self, text: str, now: datetime):
        self.path.write_text(text, encoding="utf-8")
        return refresh(self.ws, self.store, self.cfg, "calendar", now)

    def entries(self, title: str | None = None):
        found = self.store.read().find("event", {"source": "calendar"})
        return sorted(
            (e for e in found if title is None or e.data["title"] == title),
            key=lambda e: (e.data["start"], e.data["key"]),
        )

    def entry(self, title: str):
        (found,) = self.entries(title)
        return found

    def live(self) -> list[tuple[str, str]]:
        return [(e.data["title"], e.data["start"][:16]) for e in self.entries() if not e.data["cancelled"]]

    def off(self) -> list[str]:
        return [e.data["title"] for e in self.entries() if e.data["cancelled"]]

    def gone(self) -> set[str]:
        return {s.data["title"] for s in self.store.read().find("snapshot", {"source": "calendar"}) if s.data["gone"]}

    def inputs(self) -> list[str]:
        """The words of each input waiting for the assistant, in order."""
        view = self.store.read()
        found = []
        for request in view.find("request", {"state": "queued"}):
            source = view.get("source", request.data["source"]) if request.data.get("source") else None
            if source is not None and (source.data.get("watched") or {}).get("source") == "calendar":
                found.append((self.ws.sources_dir / f"{source.data['content_hash']}.txt").read_text(encoding="utf-8"))
        return found

    def promise(self, entry, **more) -> str:
        data = {
            "text": f"Send the papers for {entry.data['title']}",
            "owners": [{"person": ME}],
            "status": "open",
            "due": entry.data["start"][:10],
            "due_event": entry.id,
            **more,
        }
        with self.store.transaction() as tx:
            return tx.create("action", data, _TEST).id

    def prepare(self, entry, words: str) -> None:
        """The person writes prep notes on an entry."""
        edit = {"op": "text.edit", "record": {"kind": "event", "id": entry.id}, "field": "prep", "text": words}
        apply_as_person(self.store, self.cfg, [edit], "Wrote a prep")

    def record(self, kind: str, record_id: str) -> dict:
        return self.store.read().get(kind, record_id).data

    def nothing_happened(self, titles) -> None:
        assert self.off() == [] and self.gone() == set() and self.inputs() == []
        assert {t for t, _ in self.live()} == set(titles)
        assert removal_hold(self.store.read(), self.cfg.watch.sources[0]) is None


@pytest.fixture
def calendar(tmp_path):
    made = []

    def make(zone: str = "UTC", **settings) -> Calendar:
        made.append(Calendar(tmp_path, zone, **settings))
        return made[-1]

    yield make
    for each in made:
        each.store.close()


# ---- S-1902: nothing real comes off --------------------------------------------------------------------------------


@pytest.mark.parametrize("person", ["America/New_York", "America/Los_Angeles", "Europe/Berlin", "Asia/Tokyo"])
def test_an_all_day_event_of_a_calendar_east_of_the_person_is_never_called_off_after_its_day(calendar, person):
    cal = calendar(person)
    text = calendar_of(
        all_day("offsite-1@example.com", "Team offsite", 4),
        all_day("offsite-2@example.com", "Second offsite day", 5),
        all_day("offsite-3@example.com", "Third offsite day", 6),
        DEMO,
        BOARD,
        event("last-1@example.com", "Wrap-up", at(12)),
        zone="Europe/Berlin",
    )
    cal.read(text, at(4, 14))
    promise = cal.promise(cal.entry("Team offsite"))
    titles = {t for t, _ in cal.live()}
    for day in (5, 6, 7, 8):
        for hour, minute in ((0, 5), (12, 5), (23, 5)):
            cal.read(text, at(day, hour, minute))
            cal.nothing_happened(titles)
    assert cal.record("action", promise)["news"] == [] and cal.record("action", promise)["on_hold"] is None


@pytest.mark.parametrize("when", [at(5, 10, 20), at(5, 11, 30)], ids=["during it", "after it"])
def test_a_feed_that_drops_an_event_once_it_started_never_has_it_called_off(calendar, when):
    cal = calendar()
    cal.read(calendar_of(SUPPLIER, BUDGET, DENTIST, FAR), NOW)
    promise = cal.promise(cal.entry("Supplier call"))
    for later in range(3):
        cal.read(calendar_of(BUDGET, DENTIST, FAR), when + timedelta(minutes=10 * later))
        cal.nothing_happened({"Supplier call", "Budget review", "Dentist", "Quarter end"})
    assert cal.record("action", promise)["news"] == []


def test_a_feed_whose_only_event_has_started_and_lists_nothing_asks_nothing(calendar):
    cal = calendar()
    cal.read(calendar_of(SUPPLIER), NOW)
    cal.read(calendar_of(), at(5, 10, 20))
    cal.nothing_happened({"Supplier call"})


WEEKLY = event("weekly-1@example.com", "Weekly sync", at(5, 8), rule="FREQ=WEEKLY;BYDAY=TU")


@pytest.mark.parametrize(
    "first_five",
    [(SUPPLIER, BUDGET, DENTIST, DEMO, BOARD), (WEEKLY, SUPPLIER, DENTIST, DEMO, BOARD)],
    ids=["five meetings", "a weekly meeting among them"],
)
def test_a_feed_capped_at_five_events_keeps_the_one_pushed_off_its_end(calendar, first_five):
    cal = calendar()
    cal.read(calendar_of(*first_five), NOW)
    promise = cal.promise(cal.entry("Board prep"))
    visit = event("visit-1@example.com", "Site visit", at(6, 15))
    before = cal.live()
    for later in range(3):
        cal.read(calendar_of(*first_five[:4], visit), NOW + timedelta(minutes=10 + later))
        assert cal.off() == [] and cal.gone() == set() and cal.inputs() == []
    assert set(before) < set(cal.live()) and "Site visit" in {t for t, _ in cal.live()}
    # The nearer ones have passed, so it is listed again: the same entry, and nothing to read.
    rest = [e for e in first_five if e is not SUPPLIER]
    cal.read(calendar_of(*rest, visit), at(5, 11, 30))
    assert cal.off() == [] and cal.gone() == set() and cal.inputs() == []
    assert cal.record("action", promise)["news"] == [] and cal.record("action", promise)["on_hold"] is None


def test_a_reading_window_made_shorter_in_settings_calls_nothing_off(calendar):
    cal = calendar()
    monthly = event("monthly-1@example.com", "Monthly review", at(20), rule="FREQ=MONTHLY")
    text = calendar_of(WEEKLY, SUPPLIER, BUDGET, BOARD, FAR, monthly)
    cal.read(text, NOW)
    promise = cal.promise(cal.entries("Weekly sync")[3])
    before = [(e.id, e.data["start"], e.data["cancelled"]) for e in cal.entries()]
    cal.settings(days_ahead=3, expand_days=3)
    for later in range(3):
        cal.read(text, NOW + timedelta(minutes=10 * (later + 1)))
        assert cal.off() == [] and cal.gone() == set() and cal.inputs() == []
        assert removal_hold(cal.store.read(), cal.cfg.watch.sources[0]) is None
    # What is inside the shorter window and really deleted still comes off.
    cal.read(calendar_of(WEEKLY, BUDGET, BOARD, FAR, monthly), NOW + timedelta(hours=1))
    assert cal.off() == ["Supplier call"]
    cal.settings(days_ahead=30, expand_days=60)
    cal.read(text, NOW + timedelta(hours=2))
    assert cal.off() == []
    assert [x for x in before if x not in [(e.id, e.data["start"], e.data["cancelled"]) for e in cal.entries()]] == []
    assert cal.record("action", promise)["news"] == []


def test_a_calendar_put_back_as_it_was_earlier_the_same_day_loses_no_date_at_the_far_end(calendar):
    cal = calendar()
    daily = event("daily-1@example.com", "Daily round", at(4, 12), rule="FREQ=DAILY")
    edge = event("edge-1@example.com", "Far meeting", at(31, 12) + timedelta(days=3))  # 30 days on, at noon
    cal.read(calendar_of(daily, edge), NOW)
    cal.read(calendar_of(daily, edge, BUDGET), NOW + timedelta(hours=5))
    dates = len(cal.entries("Daily round"))
    cal.read(calendar_of(daily, edge), NOW + timedelta(hours=6))
    assert cal.off() == ["Budget review"] and len(cal.entries("Daily round")) == dates
    assert cal.entry("Far meeting").data["cancelled"] is False


def test_a_meeting_moved_past_the_window_comes_off_though_nothing_later_is_listed(calendar):
    cal = calendar()
    cal.read(calendar_of(SUPPLIER, BUDGET), NOW)
    cal.read(calendar_of(SUPPLIER, BUDGET.replace("20300306T", "20300610T")), NOW + timedelta(hours=1))
    assert cal.off() == ["Budget review"] and cal.gone() == {"Budget review"}


def test_the_last_one_off_meeting_deleted_from_a_calendar_that_keeps_its_past_comes_off(calendar):
    cal = calendar()
    past = event("past-1@example.com", "Kick-off", datetime(2030, 1, 8, 10, tzinfo=UTC))
    cal.read(calendar_of(past, WEEKLY, SUPPLIER, BOARD), NOW)
    cal.read(calendar_of(past, WEEKLY, SUPPLIER), NOW + timedelta(hours=1))
    assert cal.off() == ["Board prep"], (
        "a weekly meeting that goes on past it is listed, so the calendar reaches that far"
    )


@pytest.mark.parametrize("weekly", [False, True], ids=["single events", "with a weekly one"])
def test_the_last_meeting_of_a_calendar_that_lists_only_what_is_ahead_comes_off_when_it_is_deleted(calendar, weekly):
    """Nothing nearer came in, so nothing can have pushed it off the end of a short list."""
    cal = calendar()
    others = [SUPPLIER, BUDGET, DENTIST, *([WEEKLY] if weekly else [])]
    cal.read(calendar_of(*others, BOARD), NOW)
    promise = cal.promise(cal.entry("Board prep"))
    cal.read(calendar_of(*others), NOW + timedelta(minutes=10))
    assert cal.off() == ["Board prep"] and cal.gone() == {"Board prep"}
    assert cal.record("action", promise)["news"]
    # Put back at the service, it is on the schedule again.
    cal.read(calendar_of(*others, BOARD), NOW + timedelta(minutes=20))
    assert cal.off() == []


def test_a_meeting_pushed_off_the_list_as_the_nearest_one_started_stays_at_every_later_read(calendar):
    cal = calendar()
    visit = event("visit-1@example.com", "Site visit", at(6, 15))
    cal.read(calendar_of(SUPPLIER, BUDGET, DENTIST, DEMO, BOARD), NOW)
    # The nearest one has started and left the list, a new one came in: a list of four ahead, as before.
    cal.read(calendar_of(BUDGET, visit, DENTIST, DEMO), at(5, 10, 20))
    assert cal.off() == [] and cal.gone() == set()
    # The one pushed off isn't counted as listed, so the next read with the same four says nothing new about it.
    cal.read(calendar_of(BUDGET, visit, DENTIST, DEMO), at(5, 10, 40))
    assert cal.off() == [] and cal.gone() == set()


def test_a_meeting_kept_for_being_past_the_end_of_the_list_comes_off_once_the_list_reaches_past_it(calendar):
    cal = calendar()
    cal.read(calendar_of(SUPPLIER, BUDGET, BOARD), NOW)
    cal.read(calendar_of(SUPPLIER, BUDGET, DENTIST), NOW + timedelta(hours=1))
    assert cal.off() == [] and cal.gone() == set()
    cal.read(calendar_of(SUPPLIER, BUDGET, DENTIST, FAR), NOW + timedelta(hours=2))
    assert cal.off() == ["Board prep"]


def test_a_file_that_holds_only_its_first_few_events_is_held_and_the_person_decides(calendar):
    cal = calendar()
    nine = [event(f"n{n}@example.com", f"Meeting {n}", at(5 + n)) for n in range(9)]
    cal.read(calendar_of(*nine), NOW)
    for later in (1, 2):
        cal.read(calendar_of(*nine[:3]), NOW + timedelta(hours=later))
        assert cal.off() == [] and cal.inputs() == []
        held = removal_hold(cal.store.read(), cal.cfg.watch.sources[0])
        assert held is not None and (held.count, held.known) == (6, 9)
    confirm_removals(cal.ws, cal.store, cal.cfg, "calendar", NOW + timedelta(hours=3))
    assert cal.off() == [f"Meeting {n}" for n in range(3, 9)]


def test_a_series_that_stops_while_one_of_its_meetings_runs_keeps_that_meeting(calendar):
    cal = calendar()
    cal.read(calendar_of(WEEKLY, FAR), NOW)
    cal.read(calendar_of(FAR), at(5, 8, 20))
    kept = cal.entries("Weekly sync")
    assert [e.data["cancelled"] for e in kept[:3]] == [False, True, True]
    assert all(e.data["cancelled"] for e in kept[1:])


# ---- S-1903: one read's removals are one piece of work -------------------------------------------------------------


def busy_calendar(count: int, more: str = "") -> list[str]:
    return [
        event(f"m{n}@example.com", f"Meeting {n}", at(5, 0) + timedelta(minutes=20 * n), hours=0.25, more=more)
        for n in range(count)
    ]


def test_a_hundred_meetings_with_nothing_on_them_come_off_with_no_run(calendar):
    cal = calendar()
    events = busy_calendar(200)
    cal.read(calendar_of(*events), NOW)
    result = cal.read(calendar_of(*events[99:]), NOW + timedelta(hours=1))
    assert len(cal.off()) == 99 and len(cal.gone()) == 99
    assert result.removed == [] and cal.inputs() == []
    again = cal.read(calendar_of(*events[99:]), NOW + timedelta(hours=2))
    assert again.removed == [] and len(cal.off()) == 99


def test_one_reads_removals_are_one_input_that_names_each_meeting_something_hangs_on(calendar):
    cal = calendar()
    events = busy_calendar(60)
    cal.read(calendar_of(*events), NOW)
    promises = [cal.promise(cal.entry(f"Meeting {n}")) for n in range(12)]
    todo = cal.promise(cal.entry("Meeting 12"), due_event=None, due=None, event=cal.entry("Meeting 12").id)
    result = cal.read(calendar_of(*events[20:]), NOW + timedelta(hours=1))
    assert len(cal.off()) == 20 and len(result.removed) == 1
    (text,) = cal.inputs()
    for n in range(13):
        assert f"Meeting {n} is no longer in Work calendar." in text
    assert "Meeting 13 " not in text and "Meeting 30 " not in text
    for promise in promises:
        news = cal.record("action", promise)["news"]
        assert len(news) == 1 and "called off" in news[0]["text"]
        assert cal.record("action", promise)["on_hold"]
    assert cal.record("action", todo)["news"] == []


def test_removals_too_long_for_one_input_are_split_and_each_is_read_whole(calendar):
    cal = calendar()
    events = busy_calendar(60)
    cal.read(calendar_of(*events), NOW)
    for n in range(20):
        cal.promise(cal.entry(f"Meeting {n}"))
    cal.cfg.dispatch.max_input_chars = 1000
    cal.read(calendar_of(*events[20:]), NOW + timedelta(hours=1))
    texts = cal.inputs()
    assert 1 < len(texts) < 6 and all(len(t) <= 1000 for t in texts)
    assert sorted(
        int(t.split(" is no longer")[0].split()[-1]) for whole in texts for t in whole.split("\n\n---\n\n")
    ) == [*range(20)]


def test_a_meeting_removed_alone_is_still_its_own_input(calendar):
    cal = calendar()
    cal.read(calendar_of(SUPPLIER, BUDGET, FAR), NOW)
    cal.promise(cal.entry("Supplier call"))
    cal.read(calendar_of(BUDGET, FAR), NOW + timedelta(hours=1))
    assert cal.inputs() == ["Supplier call is no longer in Work calendar."]


def test_a_question_an_agenda_item_or_prep_notes_are_reason_enough_to_read_a_removal(calendar):
    cal = calendar()
    cal.read(calendar_of(*busy_calendar(12)), NOW)
    asked, listed, prepared = (cal.entry(f"Meeting {n}") for n in range(3))
    with cal.store.transaction() as tx:
        tx.create("question", {"to": ME, "title": "Who opens?", "kind": "decision", "event": asked.id}, _TEST)
        raised = tx.create("question", {"to": ME, "title": "Who runs the rota?", "kind": "decision"}, _TEST).id
        item = {"question": raised, "added_at": NOW.isoformat(), "text": "The rota"}
        tx.update("event", listed.id, {"agenda": [item]}, _TEST, read_version=listed.version)
    cal.prepare(prepared, "Bring the numbers.")
    cal.read(calendar_of(*busy_calendar(12)[4:]), NOW + timedelta(hours=1))
    (text,) = cal.inputs()
    assert [n for n in range(12) if f"Meeting {n} is no longer" in text] == [0, 1, 2]


def test_an_earlier_change_still_waiting_is_read_with_the_removal_in_one_input(calendar):
    cal = calendar()
    cal.read(calendar_of(BUDGET, FAR), NOW)
    asks = "ORGANIZER;CN=Sam Reed:mailto:sam.reed@example.com\nDESCRIPTION:Please bring the numbers.\n"
    invited = [event(f"i{n}@example.com", f"Invited {n}", at(8 + n), more=asks) for n in range(3)]
    cal.read(calendar_of(BUDGET, *invited, FAR), NOW + timedelta(hours=1))
    assert len(cal.inputs()) == 3
    cal.read(calendar_of(BUDGET, FAR), NOW + timedelta(hours=2))
    (text,) = cal.inputs()
    for n in range(3):
        assert f"New in Work calendar: Invited {n}" in text and f"Invited {n} is no longer in Work calendar." in text


def test_a_read_of_1500_events_with_600_removed_takes_a_few_seconds(calendar):
    cal = calendar()
    events = busy_calendar(1500)
    cal.read(calendar_of(*events), NOW)
    for n in range(0, 40):
        cal.promise(cal.entry(f"Meeting {n}"))
    began = time.process_time()
    result = cal.read(calendar_of(*events[600:]), NOW + timedelta(hours=1))
    took = time.process_time() - began
    assert len(cal.off()) == 600 and len(result.removed) == 1
    # A change of its own for each removal takes some forty seconds; as one, a slow computer takes a little over two.
    assert took < 8, f"the read took {took:.1f} seconds of processor time"


def renamed(text: str, read: int) -> str:
    return text.replace("@example.com", f"-{read}@example.com")


@pytest.mark.parametrize("unstable", [1, 9], ids=["one of them", "all of them"])
def test_events_whose_ids_change_at_every_fetch_are_the_same_meetings(calendar, unstable):
    cal = calendar()
    lunch = event("lunch-1@example.com", "Lunch", at(12, 12))
    twice = event("lunch-2@example.com", "Lunch", at(12, 12))  # two of one name at one time are still two
    all_nine = [WEEKLY, lunch, twice, SUPPLIER, BUDGET, DENTIST, DEMO, BOARD, FAR]

    def text(read: int) -> str:
        return calendar_of(*(renamed(e, read) for e in all_nine[:unstable]), *all_nine[unstable:])

    cal.read(text(0), NOW)
    promise = cal.promise(cal.entries("Weekly sync")[1])
    before = [(e.id, e.data["key"], e.data["start"]) for e in cal.entries()]
    for read in range(1, 5):
        cal.read(text(read), NOW + timedelta(minutes=10 * read))
        assert [(e.id, e.data["key"], e.data["start"]) for e in cal.entries()] == before
        assert cal.off() == [] and cal.gone() == set() and cal.inputs() == []
        assert removal_hold(cal.store.read(), cal.cfg.watch.sources[0]) is None
    # A day on, some dates have passed: still the same meetings.
    cal.read(text(9), NOW + timedelta(days=1, hours=2))
    assert cal.off() == [] and cal.inputs() == []
    assert cal.record("action", promise)["news"] == []


def test_a_meeting_whose_id_changed_once_is_still_known_when_it_moves_and_when_it_goes(calendar):
    cal = calendar()
    cal.read(calendar_of(SUPPLIER, BUDGET, FAR), NOW)
    kept = cal.entry("Supplier call").id
    again = renamed(SUPPLIER, 2)
    cal.read(calendar_of(again, BUDGET, FAR), NOW + timedelta(minutes=10))
    cal.read(calendar_of(again.replace("20300305T10", "20300305T14"), BUDGET, FAR), NOW + timedelta(minutes=20))
    assert (cal.entry("Supplier call").id, cal.entry("Supplier call").data["start"][:16]) == (kept, "2030-03-05T14:00")
    assert cal.off() == [] and cal.gone() == set()
    cal.read(calendar_of(BUDGET, FAR), NOW + timedelta(minutes=30))
    assert cal.off() == ["Supplier call"]


# ---- S-1904: a one-off event made weekly ---------------------------------------------------------------------------


def one_off(hour: int = 10, rule: str = "", day: int = 12) -> str:
    return calendar_of(event("sync-1@example.com", "Team sync", at(day, hour), rule=rule), FAR)


def test_a_one_off_event_made_weekly_is_listed_once_and_moves_with_its_promise_and_notes(calendar):
    from engine import texts

    cal = calendar()
    cal.read(one_off(), NOW)
    first = cal.entry("Team sync")
    promise = cal.promise(first)
    todo = cal.promise(first, due_event=None, due=None, event=first.id)
    cal.prepare(first, "Bring the numbers.")
    weekly = "FREQ=WEEKLY;COUNT=3"
    for later in (1, 2, 3):
        cal.read(one_off(rule=weekly), NOW + timedelta(hours=later))
        found = cal.entries("Team sync")
        assert [e.data["start"][:16] for e in found] == ["2030-03-12T10:00", "2030-03-19T10:00", "2030-03-26T10:00"]
        assert found[0].id == first.id and len({e.data["series"] for e in found}) == 1 and found[0].data["series"]
    for later in (4, 5):
        cal.read(one_off(11, weekly), NOW + timedelta(hours=later))
        found = cal.entries("Team sync")
        assert [e.data["start"][:16] for e in found] == ["2030-03-12T11:00", "2030-03-19T11:00", "2030-03-26T11:00"]
        assert found[0].id == first.id and cal.off() == []
    kept = cal.record("action", promise)
    assert (kept["due_event"], kept["due"], kept["news"], kept["on_hold"]) == (first.id, "2030-03-12", [], None)
    assert cal.record("action", todo)["event"] == first.id
    assert texts.current(cal.store.read(), "event", first.id, "prep") is not None


def test_a_one_off_made_weekly_at_another_hour_in_the_same_edit_is_the_series_first_date(calendar):
    cal = calendar("America/New_York")
    late = calendar_of(
        "BEGIN:VEVENT\nUID:sync-1@example.com\nDTSTAMP:20300301T080000Z\nDTSTART;TZID=America/New_York:20300312T210000\n"
        "DTEND;TZID=America/New_York:20300312T220000\nSUMMARY:Team sync\nEND:VEVENT\n",
        FAR,
    )
    cal.read(late, NOW)
    first = cal.entry("Team sync")
    made = late.replace("SUMMARY:Team", "RRULE:FREQ=WEEKLY;COUNT=2\nSUMMARY:Team")
    cal.read(made.replace("T210000", "T190000").replace("T220000", "T200000"), NOW + timedelta(hours=1))
    found = cal.entries("Team sync")
    assert [e.data["start"][:10] for e in found] == ["2030-03-12", "2030-03-19"] and found[0].id == first.id
    assert cal.off() == []


def test_an_all_day_one_off_made_weekly_is_listed_once(calendar):
    cal = calendar()
    day = all_day("fair-1@example.com", "Fair", 12)
    cal.read(calendar_of(day, FAR), NOW)
    first = cal.entry("Fair")
    cal.read(calendar_of(day.replace("SUMMARY", "RRULE:FREQ=WEEKLY;COUNT=2\nSUMMARY"), FAR), NOW + timedelta(hours=1))
    assert [(e.data["start"], e.data["cancelled"]) for e in cal.entries("Fair")] == [
        ("2030-03-12", False),
        ("2030-03-19", False),
    ]
    assert cal.entries("Fair")[0].id == first.id


def test_a_one_off_made_weekly_on_other_days_leaves_no_entry_on_its_old_day(calendar):
    cal = calendar()
    cal.read(one_off(), NOW)
    for later in (1, 2):
        cal.read(one_off(rule="FREQ=WEEKLY;COUNT=2", day=13), NOW + timedelta(hours=later))
    assert [s for t, s in cal.live() if t == "Team sync"] == ["2030-03-13T10:00", "2030-03-20T10:00"]


def test_a_series_made_a_one_off_and_weekly_again_keeps_one_entry_for_its_first_date(calendar):
    cal = calendar()
    weekly = "FREQ=WEEKLY;COUNT=3"
    cal.read(one_off(rule=weekly), NOW)
    first = cal.entries("Team sync")[0]
    for later, rule in enumerate(["", weekly, "", weekly], 1):
        cal.read(one_off(rule=rule), NOW + timedelta(hours=later))
        live = [e for e in cal.entries("Team sync") if not e.data["cancelled"]]
        assert live[0].id == first.id and len(live) == (3 if rule else 1)
        keys = [e.data["key"] for e in cal.entries("Team sync")]
        assert len(keys) == len(set(keys)) == 3


def test_an_entry_left_beside_its_series_by_an_earlier_version_becomes_the_series_date_it_is(calendar):
    cal = calendar()
    weekly = "FREQ=WEEKLY;COUNT=3"
    cal.read(one_off(rule=weekly), NOW)
    twin = cal.entries("Team sync")[0]
    left = {k: v for k, v in twin.data.items() if k != "id"} | {"key": "sync-1@example.com", "series": None}
    with cal.store.transaction() as tx:
        ghost = tx.create("event", left, _TEST)
    promise = cal.promise(ghost)
    for later in (1, 2, 3):
        cal.read(one_off(11, weekly), NOW + timedelta(hours=later))
        live = [e for e in cal.entries("Team sync") if not e.data["cancelled"]]
        assert [e.data["start"][:16] for e in live] == ["2030-03-12T11:00", "2030-03-19T11:00", "2030-03-26T11:00"]
        assert live[0].id == ghost.id and len(cal.entries("Team sync")) == 4
    assert cal.record("action", promise)["news"] == [] and cal.record("action", promise)["on_hold"] is None
