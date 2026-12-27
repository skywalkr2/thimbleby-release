"""A flat plan's usage is an estimate, never spending (design 6.16, S-1116): the figure a call is worked out at on a
subscription is kept apart from money charged, shown as an estimate, and never counted toward a spending limit."""

from datetime import timedelta

import httpx
import pytest

from engine import usage
from engine.ai import spending
from engine.ai.account_state import account_states
from engine.ai.task import AiTask
from engine.workspace import init_workspace
from tests.conftest import DEMO_B
from tests.test_ai import KEYS, NOW, NoCatalog, cfg, ok_body, router_with, store  # noqa: F401
from tests.test_spending_boundary import limits

TASK = AiTask("notes", "Do it.", "Reference.", "Input.", {}, expected_output=1000)


def answer(request):
    return httpx.Response(200, json=ok_body())


def flat(cfg):  # noqa: F811
    cfg.ai.providers["main"].flat_rate = True
    return cfg


def test_a_run_on_a_flat_plan_keeps_its_figure_as_an_estimate_and_counts_no_money(cfg, store):  # noqa: F811
    router, _ = router_with(flat(cfg), store, {"main": answer})
    router.call(TASK, request_id="REQ-1")
    run = store.read().list("run")[0].data
    assert run["cost_usd"] is None and run["equivalent_usd"] > 0
    assert spending.totals(store, cfg, NOW) == (0.0, 0.0)
    assert spending.equivalent(store, cfg, NOW)[0] == pytest.approx(run["equivalent_usd"])


def test_a_key_account_still_counts_what_it_costs(cfg, store):  # noqa: F811
    router, _ = router_with(cfg, store, {"main": answer})
    router.call(TASK, request_id="REQ-1")
    run = store.read().list("run")[0].data
    assert run["cost_usd"] > 0 and run.get("equivalent_usd") is None
    assert spending.totals(store, cfg, NOW)[0] == pytest.approx(run["cost_usd"])


def test_a_flat_plans_estimate_never_reaches_a_spending_limit(cfg, store):  # noqa: F811
    cfg = limits(flat(cfg))
    cfg.ai.budgets.per_day_usd = 0.002
    router, _ = router_with(cfg, store, {"main": answer})
    for n in range(3):  # each would have cost more than the whole day's limit on a key
        router.call(TASK, request_id=f"REQ-{n}")
    assert usage.spend(store, cfg, NOW).day_state == "normal"
    assert usage.spend(store, cfg, NOW).equivalent_today_usd > 0.002


def test_the_status_figures_and_the_account_row_separate_the_estimate_from_spending(cfg, store, tmp_path):  # noqa: F811
    router, _ = router_with(flat(cfg), store, {"main": answer})
    router.call(TASK, request_id="REQ-1")
    seen = usage.spend(store, cfg, NOW)
    assert seen.today_usd == seen.month_usd == 0.0 and seen.equivalent_today_usd > 0 and seen.equivalent_month_usd > 0
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    state = account_states(ws, store, cfg, NOW + timedelta(minutes=1))["main"]
    assert state.spent_today_usd == 0.0 and state.equivalent_today_usd > 0
