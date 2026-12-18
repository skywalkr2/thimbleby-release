"""Choosing an AI account and model for a task, calling it with fallbacks, and recording every call as a Run."""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from engine.ai import pricing, spending
from engine.ai.account_state import operational_fingerprint
from engine.ai.adapters import Adapter, make_adapter
from engine.ai.borrow import Borrowed, borrowed_path, chain
from engine.ai.calibration import Calibration, estimate_tokens, learn_from_run, lookup, scaled
from engine.ai.catalog import Catalogs
from engine.ai.checked import folder_of
from engine.ai.pauses import NO_RESET, Pauses, pauses_path, unsafe_reason, unsafe_text, waiting_text
from engine.ai.spending import BudgetReached, Hold
from engine.ai.task import (
    AiError,
    AiResult,
    AiTask,
    CountNotOffered,
    ModelInfo,
    packet_tokens_by_part,
    work_in_words,
)
from engine.config import Config
from engine.legacy_names import private_dir
from engine.made_up import made_up_hidden
from engine.secrets import SecretError, resolve_secret
from engine.storage import Store, WriteContext

FALLBACK_ON = {
    "rate_limited",
    "quota",
    "auth",
    "unsupported",
    "no_allowed_model",
    "no_key",
    "provider_down",
    "timeout",
    "offline",
    "no_work",
}
LEVELS = ("open", "internal", "restricted")
_SYSTEM = WriteContext(actor="engine", trust="trusted", op="run.record")


@dataclass(frozen=True)
class Independence:
    """What a check must be independent of: the accounts that wrote the work, and whether the person accepts one of
    them (as a fresh run) when no other account can take it."""

    avoid: frozenset[str]
    same_account: bool = False


@dataclass(frozen=True)
class RunPrice:
    """What one run of a task costs on the account it would use: `full` with every input token at the full price, and
    `warm` when the account's cache already holds the packet's stable part (instructions and stable text), which it
    charges at the cached price. `warm` equals `full` when the account lists no cached price. `seen` is the share of the
    account's recorded runs that were served from its cache (0 with no history): the ceiling counts that share of the
    runs after the first at the warm price, so an account whose cache is in use is not priced as if it never were."""

    full: float
    warm: float
    seen: float = 0.0

    def runs(self, count: float) -> tuple[float, float]:
        """What `count` runs of this task cost, as (likely, at most): the first at the full price and the rest warm,
        and every run at the full price less what the recorded runs show the cache saves (`seen`). A count that is an
        expected number (a share of the messages) may have a fraction; less than one run costs its share of one."""
        if count <= 0:
            return 0.0, 0.0
        likely = count * self.full if count <= 1 else self.full + (count - 1) * self.warm
        if count <= 1 or self.seen <= 0:
            return likely, count * self.full
        return likely, self.full + (count - 1) * (self.full - self.seen * (self.full - self.warm))


@dataclass(frozen=True)
class Choice:
    tier: str
    provider: str
    model_key: str
    model_id: str
    effort: str | None = None  # the tier's effort, for the tier's own accounts; the adapter applies it only if told how
    thinking: str = "default"  # the tier's wish about thinking, for the tier's own accounts; "off" only where accepted


#: What the person reads when a kind of work has no AI account to run on.
_NO_ACCOUNT = "There is no AI account for {work}"


class NoProvider(Exception):
    """No configured account can do this task. The message says why in plain words. When the only thing in the way is
    the material's data level, `level` is that level and `blocked` the accounts ("provider/model") that would take the
    work if allowed to see it, in the order the tier tries them. `no_account` is set when the kind of work has no
    account at all. `none_fits` is set when accounts exist but each is refused for a reason other than the data level
    or a sign-in, so the stopped items with the same reasons are one line."""

    def __init__(
        self,
        message: str,
        *,
        level: str | None = None,
        blocked: tuple[str, ...] = (),
        no_account: bool = False,
        none_fits: bool = False,
    ):
        super().__init__(message)
        self.level = level
        self.blocked = blocked
        self.no_account = no_account
        self.none_fits = none_fits


class IdentityHeld(NoProvider):
    """The only thing in the way is which sign-in a command-line agent runs as: `account` is the agent account, `why`
    is `changed` (it now runs as a different sign-in than the one recorded, and waits for the person's answer on Today)
    or `level` (its sign-in isn't set for the level of the material, `level`). The work waits for the person, as for a
    level no account may see; the message says why in plain words."""

    def __init__(self, message: str, *, account: str, why: str, level: str):
        super().__init__(message, level=level)
        self.account = account
        self.why = why


class CannotTranscribe(NoProvider):
    """No account that may take the work is listed as turning speech into text. The message says so in plain words."""


class CannotReadImages(NoProvider):
    """No account that may take the work is listed as reading pictures. The message says so in plain words."""


#: What the person reads when no account can turn a voice note into text.
CANNOT_TRANSCRIBE = (
    "This account can't transcribe: none of your AI accounts lists a model that turns speech into text. Type or paste "
    "what the voice note says, or list such a model under the account's settings."
)
CANNOT_READ_IMAGES = (
    "None of your AI accounts lists a model that reads pictures, so the picture is kept in your files. To have "
    "pictures read, list such a model in an account's settings."
)


class AccountPaused(NoProvider):
    """Every account that could take the work is paused until a usage limit resets. `account` is the one that resets
    first and `until` when; `tier` is the tier whose work waits; the message is what the work waits on, in plain
    words."""

    def __init__(self, account: str, until: datetime, message: str, tier: str = ""):
        super().__init__(message)
        self.account = account
        self.until = until
        self.tier = tier


class NetworkOffline(AiError):
    """Every account that could take the work, and wasn't paused, could not be reached because no connection could be
    made at all. The work waits for the network; it is not a failure of any account."""

    def __init__(self, detail: str = ""):
        super().__init__("offline", detail)


__all__ = ["BudgetReached"]


