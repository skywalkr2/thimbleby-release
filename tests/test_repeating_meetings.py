"""What a person reads about a meeting that repeats, from real calendar files read on several mornings in a row (design
6.32): the brief says a series is new once and says a move or a cancellation of it in one line (S-2240), and what is
prepared before a meeting and asked after it goes by date, whatever calendars it sits on (S-2243)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from engine import add_meeting, brief, meeting_prep
from engine.applier import apply_as_person
from engine.today_queue import queue
from tests.repeating_calendar import START, TEST, Calendars, meeting
from tests.test_many_sides import add_side

#: The first morning after the calendar was connected.
FRIDAY = START + timedelta(days=1)


@pytest.fixture
def work(tmp_path):
    made = Calendars(tmp_path, "work")
    yield made
    made.store.close()


@pytest.fixture
def two(tmp_path):
    made = Calendars(tmp_path, "work", "home")
    yield made
    made.store.close()


def said(env, now, **more):
    """The invitation lines of the morning brief as of `now`, each as what it says."""
    env.now = now
    env.cfg.steward.brief.max_lines = more.pop("max_lines", env.cfg.steward.brief.max_lines)
    found = brief.build(env.ws, env.store, env.cfg, now, "morning", **more)
    return [line for s in found.sections for line in s.lines if line.kind == "invitation"]


def told(lines):
    return [(line.change, line.text, line.state) for line in lines]


# ---- S-2240: what the brief says of an invitation ------------------------------------------------------------------


def test_connecting_a_calendar_says_nothing_was_just_sent_and_later_mornings_say_nothing_new(work):
    work.write(
        "work",
        *(meeting(uid=f"s{n}@calendar.example.com", title=f"Series {n}") for n in range(8)),
        meeting(uid="one@calendar.example.com", title="One visit", rule=None),
    )
    work.read(START)
    assert len(work.entries()) > 60
    assert said(work, START + timedelta(hours=1)) == []
    for n in range(1, 9):  # the 60 days move on: a later date of each series comes into reach
        before = len(work.entries())
        work.read(START + timedelta(days=n))
        assert said(work, START + timedelta(days=n, hours=1)) == [], f"morning {n}"
    assert len(work.entries()) >= before


def test_a_series_somebody_sends_later_is_one_line_with_its_first_date_and_is_not_said_again(work):
    work.write("work", meeting(uid="old@calendar.example.com", title="Old series"))
    work.read(START)
    work.write("work", meeting(uid="old@calendar.example.com", title="Old series"), meeting())
    work.read(FRIDAY)
    (line,) = said(work, FRIDAY + timedelta(hours=1))
    assert told([line]) == [("new", "Harbor review", "series")]
    assert (line.person_name, line.day, line.at) == ("Tamsin Marlow", "2030-03-11", "09:00")
    for n in range(2, 6):
        work.read(START + timedelta(days=n))
        assert [x for x in said(work, START + timedelta(days=n + 1, hours=1)) if x.change == "new"] == []


def test_a_single_meeting_somebody_sends_later_is_still_one_plain_line(work):
    work.read(START)
    work.write("work", meeting(rule=None))
    work.read(FRIDAY)
    assert told(said(work, FRIDAY + timedelta(hours=1))) == [("new", "Harbor review", None)]


def test_a_series_sent_to_two_calendars_is_one_line(two):
    two.read(START)
    two.write("work", meeting())
    two.write("home", meeting())
    two.read(FRIDAY)
    assert told(said(two, FRIDAY + timedelta(hours=1))) == [("new", "Harbor review", "series")]


def test_a_series_known_from_one_calendar_is_not_new_when_a_second_calendar_gets_it(two):
    two.write("work", meeting())
    two.read(START)
    two.write("home", meeting())
    two.read(FRIDAY)
    assert said(two, FRIDAY + timedelta(hours=1)) == []


def test_a_series_that_moves_to_another_time_of_day_is_one_line(work):
    work.write("work", meeting())
    work.read(START)
    work.write("work", meeting(start="20300311T140000Z", end="20300311T150000Z"))
    work.read(FRIDAY)
    (line,) = said(work, FRIDAY + timedelta(hours=1))
    assert told([line]) == [("moved", "Harbor review", "series")] and line.count >= 8
    assert (line.from_day, line.from_at, line.day, line.at) == ("2030-03-11", "09:00", "2030-03-11", "14:00")


def test_a_series_that_moves_to_another_day_of_the_week_is_one_move_and_not_cancelled_and_new(work):
    work.write("work", meeting())
    work.read(START)
    work.write("work", meeting(start="20300312T090000Z", end="20300312T100000Z", rule="FREQ=WEEKLY;BYDAY=TU"))
    work.read(FRIDAY)
    (line,) = said(work, FRIDAY + timedelta(hours=1))
    assert told([line]) == [("moved", "Harbor review", "series")]
    assert (line.from_day, line.day, line.at) == ("2030-03-11", "2030-03-12", "09:00")


def test_one_date_that_moves_and_one_that_is_called_off_are_each_said_on_their_own(work):
    work.write("work", meeting())
    work.read(START)
    moved = [("20300318T090000Z", "20300319T140000Z", "20300319T150000Z")]
    work.write("work", meeting(skipped=["20300325T090000Z"], changed=moved))
    work.read(FRIDAY)
    lines = said(work, FRIDAY + timedelta(hours=1))
    assert sorted((x.change, x.state, x.day) for x in lines) == [
        ("cancelled", None, "2030-03-25"),
        ("moved", None, "2030-03-19"),
    ]


def test_a_date_called_off_as_a_later_one_comes_into_reach_is_not_said_to_have_moved_there(work):
    work.write("work", meeting())
    work.read(START)
    last = max(e.data["start"] for e in work.entries())
    work.write("work", meeting(skipped=[last[:19].replace("-", "").replace(":", "") + "Z"]))
    later = START + timedelta(days=7)
    work.read(later)
    assert max(e.data["start"] for e in work.entries()) > last
    assert told(said(work, later + timedelta(hours=1))) == [("cancelled", "Harbor review", None)]


def test_a_series_called_off_is_one_line_that_counts_its_dates(work):
    work.write("work", meeting())
    work.read(START)
    dates = len(work.entries())
    work.write("work", meeting().replace("SUMMARY:", "STATUS:CANCELLED\nSUMMARY:"))
    work.read(FRIDAY)
    (line,) = said(work, FRIDAY + timedelta(hours=1))
    assert told([line]) == [("cancelled", "Harbor review", "series")] and line.count == dates


# ---- S-2549: only what happened is told ----------------------------------------------------------------------------

DAY = "FREQ=WEEKLY;BYDAY="
SINGLE = meeting(rule=None)
#: What a calendar holds besides: one that is suddenly empty calls nothing off.
OTHER = meeting(uid="other@calendar.example.com", title="Other thing")


def days_of(line):
    """Every day a line names, the first one first."""
    return [line.day, *(x["day"] for x in line.also)]


@pytest.mark.parametrize("one", [meeting(), SINGLE], ids=["series", "single"])
def test_a_meeting_put_on_the_persons_other_calendar_at_the_same_time_is_not_told(two, one):
    two.write("work", OTHER, one)
    two.write("home", OTHER)
    two.read(START)
    two.write("work", OTHER)
    two.write("home", OTHER, one)
    two.read(FRIDAY)
    assert said(two, FRIDAY + timedelta(hours=1)) == []


@pytest.mark.parametrize("leaves", ["work", "home"])
def test_a_meeting_that_left_one_of_two_calendars_is_not_called_off_while_the_other_has_it(two, leaves):
    two.write("work", OTHER, meeting())
    two.write("home", OTHER, meeting())
    two.read(START)
    two.write(leaves, OTHER)
    two.read(FRIDAY)
    assert said(two, FRIDAY + timedelta(hours=1)) == []
    two.write("work", OTHER)
    two.write("home", OTHER)  # now it is gone from both
    two.read(FRIDAY + timedelta(days=1))
    assert told(said(two, FRIDAY + timedelta(days=1, hours=1))) == [("cancelled", "Harbor review", "series")]


@pytest.mark.parametrize("how", ["gone", "one date skipped"])
def test_a_promise_due_at_a_meeting_that_left_one_of_two_calendars_follows_it_on_the_other(two, how):
    two.write("work", OTHER, meeting())
    two.write("home", OTHER, meeting())
    two.read(START)
    entries = [e for e in two.entries() if e.data["title"] == "Harbor review" and "2030-03-18" in e.data["start"]]
    kept = {e.data["source"]: e.id for e in entries}
    owner = two.cfg.workspace.user.person
    with two.store.transaction() as tx:
        data = {"text": "Bring the estimate", "owners": [{"person": owner}], "basis": "said"}
        promise = tx.create("action", {**data, "due": "2030-03-18", "due_event": kept["work"]}, TEST).id
    two.write("work", OTHER, *([] if how == "gone" else [meeting(skipped=["20300318T090000Z"])]))
    two.read(FRIDAY)
    now = two.store.read().get("action", promise).data
    assert (now.get("news") or [], now.get("on_hold"), now["due_event"]) == ([], None, kept["home"])
    assert "Bring the estimate" not in str(brief.build(two.ws, two.store, two.cfg, two.now, "morning").sections)
    # It moves with the calendar that still has it, and is told once that one calls it off.
    two.write("home", OTHER, meeting(changed=[("20300318T090000Z", "20300319T090000Z", "20300319T100000Z")]))
    two.read(FRIDAY + timedelta(days=1))
    assert two.store.read().get("action", promise).data["due"] == "2030-03-19"
    two.write("home", OTHER)
    two.read(FRIDAY + timedelta(days=2))
    now = two.store.read().get("action", promise).data
    assert now["on_hold"] and [n["text"] for n in now["news"]] == ["Harbor review on 2030-03-19 was called off"]


def test_one_date_called_off_on_one_calendar_only_is_told_once_the_other_has_it_off_too(two):
    two.write("work", OTHER, meeting())
    two.write("home", OTHER, meeting())
    two.read(START)
    two.write("work", OTHER, meeting(skipped=["20300318T090000Z"]))
    two.read(FRIDAY)
    assert said(two, FRIDAY + timedelta(hours=1)) == []
    two.write("home", OTHER, meeting(skipped=["20300318T090000Z"]))
    two.read(FRIDAY + timedelta(days=1))
    (line,) = said(two, FRIDAY + timedelta(days=1, hours=1))
    assert (line.change, line.state, line.day) == ("cancelled", None, "2030-03-18")
    # Put back on one of them only, it is back on once, and the other calendar following is no news.
    two.write("work", OTHER, meeting())
    two.read(FRIDAY + timedelta(days=2))
    assert told(said(two, FRIDAY + timedelta(days=2, hours=1))) == [("restored", "Harbor review", None)]
    two.write("home", OTHER, meeting())
    two.read(FRIDAY + timedelta(days=3))
    assert said(two, FRIDAY + timedelta(days=3, hours=1)) == []


def test_a_move_the_other_calendar_shows_a_day_later_is_told_once(two):
    two.write("work", OTHER, meeting())
    two.write("home", OTHER, meeting())
    two.read(START)
    later = meeting(start="20300311T140000Z", end="20300311T150000Z")
    two.write("work", OTHER, later)
    two.read(FRIDAY)
    assert told(said(two, FRIDAY + timedelta(hours=1))) == [("moved", "Harbor review", "series")]
    two.write("home", OTHER, later)
    two.read(FRIDAY + timedelta(days=1))
    assert said(two, FRIDAY + timedelta(days=1, hours=1)) == []


def test_a_meeting_put_on_the_other_calendar_at_another_time_did_move(two):
    two.write("work", OTHER, meeting())
    two.write("home", OTHER)
    two.read(START)
    two.write("work", OTHER)
    two.write("home", OTHER, meeting(start="20300311T140000Z", end="20300311T150000Z"))
    two.read(FRIDAY)
    (line,) = said(two, FRIDAY + timedelta(hours=1))
    assert (line.change, line.from_at, line.at) == ("moved", "09:00", "14:00") and line.also == []


def test_a_weekday_added_to_a_series_the_calendar_had_is_told_with_its_first_date(work):
    work.write("work", meeting())
    work.read(START)
    work.write("work", meeting(rule=DAY + "MO,WE"))
    work.read(FRIDAY)
    (line,) = said(work, FRIDAY + timedelta(hours=1))
    assert told([line]) == [("added", "Harbor review", "series")]
    assert (days_of(line), line.at) == (["2030-03-13"], "09:00")
    for n in range(2, 12):  # and is no news again as its later dates come into reach
        work.read(START + timedelta(days=n))
        assert said(work, START + timedelta(days=n, hours=1)) == [], f"morning {n}"


def test_two_weekdays_added_are_both_named(work):
    work.write("work", meeting())
    work.read(START)
    work.write("work", meeting(rule=DAY + "MO,WE,FR"))
    work.read(FRIDAY)
    (line,) = said(work, FRIDAY + timedelta(hours=1))
    assert (line.change, days_of(line)) == ("added", ["2030-03-13", "2030-03-15"])


def test_a_single_meeting_that_becomes_weekly_is_told(work):
    work.write("work", SINGLE)
    work.read(START)
    work.write("work", meeting())
    work.read(FRIDAY)
    (line,) = said(work, FRIDAY + timedelta(hours=1))
    assert told([line]) == [("repeats", "Harbor review", "series")]
    assert (line.day, line.at, line.also) == ("2030-03-18", "09:00", [])
    for n in range(2, 10):
        work.read(START + timedelta(days=n))
        assert said(work, START + timedelta(days=n, hours=1)) == [], f"morning {n}"


def test_a_series_that_moves_to_two_days_of_the_week_names_both(work):
    work.write("work", meeting())
    work.read(START)
    work.write("work", meeting(start="20300312T090000Z", end="20300312T100000Z", rule=DAY + "TU,TH"))
    work.read(FRIDAY)
    (line,) = said(work, FRIDAY + timedelta(hours=1))
    assert told([line]) == [("moved", "Harbor review", "series")]
    assert (line.from_day, days_of(line)) == ("2030-03-11", ["2030-03-12", "2030-03-14"])
    assert [x["at"] for x in line.also] == ["09:00"]


@pytest.mark.parametrize("held", [["work"], ["work", "home"]], ids=["one calendar", "two calendars"])
@pytest.mark.parametrize(
    ("was", "now", "came"),
    [
        ("MO", "TU", ["2030-03-12"]),
        ("MO", "TU,TH", ["2030-03-12", "2030-03-14"]),
        ("MO,WE", "TU,TH", ["2030-03-12", "2030-03-14"]),
    ],
)
def test_a_series_that_moves_to_other_days_is_one_line_however_many_calendars_hold_it(two, held, was, now, came):
    for calendar in ("work", "home"):
        two.write(calendar, OTHER, *([meeting(rule=DAY + was)] if calendar in held else []))
    two.read(START)
    moved = meeting(start="20300312T140000Z", end="20300312T150000Z", rule=DAY + now)
    for calendar in held:
        two.write(calendar, OTHER, moved)
    two.read(FRIDAY)
    (line,) = said(two, FRIDAY + timedelta(hours=1))
    assert told([line]) == [("moved", "Harbor review", "series")]
    assert (line.from_day, line.from_at, days_of(line), line.at) == ("2030-03-11", "09:00", came, "14:00")
    assert said(two, FRIDAY + timedelta(days=1, hours=1)) == []


def test_a_day_added_to_a_series_on_two_calendars_is_told_once_and_beside_another_meetings_move(two):
    lunch = {"uid": "lunch@calendar.example.com", "title": "Kiln lunch"}
    for calendar in ("work", "home"):
        two.write(calendar, OTHER, meeting(), meeting(**lunch))
    two.read(START)
    for calendar in ("work", "home"):
        # The lunch moves to the very days and time the review is given.
        moved = meeting(**lunch, start="20300313T090000Z", end="20300313T100000Z", rule=DAY + "WE")
        two.write(calendar, OTHER, meeting(rule=DAY + "MO,WE"), moved)
    two.read(FRIDAY)
    lines = said(two, FRIDAY + timedelta(hours=1))
    assert sorted((x.text, x.change, x.day) for x in lines) == [
        ("Harbor review", "added", "2030-03-13"),
        ("Kiln lunch", "moved", "2030-03-13"),
    ]


def test_what_a_move_changes_is_worked_out_date_by_date_when_two_calendars_hold_the_series(two):
    """Each date that went is set against the one that came for it, not against another calendar's copy of it."""
    kiln = meeting(
        uid="kiln@calendar.example.com", title="Kiln check", start="20300313T160000Z", end="20300313T170000Z"
    )
    glaze = {"uid": "glaze@calendar.example.com", "title": "Glaze test", "rule": None}
    glaze = meeting(**glaze, start="20300325T091500Z", end="20300325T094500Z")  # on the last of the three dates
    for calendar in ("work", "home"):
        two.write(calendar, kiln, meeting(rule=DAY + "MO;COUNT=3"), *([glaze] if calendar == "work" else []))
    two.read(START)
    moved = meeting(start="20300312T140000Z", end="20300312T150000Z", rule=DAY + "TU;COUNT=3")
    for calendar in ("work", "home"):
        two.write(calendar, kiln, moved, *([glaze] if calendar == "work" else []))
    two.read(FRIDAY)
    (line,) = said(two, FRIDAY + timedelta(hours=1))
    assert [(x.change, x.other, x.day) for x in line.related] == [("clash_cleared", "Glaze test", "2030-03-25")]


