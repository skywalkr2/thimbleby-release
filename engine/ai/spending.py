"""The one boundary every paid AI call passes (design 6.16, "Spending limits"): admitted against the daily, monthly
and per-kind limits before it starts, and recorded as a run with its cost when it ends.

The limits are ceilings. A call is admitted only when what was already spent, plus what the calls still running were
admitted with, plus its own estimate, stays within each limit; the estimate is then held until the call ends, when
its run is recorded and the amount is given back in one step, so the totals never miss it and never count it twice.
A call with no known price holds nothing, and starts only while each limit still has room.

What is held lives in this process: one ledger and one lock for every thread and every router, by workspace. A
total is counted in the person's own day and month (`period`): the recorded runs' costs (a real cost, an estimated one,
or the estimate of a call that may have been charged) plus what is held.

Every admitted call is also noted in the workspace's private folder until it ends, so a call the app's stop cut off
is not forgotten: at the next start it is recorded as a run that did no work and may have been charged, with its
estimate counted (`recover_interrupted`). Whether the service charged it can't be known from here; nothing claims it
was charged exactly once.
"""

from __future__ import annotations

import contextlib
import itertools
import json
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from engine.legacy_names import private_dir
from engine.local_day import day_of, zone_of
from engine.money import usd
from engine.state_file import write_whole

#: How a run's cost is known, when it is not the service's own figure or worked out from the tokens it reported.
#: `ESTIMATED`: the call was answered and gave no figure, so the cost is the estimate. `MAYBE_CHARGED`: the call may
#: have reached the service and no answer came back, so its estimate is counted until the service's own figures say.
ESTIMATED, MAYBE_CHARGED = "estimated", "maybe_charged"
#: The failures of a call that may have reached the service: it timed out, or the connection was lost after it was
#: made. A call that could not connect at all, or that the service refused, sent nothing that is charged.
MAY_HAVE_REACHED = frozenset({"timeout", "provider_down"})
#: The kind of work an account check's own model calls are recorded as.
ACCOUNT_CHECK = "account_check"
#: Where the calls running now are noted, in the workspace's private folder.
IN_FLIGHT_FILE = "ai-in-flight.json"
#: How a call the app's stop cut off is recorded.
INTERRUPTED = "interrupted"


class BudgetReached(Exception):
    """A spending limit stops new runs. The message says which and until when; `period` is "day" or "month" when
    one of the limits here refused it."""

    def __init__(self, message: str, period: str | None = None):
        super().__init__(message)
        self.period = period


class NotNoted(BudgetReached):
    """A call's durable note couldn't be written (the private folder is full, read-only or gone), so the call doesn't
    start. It is no failure of the account and no try: the work waits and is tried again by itself. It is a kind of
    `BudgetReached`, so every caller that holds work for a refused call holds this one too, with no call made."""

    def __init__(self, path: str):
        super().__init__(
            "No AI call started: the app couldn't write to its own folder to keep track of what the call might cost."
        )
        self.path = path


@dataclass
class Hold:
    """What one running call was admitted with."""

    key: str
    token: int
    kind: str | None
    usd: float
    at: datetime
    #: Its durable note's id, and which account, model, tier and request it was for (for the record of a cut-off call).
    ref: str = ""
    about: dict[str, Any] = field(default_factory=dict)
    #: What the same call holds in the person's own spending, when it is made in a practice workspace (a check of a
    #: model): it is given back with this one.
    outer: Hold | None = None


_LOCK = threading.RLock()
_HELD: dict[str, dict[int, Hold]] = {}
_TOKENS = itertools.count(1)


def _key(store: Any) -> str:
    return str(store.path)


def _in_flight(key: str) -> Path:
    return private_dir(Path(key).parent) / IN_FLIGHT_FILE


