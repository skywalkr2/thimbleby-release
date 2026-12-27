"""A spending limit stops further charges, not work a subscription already pays for (design 6.16, S-1134).
Owner, 2026-12-14: "Stop only further charges (Recommended)". After a limit is used up, work on a flat-rate account
(the person's own answer, S-1124) is admitted; a paid account, and a paid fallback after a flat one, are refused."""

import httpx
import pytest

from engine.ai import spending
from engine.ai.router import BudgetReached
from engine.ai.task import AiError
from tests.test_ai import NOW, cfg, router_with, store  # noqa: F401
from tests.test_spending_boundary import LIMIT, answer, limits, runs, spend, task


def setup(cfg, store, *, main_flat, backup_flat=False, line=("main",)):  # noqa: F811
    cfg = limits(cfg)
    cfg.ai.providers["main"].flat_rate = main_flat
    cfg.ai.providers["backup"].flat_rate = backup_flat
    cfg.ai.tiers["routine"].fallback = [f"{name}/small" for name in line[1:]]
    spend(store, LIMIT)  # the day's limit is used up by a paid run
    return cfg


def test_after_the_limit_a_flat_account_is_admitted_and_counts_no_money(cfg, store):  # noqa: F811
    router, seen = router_with(setup(cfg, store, main_flat=True), store, {"main": answer})
    router.call(task(0.08), request_id="REQ-1")  # the review's probe: paid spent the day, then flat rate
    assert len(seen) == 1 and len(runs(store)) == 2
    assert spending.totals(store, cfg, NOW)[0] == pytest.approx(LIMIT), "a flat run adds no spending"
    assert spending.held(store) == []


def test_after_the_limit_a_paid_account_is_still_refused_and_nothing_is_sent(cfg, store):  # noqa: F811
    router, seen = router_with(setup(cfg, store, main_flat=False), store, {"main": answer})
    with pytest.raises(BudgetReached, match="today"):
        router.call(task(0.08), request_id="REQ-1")
    assert seen == [] and len(runs(store)) == 1


def test_after_the_limit_a_paid_account_ahead_of_a_flat_one_is_skipped_not_called(cfg, store):  # noqa: F811
    cfg = setup(cfg, store, main_flat=False, backup_flat=True, line=("main", "backup"))
    router, seen = router_with(cfg, store, {"main": answer, "backup": answer})
    router.call(task(0.08), request_id="REQ-1")
    assert [host for host, _ in seen] == ["backup.example.net"], "the paid account is never called"


def test_after_the_limit_a_paid_fallback_behind_a_flat_account_is_refused(cfg, store):  # noqa: F811
    cfg = setup(cfg, store, main_flat=True, backup_flat=False, line=("main", "backup"))

    def limited(request):
        return httpx.Response(429, json={"error": {"message": "slow down", "code": "rate_limit"}})

    router, seen = router_with(cfg, store, {"main": limited, "backup": answer})
    with pytest.raises(AiError) as stopped:
        router.call(task(0.08), request_id="REQ-1")
    assert stopped.value.kind == "rate_limited", "the flat account's own answer is what the person is told"
    assert [host for host, _ in seen] == ["primary.example.net"], "the paid fallback is never called"
    assert spending.held(store) == []
