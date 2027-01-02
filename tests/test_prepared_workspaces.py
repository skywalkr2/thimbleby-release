"""The test run's prepared-workspace copies (tests/speedups.py) change no result: a workspace made from a template
carries the ledger times of its own making, so a test that moves the date never gets a copy stamped under another
clock."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import time_machine

from engine.storage import Store
from engine.workspace import init_workspace
from tests.conftest import DEMO_B
from tests.test_on_hold_and_follow_ups import WORKING_DAY

#: A day after the fixtures' working day, when another test may have made the same demo first.
EARLIER_RUN = datetime(2026, 12, 4, 2, 53, tzinfo=UTC)


def _first_stamp(ws, record_id: str) -> str:
    rows = (json.loads(line) for line in (ws.data_dir / "ledger.jsonl").read_text(encoding="utf-8").splitlines())
    return next(r["at"] for r in rows if r["record_id"] == record_id)


def test_a_demo_made_under_a_frozen_clock_after_another_test_made_it_on_a_later_day_carries_its_own_time(tmp_path):
    record = json.loads((DEMO_B / "data" / "action.json").read_text(encoding="utf-8"))[-1]["id"]
    with time_machine.travel(EARLIER_RUN, tick=False):
        warmed = init_workspace(tmp_path / "warm", template=DEMO_B, git=False)
    assert _first_stamp(warmed, record) == EARLIER_RUN.isoformat()
    with time_machine.travel(WORKING_DAY, tick=False):
        made = init_workspace(tmp_path / "made", template=DEMO_B, git=False)
    assert _first_stamp(made, record) == WORKING_DAY.isoformat()


def test_a_demo_made_under_a_clock_frozen_earlier_in_the_same_minute_is_never_stamped_after_its_own_now(tmp_path):
    record = json.loads((DEMO_B / "data" / "action.json").read_text(encoding="utf-8"))[-1]["id"]
    start = EARLIER_RUN.replace(minute=EARLIER_RUN.minute + 1)  # a minute no other test here makes the demo in
    with time_machine.travel(start.replace(second=40), tick=False):
        init_workspace(tmp_path / "warm", template=DEMO_B, git=False)
    with time_machine.travel(start, tick=False):
        made = init_workspace(tmp_path / "made", template=DEMO_B, git=False)
    assert _first_stamp(made, record) == start.isoformat()


def test_a_demo_whose_making_took_over_a_second_is_never_given_to_a_clock_at_its_start(tmp_path, monkeypatch):
    record = json.loads((DEMO_B / "data" / "action.json").read_text(encoding="utf-8"))[-1]["id"]
    start = EARLIER_RUN.replace(minute=EARLIER_RUN.minute + 2)  # a minute no other test here makes the demo in
    a_second_later = start + timedelta(seconds=1)
    with time_machine.travel(start, tick=False) as clock:
        real = Store.transaction

        def slowly(self, *args, **kwargs):
            clock.move_to(a_second_later)
            return real(self, *args, **kwargs)

        monkeypatch.setattr(Store, "transaction", slowly)
        slow = init_workspace(tmp_path / "slow", template=DEMO_B, git=False)
        monkeypatch.undo()
    assert _first_stamp(slow, record) == a_second_later.isoformat()
    with time_machine.travel(start, tick=False):
        made = init_workspace(tmp_path / "made", template=DEMO_B, git=False)
    assert _first_stamp(made, record) == start.isoformat()
