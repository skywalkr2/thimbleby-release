"""Measuring an account on request (design 6.16, "What a model can do, measured").

"Measure" runs the golden cases, the plugins' own cases and the learning pairs on one account's models and adds the
runs to the capability matrix (`engine/ai/matrix.py`), the same work the check on a switch does. Spending is the
person's choice, so an estimate comes first (`estimate`), and only the cases and pairs whose material the account is
allowed to see are priced and run: its most private allowed data level decides (`engine.skills.within_level`).

A measuring spends the person's own money, so it counts like any other work. Each call it makes is admitted through the
same spending boundary as every other call (`engine/ai/spending.py`), with its estimate held while it runs, and is
recorded in the person's store as a run of the kind `TASK` with what it cost (`Meter`), which the daily and monthly
totals add up like every other run. The limits apply before it starts too (`limit_reached`: a limit already used up
refuses it; `Left`: an estimate above what is left today needs the person's go, as one above the amount to ask about
does) and before each case (`Meter.stops`). A case whose next call is refused is no result, the cases after it are not
made, what was measured is kept and the measuring is kept as failed, saying what stopped it.

A measuring that was asked for is kept on this computer, in the workspace's private folder: for each model, `waiting`,
`measuring` or `failed` with why, and the amount the person agreed to. Each finished case is kept as it finishes
(`engine/ai/check_journal.py`), so one the app's stop cut off goes on where it was, on its own only while the agreed
amount isn't used up; past that it asks again (`interrupted`). The person can stop one at any time (`stop`). A finished
one leaves nothing here; the matrix holds what it found. Nothing here is a setting.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from engine.ai import pricing, spending
from engine.ai.check_journal import Journal
from engine.ai.router import LEVELS
from engine.config import Config, load_config
from engine.shipped import evaluation_found
from engine.state_file import changing, write_whole
from engine.storage import Store, WriteContext
from engine.usage import spend

log = logging.getLogger(__name__)

STATE_FILE = "ai-measures.json"
WAITING, MEASURING, FAILED = "waiting", "measuring", "failed"
#: Why a measuring failed, as kept; the screen words them.
NO_ANSWER, UNFINISHED = "no-answer", "unfinished"
#: Stopped before the end because the day's or the month's spending limit was reached.
LIMIT_DAY, LIMIT_MONTH = "limit-day", "limit-month"
#: Stopped by the person; or cut off with what they agreed to used up (or never told), so it asks again.
STOPPED, ASKS_AGAIN = "stopped", "asks-again"
#: Stopped because the account's short name stands for another model than the one the person agreed to: it asks again.
MODEL_CHANGED = "model-changed"
#: What a measuring's runs are recorded as: the kind of work, and the tier, so every report of the runs names them.
TASK = TIER = "measurement"
_SYSTEM = WriteContext(actor="engine", trust="trusted", op="run.record")


class MeasureError(ValueError):
    """A measuring that can't be planned; the message says why in plain words."""


@dataclass(frozen=True)
class Plan:
    """What measuring an account would run."""

    account: str
    models: list[str]  # the short names of the models measured, each on its own
    level: str | None  # the most private data level the account may see, None when it may see none
    cases: int  # what one model's measuring runs: cases, the plugins' cases, pairs and scenarios
    skipped: int  # left out because their material is more private than the account may see
    runs: int  # how many times each runs
    usd: float | None  # about what all of it costs; None when a model's price isn't known
    found: bool = True  # whether the evaluation corpus is there at all (an app packaged without it has none)
    done: int = 0  # of all the runs, those an earlier test finished and kept: they are not made or priced again
    by_model: dict[str, float | None] = field(default_factory=dict)  # `usd`, model by model


def most_private(cfg: Config, account: str) -> str | None:
    """The most private data level an account is allowed to see; None when it is allowed none."""
    provider = cfg.ai.providers.get(account)
    levels = [level for level in (provider.allowed_data if provider else []) if level in LEVELS]
    return max(levels, key=LEVELS.index) if levels else None


def _everything(ws: Any) -> int:
    """How many cases, plugin cases, pairs and scenarios there are, whoever may see them."""
    from engine.ai import switch_check

    return sum(len(found) for found in switch_check._items(ws, None, quick=False))


