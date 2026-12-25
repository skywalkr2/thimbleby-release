"""The jobs that ask, on every pass of the background work, whether this week was read, its goals offered and the people
looked at (S-2669, design 6.13). They run beside the screens, so they never read every request or calendar entry there
is: on a year of mail that is tens of thousands of records."""

from __future__ import annotations

import pytest

from engine import person_look, week_ahead, week_goals, week_plan
from engine.storage.store import Tx
from engine.worker import Events, Worker
from tests.test_week_goals import NOW, day, env, me, todo  # noqa: F401  (env is a fixture)


@pytest.fixture
def listed(monkeypatch):
    """The kinds read whole, in order."""
    kinds: list[str] = []
    whole = Tx.list

    def noted(self, kind, **how):
        kinds.append(kind)
        return whole(self, kind, **how)

    monkeypatch.setattr(Tx, "list", noted)
    return kinds


def test_the_weekly_jobs_never_read_every_request_or_calendar_entry(env, listed):  # noqa: F811
    ws, cfg, store = env
    todo(store, cfg, "Send the printer the proofs", day(3))
    worker = Worker(ws, store, cfg, Events(), now=lambda: NOW)
    first = worker.read_the_week_if_due()
    offered = week_goals.ask(store, cfg, NOW)
    listed.clear()
    assert worker.read_the_week_if_due() is None and worker.offer_goals_if_due() is None
    worker.look_at_the_person_if_due()
    assert first and offered
    assert "request" not in listed and "snapshot" not in listed


def test_each_weekly_job_still_finds_its_own_request_for_the_week(env):  # noqa: F811
    ws, cfg, store = env
    todo(store, cfg, "Send the printer the proofs", day(3))
    reading = week_ahead.queue(ws, store, cfg, NOW)
    goals = week_goals.ask(store, cfg, NOW)
    plan = week_plan.plan_of(store.read(), me(cfg), week_ahead._plan_for(store, cfg, NOW)[1]).id
    assert [r.id for r in week_ahead._requests(store.read(), plan)] == [reading]
    assert [r.id for r in week_goals._requests(store.read(), plan)] == [goals]
    assert week_plan._requests(store.read(), plan) == [] and person_look._looks(store.read()) == []