def test_one_of_two_weekdays_that_changes_says_what_went_and_what_came(work):
    work.write("work", meeting(rule=DAY + "MO,WE"))
    work.read(START)
    work.write("work", meeting(rule=DAY + "MO,TH"))
    work.read(FRIDAY)
    lines = said(work, FRIDAY + timedelta(hours=1))
    assert sorted((x.change, x.state, x.day) for x in lines) == [
        ("added", "series", "2030-03-14"),
        ("cancelled", "series", "2030-03-13"),
    ]


def test_a_later_date_that_comes_into_reach_is_no_news_after_the_last_one_was_put_off(work):
    """The furthest date kept was moved further still: the ones between it and its old place only came into reach."""
    work.write("work", meeting())
    work.read(START)
    last = max(datetime.fromisoformat(e.data["start"]) for e in work.entries())
    off = last + timedelta(days=16)
    stamp = "%Y%m%dT%H%M%SZ"
    moved = [(last.strftime(stamp), off.strftime(stamp), (off + timedelta(hours=1)).strftime(stamp))]
    work.write("work", meeting(changed=moved))
    work.read(FRIDAY)
    assert [x.change for x in said(work, FRIDAY + timedelta(hours=1))] == ["moved"]
    for n in range(2, 14):
        work.read(START + timedelta(days=n))
        assert said(work, START + timedelta(days=n, hours=1)) == [], f"morning {n}"


