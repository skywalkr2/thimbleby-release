"""How a calendar is read, from its link or a file (design 6.2 "Calendars from .ics"): each file's own time zone
definitions (S-1756); a link fetched again only when it changed, and one size rule for a link and a file (S-1758); each
event's own id, so one meeting on two calendars is one line on Today, and keys that stay whole when an id holds `#`
(S-1759). The network is never reached: the web client answers through a fake transport."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import yaml

import engine.net
from engine.config import load_config
from engine.connectors import ConnectorContext, ConnectorError, checked_poll
from engine.connectors import calendar as calendar_module
from engine.connectors.calendar import CalendarSettings, items, read_calendar
from engine.storage import Store
from engine.today import agenda
from engine.watch import refresh
from engine.workspace import init_workspace
from tests.conftest import DEMO_B

NOW = datetime(2030, 3, 4, 9, 0, tzinfo=UTC)
NETWORK = yaml.safe_load((Path(__file__).parent / "fixtures" / "network" / "network.yaml").read_text(encoding="utf-8"))
HOST = NETWORK["calendar_host"]
LINK = f"https://{HOST}/private/work.ics"


def calendar_of(*parts: str) -> str:
    return "BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//Fictional//Calendar//EN\n" + "".join(parts) + "END:VCALENDAR\n"


def single(uid: str, start: str, end: str, title: str, zone: str | None = None) -> str:
    on = f";TZID={zone}" if zone else ""
    return (
        f"BEGIN:VEVENT\nUID:{uid}\nDTSTAMP:20300301T080000Z\nDTSTART{on}:{start}\nDTEND{on}:{end}\n"
        f"SUMMARY:{title}\nEND:VEVENT\n"
    )


def context(tmp_path, now=NOW, **more):
    return ConnectorContext(tmp_path, now=now, timezone="UTC", **more)


# ---- S-1756: each file's own time zone definition ------------------------------------------------------------------

#: A name Outlook writes for a zone it defines itself; two calendars may define it differently.
CUSTOM = "Customized Time Zone"


def zone_definition(offset: str) -> str:
    return (
        f"BEGIN:VTIMEZONE\nTZID:{CUSTOM}\nBEGIN:STANDARD\nDTSTART:16010101T000000\nTZOFFSETFROM:{offset}\n"
        f"TZOFFSETTO:{offset}\nTZNAME:Custom\nEND:STANDARD\nEND:VTIMEZONE\n"
    )


EAST = calendar_of(
    zone_definition("+0100"), single("east-1@example.com", "20300305T100000", "20300305T110000", "East", CUSTOM)
)
WEST = calendar_of(
    zone_definition("-0500"), single("west-1@example.com", "20300305T100000", "20300305T110000", "West", CUSTOM)
)


@pytest.mark.parametrize("order", [(EAST, WEST), (WEST, EAST)], ids=["east-first", "west-first"])
def test_two_calendars_that_define_one_zone_name_differently_each_read_in_their_own(order):
    expected = {"East": "2030-03-05T10:00:00+01:00", "West": "2030-03-05T10:00:00-05:00"}
    for text in (*order, *order):
        (item,) = items(text, NOW, 1, 30, zone="UTC")
        assert item.event.start == expected[item.title], f"{item.title} is read in its own file's zone"


def test_a_zone_name_this_file_never_defines_is_never_taken_from_another_calendar():
    items(EAST, NOW, 1, 30, zone="UTC")
    bare = calendar_of(single("bare-1@example.com", "20300305T100000", "20300305T110000", "Bare", CUSTOM))
    (item,) = items(bare, NOW, 1, 30, zone="UTC")
    assert item.event.start == "2030-03-05T10:00:00+00:00", "read in the calendar's own default, never East's zone"
    assert len(item.event.notes) == 1 and CUSTOM in item.event.notes[0]


def test_an_invitation_naming_a_zone_it_never_defines_is_refused_even_after_a_calendar_defined_it():
    from engine import itip

    items(EAST, NOW, 1, 30, zone="UTC")
    invitation = (
        "BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//Fictional//Calendar//EN\nMETHOD:REQUEST\n"
        + single("invite-1@example.com", "20300305T100000", "20300305T110000", "Invited", CUSTOM).replace(
            "END:VEVENT", "ORGANIZER:mailto:host@example.com\nATTENDEE:mailto:guest@example.com\nEND:VEVENT"
        )
        + "END:VCALENDAR\n"
    )
    with pytest.raises(ValueError, match="Unresolved TZID"):
        itip.read_invitation(invitation)


# ---- S-1758: a link is fetched again only when it changed, and one size rule ----------------------------------------

BODY = calendar_of(
    single("budget-1@example.com", "20300306T150000Z", "20300306T160000Z", "Budget review"),
    single("supplier-1@example.com", "20300305T140000Z", "20300305T150000Z", "Supplier call"),
)


class Service:
    """A calendar service that answers its link with an ETag and a Last-Modified, and `304 Not Modified` to a request
    that names them, while its body is unchanged."""

    def __init__(self, body: str):
        self.body, self.etag, self.requests = body, '"v1"', []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if str(request.url) != LINK:
            return httpx.Response(404)
        if request.headers.get("if-none-match") == self.etag:
            return httpx.Response(304, headers={"ETag": self.etag})
        headers = {"ETag": self.etag, "Last-Modified": "Mon, 04 Mar 2030 08:00:00 GMT"}
        return httpx.Response(200, text=self.body, headers=headers)


@pytest.fixture
def service(monkeypatch):
    found = Service(BODY)
    monkeypatch.setattr(engine.net, "TRANSPORT", httpx.MockTransport(found))
    monkeypatch.setenv("CAL_LINK", LINK)
    return found


@pytest.fixture
def parses(monkeypatch):
    """How many times a calendar's text is handed to the parser."""
    counted = []
    real = calendar_module._calendar

    def counting(text):
        counted.append(len(text))
        return real(text)

    monkeypatch.setattr(calendar_module, "_calendar", counting)
    return counted


