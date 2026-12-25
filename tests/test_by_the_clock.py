"""What on Today changes only because time passed (design 6.28, S-2408): the worker tells the open screens when a
reminder comes due, quiet hours end, a meeting's line opens or a new day begins, with no write at all, and names only
the reads that show it. The time is passed in; names and ids come from the fixtures."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta

import pytest

from engine import by_the_clock
from engine.storage import WriteContext
from engine.today_queue import queue
from engine.worker import Events, Worker
from tests.test_reminder_lines import NOW, build, make

_TEST = WriteContext(actor="pm", trust="trusted", op="test.by-the-clock")


class Clock:
    def __init__(self, at: datetime) -> None:
        self.at = at

    def __call__(self) -> datetime:
        return self.at


class Screen:
    """An open Today: `told` is what it was told since it last looked, None when nothing was."""

    def __init__(self, tmp_path, **env):
        self.ws, self.cfg, self.store = build(tmp_path, **env)
        self.clock = Clock(NOW)
        self.events = Events(lambda: (self.store.read().ledger_position(), 0))
        self.worker = Worker(self.ws, self.store, self.cfg, self.events, now=self.clock)
        self.worker.clock_pass()
        self.told()

    def told(self) -> set[str] | None:
        before, self.seen = getattr(self, "seen", 0), self.events.version
        return None if self.seen == before else self.events.touched_since(before)

    def at(self, when: datetime) -> set[str] | None:
        self.clock.at = when
        self.worker.clock_pass()
        return self.told()


@pytest.fixture
def screen(tmp_path):
    found = Screen(tmp_path)
    yield found
    found.store.close()


def test_a_reminder_that_comes_due_is_told_with_no_other_write(screen):
    make(screen.store, screen.cfg, NOW + timedelta(seconds=12))
    position = screen.store.read().ledger_position()
    assert screen.at(NOW + timedelta(seconds=11)) is None
    assert screen.at(NOW + timedelta(seconds=12)) == {"today/queue", "status"}
    lines = queue(screen.ws, screen.store, screen.cfg, screen.clock())
    assert [x.kind for x in lines if x.kind == "reminder"] == ["reminder"]
    assert screen.store.read().ledger_position() == position
    assert screen.at(NOW + timedelta(seconds=30)) is None  # once


def test_a_reminder_in_quiet_hours_is_told_when_they_end(screen):
    make(screen.store, screen.cfg, NOW.replace(hour=22))
    assert screen.at(NOW.replace(hour=23)) is None
    screen.at(NOW + timedelta(hours=11))  # past midnight
    assert "today" in screen.at((NOW + timedelta(days=1)).replace(hour=7))


def test_a_new_day_is_told_so_a_to_do_reads_as_overdue(screen):
    due = NOW.date().isoformat()
    owners = [{"person": screen.cfg.workspace.user.person}]
    with screen.store.transaction() as tx:
        tx.create("action", {"text": "Send the estimate", "owners": owners, "due": due}, _TEST)
    screen.at(NOW)
    midnight = (NOW + timedelta(days=1)).replace(hour=0)
    assert screen.at(midnight - timedelta(seconds=1)) is None
    told = screen.at(midnight)
    assert {"today", "brief", "status"} <= told


def test_a_moment_the_computer_slept_through_is_told_on_waking(screen):
    make(screen.store, screen.cfg, NOW + timedelta(hours=1))
    screen.at(NOW)
    assert "today" in screen.at(NOW + timedelta(days=2))
    assert screen.at(NOW + timedelta(days=2, minutes=1)) is None


def test_another_time_zone_is_told_and_moves_the_next_midnight(screen):
    screen.cfg.workspace.user.timezone = "Asia/Tokyo"
    assert "today" in screen.at(NOW)
    assert "today" in screen.at(NOW.replace(hour=15))  # midnight there


def test_the_moments_are_worked_out_again_only_for_a_write_they_may_come_from(screen, monkeypatch):
    asked = []
    turns = by_the_clock.turns
    monkeypatch.setattr(by_the_clock, "turns", lambda *a: asked.append(1) or turns(*a))
    with screen.store.transaction() as tx:
        tx.create(
            "request",
            {"task": "notes", "origin": "schedule", "state": "done", "created_at": screen.store.clock()},
            _TEST,
        )
    screen.at(NOW)
    assert asked == []
    make(screen.store, screen.cfg, NOW + timedelta(hours=1))
    screen.at(NOW)
    assert asked == [1]


def test_a_meetings_line_is_told_when_it_opens_and_when_the_meeting_ends(screen):
    start = NOW + timedelta(hours=9)
    before = screen.cfg.steward.meetings.prep_hours_before = 2
    with screen.store.transaction() as tx:
        entry = {"title": "Review", "start": start.isoformat(), "end": (start + timedelta(minutes=30)).isoformat()}
        tx.create("event", entry, _TEST)
    screen.at(NOW)
    assert screen.at(start - timedelta(hours=before)) == {"today/queue", "status"}
    assert screen.at(start + timedelta(minutes=30)) is not None


def test_a_waiter_that_is_nudged_looks_at_its_own_reason_to_stop():
    events, stop = Events(), threading.Event()
    threading.Timer(0.05, lambda: (stop.set(), events.nudge())).start()
    assert events.wait(0, 30.0, given_up=stop.is_set) == 0


def test_the_running_worker_tells_a_reminder_by_itself(tmp_path):
    """The loop itself, on the real clock: nothing calls the pass."""
    ws, cfg, store = build(tmp_path)
    events = Events(lambda: (store.read().ledger_position(), 0))
    worker = Worker(ws, store, cfg, events)
    worker._loop_fns = {"clock": worker._clock_loop}
    worker._start_loop("clock")
    try:
        cfg.steward.reminders.quiet_start = cfg.steward.reminders.quiet_end = "00:00"
        make(store, cfg, datetime.now(UTC) + timedelta(seconds=1))
        events.wrote()
        seen = events.version
        assert events.wait(seen, 10.0) > seen
        assert "today/queue" in (events.touched_since(seen) or ())
    finally:
        worker._stop.set()
        events.nudge()
        worker._clock.join(5)
        store.close()
    assert not worker._clock.is_alive()
