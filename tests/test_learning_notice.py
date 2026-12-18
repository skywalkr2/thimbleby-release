"""The notice above Today while older mail is being read (design 6.32): when it shows and what state it is in, read from
the one acquisition snapshot, so a held read never reads as all clear."""

from __future__ import annotations

from datetime import timedelta

import pytest

from engine import acquisition
from engine.learning_notice import from_snapshot
from tests.test_acquisition import _CTX, LIMIT_UNTIL, NOW, _make, _request, _run, _seed, _source


@pytest.fixture
def seeded(tmp_path):
    ws, cfg, store = _make(tmp_path, [_source("a", "Work inbox"), _source("b", "Home inbox")])
    _seed(store)
    yield ws, cfg, store
    store.close()


def test_the_learning_notice_stays_while_history_is_held_and_never_tells_a_fraction_while_finding(seeded):
    _ws, cfg, store = seeded
    found = acquisition.snapshot(store, cfg, NOW)
    notice = from_snapshot(found, cfg, NOW)
    assert (notice.active, notice.state, notice.read, notice.of) == (True, "finding", 5, 0)
    # Nothing is queued or running for history, yet the notice is not gone: it is held, and says why.
    with store.transaction() as tx:
        run = next(r for r in tx.list("watch_run") if r.data["source"] == "b")
        tx.update("watch_run", run.id, {"older_read": None}, _CTX, read_version=run.version)
    held = from_snapshot(acquisition.snapshot(store, cfg, NOW), cfg, NOW)
    assert (held.active, held.state, held.reason) == (True, "held", "limit")
    assert (held.read, held.of) == (5, 8) and held.until == LIMIT_UNTIL.isoformat()


def test_a_read_waiting_to_carry_on_after_a_throttle_keeps_the_notice_and_says_until_when(tmp_path):
    ws, cfg, store = _make(tmp_path, [_source("a", "Work inbox"), _source("b", "Home inbox")])
    try:
        _seed(store, finding_kind="throttled")
        with store.transaction() as tx:  # `a` finishes, so only the wait for the service is left
            for r in tx.list("request"):
                if r.data.get("intake") == "a" and r.data["state"] == "queued":
                    tx.update("request", r.id, {"state": "done", "cause": None}, _CTX, read_version=r.version)
        found = acquisition.snapshot(store, cfg, NOW)
        notice = from_snapshot(found, cfg, NOW)
        assert (notice.active, notice.state, notice.reason) == (True, "held", "carry_on")
        assert notice.until == LIMIT_UNTIL.isoformat() and notice.of == 0  # still finding: no total
    finally:
        store.close()


def test_a_finished_history_says_so_on_its_day_and_then_goes_away(tmp_path):
    ws, cfg, store = _make(tmp_path, [_source("a", "Work inbox")])
    try:
        with store.transaction() as tx:
            _run(tx, "a", reach=30, finished=NOW.isoformat())
            for _ in range(4):
                _request(tx, "done", source="a", scope="reach")
        found = acquisition.snapshot(store, cfg, NOW)
        assert found.history.complete and not found.history.active
        done = from_snapshot(found, cfg, NOW)
        assert (done.active, done.state, done.read, done.of) == (True, "done", 4, 4)
        assert not from_snapshot(found, cfg, NOW + timedelta(days=2)).active
    finally:
        store.close()


def test_older_mail_waiting_for_the_choice_or_left_at_from_now_on_never_keeps_the_notice(tmp_path):
    """A source whose older mail waits for the person's answer, and one left at From now on, have nothing being read:
    the note about learning from older mail is not shown for either."""
    ws, cfg, store = _make(tmp_path, [_source("a", "Work inbox"), _source("b", "Home inbox")])
    try:
        with store.transaction() as tx:
            _run(tx, "a")
            _run(tx, "b")
            for _ in range(3):
                _request(tx, "needs_you", source="a", scope="first_window", awaits_reach=True, approval="required")
            for _ in range(2):
                _request(tx, "done", source="b", scope="first_window")
        found = acquisition.snapshot(store, cfg, NOW)
        assert not from_snapshot(found, cfg, NOW).active
    finally:
        store.close()
