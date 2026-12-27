"""What each kind of work costs a day (design 7.9), read from the recorded calls alone: the calls of the last
`ai.models.use_days` days, by the tier they ran on and the kind of work they did, divided by the days there was any
work. A workspace a day old is divided by one day, never by the whole window, so a day's figure is what a day of use
costs. A call that did no work isn't counted; a call with no known price is counted apart (`unpriced`) and never as
free, so a day's figure is a floor when there are any."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from engine.local_day import day_of, zone_of


@dataclass
class Spent:
    """Calls, and what they cost together."""

    runs: int = 0
    unpriced: int = 0  # of those, calls whose cost isn't known
    usd: float = 0.0  # what the others cost

    def add(self, cost: float | None) -> None:
        self.runs += 1
        if cost is None:
            self.unpriced += 1
        else:
            self.usd += float(cost)

    def per_day(self, days: int) -> float | None:
        """The known cost per day; None when there were no calls."""
        return self.usd / days if self.runs and days else None


@dataclass
class TierCost(Spent):
    kinds: dict[str, Spent] = field(default_factory=dict)  # by the task kind the calls did


@dataclass(frozen=True)
class Costs:
    days: int  # the days on which any call was made, on the person's clock
    tiers: dict[str, TierCost]  # every core tier, then any other a call ran on


def _calls(view: Any, cfg: Any, now: datetime) -> Iterator[tuple[date, dict[str, Any]]]:
    """The window's calls that did work, each with its day where the person is."""
    start, here = (now - timedelta(days=cfg.ai.models.use_days)).astimezone(UTC), zone_of(cfg)
    for stored in view.since("run", "started_at", start.date().isoformat()):
        run = stored.data
        when = datetime.fromisoformat(str(run["started_at"]))
        when = when if when.tzinfo else when.replace(tzinfo=UTC)
        if not run.get("no_work") and when.astimezone(UTC) >= start:
            yield day_of(when, here), run


def days_with_work(view: Any, cfg: Any, now: datetime) -> int:
    """On how many days of the window any call was made; what a day's use or cost is worked out over."""
    return len({day for day, _ in _calls(view, cfg, now)})


def costs(view: Any, cfg: Any, now: datetime) -> Costs:
    """What the window's calls cost, by tier and by kind of work."""
    days: set[date] = set()
    tiers = {name: TierCost() for name in cfg.ai.tiers if "/" not in name}
    for day, run in _calls(view, cfg, now):
        days.add(day)
        tier = tiers.setdefault(run["tier"], TierCost())
        tier.add(run.get("cost_usd"))
        tier.kinds.setdefault(run["task"], Spent()).add(run.get("cost_usd"))
    return Costs(len(days), tiers)
