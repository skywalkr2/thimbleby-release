"""The screens tell one story about the same fact (S-1273, S-1291): whether older mail, and the days now, are still
being read, and why they stopped. The notice above Today, the header's standing and the Morning brief all read the
one acquisition snapshot, so mail that waits or is held is never told as done or as all good."""

from __future__ import annotations

from datetime import timedelta

from engine import acquisition, brief
from engine.learning_notice import from_snapshot
from engine.storage import Store
from tests import test_brief_coverage as bc
from tests.test_acquisition import LIMIT_UNTIL, NOW, _make, _request, _run, _source

LIMIT = {"kind": "budget", "period": "day", "until": LIMIT_UNTIL.isoformat()}


def _finished_reach(store, queued=0, held=0, cause=LIMIT):
    """A source whose older mail is read to the end, and some mail of the days now still to read."""
    with store.transaction() as tx:
        _run(tx, "a", reach=30, finished=NOW.isoformat())
        for _ in range(4):
            _request(tx, "done", source="a", scope="reach")
        for _ in range(queued):
            _request(tx, "queued", source="a", scope="first_window")
        for _ in range(held):
            _request(tx, "queued", source="a", scope="first_window", cause=cause)


def test_the_notice_says_done_only_when_no_message_is_left_and_otherwise_counts_what_is_left(tmp_path):
    _ws, cfg, store = _make(tmp_path, [_source("a", "Work inbox")])
    try:
        _finished_reach(store)
        done = from_snapshot(acquisition.snapshot(store, cfg, NOW), cfg, NOW)
        assert (done.state, done.left) == ("done", 0)
        _finished_reach(store, queued=3)
        reading = from_snapshot(acquisition.snapshot(store, cfg, NOW), cfg, NOW)
        assert (reading.state, reading.left) == ("reading", 3)
        assert acquisition.snapshot(store, cfg, NOW).standing.phase == "reading"
    finally:
        store.close()


def test_mail_of_the_days_now_held_by_the_spending_limit_is_one_hold_the_notice_and_the_header_both_tell(tmp_path):
    _ws, cfg, store = _make(tmp_path, [_source("a", "Work inbox")])
    try:
        _finished_reach(store, held=2)
        found = acquisition.snapshot(store, cfg, NOW)
        notice = from_snapshot(found, cfg, NOW)
        assert (notice.state, notice.reason, notice.until, notice.left) == ("held", "limit", LIMIT_UNTIL.isoformat(), 2)
        # The header's standing carries the same hold, so it never reads as all good beside the notice.
        assert found.standing.phase == "held"
        assert [(h.source, h.why) for h in found.standing.held] == [("a", "limit")]
        assert found.history.complete is False
    finally:
        store.close()


def test_a_wait_for_a_retry_or_a_paused_account_on_the_days_now_is_told_the_same_way(tmp_path):
    _ws, cfg, store = _make(tmp_path, [_source("a", "Work inbox")])
    try:
        _finished_reach(store, held=1, cause={"kind": "retry", "until": LIMIT_UNTIL.isoformat()})
        found = acquisition.snapshot(store, cfg, NOW)
        assert [h.why for h in found.standing.held] == ["retry"]
        assert from_snapshot(found, cfg, NOW).reason == "retry"
    finally:
        store.close()


def test_a_hold_for_the_persons_own_choice_on_the_days_now_still_never_keeps_the_notice(tmp_path):
    _ws, cfg, store = _make(tmp_path, [_source("a", "Work inbox")])
    try:
        with store.transaction() as tx:
            _run(tx, "a")
            _request(tx, "needs_you", source="a", scope="first_window", awaits_reach=True, approval="required")
        assert not from_snapshot(acquisition.snapshot(store, cfg, NOW), cfg, NOW).active
    finally:
        store.close()


# S-1291: the calendar the Morning brief waits on and the header's standing come from the same hold. The owner's
# data was not available, so this is the case the code shows can disagree: the calendar was read, and mail of the
# days now was held by the spending limit; the brief said "waiting" while the header's standing said nothing was held.
def test_a_calendar_read_once_and_then_held_by_the_limit_is_waiting_in_the_brief_and_held_in_the_header(tmp_path):
    ws, cfg = bc._build(tmp_path)
    store = Store(ws.db_path, cfg=cfg, clock=bc.Clock())
    try:
        bc.read(store, "mail")
        bc.read(store, "cal")
        bc.todays_entry(store)
        calm = acquisition.snapshot(store, cfg, bc.NOW)
        assert calm.standing.phase == "complete" and calm.standing.held == []
        assert bc.covered(brief.build(ws, store, cfg, bc.NOW, "morning"))["cal"].status == "current"
        bc.waiting_request(
            store,
            "cal",
            "queued",
            cause={"kind": "budget", "period": "day", "until": (bc.NOW + timedelta(hours=5)).isoformat()},
        )
        found = acquisition.snapshot(store, cfg, bc.NOW)
        coverage = bc.covered(brief.build(ws, store, cfg, bc.NOW, "morning"))["cal"]
        assert (coverage.status, coverage.why) == ("waiting", "limit")
        assert [(h.source, h.why) for h in found.standing.held] == [("cal", "limit")]
    finally:
        store.close()


def test_a_calendar_never_checked_is_waiting_in_the_brief_and_not_read_in_the_header(tmp_path):
    ws, cfg = bc._build(tmp_path)
    store = Store(ws.db_path, cfg=cfg, clock=bc.Clock())
    try:
        bc.read(store, "mail")
        found = acquisition.snapshot(store, cfg, bc.NOW)
        cal = next(p for p in found.sources if p.source == "cal")
        assert (cal.check, cal.last_read_at) == ("never", None)
        assert bc.covered(brief.build(ws, store, cfg, bc.NOW, "morning"))["cal"].status == "waiting"
    finally:
        store.close()


def _calendar(tmp_path, *reads, failed_entry=False):
    """The brief's status of a calendar after these reads (minutes ago, outcome), and whether the header tells it."""
    ws, cfg = bc._build(tmp_path)
    store = Store(ws.db_path, cfg=cfg, clock=bc.Clock())
    try:
        bc.read(store, "mail")
        for minutes, outcome in reads:
            error = {} if outcome == "ok" else {"error_kind": "outage", "error": "x"}
            bc.read(store, "cal", bc.NOW - timedelta(minutes=minutes), outcome=outcome, **error)
        bc.todays_entry(store)
        if failed_entry:
            bc.waiting_request(store, "cal", "failed")
        found = acquisition.snapshot(store, cfg, bc.NOW)
        label = next(p.label for p in found.sources if p.source == "cal")
        coverage = bc.covered(brief.build(ws, store, cfg, bc.NOW, "morning"))["cal"]
        return coverage.status, label in found.standing.behind
    finally:
        store.close()


def test_one_failed_check_soon_after_a_good_one_is_no_gap_in_the_brief_or_the_header(tmp_path):
    assert _calendar(tmp_path, (16, "ok"), (1, "failed")) == ("current", False)


def test_a_failed_check_long_after_the_last_good_one_is_told_by_the_brief_and_the_header(tmp_path):
    assert _calendar(tmp_path, (600, "ok"), (1, "failed")) == ("waiting", True)


def test_an_entry_whose_reading_failed_is_told_by_the_brief_and_the_header(tmp_path):
    assert _calendar(tmp_path, (1, "ok"), failed_entry=True) == ("partial", True)