@dataclass
class _Held:
    """What the call now running on one account holds of the spending limits, until its run is recorded."""

    hold: Hold | None = None


def choices(
    cfg: Config,
    task_kind: str,
    data_level: str,
    *,
    tier: str | None = None,
    use: str | None = None,
    content: frozenset[str] = frozenset(),
    independent: Independence | None = None,
    unchecked: Collection[tuple[str, str]] = (),
    identity_held: Mapping[str, str] | None = None,
) -> list[Choice]:
    """The main choice for the task's tier, then its fallbacks, keeping only accounts allowed to see this data. `use`
    (a "provider/model" the person picked for this request) replaces the tier's list. For a check, accounts that wrote
    the work are left out, or put last when the person accepts the same account; the person's own pick stands.
    `unchecked` holds the (tier, "provider/model") pairs of backup accounts that can't stand in yet: a backup named
    there is never chosen. `identity_held` maps the agent accounts whose sign-in changed, and waits for the person's
    answer, to the sign-in found now: such an account takes open material only meanwhile. An account whose
    `identity_level` leaves out the material's level is never chosen for it either; when that is all that is in the
    way, the stop is `IdentityHeld`."""
    task = cfg.ai.tasks.get(task_kind)
    tier_name = tier or (task.tier if task else "routine")
    tier_cfg = cfg.ai.tiers.get(tier_name)
    if use is None and tier_cfg is None:
        raise NoProvider(_NO_ACCOUNT.format(work=work_in_words(tier_name)), no_account=True)
    if use is None and not tier_cfg.use:
        raise NoProvider(_NO_ACCOUNT.format(work=work_in_words(tier_name)), no_account=True)
    picked: list[Choice] = []
    refused: list[str] = []
    stand_ins: list[str] = []
    blocked: list[str] = []
    waiting_on_identity: list[IdentityHeld] = []
    from engine.ai.chain import effective_chain

    # The tier's effective chain: each distinct account and model once, so a backup naming exactly the main account and
    # model is not tried again, and a different model of the same account is (`engine.ai.chain`).
    refs = [use] if use is not None else [link.ref for link in effective_chain(cfg, tier_name)]
    for place, ref in enumerate(refs):
        provider_name, _, model_key = ref.partition("/")
        provider = cfg.ai.providers.get(provider_name)
        if provider is None:
            refused.append(f"{provider_name} isn't one of your AI accounts")
            continue
        if provider.adapter == "stub" and made_up_hidden():
            stand_ins.append(provider_name)
            refused.append(f"{provider_name} isn't an AI account")
            continue
        # Only a backup waits for its check: the tier's main account is never one, even when it is also listed as one.
        if use is None and place > 0 and (tier_name, ref) in unchecked:
            refused.append(f"{provider_name} is a backup that hasn't passed its connection check for this work")
            continue
        if LEVELS.index(data_level) > max(LEVELS.index(lvl) for lvl in provider.allowed_data):
            refused.append(f"{provider_name} isn't allowed to see {data_level} material")
            if takes(provider, content):
                blocked.append(ref)
            continue
        if takes(provider, content):
            stop = _identity_stop(provider, provider_name, data_level, identity_held or {})
            if stop is not None:
                refused.append(str(stop))
                waiting_on_identity.append(stop)
                continue
        if not takes(provider, content):
            refused.append(f"{provider_name} doesn't take {', '.join(sorted(content))} material")
            continue
        model_id = provider.models.get(model_key, model_key) if provider.adapter != "stub" else "stub"
        effort = tier_cfg.effort if use is None and tier_cfg is not None else None
        thinking = tier_cfg.thinking if use is None and tier_cfg is not None else "default"
        picked.append(Choice(tier_name, provider_name, model_key, model_id, effort, thinking))
    if not picked:
        if waiting_on_identity:
            raise waiting_on_identity[0]
        if stand_ins and len(stand_ins) == len(refused):
            raise NoProvider(_NO_ACCOUNT.format(work=work_in_words(tier_name)), no_account=True)
        raise NoProvider(
            "no AI account can take this: " + "; ".join(refused),
            level=data_level if blocked else None,
            blocked=tuple(blocked),
            none_fits=True,
        )
    if independent is not None and use is None:
        others = [c for c in picked if c.provider not in independent.avoid]
        same = [c for c in picked if c.provider in independent.avoid]
        if not others and not independent.same_account:
            wrote = ", ".join(sorted({c.provider for c in same}))
            raise NoProvider(
                f"this check needs an account other than the one that wrote the work ({wrote}). Add another account "
                f"for {work_in_words(tier_name)}, or accept the same account for checks in Settings, AI roles"
            )
        picked = others + (same if independent.same_account else [])
    return picked


def _identity_stop(provider: Any, name: str, data_level: str, identity_held: Mapping[str, str]) -> IdentityHeld | None:
    """Why an agent account's sign-in keeps it from material at this level, or None when it doesn't: a changed sign-in
    waiting for the person takes open material only, and an `identity_level` takes only the levels it names."""
    top = LEVELS.index(data_level)
    label = provider.label or name
    if name in identity_held and top > 0:
        found = identity_held[name]
        return IdentityHeld(
            f"the {label} agent now runs as {found}. {data_level.capitalize()} material waits until you answer on "
            "Today: keep it or sign in again",
            account=name,
            why="changed",
            level=data_level,
        )
    shown = provider.identity_level
    if shown is not None and top > max((LEVELS.index(lvl) for lvl in shown), default=-1):
        return IdentityHeld(
            f"the {label} agent's sign-in isn't set for {data_level} material. It waits until you answer: sign in as "
            "another account, or change the levels it is set for",
            account=name,
            why="level",
            level=data_level,
        )
    return None