def test_new_invitations_never_push_a_move_or_a_cancellation_out_of_the_section(work):
    kept = [meeting(uid=f"k{n}@calendar.example.com", title=f"Kept {n}") for n in range(2)]
    work.write("work", *kept)
    work.read(START)
    off = kept[0].replace("SUMMARY:", "STATUS:CANCELLED\nSUMMARY:")
    later = meeting(uid="k1@calendar.example.com", title="Kept 1", start="20300311T140000Z", end="20300311T150000Z")
    work.write("work", off, later)
    work.read(FRIDAY)
    sent = [meeting(uid=f"n{n}@calendar.example.com", title=f"Sent {n}") for n in range(6)]
    work.write("work", off, later, *sent)
    work.read(FRIDAY + timedelta(hours=1))
    lines = said(work, FRIDAY + timedelta(hours=2), max_lines=3)
    assert {x.change for x in lines[:2]} == {"moved", "cancelled"} and len(lines) == 3


# ---- S-2243: before a meeting and after it, by date ----------------------------------------------------------------


def at(day, hour, minute=0):
    return datetime(2030, 3, day, hour, minute, tzinfo=UTC)


def lines_of(env, now, kind):
    env.now = now
    return [x for x in queue(env.ws, env.store, env.cfg, now) if x.kind == kind]