def estimate(
    cfg: Config,
    ws: Any,
    account: str,
    model: str | None = None,
    env: Mapping[str, str] | None = None,
    ai_config: Path | None = None,
) -> Plan:
    """What measuring an account's models (or the one named, by its short name) would run and cost, priced as the
    switch check prices its cases. Raises MeasureError for an account or model that isn't there."""
    from engine.ai import switch_check

    provider = cfg.ai.providers.get(account)
    if provider is None:
        raise MeasureError(f"There is no account called {account}.")
    if model is not None and model not in provider.models:
        raise MeasureError(f"{model} isn't one of this account's models.")
    shorts = [model] if model is not None else list(provider.models)
    level = most_private(cfg, account)
    total = _everything(ws)
    runs = cfg.ai.evaluation.runs
    found = evaluation_found(switch_check._template())
    if level is None:
        return Plan(account, shorts, None, 0, total, runs, 0.0, found)
    usd: float | None = 0.0
    count = done = 0
    by_model: dict[str, float | None] = {}
    for short in shorts:
        ref = f"{account}/{short}"
        kept = journal(ws, cfg, ref)
        price, count = switch_check.estimate(
            cfg, ws, ref, env, ai_config=ai_config, most_private=level, **({"journal": kept} if kept.results else {})
        )
        done += len(kept.results)
        # Nothing to run costs nothing, whatever the account's price: an unknown price only matters for work that runs.
        by_model[short] = price if count else 0.0
        usd = None if by_model[short] is None or usd is None else usd + (by_model[short] or 0.0)
    return Plan(account, shorts, level, count, max(0, total - count), runs, usd, found, done, by_model)


def model_of(cfg: Config, ref: str) -> str:
    """The model an account's short name ("account/short name") stands for now, as "account/model id"."""
    account, _, short = ref.partition("/")
    provider = cfg.ai.providers.get(account)
    return f"{account}/{provider.models.get(short, short) if provider is not None else short}"


def journal(ws: Any, cfg: Config, ref: str, model: str | None = None) -> Journal:
    """What a model's test finished and spent so far ("account/short name"), for the model id it stands for now, or
    for `model`, the one a test was agreed to for."""
    return Journal(ws.private_dir, f"skills:{ref}", model or model_of(cfg, ref))


def cost_unknown(cfg: Config, ref: str, kept: Journal, agreed_usd: float | None) -> bool:
    """Whether what a check cost can't be said: a call of it had no known cost, or none is noted yet and the model had
    no known price when the person agreed. Never for an account that costs nothing by the call."""
    if pricing.is_flat(cfg, ref.partition("/")[0]):
        return False
    return kept.cost_unknown or (agreed_usd is None and not kept.spent_usd)


#: The four states of a skill check, as the screen tells them apart.
NO_RESOURCES, NONE_ELIGIBLE, ELIGIBLE, MEASURED = "no-resources", "none-eligible", "eligible", "measured"


def check_state(plan: Plan, measured: bool = False) -> str:
    """Which of the four states a skill check is in: the evaluation resources aren't there (`NO_RESOURCES`), they are
    but the account's permissions let it see no case (`NONE_ELIGIBLE`), cases are eligible and nothing is authorized
    yet (`ELIGIBLE`), or a measuring finished with its results (`MEASURED`). Reading the state makes no call."""
    if measured:
        return MEASURED
    if not plan.found:
        return NO_RESOURCES
    return ELIGIBLE if plan.cases else NONE_ELIGIBLE


def state_line(plan: Plan, cfg: Config | None = None, measured: bool = False) -> str:
    """The wording-sheet line for a check's state, with the case count and the cost estimate filled in."""
    from engine.sides import word

    state = check_state(plan, measured)
    if state == NONE_ELIGIBLE:
        key = "ai_skills.check_none_open" if plan.level == "open" else "ai_skills.check_none_allowed"
        if not plan.skipped:
            key = "ai_skills.check_none"
        return word(cfg, key)
    key = {
        NO_RESOURCES: "ai_skills.check_no_resources",
        ELIGIBLE: "ai_skills.check_eligible",
        MEASURED: "ai_skills.check_measured",
    }[state]
    if state == ELIGIBLE and plan.usd is None:
        # No price to give: a subscription draws on its plan's allowance; any other account's price isn't known.
        flat = cfg is not None and pricing.is_flat(cfg, plan.account)
        return word(cfg, f"{key}_{'plan' if flat else 'unpriced'}").format(cases=plan.cases)
    return word(cfg, key).format(cases=plan.cases, cost=f"${plan.usd or 0:.2f}")