def route(
    cfg: Config, task_kind: str, *, input_chars: int, quoted_messages: int, data_level: str, default: str | None = None
) -> str:
    """The tier for one request: the first routing rule that matches, otherwise the task's own tier.
    Decided from measurable facts about the request, before any call."""
    for rule in cfg.ai.routing:
        when = rule.when
        if when.task is not None and when.task != task_kind:
            continue
        if when.input_chars_over is not None and input_chars <= when.input_chars_over:
            continue
        if when.quoted_messages_over is not None and quoted_messages <= when.quoted_messages_over:
            continue
        if when.data_level is not None and when.data_level != data_level:
            continue
        return rule.tier
    if default is not None:
        return default
    task = cfg.ai.tasks.get(task_kind)
    return task.tier if task else "routine"


def takes(provider: Any, content: frozenset[str]) -> bool:
    """Whether an account takes material with these content levels: an account with no list takes every level."""
    return provider.content_levels is None or content <= set(provider.content_levels)


def accounts(cfg: Config, data_level: str, content: frozenset[str] = frozenset()) -> list[str]:
    """Every "provider/model" set up for any tier that may see material at this level and takes these content levels,
    in tier order, once each."""
    found: list[str] = []
    for tier in cfg.ai.tiers.values():
        for ref in [tier.use, *tier.fallback]:
            provider = cfg.ai.providers.get(ref.partition("/")[0]) if ref else None
            if provider is None or ref in found or not takes(provider, content):
                continue
            if LEVELS.index(data_level) <= max(LEVELS.index(lvl) for lvl in provider.allowed_data):
                found.append(ref)
    return found


#: The failures of a call that, when the computer slept during it, are a call cut off with no answer.
CUT_OFF_BY = ("timeout", "provider_down")


def _outcome(result: AiResult | None, error: AiError | None) -> str:
    if (error is not None and error.kind == "refused") or (result is not None and result.refused):
        return "refused"
    return "ok" if error is None else "error"


def escalation_tier(cfg: Config, tier: str) -> str | None:
    tier_cfg = cfg.ai.tiers.get(tier)
    return tier_cfg.escalate_to if tier_cfg else None