def write_prep(env, entry_id, text="Raise the budget."):
    op = {"op": "text.edit", "record": {"kind": "event", "id": entry_id}, "field": "prep", "text": text}
    apply_as_person(env.store, env.cfg, [op], "Wrote a prep")


def owes(env, person):
    with env.store.transaction() as tx:
        data = {"text": "Send the contract", "owners": [{"person": person}], "basis": "said"}
        data["promised_to"] = [env.cfg.workspace.user.person]
        tx.create("action", data, TEST)


def test_a_meeting_on_two_calendars_is_prepared_and_asked_about_once_and_settling_it_settles_both(two):
    owes(two, two.person("Tamsin Marlow"))
    two.write("work", meeting())
    two.write("home", meeting())
    two.read(START)
    before = at(11, 7)
    (prepare,) = lines_of(two, before, "meeting_prep")
    made = brief.build(two.ws, two.store, two.cfg, before, "morning")
    assert len([x for s in made.sections for x in s.lines if x.kind == "prepare"]) == 1
    entries = [e for e in two.entries() if e.data["start"].startswith("2030-03-11")]
    assert len(entries) == 2
    other = next(e.id for e in entries if e.id != prepare.event)
    write_prep(two, other)
    assert lines_of(two, before, "meeting_prep") == []

    after = at(11, 11)
    (asked,) = lines_of(two, after, "meeting_capture")
    other = next(e.id for e in entries if e.id != asked.event)
    meeting_prep.capture(two.ws, two.store, two.cfg, other, "", after)
    assert lines_of(two, after, "meeting_capture") == []
    # The next date is a meeting of its own: prepared, and asked about.
    assert len(lines_of(two, at(18, 7), "meeting_prep")) == 1
    assert len(lines_of(two, at(18, 11), "meeting_capture")) == 1


