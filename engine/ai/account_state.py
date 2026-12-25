"""What each AI account is doing now, for its row in Settings: when it last answered and what it cost today, which kinds
of work it passed the connection check for (or failed), when it was checked, and until when a usage limit holds it.

Read from the recorded runs, the check results the workspace keeps and the pauses; nothing here calls an account. A call
that found no network says nothing about an account and is left out.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from engine.ai.identity import Shown, shown
from engine.ai.task import NO_WORK_KINDS
from engine.config import Config
from engine.today import zone

# How many of the newest runs are looked through for each account's last answer.
#: How many of one account's newest runs its readiness reads (engineering policy: bounded whatever the history).
ACCOUNT_WINDOW = 100
#: How long a piece of work that succeeded still says the account is ready, with no valid check since. An older success
#: is history, not readiness.
RECENT = timedelta(hours=24)
#: The task a connection check's calls are recorded under: a check is not the account's operational work.
CHECK_TASK = "account_check"
#: Runs that check or measure an account rather than do the person's work: they make it neither ready nor failing.
NOT_THE_WORK = frozenset({CHECK_TASK, "measurement"})

#: The states of an account's readiness, the one value the Settings row, the header and Today read (`Readiness`).
ReadinessState = str
PAUSED, FAILING, CHECKED_SINCE_FAILURE, NEEDS_CHECK, READY, UNCONFIRMED, UNTESTED = (
    "paused",
    "failing",
    "checked_since_failure",
    "needs_check",
    "ready",
    "unconfirmed",
    "untested",
)


@dataclass(frozen=True)
class Readiness:
    """Whether an account can be counted on now, from what is recorded, with no call: `state` is the one summary every
    screen shows. `checked` is a passing connection check for the settings as they are now, `check_outdated` a saved
    check made before the settings changed. `last_success_at` is the account's last successful operational work (a
    check is not work) and `recent` whether that falls within `RECENT`. `failing_for` names the kinds of work (tiers)
    whose operational work failed after their own last success, `failure_kind` and `failure_at` the newest of those
    failures; a failure on one kind of work never marks the others. `network` says the newest problem was the network,
    which is never laid on the account. A passing check after a failure does not erase it: the state says so until
    work succeeds."""

    state: ReadinessState = UNTESTED
    checked: bool = False
    check_outdated: bool = False
    last_success_at: datetime | None = None
    recent: bool = False
    failing_for: list[str] = field(default_factory=list)
    failure_kind: str | None = None
    failure_at: datetime | None = None
    network: bool = False


def readiness_of(
    runs: list[dict[str, Any]],
    *,
    checked: bool,
    check_outdated: bool,
    checked_at: datetime | None,
    paused: bool,
    now: datetime,
) -> Readiness:
    """One account's readiness from its runs, newest first, and its check and pause, by the rules on `Readiness`."""
    last_success: datetime | None = None
    success_by_tier: dict[str, datetime] = {}
    failures: dict[str, tuple[datetime, str]] = {}
    network = False
    seen_problem = False
    for run in runs:
        if run.get("task") in NOT_THE_WORK:
            continue
        at, tier = _at(run["started_at"]), run.get("tier") or ""
        if run.get("outcome") == "ok":
            last_success = last_success or at
            success_by_tier.setdefault(tier, at)
            continue
        if run.get("no_work") or run.get("error_kind") == "no_work":
            continue
        if run.get("error_kind") == "offline":
            if not seen_problem and last_success is None:
                network = True
            seen_problem = True
            continue
        seen_problem = True
        if tier not in success_by_tier and tier not in failures:
            failures[tier] = (at, str(run.get("error_kind") or run.get("outcome") or "other"))
    failing = sorted(failures)
    newest = max(failures.values(), default=None)
    recent = last_success is not None and now - last_success <= RECENT
    if paused:
        state = PAUSED
    elif failing and not (checked and checked_at is not None and newest is not None and checked_at > newest[0]):
        state = FAILING
    elif failing:
        state = CHECKED_SINCE_FAILURE
    elif check_outdated and not recent:
        state = NEEDS_CHECK
    elif recent or checked:
        state = READY
    elif last_success is not None:
        state = UNCONFIRMED
    else:
        state = UNTESTED
    return Readiness(
        state=state,
        checked=checked,
        check_outdated=check_outdated,
        last_success_at=last_success,
        recent=recent,
        failing_for=failing,
        failure_kind=newest[1] if newest else None,
        failure_at=newest[0] if newest else None,
        network=network,
    )