@dataclass(frozen=True)
class Left:
    """What the person's spending limits leave, counted from every recorded run (a measuring's too)."""

    spent_today_usd: float
    today_usd: float  # what may still be spent today: the day's limit or the month's, whichever is nearer
    month_usd: float

    def passed_by(self, plan: Plan) -> bool:
        """Whether the plan's estimate is more than what is left today. An unknown price can't pass anything."""
        return plan.usd is not None and plan.usd > self.today_usd


def left(store: Store, cfg: Config, now: datetime | None = None) -> Left:
    """What is left of the day's and the month's limits, never below nothing."""
    s = spend(store, cfg, now)
    day, month = max(0.0, s.per_day_usd - s.today_usd), max(0.0, s.per_month_usd - s.month_usd)
    return Left(s.today_usd, min(day, month), month)


def limit_reached(store: Store, cfg: Config, now: datetime | None = None) -> str | None:
    """`LIMIT_MONTH` or `LIMIT_DAY` when that limit is already used up (as the router stops other work), else None."""
    s = spend(store, cfg, now)
    if s.month_usd >= s.per_month_usd:
        return LIMIT_MONTH
    if s.today_usd >= s.per_day_usd:
        return LIMIT_DAY
    return None


def held_by_limit(store: Any, cfg: Any, requests: list[Any], now: Any) -> tuple[str, Any] | None:
    """Which spending limit holds these waiting requests, and when it lifts, as `(period, moment)`; None when nothing is
    held by a limit (a request caught mid-attempt by the worker's retries doesn't lift a hold). Held means a limit is
    used up, or the least any waiting request is estimated to cost is more than the limits leave. The day's limit lifts
    at the next UTC midnight (the spending totals are counted by UTC day) and the month's at the start of the next UTC
    month."""
    if not requests:
        return None
    reached = limit_reached(store, cfg, now)
    if reached is None:
        low = [(r.data.get("range_usd") or [None])[0] for r in requests]
        if any(x is None for x in low):
            return None
        room = left(store, cfg, now)
        if min(low) <= room.today_usd + 1e-9:
            return None
        reached = LIMIT_MONTH if room.month_usd <= room.today_usd else LIMIT_DAY
    moment = now.astimezone(UTC)
    if reached == LIMIT_MONTH:
        first = moment.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        return "month", (first + timedelta(days=32)).replace(day=1)
    midnight = datetime(moment.year, moment.month, moment.day, tzinfo=UTC)
    return "day", midnight + timedelta(days=1)


def limit_words(cfg: Config, reason: str) -> str:
    """The sentence a used-up limit gets, the same as the router's for other work."""
    from engine.money import usd

    budgets = cfg.ai.budgets
    if reason == LIMIT_MONTH:
        return f"Paused: this month's AI budget ({usd(budgets.per_month_usd)}) is used up."
    return f"Paused until tomorrow: today's AI budget ({usd(budgets.per_day_usd)}) is used up."


def needs_go(cfg: Config, plan: Plan, room: Left | None = None) -> bool:
    """Whether the person's go is needed first: the estimate is above the amount they asked to be asked about, or
    there is none and they asked to be asked about those too, or (given `room`) it is more than the limits leave
    today."""
    budgets = cfg.ai.budgets
    if room is not None and room.passed_by(plan):
        return True
    if plan.usd is None:
        return pricing.go_needed(cfg, pricing.FLAT if pricing.is_flat(cfg, plan.account) else pricing.UNKNOWN)
    return plan.usd > budgets.confirm_above_usd


class Stopped(spending.BudgetReached):
    """The person stopped the check, or what they agreed to for it is used up: no further call of it is made."""