def own(env, repeat="week", **more):
    return add_meeting.add_meeting(env.store, env.cfg, "Print sync", "2030-03-11", "09:00", repeat=repeat, **more).entry


def test_a_note_kept_for_one_date_of_the_persons_own_meeting_leaves_the_next_date_to_prepare(work):
    found = own(work, role="run")
    (line,) = lines_of(work, FRIDAY, "meeting_prep")
    assert line.occurrence == "2030-03-11T09:00:00+00:00"
    write_prep(work, found)
    assert lines_of(work, FRIDAY + timedelta(hours=1), "meeting_prep") == []
    (following,) = lines_of(work, FRIDAY + timedelta(days=7), "meeting_prep")
    assert (following.event, following.occurrence) == (found, "2030-03-18T09:00:00+00:00")
    # Changing the note before its own date ends keeps it that date's.
    work.now = at(11, 8)
    write_prep(work, found, "Raise the budget and the date.")
    assert lines_of(work, at(11, 8, 30), "meeting_prep") == []
    assert len(lines_of(work, FRIDAY + timedelta(days=7), "meeting_prep")) == 1


def test_the_persons_own_repeating_meeting_is_asked_about_after_every_date(work):
    work.cfg.steward.meetings.capture_alone = True
    found = own(work)
    for day in (11, 18, 25):
        (line,) = lines_of(work, at(day, 11), "meeting_capture")
        assert (line.event, line.occurrence[:10]) == (found, f"2030-03-{day}")
        done = meeting_prep.capture(work.ws, work.store, work.cfg, found, "", at(day, 11), occurrence=line.occurrence)
        assert lines_of(work, at(day, 12), "meeting_capture") == []
    meeting_prep.uncapture(work.store, found, done.captured_at)
    assert [x.occurrence[:10] for x in lines_of(work, at(25, 12), "meeting_capture")] == ["2030-03-25"]
    assert lines_of(work, at(18, 12), "meeting_capture") == []  # only that marking was taken back