def _noted(key: str) -> dict[str, Any]:
    try:
        found = json.loads(_in_flight(key).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _note(hold: Hold, gone: bool = False) -> bool:
    """Note a running call in the private folder, or (`gone`) take its note away. Called under the lock. Returns
    whether the note was written: a call whose note can't be written never starts (`admit`). A note that can't be
    taken away stays, and the next start finds the call's run by its id and records nothing more, or records it as
    maybe charged."""
    notes = _noted(hold.key)
    if gone:
        if notes.pop(hold.ref, None) is None:
            return True
    else:
        notes[hold.ref] = {"kind": hold.kind, "usd": hold.usd, "at": hold.at.isoformat(), **hold.about}
    try:
        write_whole(_in_flight(hold.key), json.dumps(notes, sort_keys=True))
    except OSError:
        return False
    return True


def _recorded_calls(store: Any, notes: dict[str, Any]) -> set[str]:
    """Of the noted calls, those a committed run already carries (settled, or recovered before a stop cut the recovery
    short), read from the runs since the oldest note began: never the whole history."""
    if not notes:
        return set()
    starts = [datetime.fromisoformat(str(n["at"])) for n in notes.values() if n.get("at")]
    # A day before the oldest note's UTC day, so a time written with an offset is never missed at the edge.
    oldest = (min(starts).astimezone(UTC) - timedelta(days=1)).date().isoformat() if starts else "0000-01-01"
    return {r.data.get("call") for r in store.read().since("run", "started_at", oldest) if r.data.get("call") in notes}


def recover_interrupted(store: Any, context: Any) -> list[str]:
    """At start: record each call the last stop cut off (still noted, with nothing running now) as a run that did no
    work and may have been charged, its estimate counted toward the limits until the service's own figures say. It is
    not counted against the account, and no try is taken from its request. Returns the runs' ids."""
    key = _key(store)
    with _LOCK:
        if _HELD.get(key):
            return []  # calls are running in this process: what is noted is theirs
        notes = _noted(key)
        made = []
        recorded_calls = _recorded_calls(store, notes)
        for ref, note in notes.items():
            if ref in recorded_calls:
                continue  # its run was committed before the stop took its note away: it is not counted again
            data = {
                "call": ref,
                "request": note.get("request"),
                "task": note.get("kind") or "unknown",
                "provider": note.get("provider") or "unknown",
                "model": note.get("model") or "unknown",
                "tier": note.get("tier") or "unknown",
                "settings": note.get("settings"),
                "outcome": "error",
                "error_kind": INTERRUPTED,
                "no_work": True,
                "cost_usd": note.get("usd") or None,
                "cost_basis": MAYBE_CHARGED,
                "error_detail": "The app stopped while this call was running; it may have reached the service.",
                "started_at": note.get("at"),
            }
            with store.transaction() as tx:
                made.append(tx.create("run", data, context).id)
        if notes:
            with contextlib.suppress(OSError):
                _in_flight(key).unlink()
    return made


def held(store: Any) -> list[Hold]:
    """What the calls still running on this workspace were admitted with."""
    with _LOCK:
        return list(_HELD.get(_key(store), {}).values())


@dataclass(frozen=True)
class Period:
    """The person's day and month a moment falls in, each from its first moment up to the next one's, as UTC times."""

    day: datetime
    next_day: datetime
    month: datetime
    next_month: datetime


def period(cfg: Any, now: datetime) -> Period:
    """When the day and the month of `now` begin and end where the person is (`workspace.user.timezone`). The one
    place that says so: the totals, the limits, the warning, the time a limit ends and an account's own line all read
    it. A day the clocks change is as long as it really is."""
    here = zone_of(cfg)
    today = day_of(now, here)
    first = today.replace(day=1)

    def begins(day: date) -> datetime:
        return datetime.combine(day, time.min, here).astimezone(UTC)

    return Period(
        begins(today),
        begins(today + timedelta(days=1)),
        begins(first),
        begins((first + timedelta(days=32)).replace(day=1)),
    )


def _at(stamp: str) -> datetime:
    at = datetime.fromisoformat(stamp)
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def _this_month(store: Any, span: Period) -> list[Any]:
    """The runs that started in this month, and a day either side of its first: only those can count, so the totals
    never read the whole history. Each caller checks the exact moment."""
    return store.read().shared_since("run", "started_at", (span.month - timedelta(days=1)).date().isoformat())


def _add_up(store: Any, cfg: Any, now: datetime, value: Callable[[dict[str, Any]], float]) -> tuple[float, float]:
    """What `value` gives for the recorded runs, added up for the person's today and this month."""
    span = period(cfg, now)
    day = month = 0.0
    for run in _this_month(store, span):
        amount = value(run.data)
        if not amount:
            continue
        at = _at(run.data["started_at"])
        if span.month <= at < span.next_month:
            month += amount
            if span.day <= at < span.next_day:
                day += amount
    return day, month


def recorded(store: Any, cfg: Any, now: datetime, kind: str | None = None) -> tuple[float, float]:
    """USD the recorded runs cost in the person's today and this month, for one kind of work when `kind` is given."""
    return _add_up(
        store, cfg, now, lambda run: (run.get("cost_usd") or 0.0) if kind is None or run.get("task") == kind else 0.0
    )


#: How far back the person's own days are looked at for what one costs, and the fewest of them that say anything.
_DAYS_BACK, _FEWEST_DAYS = 14, 3


def usual_day(store: Any, cfg: Any, now: datetime) -> tuple[float, int] | None:
    """What the assistant's work cost on one of the person's days, all kinds of work together: the average in USD over
    their days of the last two weeks on which something was charged, and how many those were. Today isn't over, so it
    isn't one of them. None before three such days."""
    here = zone_of(cfg)
    today = day_of(now, here)
    since = today - timedelta(days=_DAYS_BACK)
    days: dict[date, float] = {}
    for run in store.read().shared_since("run", "started_at", (since - timedelta(days=1)).isoformat()):
        amount = run.data.get("cost_usd") or 0.0
        day = day_of(_at(run.data["started_at"]), here)
        if amount and since <= day < today:
            days[day] = days.get(day, 0.0) + amount
    return (sum(days.values()) / len(days), len(days)) if len(days) >= _FEWEST_DAYS else None


def flat_apart(cfg: Any, data: dict[str, Any]) -> dict[str, Any]:
    """A run's record with money charged and the estimated equivalent kept apart. On a flat-plan account (a
    subscription, or a model on this computer) the figure a call is worked out at is what it would have cost on a
    pay-per-use key, so it moves to `equivalent_usd` and `cost_usd` stays empty: only money actually charged counts
    toward a spending limit.
    Any other account's record is returned unchanged."""
    from engine.ai.pricing import is_flat

    if data.get("cost_usd") is None or not is_flat(cfg, data.get("provider") or ""):
        return data
    return {**data, "cost_usd": None, "cost_basis": None, "equivalent_usd": data["cost_usd"]}


def equivalent(store: Any, cfg: Any, now: datetime) -> tuple[float, float]:
    """The estimated equivalent USD of the runs on flat-plan accounts in the person's today and this month. Shown,
    labelled as an estimate; never part of `totals`."""
    return _add_up(store, cfg, now, lambda run: run.get("equivalent_usd") or 0.0)


def may_have_been_charged(store: Any, cfg: Any, now: datetime) -> tuple[float, float]:
    """Of the recorded costs, how much today and this month is the estimate of a call that got no answer."""
    return _add_up(
        store, cfg, now, lambda run: (run.get("cost_usd") or 0.0) if run.get("cost_basis") == MAYBE_CHARGED else 0.0
    )


def totals(store: Any, cfg: Any, now: datetime, kind: str | None = None) -> tuple[float, float]:
    """USD spent in the person's today and this month: the recorded runs plus what the running calls hold."""
    with _LOCK:
        span = period(cfg, now)
        day, month = recorded(store, cfg, now, kind)
        for hold in _HELD.get(_key(store), {}).values():
            if (kind is None or hold.kind == kind) and span.month <= hold.at < span.next_month:
                month += hold.usd
                if span.day <= hold.at < span.next_day:
                    day += hold.usd
    return day, month


def today_by_account(store: Any, cfg: Any, now: datetime) -> dict[str, tuple[float, float]]:
    """Of the person's today, what each account cost and its flat-plan equivalent, counted as `totals` counts: the
    recorded runs, plus what the running calls that name their account hold."""
    with _LOCK:
        span = period(cfg, now)
        found: dict[str, tuple[float, float]] = {}

        def add(account: str, cost: float, equal: float) -> None:
            before = found.get(account, (0.0, 0.0))
            found[account] = (before[0] + cost, before[1] + equal)

        for stored in _this_month(store, span):
            run = stored.data
            if span.day <= _at(run["started_at"]) < span.next_day:
                add(run["provider"], run.get("cost_usd") or 0.0, run.get("equivalent_usd") or 0.0)
        for hold in _HELD.get(_key(store), {}).values():
            if hold.about.get("provider") and span.day <= hold.at < span.next_day:
                add(hold.about["provider"], hold.usd, 0.0)
    return found


def _over(total: float, amount: float, limit: float) -> bool:
    """Whether a call estimated at `amount` can't start with `total` already counted: the limit is used up, or the
    call would take the total past it."""
    return total >= limit or total + amount > limit + 1e-9


def _refuse(budgets: Any, kind: str | None, amount: float, day: float, month: float, by_kind: bool) -> None:
    limits = budgets.per_task.get(kind) if by_kind else budgets
    scope = " for this kind of work" if by_kind else ""
    name = "budget for this kind of work" if by_kind else "AI budget"
    for total, limit, when, wait, period in (
        (month, limits.per_month_usd, "this month's", "Paused", "month"),
        (day, limits.per_day_usd, "today's", "Paused until tomorrow", "day"),
    ):
        if limit is None or not _over(total, amount, limit):
            continue
        if total >= limit:
            raise BudgetReached(f"{wait}: {when} {name} ({usd(limit)}) is used up.", period)
        raise BudgetReached(
            f"{wait}: this run is estimated at {usd(amount)}, more than what is left of {when} budget{scope} "
            f"({usd(max(0.0, limit - total))} of {usd(limit)}).",
            period,
        )


def check(store: Any, cfg: Any, kind: str | None, now: datetime, amount: float = 0.0) -> None:
    """Raise `BudgetReached` when a call of `kind` estimated at `amount` can't start now, by the limits of the settings
    (`cfg`) and the person's own day and month. Nothing is held."""
    budgets = cfg.ai.budgets
    with _LOCK:
        if kind and budgets.per_task.get(kind) is not None:
            _refuse(budgets, kind, amount, *totals(store, cfg, now, kind), by_kind=True)
        _refuse(budgets, kind, amount, *totals(store, cfg, now), by_kind=False)


def admit(
    store: Any,
    cfg: Any,
    kind: str | None,
    amount: float | None,
    now: datetime,
    about: dict[str, Any] | None = None,
    flat: bool = False,
) -> Hold:
    """Admit one call and hold its estimate (`amount`; None when its price isn't known, which holds nothing). Raises
    `BudgetReached` when it doesn't fit. Every admitted call ends in `release`, or `settle` with its run. `about`
    names its account (`provider`), `model`, `tier` and `request`, kept with its durable note. `flat`: the call is
    on a flat plan and charges nothing, so no limit stops it; it is still noted until it ends."""
    amount = max(0.0, amount or 0.0)
    with _LOCK:
        if not flat:
            check(store, cfg, kind, now, amount)
        hold = Hold(_key(store), next(_TOKENS), kind, amount, now, uuid.uuid4().hex, dict(about or {}))
        if not _note(hold):
            # A call the app can't keep a durable note of could be charged and then forgotten by a stop: it never
            # starts, and nothing is held for it.
            raise NotNoted(str(_in_flight(hold.key)))
        _HELD.setdefault(hold.key, {})[hold.token] = hold
    return hold


def settling() -> Any:
    """The boundary's lock, for a caller that records several runs and gives back one hold in one step."""
    return _LOCK


def release(hold: Hold | None) -> None:
    """Give back what a call held. Giving back twice changes nothing."""
    if hold is None:
        return
    with _LOCK:
        release(hold.outer)
        calls = _HELD.get(hold.key)
        if calls is not None:
            calls.pop(hold.token, None)
            if not calls:
                _HELD.pop(hold.key, None)
        if hold.ref:
            _note(hold, gone=True)


def reduce(hold: Hold | None, part: float) -> None:
    """Give back part of a hold that covers several calls, for one of them that ended with nothing to record."""
    if hold is not None:
        with _LOCK:
            hold.usd = max(0.0, hold.usd - part)


def settle(store: Any, hold: Hold | None, data: dict[str, Any], context: Any, *, part: float | None = None) -> str:
    """Record a call's run and give back what it held, in one step, so no total sees both or neither. With `part`,
    only that much of the hold is given back and the rest stays held (a hold that covers several calls). Returns the
    run's id."""
    with _LOCK:
        if hold is not None and hold.ref:
            data = {**data, "call": hold.ref}  # so a call recorded here is never recorded again from its note
        with store.transaction() as tx:
            run_id = tx.create("run", data, context).id
        if hold is not None and part is not None:
            hold.usd = max(0.0, hold.usd - part)
        else:
            release(hold)
    return run_id
