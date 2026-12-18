"""One readiness for an AI account, read by the Settings row, the header and Today (S-0875, Batch 1A). Build 79's row
said "Ready · answered 16 hours ago" while every later call failed; readiness reads what is recorded, makes no call,
and keeps a past success, a check, a later failure, a pause and changed settings apart."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from engine.ai.account_state import (
    CHECKED_SINCE_FAILURE,
    FAILING,
    NEEDS_CHECK,
    PAUSED,
    READY,
    UNCONFIRMED,
    UNTESTED,
    readiness_of,
)

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


def run(hours_ago: float, outcome: str = "ok", tier: str = "routine", error: str | None = None, task: str = "notes"):
    at = (NOW - timedelta(hours=hours_ago)).isoformat()
    return {"started_at": at, "outcome": outcome, "tier": tier, "error_kind": error, "task": task}


def state(runs, checked=False, outdated=False, checked_hours_ago=None, paused=False):
    at = NOW - timedelta(hours=checked_hours_ago) if checked_hours_ago is not None else None
    newest_first = sorted(runs, key=lambda r: r["started_at"], reverse=True)
    return readiness_of(newest_first, checked=checked, check_outdated=outdated, checked_at=at, paused=paused, now=NOW)


def test_a_success_long_ago_is_history_and_a_recent_one_or_a_valid_check_is_readiness():
    assert state([run(40)]).state == UNCONFIRMED
    assert state([run(2)]).state == READY
    assert state([], checked=True, checked_hours_ago=60).state == READY
    assert state([]).state == UNTESTED


def test_a_later_failure_marks_only_the_kind_of_work_that_failed():
    found = state([run(5, tier="routine"), run(5, tier="deep"), run(1, "error", tier="deep", error="provider_down")])
    assert found.state == FAILING and found.failing_for == ["deep"]
    assert found.failure_kind == "provider_down" and found.last_success_at is not None


def test_a_check_after_a_failure_does_not_erase_it_and_later_work_does():
    failed = [run(5), run(3, "error", error="auth")]
    after_check = state(failed, checked=True, checked_hours_ago=1)
    assert after_check.state == CHECKED_SINCE_FAILURE and after_check.failure_kind == "auth"
    assert state([*failed, run(0.5)], checked=True, checked_hours_ago=1).state == READY


def test_a_pause_wins_over_a_passing_check():
    assert state([run(1)], checked=True, checked_hours_ago=0.5, paused=True).state == PAUSED


def test_the_network_failing_is_never_laid_on_the_account():
    found = state([run(30), run(0.2, "error", error="offline")])
    assert found.network is True and found.failing_for == [] and found.state == UNCONFIRMED


def test_changed_settings_ask_for_a_new_check_until_work_succeeds():
    assert state([run(40)], outdated=True).state == NEEDS_CHECK
    assert state([run(1)], outdated=True).state == READY


def test_a_check_is_not_operational_work_either_way():
    """A connection check's calls never make an account ready by themselves, and a failed one is not a work failure."""
    assert state([run(1, task="account_check")]).state == UNTESTED
    assert state([run(2), run(1, "error", error="auth", task="account_check")]).state == READY