class Router:
    def __init__(
        self,
        cfg: Config,
        store: Store,
        *,
        env: Mapping[str, str] | None = None,
        adapter_factory: Callable[[str, Any, str | None], Adapter] = make_adapter,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        sleep: Callable[[float], None] = time.sleep,
        on_wait: Callable[[float], None] | None = None,
        catalogs: Catalogs | None = None,
        calibration_from: Any = None,
    ):
        self.sleep = sleep
        #: What an account's own service counted for a request, kept so a packet is counted once.
        self._counts: dict[tuple[str, str, int], int | None] = {}
        #: Where what was measured about the accounts is read from, when it isn't beside this store: an estimate that
        #: prices a practice workspace is corrected by what the person's own workspace measured.
        self.calibration_from = calibration_from
        self.on_wait = on_wait
        self.catalogs = catalogs or Catalogs(
            private_dir(store.path.parent) / "ai-catalog.json", cfg.ai.catalog_refresh_hours
        )
        self.cfg = cfg
        self.store = store
        self.env = env
        self.adapter_factory = adapter_factory
        self.now = now
        self.pauses = Pauses(pauses_path(store), now)
        self.borrowed = Borrowed(borrowed_path(store), now)

    def _unchecked(self) -> frozenset[tuple[str, str]]:
        """The backup accounts that can't stand in yet, as (tier, "provider/model"): not checked for that tier's work
        and not accepted unchecked, or whose last check failed. Read from what the checks kept, at the moment of use."""
        from engine.ai.checked import cannot_stand_in, folder_of

        return frozenset((s.tier, s.ref) for s in cannot_stand_in(folder_of(self.store), self.cfg))

    def _identity_held(self, task_kind: str, tier: str | None, use: str | None) -> dict[str, str]:
        """The agent accounts whose sign-in changed and wait for the person's answer, each with the sign-in found now.
        Before a run, every agent account this work could use is read again when its configured time has passed, so a
        change found by a run is held at once. Read from what the checks kept, at the moment of use."""
        from engine.ai import identity

        where = folder_of(self.store)
        task = self.cfg.ai.tasks.get(task_kind)
        tier_cfg = self.cfg.ai.tiers.get(tier or (task.tier if task else "routine"))
        refs = [use] if use is not None else ([tier_cfg.use, *tier_cfg.fallback] if tier_cfg and tier_cfg.use else [])
        for name in dict.fromkeys(ref.partition("/")[0] for ref in refs):
            identity.watch(where, self.cfg, name, self.adapter_factory, self.env, self.now())
        return {n: who for n, who in identity.held(where).items() if n in self.cfg.ai.providers}

    def call(
        self,
        task: AiTask,
        *,
        request_id: str | None,
        data_level: str = "internal",
        tier: str | None = None,
        use: str | None = None,
        content: frozenset[str] = frozenset(),
        independent: Independence | None = None,
        offline_known: bool = False,
        spend_limit: float | None = None,
        unpriced_ok: bool = True,
    ) -> tuple[AiResult, Choice, str]:
        """Run the task on the first account that can serve it. Returns the result, the choice and the Run id. A
        refusal is returned like an answer (marked refused), never handed to the next account. `offline_known`: the
        request is already waiting for the network, so a call that again finds none is not recorded as another run.
        `spend_limit` and `unpriced_ok`: what the person allowed for this run; an account in line whose estimate is
        above the limit, or unknown when an unpriced run isn't allowed, is never called."""
        # A limit already used up stops further charges, not work a flat plan pays for: the stop is kept here and each
        # account in line is judged against it once chosen (a flat-rate account is admitted, a paid one refused).
        stopped = self._budget_stop(task.kind)
        last: AiError | None = None
        try:
            picked = choices(
                self.cfg,
                task.kind,
                data_level,
                tier=tier,
                use=use,
                content=content,
                independent=independent,
                unchecked=self._unchecked(),
                identity_held=self._identity_held(task.kind, tier, use),
            )
        except NoProvider:
            if stopped is not None:
                raise stopped from None  # with no account to judge, the spent limit is what the person is told
            raise
        if task.audio is not None:
            options = self._that_transcribe(picked)
        elif task.image is not None:
            options = self._that_fit(task, self._that_read_images(picked))
        else:
            options = self._that_fit(task, list(picked))
        paused: dict[str, datetime] = {}  # each paused account, with when its limit resets
        paused_choices = 0  # the choices not tried for a pause: one account's pause covers every model of it
        offline = 0  # choices whose account could not be reached at all
        over: list[Choice] = []  # accounts in line that would cost more than the person allowed
        step_began = time.monotonic()
        step_limit = self.cfg.steward.ai_step_deadline_minutes * 60.0
        for position, choice in enumerate(options):
            if position and time.monotonic() - step_began > step_limit:
                # The step has used its whole allowance: no further account is tried, and the work waits to retry.
                raise AiError("timeout", "the AI step went past its time allowance")
            if spend_limit is not None:
                cost = self._price_of(task, choice)
                if (
                    cost is None
                    and not pricing.allowed_without_price(self.cfg, self._state_of(task, choice), unpriced_ok)
                ) or (cost is not None and cost > spend_limit):
                    over.append(choice)
                    continue
            if stopped is not None and not pricing.is_flat(self.cfg, choice.provider):
                continue  # a limit used up: no account that charges is called
            held = self.pauses.until(choice.provider)
            if held is not None:
                # A usage limit isn't over: this account isn't called, and the next in line takes the work.
                paused[choice.provider] = held
                paused_choices += 1
                continue
            settings = self.cfg.ai.providers[choice.provider]
            started = self.now()
            clock = time.monotonic()
            held = _Held()
            try:
                try:
                    secret = resolve_secret(settings.auth, self.env)
                    adapter = self.adapter_factory(settings.adapter, settings, secret)
                    # Wait out a rate limit only on the last account in line; otherwise the next one is faster.
                    last_in_line = position == len(options) - 1
                    result = self._run_paced(adapter, task, choice, request_id, last_in_line, independent, held)
                except SecretError as err:
                    last = AiError("no_key", str(err))
                    self._record(
                        task, request_id, choice, started, time.monotonic() - clock, None, last, independent, held.hold
                    )
                    continue
                except AiError as err:
                    # A call that timed out or lost its connection may have reached the service: its estimate counts.
                    reached = err.kind in spending.MAY_HAVE_REACHED and err.sent
                    if err.kind in CUT_OFF_BY and self._slept(started, clock):
                        # The computer slept during the call: it was cut off with no answer, so it did no work.
                        err = AiError("no_work", err.detail)
                    last = err
                    if err.kind == "offline":
                        offline += 1
                    if not (err.kind == "offline" and offline_known):
                        self._record(
                            task,
                            request_id,
                            choice,
                            started,
                            time.monotonic() - clock,
                            None,
                            err,
                            independent,
                            held.hold,
                            reached=reached,
                        )
                    until = self._pause_until(err, position == len(options) - 1)
                    if until is not None:
                        self.pauses.pause(choice.provider, until)
                        paused[choice.provider] = until
                        paused_choices += 1
                    if err.kind in FALLBACK_ON:
                        continue
                    raise
                run_id = self._record(
                    task, request_id, choice, started, time.monotonic() - clock, result, None, independent, held.hold
                )
            finally:
                # Whatever ended the call, nothing stays held: a recorded run gave its amount back already.
                spending.release(held.hold)
            if self.pauses.until(choice.provider) is not None:
                # An answer proves the limit has lifted, whatever reset time was written down earlier.
                self.pauses.clear(choice.provider)
            return result, choice, run_id
        if paused and paused_choices == len(options):
            account, until = min(paused.items(), key=lambda item: item[1])
            lent = self._lent(options[0].tier, independent) if use is None else None
            if lent is not None:
                # The person said yes to using another tier's account until the limit resets.
                try:
                    return self.call(
                        task,
                        request_id=request_id,
                        data_level=data_level,
                        tier=tier,
                        use=lent,
                        content=content,
                        offline_known=offline_known,
                        spend_limit=spend_limit,
                        unpriced_ok=unpriced_ok,
                    )
                except NoProvider:
                    pass
                except AiError as err:
                    if err.kind not in FALLBACK_ON:
                        raise
            held = unsafe_reason(private_dir(self.store.path.parent), account)
            raise AccountPaused(
                account,
                until,
                unsafe_text(account, held)
                if held
                else waiting_text(self.cfg, account, until, self.now(), data_level=data_level),
                tier=options[0].tier,
            )
        if last is None and stopped is not None:
            raise stopped  # every account left to try would charge
        if last is None and over:
            raise BudgetReached(
                "the accounts left to try would cost more than you allowed for this run, or their price isn't known"
            )
        assert last is not None
        if offline and offline + paused_choices + len(over) == len(options):
            raise NetworkOffline(last.detail)
        raise last

    def _slept(self, started: datetime, clock: float) -> bool:
        """Whether the computer was asleep during a call that began at `started` (wall clock) and `clock` (the awake
        clock): the time on the wall clock ran ahead of the time the computer was awake by more than the configured
        gap."""
        wall = (self.now() - started).total_seconds()
        return wall - (time.monotonic() - clock) > self.cfg.dispatch.sleep_gap_seconds

    def _lent(self, tier: str, independent: Independence | None = None) -> str | None:
        """The account of another tier the person said yes to for this tier's work, while that answer counts and the
        account is still free, still another tier's and fit for a check's independence; None otherwise."""
        ref = self.borrowed.lent(tier)
        if ref is None:
            return None
        provider = ref.partition("/")[0]
        own = {r.partition("/")[0] for r in chain(self.cfg, tier)}
        elsewhere = any(ref in chain(self.cfg, other) for other in self.cfg.ai.tiers if other != tier)
        if provider in own or not elsewhere or self.pauses.until(provider) is not None:
            return None
        if independent is not None and provider in independent.avoid and not independent.same_account:
            return None
        return ref

    def _for_model(self, adapter: Adapter, task: AiTask, choice: Choice) -> AiTask:
        """The task as this account's model is asked to do it: the tier's effort and thinking, and for an adapter whose
        service lists what each model can do, the catalog's entry for the model, so it sends only what is accepted."""
        changes: dict[str, Any] = {}
        if choice.effort:
            changes["effort"] = choice.effort
        if choice.thinking != "default":
            changes["thinking"] = choice.thinking
        if getattr(adapter, "reads_capabilities", False):
            changes["model_info"] = self.model_info(choice, need_limits=True)
        return replace(task, **changes) if changes else task

    def _first_choice(
        self, task: AiTask, options: list[Choice], data_level: str, independent: Independence | None
    ) -> Choice:
        """The account a request would use first: the first that fits, or the account lent for the tier while every
        one of its own accounts is paused."""
        if task.audio is not None:
            options = self._that_transcribe(options)
        elif task.image is not None:
            options = self._that_read_images(options)
        fitting = self._that_fit(task, list(options))
        if all(self.pauses.until(c.provider) is not None for c in fitting):
            lent = self._lent(options[0].tier, independent)
            if lent is not None:
                try:
                    return choices(self.cfg, task.kind, data_level, tier=options[0].tier, use=lent)[0]
                except NoProvider:
                    pass
        return fitting[0]

    def _pause_until(self, err: AiError, last_in_line: bool) -> datetime | None:
        """When a failed call's account can be used again, if the failure is a usage limit: the reset the account
        gave, or for a request to slow down that kept coming after the waits in the call, the configured pause. A
        usage limit with no reset (an account out of credit) pauses it until a check is answered or the accounts
        change (`NO_RESET`). A short wait the call itself made is no pause."""
        limits = self.cfg.ai.rate_limits
        if err.kind == "quota":
            if err.retry_after is None:
                return NO_RESET  # no credit, or a limit with no reset given: it waits for the person, never retried
            seconds = err.retry_after
        elif err.kind == "rate_limited":
            known = err.retry_after
            seconds = known if known is not None and known > limits.max_wait_seconds else None
            if seconds is None and last_in_line:
                seconds = limits.pause_seconds
        else:
            return None  # only a usage limit pauses an account; no connection, a timeout or an outage never does
        return self.now() + timedelta(seconds=seconds) if seconds else None

    def _run_paced(
        self,
        adapter: Adapter,
        task: AiTask,
        choice: Choice,
        request_id: str | None,
        wait: bool,
        independent: Independence | None = None,
        held: _Held | None = None,
    ) -> AiResult:
        """Run on one account, waiting and trying again while it says to slow down, within the configured limits.
        Every try is admitted against the spending limits first, with the run's estimate held while it runs (`held`
        carries it back to the caller, which records the run): a try the limits have no room for raises
        `BudgetReached`, also after a wait."""
        limits = self.cfg.ai.rate_limits
        held = held if held is not None else _Held()
        estimate = self._price_of(task, choice)
        flat = pricing.is_flat(self.cfg, choice.provider)
        if flat:
            estimate = None  # a flat plan's call holds no money: only money actually charged counts toward a limit
        for attempt in range(limits.tries if wait else 1):
            started, clock = self.now(), time.monotonic()
            held.hold = spending.admit(
                self.store,
                self.cfg.ai.budgets,
                task.kind,
                estimate,
                started,
                about={
                    "provider": choice.provider,
                    "model": choice.model_id,
                    "tier": choice.tier,
                    "request": request_id,
                    "settings": operational_fingerprint(self.cfg, choice.provider),
                },
                flat=flat,  # a flat plan charges nothing, so a spent limit never stops it
            )
            try:
                return adapter.run(self._for_model(adapter, task, choice), choice.model_id)
            except AiError as err:
                pause = err.retry_after if err.retry_after is not None else 2.0 * 2**attempt
                if (
                    not wait
                    or err.kind != "rate_limited"
                    or attempt + 1 >= limits.tries
                    or pause > limits.max_wait_seconds
                ):
                    raise
                # The account said to wait: nothing was charged, so the try's amount is given back with its run.
                self._record(
                    task, request_id, choice, started, time.monotonic() - clock, None, err, independent, held.hold
                )
                held.hold = None
                if self.on_wait is not None:
                    self.on_wait(pause)
                self.sleep(pause)
        raise AssertionError("unreachable")

    # ---- budgets and runs --------------------------------------------------------------------------------------------

    def spent(self) -> tuple[float, float]:
        """USD spent today and this month (UTC): the recorded runs, plus what the calls still running hold."""
        return spending.totals(self.store, self.now())

    def estimate(
        self,
        task: AiTask,
        *,
        tier: str | None = None,
        data_level: str = "internal",
        use: str | None = None,
        content: frozenset[str] = frozenset(),
        independent: Independence | None = None,
    ) -> float | None:
        """What a run would cost in USD on the account it would use, or None when the price isn't known.
        Input from the packet's size; output from past runs of this kind, or its configured typical size."""
        choice = self.account_for(
            task, tier=tier, data_level=data_level, use=use, content=content, independent=independent
        )
        return self._price_of(task, choice) if choice is not None else None

    def run_price(
        self,
        task: AiTask,
        *,
        tier: str | None = None,
        data_level: str = "internal",
        use: str | None = None,
        content: frozenset[str] = frozenset(),
        independent: Independence | None = None,
    ) -> RunPrice | None:
        """What one run of the task costs on the account it would use, at the full price and with the stable part of
        its packet served from the cache (the account's `cached_input_per_million` from its model's price); None when
        the price isn't known. A single run's `estimate` stays the full price."""
        choice = self.account_for(
            task, tier=tier, data_level=data_level, use=use, content=content, independent=independent
        )
        full = self._price_of(task, choice) if choice is not None else None
        if choice is None or full is None:
            return None
        info = self.model_info(choice)
        cached = info.cached_input_per_million
        if (
            task.audio is not None
            or cached is None
            or info.input_per_million is None
            or cached >= info.input_per_million
        ):
            return RunPrice(full, full)
        stable = round(estimate_tokens(len(task.instructions) + len(task.stable)) * self.calibration(choice).ratio)
        saving = stable * (info.input_per_million - cached) / 1e6
        return RunPrice(full, max(0.0, full - saving), self.cache_use(choice.provider))

    def cache_use(self, provider: str) -> float:
        """The share of the account's latest recorded runs (`ai.estimates.cache_history_runs`) whose service reported
        input served from its cache; 0 when none is recorded or the service reports none."""
        runs = [
            r.data
            for r in self.store.read().list("run")
            if r.data.get("provider") == provider
            and r.data.get("outcome") == "ok"
            and r.data.get("input_tokens") is not None
        ]
        runs = runs[-self.cfg.ai.estimates.cache_history_runs :]
        if not runs:
            return 0.0
        return sum(1 for r in runs if (r.get("cached_input_tokens") or 0) > 0) / len(runs)

    def price_state(
        self,
        task: AiTask,
        *,
        tier: str | None = None,
        data_level: str = "internal",
        use: str | None = None,
        content: frozenset[str] = frozenset(),
        independent: Independence | None = None,
    ) -> str | None:
        """What the cost of a run is on the account it would use: `priced`, `flat` or `unknown` (design 6.16); None when
        no account takes it."""
        choice = self.account_for(
            task, tier=tier, data_level=data_level, use=use, content=content, independent=independent
        )
        return self._state_of(task, choice) if choice is not None else None

    def _state_of(self, task: AiTask, choice: Choice) -> str:
        return pricing.state_of(self.cfg, choice.provider, self._price_of(task, choice))

    def account_for(
        self,
        task: AiTask,
        *,
        tier: str | None = None,
        data_level: str = "internal",
        use: str | None = None,
        content: frozenset[str] = frozenset(),
        independent: Independence | None = None,
    ) -> Choice | None:
        """The account a run would go to first, which is the one the estimate is priced on: the first on its tier that
        may see the material and whose model's context window holds the packet and its answer. None when no account
        takes it (including when none has a window that fits)."""
        try:
            options = choices(
                self.cfg,
                task.kind,
                data_level,
                tier=tier,
                use=use,
                content=content,
                independent=independent,
                unchecked=self._unchecked(),
            )
            return self._first_choice(task, options, data_level, independent)
        except NoProvider:
            return None

    def _price_of(self, task: AiTask, choice: Choice) -> float | None:
        """What this task would cost in USD on this account, or None when its price isn't known."""
        info = self.model_info(choice)
        if task.audio is not None:
            if info.audio_per_minute is None:
                return None
            kbps = self.cfg.steward.capture.audio_kbps
            return len(task.audio.data) * 8 / (kbps * 1000) / 60 * info.audio_per_minute
        if info.input_per_million is None or info.output_per_million is None:
            return None
        output = task.expected_output or self.typical_output(task.kind)
        read = self._input_tokens(task, choice)
        return (read * info.input_per_million + output * info.output_per_million) / 1e6

    def _expected_image_tokens(self, task: AiTask) -> int:
        if task.image is None:
            return 0
        from engine.tasks import settings

        return settings(self.cfg, self.store.plugins.tasks.get(task.kind), task.kind).expected_image_tokens

    def _input_tokens(self, task: AiTask, choice: Choice) -> int:
        """Estimate text plus the configured input tokens for one image, corrected by the account's calibration."""
        raw = estimate_tokens(task.size) + self._expected_image_tokens(task)
        return scaled(raw, self.calibration(choice))

    def estimate_for(
        self, kind: str, input_tokens: int, output_tokens: int | None = None, *, data_level: str = "internal"
    ) -> float | None:
        """What a run of `kind` with this many tokens read (and written: by default its typical answer) would cost in
        USD on the account it would use first, priced as the request's go will be; None when the price isn't known
        or no account takes the work."""
        try:
            options = list(choices(self.cfg, kind, data_level, tier=self._tier_for(kind), unchecked=self._unchecked()))
        except NoProvider:
            return None
        output = self.typical_output(kind) if output_tokens is None else output_tokens
        from engine.tasks import settings

        floor = settings(self.cfg, self.store.plugins.tasks.get(kind), kind).min_context
        for choice in options:
            window = self.model_info(choice, need_limits=True).context_tokens
            read = scaled(input_tokens, self.calibration(choice))
            if window is not None and window < max(read + max(0, output), floor):
                continue  # this account's model can't hold it: the estimate is for the first one that can
            info = self.model_info(choice)
            if info.input_per_million is None or info.output_per_million is None:
                return None
            return (read * info.input_per_million + max(0, output) * info.output_per_million) / 1e6
        return None

    def first_choice_for(self, kind: str, data_level: str = "internal") -> Choice | None:
        """The account a run of `kind` would use first, or None when no account takes the work."""
        try:
            options = choices(self.cfg, kind, data_level, tier=self._tier_for(kind), unchecked=self._unchecked())
        except NoProvider:
            return None
        return options[0] if options else None

    def blocked_for(self, kind: str, data_level: str = "internal") -> tuple[str, ...]:
        """The accounts that would take a run of `kind` but may not see material at `data_level`; none when an account
        takes the work or when no account is set up for it."""
        try:
            choices(self.cfg, kind, data_level, tier=self._tier_for(kind), unchecked=self._unchecked())
        except NoProvider as err:
            return tuple(dict.fromkeys(ref.partition("/")[0] for ref in err.blocked)) if err.level else ()
        return ()

    def _tier_for(self, kind: str) -> str:
        """The tier a kind of work runs on now: the workspace's `ai.tasks.<kind>.tier`, then the tier the kind declares,
        then its role's tier, then the usual one; a plugin's own tier, once the person mapped it, is itself, and else
        the core tier it falls back to."""
        from engine import pack_tiers
        from engine.tasks import settings

        named = settings(self.cfg, self.store.plugins.tasks.get(kind), kind).tier
        return pack_tiers.effective(self.cfg, self.store.plugins, named)

    def calibration(self, choice: Choice) -> Calibration:
        """How this account's model counts compared with the app's own count, and the fixed tokens its adapter adds to
        every request, as kept on this computer (ratio 1 and no overhead until something was measured). Read at the
        moment of use, so a check or a run's report applies to the next estimate."""
        return lookup(
            self.calibration_from or folder_of(self.store),
            choice.provider,
            choice.model_id,
            self.cfg.ai.estimates.calibration_runs,
        )

    def _learn(self, choice: Choice, task: AiTask, result: AiResult | None) -> None:
        """A finished run whose service reported its input tokens moves the account model's ratio. A failure to keep it
        never fails the run."""
        if result is None or result.input_tokens is None:
            return
        with contextlib.suppress(OSError):
            learn_from_run(
                folder_of(self.store),
                choice.provider,
                choice.model_id,
                input_chars=task.size + 4 * self._expected_image_tokens(task),
                input_tokens=result.input_tokens,
                now=self.now(),
            )

    def typical_output(self, kind: str) -> int:
        """The average answer size of the last runs of this kind, or the kind's configured typical size."""
        sizes = [
            r.data["output_tokens"]
            for r in self.store.read().list("run")
            if r.data.get("task") == kind and r.data.get("outcome") == "ok" and r.data.get("output_tokens")
        ][-20:]
        if sizes:
            return round(sum(sizes) / len(sizes))
        from engine.tasks import settings

        return settings(self.cfg, self.store.plugins.tasks.get(kind), kind).expected_output

    def spent_on(self, kind: str) -> tuple[float, float]:
        """USD spent today and this month (UTC) on one kind of work, with what its running calls hold."""
        return spending.totals(self.store, self.now(), kind)

    def _check_budget(self, kind: str | None = None) -> None:
        """Raise `BudgetReached` when a limit is already used up. The call itself is admitted, with its estimate, on the
        account it runs on (`_run_paced`)."""
        spending.check(self.store, self.cfg.ai.budgets, kind, self.now())

    def _budget_stop(self, kind: str | None = None) -> BudgetReached | None:
        """The refusal for a limit already used up, or None. It stops further charges only: an account that charges
        is never called while it stands, and a flat-rate account goes on."""
        try:
            self._check_budget(kind)
        except BudgetReached as err:
            return err
        return None

    def _that_transcribe(self, options: list[Choice]) -> list[Choice]:
        """Keep only the accounts whose model is listed as turning speech into text, by the model's catalog entry or
        by the account's own list of such models. A model is never assumed to from its name."""
        able = [choice for choice in options if self.model_info(choice).transcribes]
        if not able:
            raise CannotTranscribe(CANNOT_TRANSCRIBE)
        return able

    def _that_read_images(self, options: list[Choice]) -> list[Choice]:
        """Keep only accounts whose model listing or account setting says it reads pictures."""
        able = [choice for choice in options if self.model_info(choice).reads_images]
        if not able:
            raise CannotReadImages(CANNOT_READ_IMAGES)
        return able

    def transcribers(
        self, kind: str, data_level: str = "internal", content: frozenset[str] = frozenset()
    ) -> list[Choice]:
        """The accounts that may read material at this level and are listed as turning speech into text, in the order
        the work's tier tries them. Raises `CannotTranscribe` when none is, and `NoProvider` when no account may see
        the material at all."""
        return self._that_transcribe(choices(self.cfg, kind, data_level, content=content, unchecked=self._unchecked()))

    def image_readers(
        self, kind: str, data_level: str = "internal", content: frozenset[str] = frozenset()
    ) -> list[Choice]:
        """Accounts allowed to read the material whose models are listed as reading pictures, in tier order."""
        return self._that_read_images(choices(self.cfg, kind, data_level, content=content, unchecked=self._unchecked()))

    def _that_fit(self, task: AiTask, options: list[Choice]) -> list[Choice]:
        """Drop accounts whose model can't hold this request plus its answer, by the account's model list (the catalog's
        context size), and any whose window is under the kind of work's own minimum (`min_context`). The request is
        counted with the account's own count where its service offers one and the packet is near the window's edge,
        else by the app's own count corrected for this account's model. A model with no known context size is kept."""
        fitting = []
        windows: list[int] = []
        needed_most = 0
        for choice in options:
            context = self.model_info(choice, need_limits=True).context_tokens
            if context is None:
                fitting.append(choice)
                continue
            needed = max(self._tokens_needed(task, choice, context), task.min_context)
            needed_most = max(needed_most, needed)
            windows.append(context)
            if context >= needed:
                fitting.append(choice)
        if not fitting:
            if task.min_context and windows and max(windows) < task.min_context:
                raise NoProvider(
                    f"this work needs a model that reads at least {task.min_context:,} tokens at once, and none of "
                    f"the accounts for this work does (the largest reads {max(windows):,})"
                )
            raise NoProvider(
                f"this is too long for every account for this work (about {needed_most:,} tokens with the answer; the "
                f"largest account reads {max(windows):,})"
            )
        return fitting

    def _tokens_needed(self, task: AiTask, choice: Choice, window: int) -> int:
        """What this request needs of a model's window on this account: its tokens (the app's own count corrected for
        the account's model, or the account's own count when the packet is within `ai.estimates.context_margin` of the
        window and the service offers one) plus the most its answer may use."""
        guess = self._input_tokens(task, choice) + task.max_output
        if abs(guess - window) <= self.cfg.ai.estimates.context_margin * window:
            counted = self._counted(task, choice)
            if counted is not None:
                return counted + task.max_output
        return guess

    def _counted(self, task: AiTask, choice: Choice) -> int | None:
        """The tokens the account's own service counts for this request, where its adapter can count one without
        running it; None when it can't, or the count fails (the app's own count then stands). Kept for the request."""
        key = (
            choice.provider,
            choice.model_id,
            hash(
                (
                    task.instructions,
                    task.stable,
                    task.request,
                    task.image.media_type if task.image else None,
                    task.image.data if task.image else None,
                )
            ),
        )
        if key in self._counts:
            return self._counts[key]
        found: int | None = None
        settings = self.cfg.ai.providers[choice.provider]
        try:
            adapter = self.adapter_factory(settings.adapter, settings, resolve_secret(settings.auth, self.env))
            counter = getattr(adapter, "count_tokens", None)
            if callable(counter):
                found = int(counter(task, choice.model_id))
        except (SecretError, AiError, CountNotOffered, ValueError):
            found = None
        self._counts[key] = found
        return found

    def model_info(self, choice: Choice, *, need_limits: bool = False) -> ModelInfo:
        """What is known about the chosen model: the provider's catalog, with prices in config taking precedence.
        With prices in config and no need for the model's limits, the catalog isn't fetched."""
        settings = self.cfg.ai.providers[choice.provider]

        def fetch() -> dict[str, ModelInfo]:
            adapter = self.adapter_factory(settings.adapter, settings, resolve_secret(settings.auth, self.env))
            return adapter.catalog() if hasattr(adapter, "catalog") else {}

        price = self.cfg.ai.prices.get(f"{choice.provider}/{choice.model_key}")
        if price is not None and not need_limits:
            info = ModelInfo()
        else:
            info = self.catalogs.model(choice.provider, choice.model_id, fetch) or ModelInfo()
        if price is not None:
            info.input_per_million = price.input_per_million
            info.output_per_million = price.output_per_million
            info.cached_input_per_million = price.cached_input_per_million
            if price.audio_per_minute is not None:
                info.audio_per_minute = price.audio_per_minute
        elif info.input_per_million is None or info.output_per_million is None:
            # The service lists no price: the price the app ships for its kind of service, so estimates and the
            # spending limits count its runs.
            from engine.ai.shipped_prices import price_for

            known = price_for(getattr(settings, "kind", None), choice.model_id)
            if known is not None:
                info.input_per_million = known["input"]
                info.output_per_million = known["output"]
                info.cached_input_per_million = known["cached_input"]
        if {choice.model_key, choice.model_id} & set(settings.transcribe_models):
            info.transcribes = True  # the account lists this model as taking speech; nothing else is assumed
        if {choice.model_key, choice.model_id} & set(settings.image_models):
            info.reads_images = True  # the account lists this model as reading pictures; nothing else is assumed
        return info

    def _cost(self, choice: Choice, result: AiResult | None) -> float | None:
        if result is not None and result.cost_usd is not None:
            return result.cost_usd
        if result is None or result.input_tokens is None or result.output_tokens is None:
            return None
        info = self.model_info(choice)
        if info.input_per_million is None or info.output_per_million is None:
            return None
        cached = min(result.cached_input_tokens or 0, result.input_tokens)
        cached_price = info.cached_input_per_million
        cached_price = info.input_per_million if cached_price is None else cached_price
        fresh = result.input_tokens - cached
        total = fresh * info.input_per_million + cached * cached_price + result.output_tokens * info.output_per_million
        return total / 1e6

    def _record(
        self,
        task: AiTask,
        request_id: str | None,
        choice: Choice,
        started: datetime,
        seconds: float,
        result: AiResult | None,
        error: AiError | None,
        independent: Independence | None = None,
        hold: Hold | None = None,
        *,
        reached: bool = False,
    ) -> str:
        """Record the call as a run and give back what it held. Its cost is the service's own figure or worked out
        from the tokens it reported; an answer that gave neither costs its estimate, marked as estimated; a call with
        no answer that may have reached the service (`reached`) costs its estimate, marked as maybe charged."""
        cost, basis = self._cost(choice, result), None
        estimate = hold.usd if hold is not None and hold.usd > 0 else None
        if cost is None and estimate is not None:
            if result is not None:
                cost, basis = estimate, spending.ESTIMATED
            elif reached:
                cost, basis = estimate, spending.MAYBE_CHARGED
        data: dict[str, Any] = {
            "request": request_id,
            "task": task.kind,
            "provider": choice.provider,
            "model": result.model_served if result else choice.model_id,
            "tier": choice.tier,
            # The settings the call began under, kept on its hold when it was admitted: settings saved while it ran
            # are never credited with it.
            "settings": (hold.about.get("settings") if hold is not None else None)
            or operational_fingerprint(self.cfg, choice.provider),
            "input_chars": task.size,
            "output_chars": len(result.text) if result else 0,
            "packet_parts": packet_tokens_by_part(task),
            "input_tokens": result.input_tokens if result else None,
            "output_tokens": result.output_tokens if result else None,
            "cached_input_tokens": result.cached_input_tokens if result else None,
            "cost_usd": cost,
            "cost_basis": basis,
            "seconds": round(seconds, 3),
            "outcome": _outcome(result, error),
            "independence": (
                None
                if independent is None
                else ("same_account" if choice.provider in independent.avoid else "other_account")
            ),
            "error_kind": error.kind if error else ("refused" if result and result.refused else None),
            "error_detail": error.detail if error else (result.refusal if result and result.refused else None),
            "no_work": error is not None and error.kind == "no_work",
            "started_at": started.isoformat(),
            "knowledge": task.knowledge,
        }
        run_id = spending.settle(self.store, hold, spending.flat_apart(self.cfg, data), _SYSTEM)
        self._learn(choice, task, result)
        return run_id