def test_a_mark_kept_before_dates_were_marked_counts_for_the_date_that_had_ended_then(work):
    work.cfg.steward.meetings.capture_alone = True
    found = own(work)
    with work.store.transaction() as tx:
        entry = tx.get("event", found)
        tx.update("event", found, {"captured_at": at(11, 11).isoformat()}, TEST, read_version=entry.version)
    assert lines_of(work, at(11, 12), "meeting_capture") == []
    assert len(lines_of(work, at(18, 11), "meeting_capture")) == 1


def test_a_meeting_two_sides_calendars_hold_is_one_line_that_both_sides_show(tmp_path):
    env = Calendars(tmp_path, "work", "home")
    held = (env.ws, env.cfg, env.store)
    ids = [add_side(held, "Weekday job"), add_side(held, "Side business", kind="business")]
    for source, side in zip(env.cfg.watch.sources, ids, strict=True):
        source.sides = [side]
    env.write("work", meeting())
    env.write("home", meeting())
    env.read(START)
    (line,) = lines_of(env, at(11, 7), "meeting_prep")
    assert sorted(line.sides) == sorted(ids)
    env.store.close()


# ---- S-2245: a prep note is as of when it was asked for ------------------------------------------------------------


def note_packet(env, entry, asked, **more):
    from engine import packet

    env.now = asked
    request = meeting_prep.ask_for_note(env.store, entry, **more)
    return packet.build(env.ws, env.store, env.cfg, request, asked.date()).task.request


def test_a_note_asked_for_at_eight_does_not_say_the_person_met_somebody_they_meet_at_nine(work):
    work.person("Tamsin Marlow")
    work.write(
        "work",
        meeting(uid="nine@calendar.example.com", title="Morning call", rule=None),
        meeting(title="Harbor review", start="20300311T150000Z", end="20300311T160000Z", rule=None),
    )
    work.read(START)
    entry = next(e.id for e in work.entries() if e.data["title"] == "Harbor review")
    before = note_packet(work, entry, at(11, 8))
    met = "Last in touch: a meeting with them on 2030-03-11"
    assert "Tamsin Marlow" in before and met not in before
    with work.store.transaction() as tx:
        for request in tx.list("request"):
            tx.update("request", request.id, {"dismissed": True}, TEST, read_version=request.version)
    assert met in note_packet(work, entry, at(11, 11))


# ---- S-2246: what is outside the hours a line shows in is not worked out -------------------------------------------


def test_only_the_meetings_in_the_hours_a_line_shows_in_have_their_guests_worked_out(work, monkeypatch):
    from engine import meeting_guests, people_memory

    for name in ("Tamsin Marlow", "Dara Keene"):
        owes(work, work.person(name))
    rule = "FREQ=DAILY"
    many = [
        meeting(uid=f"d{n}@calendar.example.com", title=f"Daily {n}", start=f"203003{8:02d}T{8 + n:02d}0000Z",
                end=f"203003{8:02d}T{8 + n:02d}3000Z", rule=rule)
        for n in range(4)
    ]  # fmt: skip
    work.write("work", *many)
    work.read(START)
    assert len(work.entries()) > 200
    worked, indexes = [], []
    guests = meeting_guests.guests
    view = type(work.store.read())
    derived = view.derived

    def counted(view, cfg, data, **more):
        worked.append((data["key"], data["start"]))
        return guests(view, cfg, data, **more)

    def built(self, key, build):
        def once():
            indexes.extend([1] if key[0] == "open with each person" else [])
            return build()

        return derived(self, key, once)

    for module in (meeting_guests, meeting_prep, people_memory):
        monkeypatch.setattr(module, "guests", counted)
    monkeypatch.setattr(view, "derived", built)
    now = at(11, 7)
    work.now = now
    with work.store.read_scope():
        assert len(meeting_prep.prep_lines(work.store, work.cfg, now)) == 4
        brief.build(work.ws, work.store, work.cfg, now, "morning")
    # The hours a line shows in reach from two days back to the day ahead: never the two hundred other dates.
    assert {start[:10] for _, start in worked} <= {"2030-03-09", "2030-03-10", "2030-03-11"}
    assert len(set(worked)) <= 12 and len(indexes) == 1


# ---- the date on the way to the page and the draft -----------------------------------------------------------------


def test_the_note_kept_for_an_earlier_date_is_not_the_text_a_later_dates_note_revises(work):
    found = own(work, role="run")
    work.now = at(8, 9)
    write_prep(work, found, "Raise the ribbon colors.")
    same = note_packet(work, found, at(8, 10), occurrence="2030-03-11T09:00:00+00:00")
    assert "Raise the ribbon colors." in same
    with work.store.transaction() as tx:
        for request in tx.list("request"):
            tx.update("request", request.id, {"dismissed": True}, TEST, read_version=request.version)
    later = note_packet(work, found, at(15, 10), occurrence="2030-03-18T09:00:00+00:00")
    assert "Raise the ribbon colors." not in later and "2030-03-18" in later


