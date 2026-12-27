from datetime import UTC, datetime

from engine.usage import budget_state


def test_budget_state_distinguishes_four_states():
    assert budget_state(0, 10, 0.8) == "normal"
    assert budget_state(8, 10, 0.8) == "approaching"
    assert budget_state(10, 10, 0.8) == "reached"
    assert budget_state(10.5, 10, 0.8) == "exceeded"


def test_spend_reset_times_roll_over_the_day_and_the_year(monkeypatch):
    """Each budget starts over at the person's own midnight, also at the end of a year."""
    from types import SimpleNamespace

    from engine import usage

    budgets = SimpleNamespace(per_day_usd=1.0, per_month_usd=10.0, warn_at=0.8)
    user = SimpleNamespace(timezone="America/New_York")
    cfg = SimpleNamespace(ai=SimpleNamespace(budgets=budgets), workspace=SimpleNamespace(user=user))
    for total in ("totals", "may_have_been_charged", "equivalent"):
        monkeypatch.setattr(usage.spending, total, lambda store, cfg, now: (0.0, 0.0))
    s = usage.spend(None, cfg, datetime(2026, 12, 31, 15, 0, tzinfo=UTC))
    assert datetime.fromisoformat(s.day_resets_at) == datetime(2027, 1, 1, 5, 0, tzinfo=UTC)
    assert datetime.fromisoformat(s.month_resets_at) == datetime(2027, 1, 1, 5, 0, tzinfo=UTC)