class Meter:
    """Counts what one check of a model spends in the person's own spending, and says when it must stop. The cases run
    on a scratch copy with a store of its own, so every call made there is admitted here first, against the person's
    limits and with its estimate held (`admit_call`), and recorded here with its cost when it ends (`settle_call`),
    as ordinary work is. Between two cases about what one case costs is held (`stops`).

    `journal` keeps what the check has spent across a restart. `stop_asked` says whether the person stopped it, and
    `ceiling` is the amount it may not pass, for a check that goes on after a restart: what the person agreed to.
    `settings` reads the person's settings as they are at that moment, so a limit changed while the check runs holds
    from its next call. `ref` ("account/short name") and `model` ("account/model id") are the choice checked and the
    model the person agreed to: once the name stands for another model, no further call is made."""

    def __init__(
        self,
        store: Store,
        cfg: Config,
        now: Callable[[], datetime] | None = None,
        per_case: float | None = None,
        *,
        journal: Any = None,
        stop_asked: Callable[[], bool] | None = None,
        ceiling: float | None = None,
        settings: Callable[[], Config | None] | None = None,
        ref: str | None = None,
        model: str | None = None,
    ) -> None:
        self.store, self.cfg = store, cfg
        self.settings, self.ref, self.model = settings, ref, model
        self.now = now or (lambda: datetime.now(UTC))
        self.reason: str | None = None  # what stopped it, once something has
        #: About what one case costs, held while it runs: the plan's figure, else the dearest case counted so far.
        self.per_case = per_case
        self.journal, self.stop_asked, self.ceiling = journal, stop_asked, ceiling
        self._dearest = 0.0
        self._hold: spending.Hold | None = None
        self._counted = 0.0  # of the case now running, what its calls already recorded here
        self._open: set[str] = set()  # calls noted in the journal whose real cost isn't known yet

    def _other_model(self) -> bool:
        """Whether the choice checked stands for another model now than the one agreed to."""
        return self.model is not None and self.ref is not None and model_of(self.cfg, self.ref) != self.model

    def _admit(self, amount: float | None, about: dict[str, Any] | None = None, flat: bool = False) -> spending.Hold:
        """Admit one call, or one case, keeping what stops it as `reason`."""
        if self.settings is not None:  # settings that can't be read right now leave the last ones that could
            self.cfg = self.settings() or self.cfg
        if self.reason is None:
            if self.stop_asked is not None and self.stop_asked():
                self.reason = STOPPED
            elif self._other_model():
                self.reason = MODEL_CHANGED
            elif self.ceiling is not None and not flat and self._spent() >= self.ceiling:
                self.reason = ASKS_AGAIN
        if self.reason is not None:
            raise Stopped("This check was stopped.")
        try:
            return spending.admit(self.store, self.cfg.ai.budgets, TASK, amount, self.now(), about=about, flat=flat)
        except spending.BudgetReached as err:
            self.reason = {"month": LIMIT_MONTH, "day": LIMIT_DAY}.get(err.period or "", UNFINISHED)
            raise

    def _spent(self) -> float:
        return self.journal.spent_usd if self.journal is not None else 0.0

    def stops(self) -> bool:
        """Whether the next case isn't made: the person stopped the check, a limit is used up, or about what one case
        costs doesn't fit in what is left. A case that may run holds that amount until its first call, which holds its
        own. Once something has stopped it, it stays stopped."""
        self.release()
        if self.reason is None:
            amount = self.per_case if self.per_case is not None else self._dearest
            with contextlib.suppress(spending.BudgetReached):
                self._hold = self._admit(amount)
        return self.reason is not None

    def admit_call(self, provider: str, model: str, amount: float | None, flat: bool) -> spending.Hold:
        """Admit one call of the case now running in the person's own spending. Raises `BudgetReached` when it may not
        be made."""
        with spending.settling():
            self.release()  # from here on the case holds what its call is estimated at
            hold = self._admit(amount, {"provider": provider, "model": model, "tier": TIER}, flat)
            if self.journal is not None and not flat:
                self.journal.cost(hold.ref, amount)
                self._open.add(hold.ref)
        return hold

    def settle_call(self, hold: spending.Hold, data: dict[str, Any]) -> None:
        """Record a call that ended, with what it cost. One that charged nothing leaves no run; one whose cost isn't
        known (a model with no known price) leaves a run with no cost, as ordinary work does."""
        cost = data.get("cost_usd")
        asked = data.get("outcome") != "error" or data.get("error_kind") in spending.MAY_HAVE_REACHED
        unknown = cost is None and asked and not data.get("no_work")
        self._know(hold.ref, None if unknown else cost or 0.0)
        if not cost and not unknown:
            spending.release(hold)
            return
        self._counted += cost or 0.0
        kept = {k: data.get(k) for k in ("provider", "model", "cost_usd", "cost_basis", "seconds", "outcome")}
        self._record(hold, {**kept, "error_kind": data.get("error_kind"), "no_work": bool(data.get("no_work"))})

    def _record(self, hold: spending.Hold | None, data: dict[str, Any]) -> None:
        about = {"request": None, "task": TASK, "tier": TIER, "started_at": self.now().isoformat()}
        spending.settle(self.store, hold, spending.flat_apart(self.cfg, {**about, **data}), _SYSTEM)

    def _know(self, call: str, cost: float | None) -> None:
        if call in self._open:
            self._open.discard(call)
            self.journal.cost(call, cost)

    def release(self) -> None:
        """Give back what the case now running holds: called when its first call is made, when it is counted, and when
        a check ends. A call that ended with nothing recorded charged nothing."""
        spending.release(self._hold)
        self._hold = None
        for call in list(self._open):
            self._know(call, 0.0)

    def count(self, result: Any) -> None:
        """Count one finished case: what it cost beyond what its calls recorded (all of it, for a case whose calls
        were not made through this meter) is recorded as a run on each account it called, its cost shared among them.
        A case that made no call, or whose cost isn't known, adds nothing."""
        rest, self._counted = (result.cost_usd or 0.0) - self._counted, 0.0
        self._dearest = max(self._dearest, result.cost_usd or 0.0)
        if not result.accounts or rest <= 1e-9:
            self.release()
            return
        with spending.settling():
            self.release()
            for ref in result.accounts:
                provider, _, model = ref.partition("/")
                share = len(result.accounts)
                data = {"provider": provider, "model": model, "cost_usd": rest / share, "outcome": "ok"}
                self._record(None, {**data, "seconds": result.seconds / share})
        if self.journal is not None:
            self.journal.cost(f"case:{result.case}:{result.run}", rest)