def test_a_note_typed_on_a_dates_page_is_that_dates_and_only_its_line_goes(work):
    from fastapi.testclient import TestClient

    from api.app import create_app

    work.cfg.steward.meetings.prep_hours_before = 48
    found = own(work, repeat="day", role="run")
    app = create_app(work.ws, work.cfg, "repeating-token", start_worker=False)
    app.state.store.clock = lambda: work.now.isoformat()
    app.state.worker.now = lambda: work.now
    work.now = at(11, 7)
    today, tomorrow = "2030-03-11T09:00:00+00:00", "2030-03-12T09:00:00+00:00"
    body = {"kind": "event", "id": found, "field": "prep"}
    with TestClient(app, headers={"Authorization": "Bearer repeating-token"}) as http:

        def lines():
            return [x.occurrence for x in lines_of(work, work.now, "meeting_prep")]

        def note(date):
            return http.get(f"/api/meetings/{found}/prep", params={"occurrence": date}).json()["note"]["state"]

        assert lines()[0] == today
        typed = http.post("/api/texts/edit", json={**body, "text": "Raise the budget.", "occurrence": tomorrow})
        assert typed.status_code == 200, typed.text
        assert lines()[0] == today, "today's is still asked for"
        assert (note(today), note(tomorrow)) == ("none", "kept")
        # The next morning tomorrow's note is there, so nothing asks for it.
        assert tomorrow not in [x.occurrence for x in lines_of(work, at(12, 7), "meeting_prep")]
        assert http.post(f"/api/changesets/{typed.json()['changeset']}/undo", json={"ops": None}).status_code == 200
        assert note(tomorrow) == "none" and tomorrow in [
            x.occurrence for x in lines_of(work, at(12, 7), "meeting_prep")
        ]
        # A page that names no date keeps what it did: the note is for the date that is coming.
        work.now = at(11, 8)
        assert http.post("/api/texts/edit", json={**body, "text": "Raise the ink."}).status_code == 200
        assert (note(today), note(tomorrow)) == ("kept", "none") and today not in lines()
        # A date the meeting doesn't have is refused, never put on another one.
        for gone in ("soon", "2030-03-10T09:00:00+00:00"):
            refused = http.post("/api/texts/edit", json={**body, "text": "x", "occurrence": gone})
            assert refused.status_code == 422 and "no such date" in refused.json()["detail"]


def test_the_page_and_its_acts_are_for_the_date_they_name(work):
    from fastapi.testclient import TestClient

    from api.app import create_app

    work.cfg.steward.meetings.capture_alone = True
    found = own(work, repeat="day")
    app = create_app(work.ws, work.cfg, "repeating-token", start_worker=False)
    app.state.store.clock = lambda: work.now.isoformat()
    app.state.worker.now = lambda: work.now
    work.now = at(12, 11)
    first, second = "2030-03-11T09:00:00+00:00", "2030-03-12T09:00:00+00:00"
    with TestClient(app, headers={"Authorization": "Bearer repeating-token"}) as http:

        def page(date):
            got = http.get(f"/api/meetings/{found}/prep", params={"occurrence": date})
            assert got.status_code == 200, got.text
            return got.json()

        assert (page(first)["start"][:10], page(second)["start"][:10]) == ("2030-03-11", "2030-03-12")
        kept = http.post(f"/api/meetings/{found}/capture", json={"text": "", "occurrence": second})
        assert kept.status_code == 200, kept.text
        assert page(second)["captured_at"] and not page(first).get("captured_at")
        undone = http.post(f"/api/meetings/{found}/capture/undo", json={"captured_at": kept.json()["captured_at"]})
        assert undone.status_code in (200, 204), undone.text
        assert not page(second).get("captured_at")


# ---- S-2565: a note for each date, on that date's page -------------------------------------------------------------

MONDAY, TUESDAY, WEDNESDAY = (f"2030-03-{day}T09:00:00+00:00" for day in (11, 12, 13))


@pytest.fixture
def page(work):
    """The routes a date's page uses, at seven on Monday the 11th: what its text is, and what writing one does."""
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from api.app import create_app

    app = create_app(work.ws, work.cfg, "repeating-token", start_worker=False)
    app.state.store.clock = lambda: work.now.isoformat()
    app.state.worker.now = lambda: work.now
    work.now = at(11, 7)
    with TestClient(app, headers={"Authorization": "Bearer repeating-token"}) as http:

        def field(entry, occurrence=None):
            query = {"kind": "event", "id": entry, "field": "prep"}
            found = http.get("/api/texts", params=query | ({"occurrence": occurrence} if occurrence else {}))
            assert found.status_code == 200, found.text
            return found.json()

        def write(entry, words, occurrence=None):
            body = {"kind": "event", "id": entry, "field": "prep", "text": words}
            done = http.post("/api/texts/edit", json=body | ({"occurrence": occurrence} if occurrence else {}))
            assert done.status_code == 200, done.text
            return done.json()["changeset"]

        def undo(changeset):
            assert http.post(f"/api/changesets/{changeset}/undo", json={"ops": None}).status_code == 200

        def move(entry, start, end):
            version = app.state.store.read().get("event", entry).version
            done = http.post(f"/api/events/{entry}/move", json={"read_version": version, "start": start, "end": end})
            assert done.status_code == 200 and done.json()["refused"] is None, done.text
            return done.json()["changeset"]

        yield SimpleNamespace(field=field, write=write, undo=undo, move=move, http=http, store=app.state.store)


