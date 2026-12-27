"""Settings shows what each kind of work costs a day: the recorded cost of its calls in the days the settings name for
use (`ai.models.use_days`), per day there was any work, with how many calls had no price. Names come from the
fixtures."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from engine.ai import tier_costs
from engine.storage import Store, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B

NOW = datetime(2026, 10, 28, 12, 0, tzinfo=UTC)
_TEST = WriteContext(actor="engine", trust="trusted", op="test.tier-costs")


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={"storage.backups.automatic": False})
    store = Store(ws.db_path, cfg=cfg)
    yield ws, cfg, store
    store.close()


def run(store, tier: str, cost: float | None, *, days_ago: float = 1, **more) -> None:
    store.clock = lambda: NOW.isoformat()
    with store.transaction() as tx:
        tx.create(
            "run",
            {
                "task": "notes",
                "provider": "stub",
                "model": "default",
                "tier": tier,
                "outcome": "ok",
                "cost_usd": cost,
                "started_at": (NOW - timedelta(days=days_ago)).isoformat(),
                **more,
            },
            _TEST,
        )


def test_a_days_cost_is_worked_out_over_the_days_there_was_work_never_over_the_whole_window(env):
    """A workspace a day old: what it cost that day is what a day costs, not a seventh of it."""
    _, cfg, store = env
    assert cfg.ai.models.use_days > 2
    run(store, "routine", 0.7, days_ago=0.1)
    run(store, "deep", 3.5, days_ago=0.1)
    found = tier_costs.costs(store.read(), cfg, NOW)
    assert found.days == 1
    assert found.tiers["routine"].per_day(found.days) == pytest.approx(0.7)
    assert found.tiers["deep"].per_day(found.days) == pytest.approx(3.5)
    # A second day of work, with nothing on the stronger model that day: both share the same two days, so they add up.
    run(store, "routine", 0.7, days_ago=2)
    found = tier_costs.costs(store.read(), cfg, NOW)
    assert found.days == 2 and found.tiers["routine"].runs == 2
    assert found.tiers["routine"].per_day(found.days) == pytest.approx(0.7)
    assert found.tiers["deep"].per_day(found.days) == pytest.approx(1.75)


def test_a_day_is_the_persons_own_day(env):
    """Two calls on one evening where the person is, on either side of midnight in UTC, are one day's work."""
    _, cfg, store = env
    cfg.workspace.user.timezone = "America/New_York"
    midnight = NOW.replace(hour=0) - timedelta(days=1)
    for hours in (-1, 1):
        run(store, "routine", 0.5, days_ago=(NOW - midnight - timedelta(hours=hours)) / timedelta(days=1))
    assert tier_costs.costs(store.read(), cfg, NOW).days == 1


def test_calls_outside_the_days_and_calls_that_did_no_work_are_not_counted(env):
    _, cfg, store = env
    run(store, "routine", 9.0, days_ago=cfg.ai.models.use_days + 2)
    run(store, "routine", 9.0, no_work=True)
    found = tier_costs.costs(store.read(), cfg, NOW)
    assert found.days == 0
    assert found.tiers["routine"].runs == 0 and found.tiers["routine"].per_day(found.days) is None


def test_a_call_with_no_price_is_counted_apart_and_never_as_free(env):
    _, cfg, store = env
    run(store, "routine", 0.5)
    run(store, "routine", None)
    found = tier_costs.costs(store.read(), cfg, NOW)
    assert (found.tiers["routine"].runs, found.tiers["routine"].unpriced) == (2, 1)
    assert found.tiers["routine"].per_day(found.days) == pytest.approx(0.5)


def test_every_core_tier_is_listed_even_with_no_calls_and_no_call_on_another_is_left_out(env):
    _, cfg, store = env
    core = {name for name in cfg.ai.tiers if "/" not in name}
    assert set(tier_costs.costs(store.read(), cfg, NOW).tiers) == core
    run(store, "example/long", 0.2)
    found = tier_costs.costs(store.read(), cfg, NOW)
    assert set(found.tiers) == core | {"example/long"} and found.tiers["example/long"].usd == 0.2


def test_the_routing_view_gives_each_kind_of_work_its_cost_a_day_and_they_add_up_to_what_was_spent(tmp_path):
    from tests.test_setup import client, make

    ws, cfg, store = make(tmp_path)
    works = [("notes", "routine", 0.5), ("notes", "deep", 0.9), ("ask", "routine", 0.2), ("ask", "routine", None)]
    with store.transaction() as tx:
        for task, tier, cost in works:
            tx.create(
                "run",
                {
                    "task": task,
                    "provider": "stub",
                    "model": "default",
                    "tier": tier,
                    "outcome": "ok",
                    "cost_usd": cost,
                    "started_at": (datetime.now(UTC) - timedelta(minutes=1)).isoformat(),
                },
                _TEST,
            )
    c, api = client(ws, cfg, store)
    costs = c.get(f"{api}/ai/routing").json()["costs"]
    assert (costs["days"], costs["window_days"]) == (1, cfg.ai.models.use_days)
    tiers = {t["name"]: t for t in costs["tiers"]}
    assert [(k["name"], k["runs"], k["unpriced_runs"], k["cost_per_day_usd"]) for k in tiers["routine"]["kinds"]] == [
        ("notes", 1, 0, 0.5),
        ("ask", 2, 1, 0.2),
    ]
    assert tiers["deep"]["cost_per_day_usd"] == pytest.approx(0.9)
    assert sum(t["cost_per_day_usd"] or 0 for t in tiers.values()) == pytest.approx(1.6)
    assert all(k["label"] for t in tiers.values() for k in t["kinds"])