def takes(run: Callable[..., Any], name: str) -> bool:
    """Whether an evaluator takes the argument `name`."""
    import inspect

    try:
        return name in inspect.signature(run).parameters
    except (TypeError, ValueError):
        return False


def metered(
    run: Callable[..., Any],
    store: Store,
    cfg: Config,
    **how: Any,
) -> Callable[..., Any]:
    """`run` (an evaluator such as `switch_check.evaluate_on`) with a `Meter` passed in when it takes one, so what a
    check spends counts toward the person's limits like any run; an evaluator that takes none is called as it is.
    `how` is passed to the meter."""
    if not takes(run, "meter"):
        return run

    def with_meter(*args: Any, **kwargs: Any) -> Any:
        meter = Meter(store, cfg, **how)
        try:
            report = run(*args, meter=meter, **kwargs)
        finally:
            meter.release()
        if meter.reason is not None:
            # Something cut the check short: the report says so, a limit in the words other work gets at it.
            limited = meter.reason in (LIMIT_DAY, LIMIT_MONTH)
            report.stopped_by = limit_words(meter.cfg, meter.reason) if limited else meter.reason
        return report

    return with_meter


# ---- what is kept ----------------------------------------------------------------------------------------------------


def path_of(ws: Any) -> Path:
    """Where this workspace keeps the measurings that were asked for."""
    return ws.private_dir / STATE_FILE


def read(ws: Any) -> dict[str, dict[str, Any]]:
    """Every asked-for measuring by "account/short model name": `state` (waiting, measuring or failed), `why` for a
    failed one and `at`."""
    try:
        data = json.loads(path_of(ws).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return (
        {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, dict)} if isinstance(data, dict) else {}
    )


def _write(ws: Any, data: dict[str, dict[str, Any]]) -> None:
    write_whole(path_of(ws), json.dumps(data, sort_keys=True, indent=2) + "\n")


def _now() -> str:
    return datetime.now(UTC).isoformat()


def begin(
    ws: Any,
    refs: list[str],
    agreed: Mapping[str, float | None] | None = None,
    total: int = 0,
    cfg: Config | None = None,
) -> list[str]:
    """Ask for these models ("account/short name") to be measured, now that the person said go. One already waiting or
    measuring is left as it is; one that failed or was stopped is asked again and goes on where it was. `agreed` is
    the whole amount they agreed to for each, with what an earlier go already spent; None when no price is known.
    `total` is how many runs each makes in all. `cfg` is the settings the price was worked out with (the saved ones
    when not given): the model each name stands for there is the one agreed to.
    Returns the refs that were already waiting or measuring."""
    cfg = cfg or _settings(ws)
    with changing(path_of(ws)):
        data = read(ws)
        already = [ref for ref in refs if data.get(ref, {}).get("state") in (WAITING, MEASURING)]
        for ref in refs:
            if ref not in already:
                usd = (agreed or {}).get(ref)
                go = {"go": uuid.uuid4().hex, "agreed_usd": usd, "total": total}
                go["model"] = model_of(cfg, ref) if cfg is not None else None
                data[ref] = {"state": WAITING, "why": None, "at": _now(), **go}
        _write(ws, data)
    return already