def test_a_link_answered_not_modified_reads_nothing_new_and_parses_nothing(tmp_path, service, parses):
    settings = CalendarSettings(address="env:CAL_LINK")
    first = read_calendar(settings, {}, context(tmp_path))
    assert sorted(i.title for i in first.items) == ["Budget review", "Supplier call"] and len(parses) == 1
    assert "if-none-match" not in service.requests[0].headers
    later = context(tmp_path, now=NOW + timedelta(minutes=10))
    second = read_calendar(settings, first.state, later)
    asked = service.requests[-1].headers
    assert asked.get("if-none-match") == '"v1"' and asked.get("if-modified-since") == "Mon, 04 Mar 2030 08:00:00 GMT"
    assert len(parses) == 1, "an answer of 'not modified' is never parsed"
    assert second.items == first.items and second.removed == [] and second.state == first.state
    checked_poll(second)


def test_a_link_whose_unchanged_body_comes_back_whole_is_not_parsed_again(tmp_path, monkeypatch, parses):
    monkeypatch.setenv("CAL_LINK", LINK)
    monkeypatch.setattr(engine.net, "TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(200, text=BODY)))
    settings = CalendarSettings(address="env:CAL_LINK")
    first = read_calendar(settings, {}, context(tmp_path))
    second = read_calendar(settings, first.state, context(tmp_path, now=NOW + timedelta(minutes=10)))
    assert len(parses) == 1 and second.items == first.items
    changed = BODY.replace("Budget review", "Budget review, moved room")
    monkeypatch.setattr(engine.net, "TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(200, text=changed)))
    third = read_calendar(settings, second.state, context(tmp_path, now=NOW + timedelta(minutes=20)))
    assert len(parses) == 2 and "Budget review, moved room" in [i.title for i in third.items]


def test_an_unchanged_calendar_is_read_again_on_a_new_day_so_its_window_moves(tmp_path, service, parses):
    settings = CalendarSettings(address="env:CAL_LINK")
    first = read_calendar(settings, {}, context(tmp_path))
    next_day = read_calendar(settings, first.state, context(tmp_path, now=NOW + timedelta(days=3)))
    assert "if-none-match" not in service.requests[-1].headers, "a new day fetches the calendar whole"
    assert len(parses) == 2 and [i.title for i in next_day.items] == [
        "Budget review"
    ]  # the call on the 5th has aged out


def test_an_unchanged_file_is_not_parsed_again(tmp_path, parses):
    path = tmp_path / "work.ics"
    path.write_text(BODY, encoding="utf-8")
    settings = CalendarSettings(file=str(path))
    first = read_calendar(settings, {}, context(tmp_path))
    second = read_calendar(settings, first.state, context(tmp_path, now=NOW + timedelta(minutes=10)))
    assert len(parses) == 1 and second.items == first.items


def test_a_link_over_the_size_rule_is_refused_with_the_same_message_as_a_file(tmp_path, monkeypatch):
    big = calendar_of(
        *(single(f"e{n}@example.com", "20300305T100000Z", "20300305T110000Z", "x" * 60) for n in range(40))
    )
    assert len(big.encode()) > 2048
    monkeypatch.setenv("CAL_LINK", LINK)
    monkeypatch.setattr(engine.net, "TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(200, text=big)))
    with pytest.raises(ConnectorError) as by_link:
        read_calendar(CalendarSettings(address="env:CAL_LINK", max_kb=2), {}, context(tmp_path))
    path = tmp_path / "big.ics"
    path.write_text(big, encoding="utf-8")
    with pytest.raises(ConnectorError) as by_file:
        read_calendar(CalendarSettings(file=str(path), max_kb=2), {}, context(tmp_path))
    assert by_link.value.kind == by_file.value.kind == "no_access"
    assert by_link.value.detail == by_file.value.detail and "2 KB" in by_link.value.detail
    assert by_link.value.advice_key == by_file.value.advice_key == "sources.advice.raise_calendar_size"
    # The same rule holds when the core hands the connector a web client of its own, which may take more.
    client = engine.net.WebClient([HOST], transport=httpx.MockTransport(lambda r: httpx.Response(200, text=big)))
    with pytest.raises(ConnectorError) as handed:
        read_calendar(CalendarSettings(address="env:CAL_LINK", max_kb=2), {}, context(tmp_path, web=client))
    assert handed.value.detail == by_file.value.detail


def test_a_12_mb_calendar_link_is_read_with_the_shipped_size_rule_and_one_past_20_mb_is_refused(tmp_path, monkeypatch):
    # Past events are left out before the parse, so a work calendar with years of history costs its download only;
    # the shipped rule takes 20 MB (S-1793).
    note = "DESCRIPTION:" + "Notes from the weekly review, kept for the record. " * 20 + "\n"
    past = single("p@example.com", "20200105T100000Z", "20200105T110000Z", "Long ago").replace(
        "SUMMARY", note + "SUMMARY"
    )
    soon = single("soon-1@example.com", "20300305T100000Z", "20300305T110000Z", "Next week's review")

    def calendar(size: int) -> str:
        return calendar_of(*(past.replace("p@", f"p{n}@") for n in range(size // len(past))), soon)

    twelve = calendar(12 * 1024 * 1024)
    assert 12 * 1024 * 1024 - 2048 < len(twelve.encode()) < 20 * 1024 * 1024
    monkeypatch.setenv("CAL_LINK", LINK)
    monkeypatch.setattr(engine.net, "TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(200, text=twelve)))
    settings = CalendarSettings(address="env:CAL_LINK")
    assert settings.max_kb == 20 * 1024
    read = read_calendar(settings, {}, context(tmp_path))
    assert [i.title for i in read.items] == ["Next week's review"]
    over = calendar(21 * 1024 * 1024)
    monkeypatch.setattr(engine.net, "TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(200, text=over)))
    with pytest.raises(ConnectorError) as refused:
        read_calendar(settings, {}, context(tmp_path))
    assert refused.value.kind == "no_access" and "20480 KB" in refused.value.detail


def test_past_single_events_are_left_out_before_the_calendar_is_parsed(tmp_path, parses):
    old = [single(f"old-{n}@example.com", "20200105T100000Z", "20200105T110000Z", "Long ago") for n in range(50)]
    zoned = single("zoned-1@example.com", "20300305T100000", "20300305T110000", "Zoned", "Europe/Paris")
    series = (
        "BEGIN:VEVENT\nUID:series-1@example.com\nDTSTAMP:20300301T080000Z\nDTSTART:20200107T100000Z\n"
        "DTEND:20200107T110000Z\nRRULE:FREQ=WEEKLY\nSUMMARY:Weekly since 2020\nEND:VEVENT\n"
    )
    text = calendar_of(
        *old, zoned, series, single("next-1@example.com", "20300305T120000Z", "20300305T130000Z", "Next")
    )
    found = {i.title for i in items(text, NOW, 1, 30, zone="UTC")}
    assert found == {"Zoned", "Weekly since 2020", "Next"}
    assert parses[-1] < len(text) / 3, "the fifty past events never reach the parser"


# ---- S-1759: each event's id, and keys kept whole ------------------------------------------------------------------


def test_an_event_carries_its_own_id_and_so_does_a_changed_date_of_a_series_the_file_doesnt_hold():
    change = (
        "BEGIN:VEVENT\nUID:series-9@example.com\nDTSTAMP:20300301T080000Z\nRECURRENCE-ID:20300305T100000Z\n"
        "DTSTART:20300305T150000Z\nDTEND:20300305T160000Z\nSUMMARY:Moved\nEND:VEVENT\n"
    )
    text = calendar_of(single("one-1@example.com", "20300305T100000Z", "20300305T110000Z", "One"), change)
    found = {i.title: i for i in items(text, NOW, 1, 30, zone="UTC")}
    assert found["One"].event.uid == "one-1@example.com"
    assert found["Moved"].event.uid == "series-9@example.com" and found["Moved"].key != "series-9@example.com"


def test_a_series_whose_id_holds_a_hash_shows_its_moved_date_at_the_new_time():
    uid = "abc#1@example.com"
    text = calendar_of(
        f"BEGIN:VEVENT\nUID:{uid}\nDTSTAMP:20300301T080000Z\nDTSTART:20300305T100000Z\nDTEND:20300305T110000Z\n"
        "RRULE:FREQ=WEEKLY;COUNT=4\nSUMMARY:Weekly\nEND:VEVENT\n",
        f"BEGIN:VEVENT\nUID:{uid}\nDTSTAMP:20300301T080000Z\nRECURRENCE-ID:20300312T100000Z\n"
        "DTSTART:20300312T150000Z\nDTEND:20300312T160000Z\nSUMMARY:Weekly\nEND:VEVENT\n",
    )
    (item,) = items(text, NOW, 1, 30, zone="UTC")
    assert item.key == uid and item.event.uid == uid
    moved = [o for o in item.event.occurrences if o.was]
    assert [(o.start, o.was) for o in moved] == [("2030-03-12T15:00:00+00:00", "2030-03-12T10:00:00+00:00")]


def test_two_changed_dates_of_a_series_the_file_doesnt_hold_give_two_keys(tmp_path):
    def change(start: str) -> str:
        return (
            "BEGIN:VEVENT\nUID:series-8@example.com\nDTSTAMP:20300301T080000Z\nRECURRENCE-ID:20300305T100000Z\n"
            f"DTSTART:{start}\nDTEND:{start[:9]}235900Z\nSUMMARY:Moved\nEND:VEVENT\n"
        )

    # The same date of the series, changed twice (a service that keeps the earlier change beside the later one).
    path = tmp_path / "shared.ics"
    path.write_text(calendar_of(change("20300305T150000Z"), change("20300305T160000Z")), encoding="utf-8")
    poll = checked_poll(read_calendar(CalendarSettings(file=str(path)), {}, context(tmp_path)))
    keys = [i.key for i in poll.items]
    assert len(keys) == 2 and len(set(keys)) == 2
    assert {i.event.uid for i in poll.items} == {"series-8@example.com"}


def test_a_meeting_on_two_calendars_is_one_line_on_today(tmp_path):
    meeting = single("review-7@example.com", "20300304T150000Z", "20300304T160000Z", "Quarterly review")
    own = single("own-1@example.com", "20300304T170000Z", "20300304T180000Z", "Dentist")
    (tmp_path / "mine.ics").write_text(calendar_of(meeting, own), encoding="utf-8")
    (tmp_path / "team.ics").write_text(calendar_of(meeting), encoding="utf-8")
    sources = [
        {"id": name, "connector": "calendar", "label": name, "first_run": "baseline", "settings": {"file": str(path)}}
        for name, path in (("mine", tmp_path / "mine.ics"), ("team", tmp_path / "team.ics"))
    ]
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    (ws.config_dir / "watch.yaml").write_text(yaml.safe_dump({"version": 1, "sources": sources}), encoding="utf-8")
    cfg = load_config(ws.config_dir, env={})
    store = Store(ws.db_path, cfg=cfg)
    try:
        for source in ("mine", "team"):
            assert refresh(ws, store, cfg, source, NOW).outcome in ("ok", "baseline")
        rows = [r for r in agenda(store, cfg, NOW) if r.title == "Quarterly review"]
        assert len(rows) == 1 and rows[0].source == "mine" and rows[0].also_in == ["team"]
    finally:
        store.close()


# ---- S-1779: one event with a broken date or time -------------------------------------------------------------------

BROKEN = (
    "BEGIN:VEVENT\nUID:broken-1@example.com\nDTSTAMP:20300301T080000Z\nDTSTART:20300306T100000Z\n"
    "DTEND:2030030X6T110000Z\nSUMMARY:Typed by hand\nEND:VEVENT\n"
)
AROUND_IT = calendar_of(
    single("before-1@example.com", "20300305T100000Z", "20300305T110000Z", "Before it"),
    BROKEN,
    single("after-1@example.com", "20300307T100000Z", "20300307T110000Z", "After it"),
)


def test_one_event_with_a_broken_end_is_skipped_and_named_and_the_rest_is_read(tmp_path):
    path = tmp_path / "shared.ics"
    path.write_text(AROUND_IT, encoding="utf-8")
    settings = CalendarSettings(file=str(path))
    for now in (NOW, NOW + timedelta(minutes=10)):  # the second read comes from the parse kept from the first
        poll = read_calendar(settings, {}, context(tmp_path, now=now))
        assert {i.title for i in poll.items} == {"Before it", "After it"}
        (skipped,) = poll.unreadable
        assert skipped.key == "broken-1@example.com"
        assert "end time" in skipped.reason and "2030-03-06" in skipped.reason
        assert "Typed by hand" not in skipped.reason, "the reason never carries the event's own text"


def test_a_calendar_with_one_broken_event_is_read_and_the_person_is_told_which(tmp_path):
    (tmp_path / "shared.ics").write_text(AROUND_IT, encoding="utf-8")
    source = {
        "id": "shared",
        "connector": "calendar",
        "label": "Shared",
        "settings": {"file": str(tmp_path / "shared.ics")},
    }
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    (ws.config_dir / "watch.yaml").write_text(yaml.safe_dump({"version": 1, "sources": [source]}), encoding="utf-8")
    cfg = load_config(ws.config_dir, env={})
    store = Store(ws.db_path, cfg=cfg)
    try:
        assert refresh(ws, store, cfg, "shared", NOW).outcome in ("ok", "baseline")
        told = [
            q for q in store.read().list("question") if (q.data.get("resolves") or {}).get("kind") == "watch_unreadable"
        ]
        assert len(told) == 1 and "broken-1@example.com" in told[0].data["text"]
        assert "end time" in told[0].data["text"]
    finally:
        store.close()


# ---- S-1834: one odd event never stops the calendar, and a series left out is named ---------------------------------

GOOD_TWO = (
    single("good-1@example.com", "20300305T100000Z", "20300305T110000Z", "First good"),
    single("good-2@example.com", "20300307T100000Z", "20300307T110000Z", "Second good"),
)


def odd(*lines: str) -> str:
    return "BEGIN:VEVENT\nUID:odd-1@example.com\nDTSTAMP:20300301T080000Z\n" + "\n".join(lines) + "\nEND:VEVENT\n"


ODD_EVENTS = {
    # Each stopped the whole calendar before.
    "a monthly rule on the 99th Monday": (
        odd("DTSTART:20300301T090000Z", "DTEND:20300301T100000Z", "RRULE:FREQ=MONTHLY;BYDAY=99MO", "SUMMARY:Odd"),
        "first date",
    ),
    "a start in the last year with a length": (
        odd("DTSTART:99991231T230000Z", "DURATION:P2D", "SUMMARY:Odd"),
        "start time",
    ),
    "a length past the last date": (
        odd("DTSTART:20300306T090000Z", "DURATION:P10000000W", "SUMMARY:Odd"),
        "length",
    ),
    "an alarm whose trigger can't be read": (
        odd(
            "DTSTART:20300306T090000Z",
            "DTEND:20300306T100000Z",
            "SUMMARY:Odd",
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            "TRIGGER:before",
            "DESCRIPTION:Reminder",
            "END:VALARM",
        ),
        "read",
    ),
    # Each was left out with nobody told before.
    "a series whose left-out date can't be read, begun before the window": (
        odd(
            "DTSTART:20300220T090000Z",
            "DTEND:20300220T100000Z",
            "RRULE:FREQ=DAILY;COUNT=40",
            "EXDATE:Christmas",
            "SUMMARY:Odd",
        ),
        "dates left out",
    ),
    "a series on the 99th Monday begun before the window": (
        odd("DTSTART:20290101T090000Z", "DTEND:20290101T100000Z", "RRULE:FREQ=MONTHLY;BYDAY=99MO", "SUMMARY:Odd"),
        "repeat rule",
    ),
    "an event with no start": (odd("DTEND:20300306T100000Z", "SUMMARY:Odd"), "start time"),
    "an event in the first year, in a zone": (
        odd(
            "DTSTART;TZID=Europe/Berlin:00010101T090000",
            "DTEND;TZID=Europe/Berlin:00010101T100000",
            "SUMMARY:Odd",
        ),
        "start time",
    ),
    "a daily series starting in the last year": (
        odd("DTSTART:99991230T090000Z", "RRULE:FREQ=DAILY", "SUMMARY:Odd"),
        "start time",
    ),
}


@pytest.mark.parametrize("case", list(ODD_EVENTS))
def test_one_odd_event_beside_two_good_ones_never_stops_the_calendar_and_is_named_when_left_out(case):
    event, expected = ODD_EVENTS[case]
    skipped: list = []
    found = items(calendar_of(GOOD_TWO[0], event, GOOD_TWO[1]), NOW, 3, 60, zone="UTC", skipped=skipped)
    titles = {i.title for i in found}
    assert {"First good", "Second good"} <= titles
    if expected == "read":
        assert "Odd" in titles and skipped == []
        return
    if expected == "first date":  # shown by the date that can be read, and named so the others aren't missed unsaid
        assert "Odd" in titles
        (in_part,) = skipped
        assert in_part.key == "odd-1@example.com" and "repeat rule" in in_part.reason
        return
    assert "Odd" not in titles
    (left_out,) = skipped
    assert left_out.key == "odd-1@example.com" and expected in left_out.reason
    assert "Odd" not in left_out.reason and "Christmas" not in left_out.reason, "never the event's own text"
    assert "0001-" not in left_out.reason and "9999-" not in left_out.reason, "a 'no date' mark is never shown as a day"


def test_a_series_whose_rule_ended_before_the_window_is_not_named_whatever_its_odd_dates():
    ended = odd(
        "DTSTART:20290101T090000Z",
        "DTEND:20290101T100000Z",
        "RRULE:FREQ=DAILY;COUNT=40",
        "EXDATE:Christmas",
        "SUMMARY:Odd",
    )
    skipped: list = []
    found = items(calendar_of(GOOD_TWO[0], ended, GOOD_TWO[1]), NOW, 3, 60, zone="UTC", skipped=skipped)
    assert {i.title for i in found} == {"First good", "Second good"} and skipped == []


def test_a_series_whose_left_out_date_cant_be_read_shows_its_first_date_and_says_which_part():
    series = odd(
        "DTSTART:20300303T090000Z",
        "DTEND:20300303T100000Z",
        "RRULE:FREQ=DAILY;COUNT=40",
        "EXDATE:Christmas",
        "SUMMARY:Odd",
    )
    found = {i.title: i for i in items(calendar_of(series), NOW, 3, 60, zone="UTC")}
    notes = found["Odd"].event.notes
    assert any("dates left out can't be read" in n for n in notes) and not any("repeat rule" in n for n in notes)
