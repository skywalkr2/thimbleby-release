"""The day and the month spending is counted in are the person's own (design 6.16, "Spending snapshot"): the totals, the
limits, the moment a limit lifts and the account's own line all begin where the person's day does, whatever offset a run
was written with, and what was recorded before counts without being rewritten. No AI call is made."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from engine.ai import measure, spending
from engine.ai.account_state import account_states
from engine.storage import Store, WriteContext
from engine.usage import spend
from engine.workspace import init_workspace
from tests.conftest import DEMO_B

NEW_YORK = ZoneInfo("America/New_York")
#: Eight in the evening of one day, which is the next day in UTC, and the morning after.
EVENING = datetime(2026, 11, 17, 20, 0, tzinfo=NEW_YORK)
MORNING = datetime(2026, 11, 18, 9, 0, tzinfo=NEW_YORK)
CONTEXT = WriteContext(actor="engine", trust="trusted", op="test")


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    cfg.workspace.user.timezone = "America/New_York"
    cfg.ai.budgets.per_day_usd, cfg.ai.budgets.per_month_usd = 1.0, 10.0
    store = Store(ws.db_path, cfg=cfg)
    with store.transaction() as tx:  # the template's own history spends nothing here
        for run in tx.list("run"):
            tx.update("run", run.id, {"cost_usd": None, "equivalent_usd": None}, CONTEXT, read_version=run.version)
    yield SimpleNamespace(ws=ws, cfg=cfg, store=store, account=next(iter(cfg.ai.providers)))
    store.close()


def ran(env, at: datetime, usd: float, **more) -> None:
    data = {
        "task": "notes",
        "provider": env.account,
        "model": "m",
        "tier": "routine",
        "cost_usd": usd,
        "outcome": "ok",
        "started_at": at.isoformat(),
        **more,
    }
    with env.store.transaction() as tx:
        tx.create("run", data, CONTEXT)


def on_the_account(env, now: datetime) -> float:
    return account_states(env.ws, env.store, env.cfg, now)[env.account].spent_today_usd


@pytest.mark.parametrize("written_in", [UTC, NEW_YORK])
def test_an_evenings_spending_is_not_the_next_mornings(env, written_in):
    ran(env, EVENING.astimezone(written_in), 0.75)
    that_evening = spend(env.store, env.cfg, (EVENING + timedelta(minutes=5)).astimezone(UTC))
    assert (that_evening.today_usd, that_evening.month_usd) == (0.75, 0.75)
    ran(env, (MORNING - timedelta(minutes=20)).astimezone(written_in), 0.25)
    now = MORNING.astimezone(UTC)
    found = spend(env.store, env.cfg, now)
    assert (found.today_usd, found.month_usd) == (0.25, 1.0)
    assert on_the_account(env, now) == found.today_usd, "the account's line and the status menu say the same"


def test_what_one_of_my_days_costs_is_the_average_of_the_days_with_a_charge(env):
    """S-3112: nothing before three days, never today's unfinished one, and a day with no work isn't counted."""
    from engine.ai.spending import usual_day

    now = MORNING.astimezone(UTC)
    for days, usd in ((0, 9.0), (1, 0.25), (1, 0.25), (3, 1.0)):
        ran(env, MORNING - timedelta(days=days, hours=1), usd)
    ran(env, MORNING - timedelta(days=5), None, equivalent_usd=2.0)
    assert usual_day(env.store, env.cfg, now) is None
    ran(env, MORNING - timedelta(days=6), 1.5)
    ran(env, MORNING - timedelta(days=30), 8.0)
    assert usual_day(env.store, env.cfg, now) == (1.0, 3)


def test_the_limit_the_warning_and_the_time_it_ends_follow_the_same_day(env):
    ran(env, EVENING.astimezone(UTC), 1.0)
    evening = (EVENING + timedelta(hours=1)).astimezone(UTC)
    found = spend(env.store, env.cfg, evening)
    midnight = datetime(2026, 11, 18, 0, 0, tzinfo=NEW_YORK)
    assert found.day_state == "reached" and found.warn_today
    assert datetime.fromisoformat(found.day_resets_at) == midnight
    assert datetime.fromisoformat(found.month_resets_at) == datetime(2026, 12, 1, 0, 0, tzinfo=NEW_YORK)
    waiting = [SimpleNamespace(data={"range_usd": [0.01, 0.04]})]
    assert measure.held_by_limit(env.store, env.cfg, waiting, evening) == ("day", midnight)
    # A minute before the person's midnight the limit still stands; at midnight there is a day's room again.
    with pytest.raises(spending.BudgetReached) as refused:
        spending.check(env.store, env.cfg, "notes", (midnight - timedelta(minutes=1)).astimezone(UTC))
    assert refused.value.period == "day"
    spending.check(env.store, env.cfg, "notes", midnight.astimezone(UTC))
    assert measure.held_by_limit(env.store, env.cfg, waiting, midnight.astimezone(UTC)) is None


def test_a_month_begins_with_the_persons_first_day(env):
    ran(env, datetime(2026, 11, 30, 20, 0, tzinfo=NEW_YORK).astimezone(UTC), 0.5)  # the 1st in UTC, still November here
    last_evening = datetime(2026, 11, 30, 22, 0, tzinfo=NEW_YORK).astimezone(UTC)
    assert spend(env.store, env.cfg, last_evening).month_usd == 0.5
    assert spend(env.store, env.cfg, datetime(2026, 12, 1, 9, 0, tzinfo=NEW_YORK)).month_usd == 0.0
    # East of UTC the person's month begins while UTC is still in the last one.
    env.cfg.workspace.user.timezone = "Asia/Tokyo"
    tokyo = ZoneInfo("Asia/Tokyo")
    ran(env, datetime(2027, 1, 1, 8, 0, tzinfo=tokyo).astimezone(UTC), 0.25)
    assert spend(env.store, env.cfg, datetime(2027, 1, 1, 8, 30, tzinfo=tokyo).astimezone(UTC)).month_usd == 0.25


@pytest.mark.parametrize(
    ("day", "hours"),
    [(datetime(2026, 11, 1, 12, tzinfo=NEW_YORK), 25), (datetime(2027, 3, 14, 12, tzinfo=NEW_YORK), 23)],
)
def test_a_day_the_clocks_change_is_as_long_as_it_is(env, day, hours):
    period = spending.period(env.cfg, day.astimezone(UTC))
    assert period.next_day - period.day == timedelta(hours=hours)
    assert period.day.astimezone(NEW_YORK).hour == period.next_day.astimezone(NEW_YORK).hour == 0


def test_what_a_running_call_holds_counts_on_its_account_too(env):
    """The totals count what a call still running was admitted with, and so does the line of the account it is on."""
    now = MORNING.astimezone(UTC)
    ran(env, now, 0.25)
    hold = spending.admit(env.store, env.cfg, "notes", 0.5, now, about={"provider": env.account})
    try:
        assert spend(env.store, env.cfg, now).today_usd == pytest.approx(0.75)
        assert on_the_account(env, now) == pytest.approx(0.75)
    finally:
        spending.release(hold)


def test_a_call_that_runs_over_midnight_never_opens_more_than_the_limit_on_either_day(env):
    """A call begun before midnight counts on the day it began, while it runs and once it is recorded, so the new day's
    limit is the new day's own and the old day's is never passed."""
    midnight = datetime(2026, 11, 18, 0, 0, tzinfo=NEW_YORK)
    before, after = (midnight - timedelta(minutes=1)).astimezone(UTC), (midnight + timedelta(minutes=1)).astimezone(UTC)
    hold = spending.admit(env.store, env.cfg, "notes", 0.9, before)
    with pytest.raises(spending.BudgetReached):
        spending.admit(env.store, env.cfg, "notes", 0.2, before)
    run = {"task": "notes", "provider": env.account, "model": "m", "tier": "routine", "outcome": "ok", "cost_usd": 0.9}
    spending.settle(env.store, hold, {**run, "started_at": hold.at.isoformat()}, CONTEXT)
    assert spending.totals(env.store, env.cfg, before)[0] == pytest.approx(0.9)
    assert spending.totals(env.store, env.cfg, after)[0] == 0.0


def test_a_changed_time_zone_lets_the_work_a_limit_held_try_again(env):
    """The day a limit counts in moves with the time zone, so work held until the old day's end is tried again now."""
    from engine import worker

    held = {"task": "notes", "origin": "input", "state": "queued", "created_at": EVENING.isoformat()}
    cause = {"kind": "budget", "period": "day", "until": MORNING.isoformat()}
    with env.store.transaction() as tx:
        waiting = tx.create("request", {**held, "cause": cause}, CONTEXT).id
    assert worker.changes_spending_limits("workspace.user.timezone")
    assert not worker.changes_spending_limits("workspace.user.name")
    worker.release_budget_waits(env.store)
    assert env.store.read().get("request", waiting).data["cause"] is None