def waiting(ws: Any) -> list[str]:
    """The models whose measuring is still to run."""
    return [ref for ref, entry in read(ws).items() if entry.get("state") == WAITING]


def asks_again(cfg: Config | None, ref: str, entry: Mapping[str, Any], spent: float) -> str | None:
    """Why a check that was cut off can't go on by itself and asks again, or None when it goes on: only on what the
    person agreed to. One whose name stands for another model by now asks again, whatever it costs. An account that
    costs nothing goes on; one that charges goes on while less than the agreed amount is spent. One left by an earlier
    version kept no agreed amount or model, and one with no known price has no amount, so they ask again."""
    if cfg is None or not {"agreed_usd", "model"} <= entry.keys():
        return ASKS_AGAIN
    if entry["model"] != model_of(cfg, ref):
        return MODEL_CHANGED
    if pricing.is_flat(cfg, ref.partition("/")[0]):
        return None
    return None if entry["agreed_usd"] is not None and spent < entry["agreed_usd"] else ASKS_AGAIN


def settings_now(ws: Any, env: Mapping[str, str] | None = None) -> Callable[[], Config | None]:
    """Reads the saved settings as they are at each call, for a check that goes on while the person changes them: they
    are loaded again only when a file changed, and None when they can't be read at that moment."""
    kept: dict[str, Any] = {}

    def now() -> Config | None:
        try:
            files = {str(p): p.read_bytes() for p in sorted(ws.config_dir.rglob("*.yaml"))}
        except OSError:
            return None
        if kept.get("files") != files:
            kept.update(cfg=_settings(ws, env), files=files)
        return kept["cfg"]

    return now


def interrupted(ws: Any, env: Mapping[str, str] | None = None) -> None:
    """Settle the measurings an earlier run of the app left. One that was running goes on where it was, while what the
    person agreed to isn't used up; past that it is put aside and asks again. One left by an earlier version of the
    app, whose go named no amount or model that was kept, asks again too, even when it hadn't started. Called when no
    thread is measuring."""
    with changing(path_of(ws)):
        data = read(ws)
        left_over = {
            ref: entry
            for ref, entry in data.items()
            if entry.get("state") == MEASURING
            or (entry.get("state") == WAITING and not {"agreed_usd", "model"} <= entry.keys())
        }
        if not left_over:  # a file written again with nothing new in it would read as a change to every screen
            return
        cfg = _settings(ws, env)
        for ref, entry in left_over.items():
            spent = journal(ws, cfg, ref).spent_usd if cfg is not None else 0.0
            why = asks_again(cfg, ref, entry, spent)
            if why is None:
                entry |= {"state": WAITING, "resumed": True}
            else:
                entry |= {"state": FAILED, "why": why, "at": _now()}
        _write(ws, data)


def stop(ws: Any, refs: list[str]) -> list[str]:
    """Stop these models' measurings at the person's word: none of them makes another call. What is finished is kept.
    Returns the ones that were waiting or running."""
    with changing(path_of(ws)):
        data = read(ws)
        found = [ref for ref in refs if data.get(ref, {}).get("state") in (WAITING, MEASURING)]
        for ref in found:
            data[ref] |= {"state": FAILED, "why": STOPPED, "detail": None, "at": _now()}
        if found:
            _write(ws, data)
    return found


def state_of(ws: Any, ref: str) -> dict[str, Any] | None:
    return read(ws).get(ref)


def _set(
    ws: Any, ref: str, state: str | None, why: str | None = None, detail: str | None = None, go: str | None = None
) -> bool:
    """Keep how a measuring stands. With `go`, only while the entry is still the one that go made and nobody stopped
    it: the person's Stop, and a later go, are never written over. Returns whether it was written."""
    with changing(path_of(ws)):
        data = read(ws)
        entry = data.get(ref)
        if go is not None and (entry is None or entry.get("go") != go or entry.get("state") == FAILED):
            return False
        if state is None:
            data.pop(ref, None)
        elif entry is not None:
            data[ref] = {**entry, "state": state, "why": why, "detail": detail, "at": _now()}
        _write(ws, data)
        return True