def readiness_fields(account: str, found: Readiness, here: Any) -> dict[str, Any]:
    """An account's readiness as the fields of its view, with times on the person's own clock (`here`), for every
    screen that shows it: the Settings row and the assistant's status read the same value."""
    return {
        "account": account,
        "state": found.state,
        "checked": found.checked,
        "check_outdated": found.check_outdated,
        "last_success_at": found.last_success_at.astimezone(here) if found.last_success_at else None,
        "recent": found.recent,
        "failing_for": list(found.failing_for),
        "failure_kind": found.failure_kind,
        "failure_at": found.failure_at.astimezone(here) if found.failure_at else None,
        "network": found.network,
    }


@dataclass(frozen=True)
class AccountState:
    answered_at: datetime | None = None
    spent_today_usd: float = 0.0
    #: What today's calls on a flat plan would have cost on a key: an estimate, never counted as spending.
    equivalent_today_usd: float = 0.0
    checked_for: list[str] = field(default_factory=list)
    check_failed_for: list[str] = field(default_factory=list)
    checked_at: datetime | None = None
    paused_until: datetime | None = None
    #: Why it is held when it isn't a usage limit (`HOLD_KINDS` in engine.ai.pauses); None for a limit or no pause.
    hold_cause: str | None = None
    identity: Shown = field(default_factory=Shown)
    readiness: Readiness = field(default_factory=Readiness)


def _at(text: str) -> datetime:
    when = datetime.fromisoformat(text)
    return when if when.tzinfo else when.replace(tzinfo=UTC)


#: The fields of an account's settings that decide how its calls are made: a change to any of them makes its earlier
#: runs say nothing about it now. Who may see what, labels, prices and billing don't.
_OPERATIONAL = (
    "adapter",
    "agent",
    "auth",
    "base_url",
    "effort_param",
    "json_mode",
    "max_tokens_param",
    "models",
    "send_temperature",
    "thinking_room",
    "timeout_seconds",
)
SETTINGS_SEEN_FILE = "ai-settings-seen.json"


def operational_fingerprint(cfg: Config, name: str) -> str | None:
    """A hash of how the account's calls are made now (`_OPERATIONAL`); None when it isn't set up. Each run is stamped
    with it, so its history under other settings can be told apart, whatever order the changes came in."""
    import hashlib
    import json

    provider = cfg.ai.providers.get(name)
    if provider is None:
        return None
    dumped = provider.model_dump(mode="json")
    return hashlib.sha256(json.dumps({k: dumped.get(k) for k in _OPERATIONAL}, sort_keys=True).encode()).hexdigest()


def settings_since(ws: Any, cfg: Config, name: str, now: datetime) -> datetime | None:
    """When the account's settings took the form they have now, as far as the app has seen: None while they are as
    they were when first seen (its whole history counts), else the time the change was first seen (only runs since
    count toward its readiness). Kept in the private folder, written only when the settings changed."""
    import contextlib
    import json

    from engine.state_file import changing, write_whole

    fingerprint = operational_fingerprint(cfg, name)
    if fingerprint is None:
        return None
    path = ws.private_dir / SETTINGS_SEEN_FILE
    with changing(path):
        try:
            seen = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            seen = {}
        mine = seen.get(name) if isinstance(seen, dict) else None
        if isinstance(mine, dict) and mine.get("fingerprint") == fingerprint:
            since = mine.get("since")
            return datetime.fromisoformat(since) if since else None
        changed = now.astimezone(UTC) if isinstance(mine, dict) else None  # first seen: its history counts
        seen = seen if isinstance(seen, dict) else {}
        seen[name] = {"fingerprint": fingerprint, "since": changed.isoformat() if changed else None}
        with contextlib.suppress(OSError):
            write_whole(path, json.dumps(seen, sort_keys=True))
        return changed


def _present_history(view: Any, ws: Any, cfg: Config, name: str, now: datetime) -> list[dict[str, Any]]:
    """The account's runs that speak for it as it is set up now, newest first: its newest `ACCOUNT_WINDOW` runs in each
    tier (so a busy tier never hides a quiet one's) and in all, bounded whatever the history. A run stamped with the
    settings it was made under counts only when they are the present ones, so going back to earlier settings brings
    their history back, and a call that started before a change counts for the settings it started under. A run from
    before runs were stamped counts only while the account's settings are as they were first seen."""
    present = operational_fingerprint(cfg, name)
    since = settings_since(ws, cfg, name, now)
    found: dict[str, dict[str, Any]] = {}
    for tier in [None, *cfg.ai.tiers]:
        for stored in view.runs_of_account(name, ACCOUNT_WINDOW, tier=tier):
            run = stored.data
            stamp = run.get("settings")
            if stamp is not None:
                if stamp == present:
                    found[stored.id] = run
            elif since is None:
                found[stored.id] = run
    return sorted(found.values(), key=lambda r: str(r["started_at"]), reverse=True)