def test_each_dates_page_has_its_own_note_and_a_date_with_none_has_an_empty_field(work, page):
    entry = own(work, repeat="day")
    page.write(entry, "Raise the budget.", MONDAY)
    second = page.write(entry, "Ask about the ink.", TUESDAY)
    assert [page.field(entry, day)["text"] for day in (MONDAY, TUESDAY, WEDNESDAY)] == [
        "Raise the budget.",
        "Ask about the ink.",
        "",
    ]
    empty = page.field(entry, WEDNESDAY)
    assert (empty["current"], empty["authorship"]) == (None, [])
    # A page that names no date is on the one that is coming.
    assert page.field(entry)["text"] == "Raise the budget."
    # The list has every version, each with the date it is for, and says which one is on the page.
    monday = page.field(entry, MONDAY)
    assert [(v["number"], v["day"]) for v in monday["versions"]] == [(1, "2030-03-11"), (2, "2030-03-12")]
    assert (monday["current"], page.field(entry, TUESDAY)["current"]) == (1, 2)
    # Changing the first again leaves the second, and each Undo takes back only its own.
    third = page.write(entry, "Raise the budget. And the lamps.", MONDAY)
    assert page.field(entry, TUESDAY)["text"] == "Ask about the ink."
    page.undo(third)
    assert page.field(entry, MONDAY)["text"] == "Raise the budget."
    page.undo(second)
    assert (page.field(entry, MONDAY)["text"], page.field(entry, TUESDAY)["text"]) == ("Raise the budget.", "")


def test_who_wrote_a_dates_note_is_worked_out_from_that_dates_own_note(work, page):
    entry = own(work, repeat="day")
    page.write(entry, "Raise the budget.", MONDAY)
    page.write(entry, "Ask about the ink.", TUESDAY)
    page.write(entry, "Raise the budget now.", MONDAY)
    page.write(entry, "Bring the lamp.", WEDNESDAY)
    assert [(v["day"], v["base"]) for v in page.field(entry, MONDAY)["versions"]] == [
        ("2030-03-11", None),
        ("2030-03-12", None),
        ("2030-03-11", 1),
        ("2030-03-13", None),
    ]


def test_a_single_meetings_note_and_other_texts_are_as_before(work, page):
    entry = own(work, repeat=None)
    page.write(entry, "Raise the budget.")
    page.write(entry, "Raise the budget first.")
    for occurrence in (None, MONDAY, "soon"):
        found = page.field(entry, occurrence)
        assert (found["text"], found["current"]) == ("Raise the budget first.", 2)
        assert [v["day"] for v in found["versions"]] == [None, None]


def test_the_next_meetings_note_goes_to_its_new_day_when_the_series_moves_to_another_weekday(work, page):
    entry = own(work, repeat="week")
    page.write(entry, "Raise the budget.", "2030-03-18T09:00:00+00:00")
    moved = page.move(entry, "2030-03-19T14:00:00+00:00", "2030-03-19T15:00:00+00:00")
    read = lambda at: page.field(entry, f"2030-03-{at}:00:00+00:00")["text"]  # noqa: E731
    assert [read("19T14"), read("26T14")] == ["Raise the budget.", ""]
    page.undo(moved)
    assert [read("11T09"), read("18T09"), read("25T09")] == ["", "Raise the budget.", ""]


def test_a_note_goes_with_its_date_when_the_whole_series_moves(work, page):
    entry = own(work, repeat="week")
    page.write(entry, "Raise the budget.", MONDAY)
    page.write(entry, "Ask about the ink.", "2030-03-25T09:00:00+00:00")
    moved = page.move(entry, "2030-03-19T14:00:00+00:00", "2030-03-19T15:00:00+00:00")

    def texts(*days):
        return [page.field(entry, f"2030-{day}:00:00+00:00")["text"] for day in days]

    assert texts("03-19T14", "03-26T14", "04-02T14") == ["", "Ask about the ink.", ""]
    assert page.field(entry)["text"] == "", "a note for a date that is gone is not the next one's"
    page.undo(moved)
    assert texts("03-11T09", "03-18T09", "03-25T09") == ["Raise the budget.", "", "Ask about the ink."]