def _settings(ws: Any, env: Mapping[str, str] | None = None) -> Config | None:
    try:
        return load_config(ws.config_dir, env=dict(env) if env is not None else None)
    except Exception:  # the settings can't be read: what uses them masks with none, which still hides keys and paths
        return None


def _cause(ws: Any, store: Store, cfg: Config | None, err: BaseException) -> str:
    """A measuring's failure in a few words the person can read and send: the error's kind and its message, with
    secrets, addresses, paths and names masked (`engine.problems`), and nothing of the work itself."""
    from engine import problems

    text = problems.masker_for(ws, store, cfg)(f"{type(err).__name__}: {err}")
    return text if len(text) <= 200 else text[:199].rstrip() + "…"


def _per_case(cfg: Config, ws: Any, ref: str, env: Mapping[str, str]) -> float | None:
    """About what one case of a model's measuring costs, from its plan; None when it can't be priced."""
    account, _, model = ref.partition("/")
    try:
        plan = estimate(cfg, ws, account, model or None, env)
    except Exception:  # a plan that can't be made prices nothing: the cases then hold what the dearest one cost
        return None
    left_over = plan.cases * plan.runs - plan.done
    return plan.usd / left_over if plan.usd is not None and left_over > 0 else None


def run_waiting(
    ws: Any,
    env: Mapping[str, str] | None = None,
    evaluator: Callable[..., Any] | None = None,
    *,
    store: Store,
    now: Callable[[], datetime] | None = None,
) -> list[str]:
    """Run every measuring still waiting, one after another. Each adds its runs to the matrix and leaves nothing
    behind, and its cost is counted in the person's spending in `store` (`Meter`); one that wasn't answered at all,
    or that can't finish, is kept as failed with why, never as a result, and one a spending limit stopped is kept as
    failed too, with what it measured before that kept in the matrix. Returns the models that were run."""
    from engine.ai import switch_check

    env = os.environ if env is None else env
    run = evaluator or switch_check.evaluate_on
    done = []
    for ref in waiting(ws):
        entry = state_of(ws, ref) or {}
        go = entry.get("go")
        if not _set(ws, ref, MEASURING, go=go):
            continue  # stopped before it began
        try:
            cfg = load_config(ws.config_dir, env=dict(env))
            model = entry.get("model") or model_of(cfg, ref)
            kept = journal(ws, cfg, ref, model)
            agreed = entry.get("agreed_usd") if entry.get("resumed") else None
            meter = Meter(
                store,
                cfg,
                now,
                _per_case(cfg, ws, ref, env),
                journal=kept,
                stop_asked=lambda ref=ref, go=go: not _going(ws, ref, go),
                ceiling=agreed,
                settings=settings_now(ws, env),
                ref=ref,
                model=model,
            )
            how = {"journal": kept} if takes(run, "journal") else {}
            try:
                report = run(ref, cfg, ws, env, most_private(cfg, ref.partition("/")[0]), meter=meter, **how)
            finally:
                meter.release()
            made = sum(not r.not_run for r in report.results)
            if meter.reason is not None:
                _set(ws, ref, FAILED, meter.reason, go=go)
            elif switch_check.enough(report):
                if _set(ws, ref, None, go=go):
                    kept.clear()  # it finished: a later test of this model starts afresh
            else:
                _set(ws, ref, FAILED, UNFINISHED if made else NO_ANSWER, go=go)
        except Exception as err:  # a measuring that can't run is shown as one that didn't finish, never as a result
            from engine import problems

            log.exception("measuring %s could not finish", ref)
            settings = _settings(ws)
            if settings is not None:  # kept for the problem report the person can send
                problems.note(ws, store, settings, "measuring an account", err)
            _set(ws, ref, FAILED, UNFINISHED, _cause(ws, store, settings, err), go=go)
        done.append(ref)
    return done


def _going(ws: Any, ref: str, go: str | None) -> bool:
    """Whether a measuring that runs may make its next call: nobody stopped it, and no later go took its place."""
    entry = state_of(ws, ref)
    return entry is not None and entry.get("state") == MEASURING and entry.get("go") == go