def account_states(ws: Any, store: Any, cfg: Config, now: datetime | None = None) -> dict[str, AccountState]:
    """The state of every account in the settings, by its name there. Times are on the person's own clock."""
    from engine.ai.checked import check_failed, check_outdated, checked_at, is_checked
    from engine.ai.pauses import Pauses, hold_cause, pauses_path, refused_hold

    now = now or datetime.now(UTC)
    here = zone(cfg)
    day_start = datetime.combine(now.astimezone(here).date(), datetime.min.time(), tzinfo=here)
    view = store.read()

    # Each account's own newest runs (a busy account never hides a quiet one's), from when its settings took their
    # present form: a run under earlier settings says nothing about these.
    answered: dict[str, datetime] = {}
    runs_of: dict[str, list[dict[str, Any]]] = {}
    for name in cfg.ai.providers:
        for run in _present_history(view, ws, cfg, name, now):
            runs_of.setdefault(name, []).append(run)
            if run.get("error_kind") in NO_WORK_KINDS or run.get("outcome") != "ok":
                continue
            answered.setdefault(name, _at(run["started_at"]))
    spent: dict[str, float] = {}
    equivalent: dict[str, float] = {}
    for stored in view.shared_since(
        "run", "started_at", (day_start.astimezone(UTC) - timedelta(days=1)).date().isoformat()
    ):
        run = stored.data
        if run.get("error_kind") in NO_WORK_KINDS or _at(run["started_at"]) < day_start:
            continue
        spent[run["provider"]] = spent.get(run["provider"], 0.0) + (run.get("cost_usd") or 0.0)
        equivalent[run["provider"]] = equivalent.get(run["provider"], 0.0) + (run.get("equivalent_usd") or 0.0)

    paused = Pauses(pauses_path(store), lambda: now).active()
    found: dict[str, AccountState] = {}
    for name, provider in cfg.ai.providers.items():
        refs = [f"{name}/{short}" for short in provider.models]
        passed = [t for t in cfg.ai.tiers if any(is_checked(ws, cfg, ref, t) for ref in refs)]
        failed = [t for t in cfg.ai.tiers if any(check_failed(ws, cfg, ref, t) for ref in refs)]
        stamps = [s for s in (checked_at(ws, cfg, ref) for ref in refs) if s is not None]
        last = answered.get(name)
        until = paused.get(name)
        refused = refused_hold(ws.private_dir, name) if until else None
        found[name] = AccountState(
            answered_at=last.astimezone(here) if last else None,
            spent_today_usd=spent.get(name, 0.0),
            equivalent_today_usd=equivalent.get(name, 0.0),
            checked_for=[t for t in passed if t not in failed],
            check_failed_for=failed,
            checked_at=max(stamps).astimezone(here) if stamps else None,
            paused_until=until.astimezone(here) if until else None,
            hold_cause=hold_cause(ws.private_dir, name) if until else None,
            identity=shown(ws, name),
            readiness=readiness_of(
                runs_of.get(name, []),
                checked=bool(passed) and not failed,
                check_outdated=not stamps and any(check_outdated(ws, cfg, ref) for ref in refs),
                checked_at=max(stamps) if stamps else None,
                # An account held for a refused key or sign-in is failing, not waiting for a limit: its runs say why.
                paused=until is not None and refused is None,
                now=now,
            ),
        )
    return found


#: The assistant's availability for one kind of work.
AVAILABLE, THROUGH_BACKUP, UNAVAILABLE = "available", "through_backup", "unavailable"


@dataclass(frozen=True)
class Availability:
    """Whether a kind of work (a tier) can be done now, told apart from any one account's health: `account` is the one
    that would take it; `blocked` the accounts in its chain that can't now (paused or failing), in order."""

    tier: str
    state: str
    account: str | None
    blocked: list[str] = field(default_factory=list)


def availability(cfg: Config, states: dict[str, AccountState]) -> list[Availability]:
    """For each tier, the first account in its effective chain (`engine.ai.chain`) whose readiness isn't paused or
    failing: the main one (available), a backup (available through it), or none (unavailable). Read from the accounts'
    one readiness, with no call."""
    from engine.ai.chain import effective_chain

    found = []
    for tier in cfg.ai.tiers:
        links = effective_chain(cfg, tier)
        if not links:
            continue
        blocked: list[str] = []
        taker: tuple[int, str] | None = None
        for link in links:
            state = states.get(link.provider)
            if state is None or state.readiness.state in (PAUSED, FAILING):
                if link.provider not in blocked:
                    blocked.append(link.provider)
                continue
            taker = (link.place, link.provider)
            break
        if taker is None:
            found.append(Availability(tier, UNAVAILABLE, None, blocked))
        else:
            found.append(Availability(tier, AVAILABLE if taker[0] == 0 else THROUGH_BACKUP, taker[1], blocked))
    return found
