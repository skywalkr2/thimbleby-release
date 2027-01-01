"""Whether the assistant is alive, for the header's status line: when it last ran, today's runs by account, what waits
for it, the order of accounts each tier falls back through, and the accounts paused until a limit resets.

Only today's runs and the few newest ones are read, so the answer stays cheap however many runs there are. A call that
found no network says nothing about the assistant and is left out of every count.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta

from engine.ai.account_state import NOT_THE_WORK as _NOT_THE_WORK
from engine.ai.key_check import CHECKED
from engine.ai.pricing import is_flat
from engine.ai.task import NO_WORK_KINDS
from engine.config import Config
from engine.storage import Store
from engine.today import zone

# How many of the newest runs are looked through for the last one that reached an account.
LATEST_WINDOW = 20
# How long a restart of stopped background work stays on the status.
RESTARTED_WINDOW = timedelta(hours=1)

#: What each kind of work is called to the person, by task kind: one plain word per kind (the screen words it from the
#: wording sheet). A kind not listed here, a plugin's among them, is "working".
WORK_WORDS = {
    "notes": "reading",
    "read-image": "reading",
    "transcribe": "reading",
    "sort-mail": "sorting",
    "action-work": "drafting",
    "monday-message": "drafting",
    "meeting-prep": "drafting",
    "side-draft": "drafting",
    "offer-draft": "drafting",
    "ask": "answering",
    "learn-correction": "learning",
    "follow-on": "updating",
    "guess-fit": "updating",
    "tidy-facts": "updating",
}
OTHER_WORK = "working"
#: Reading a source's older mail (its first window, a reach or a look further back), never called new mail.
OLDER_WORK = "older"


@dataclass(frozen=True)
class AccountRuns:
    account: str
    count: int
    failed: int


@dataclass(frozen=True)
class Chain:
    tier: str
    accounts: list[str]


@dataclass(frozen=True)
class Paused:
    account: str
    until: datetime
    subscription: bool = False
    #: Why the account is held when it isn't a usage limit (`HOLD_KINDS` in engine.ai.pauses); None for a limit.
    hold_cause: str | None = None


@dataclass(frozen=True)
class AssistantState:
    last_run_at: datetime | None
    last_run_failed: bool
    runs_today: list[AccountRuns]
    queued: int
    oldest_queued_since: datetime | None
    chains: list[Chain]
    paused: list[Paused] = field(default_factory=list)
    #: When background work was last started again after it stopped, if that was within the last hour.
    loop_restarted_at: datetime | None = None
    #: When the longest-stuck piece of background work last checked in, while one is stuck.
    loop_stuck_since: datetime | None = None
    #: What the assistant is working on now: the word for the oldest running work (`WORK_WORDS`), and how many pieces of
    #: that same work run; none while nothing runs.
    working_on: str | None = None
    working_count: int = 0
    #: Older mail (history) and mail that arrived from now on, apart, from the acquisition snapshot.
    older_waiting: int = 0
    older_held: int = 0
    new_waiting: int = 0
    #: Where the reading of the person's sources stands (`acquisition.Standing` as a dict), told from the same snapshot
    #: as Today, setup and the account card: a hold is not a request, so it is not in the counts above.
    reading: dict | None = None


def _at(text: str) -> datetime:
    when = datetime.fromisoformat(text)
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def _reached(run: dict) -> bool:
    return run.get("error_kind") not in NO_WORK_KINDS


#: Runs that only check or measure an account. They are not the assistant failing at its work.


def _failing(store: Store, cfg: Config, account: str, now: datetime) -> bool:
    """Whether the account's readiness says its work is failing (`engine.ai.account_state`)."""
    from engine.ai.account_state import FAILING, account_states
    from engine.workspace import Workspace

    found = account_states(Workspace(store.path.parent), store, cfg, now).get(account)
    return found is not None and found.readiness.state == FAILING


def _taking_work(cfg: Config) -> set[str]:
    """The accounts in a tier's chain. An error on any other account is not the assistant failing."""
    return {name for chain in chains(cfg) for name in chain.accounts}


def chains(cfg: Config) -> list[Chain]:
    """For each tier that has an account, the accounts it tries in order (by their names in the settings), each once."""
    found = []
    for tier, settings in cfg.ai.tiers.items():
        if not settings.use:
            continue
        accounts: list[str] = []
        for ref in [settings.use, *settings.fallback]:
            name = ref.partition("/")[0]
            if name not in accounts:
                accounts.append(name)
        found.append(Chain(tier=tier, accounts=accounts))
    return found


def assistant_state(
    store: Store,
    cfg: Config,
    now: datetime | None = None,
    *,
    loop_restarted_at: datetime | None = None,
    loop_stuck_since: datetime | None = None,
) -> AssistantState:
    from engine.ai.pauses import Pauses, pauses_path

    now = now or datetime.now(UTC)
    here = zone(cfg)
    day_start = datetime.combine(now.astimezone(here).date(), datetime.min.time(), tzinfo=here)
    view = store.read()

    # A run written as a UTC time can fall on the day before the person's local date, so the lookup starts a day early.
    today: dict[str, list[int]] = {}
    for stored in view.shared_since(
        "run", "started_at", (day_start.astimezone(UTC) - timedelta(days=1)).date().isoformat()
    ):
        run = stored.data
        if not _reached(run) or _at(run["started_at"]) < day_start or run["provider"] == CHECKED:
            continue  # a check of a key isn't a task, and the name it runs under is no account's
        count = today.setdefault(run["provider"], [0, 0])
        count[0] += 1
        count[1] += run["outcome"] != "ok"
    runs_today = [AccountRuns(account, c[0], c[1]) for account, c in sorted(today.items())]

    reached = [s.data for s in view.latest("run", "started_at", LATEST_WINDOW) if _reached(s.data)]
    newest = reached[0] if reached else None
    taking = _taking_work(cfg)
    # A check, a measurement, or an error on an account that is not taking the work does not fail the assistant.
    status_run = next(
        (run for run in reached if run.get("task") not in _NOT_THE_WORK and run.get("provider") in taking),
        None,
    )

    # Waiting for the assistant: queued, not set aside, and not held for the person's go (that wait is theirs).
    queued = [
        created
        for _id, dismissed, set_aside, approval, created in view.project(
            "request", ("dismissed", "set_aside", "approval", "created_at"), {"state": "queued"}
        )
        if not dismissed and not set_aside and approval != "required"
    ]
    oldest = min((_at(str(created)) for created in queued), default=None)

    running = sorted(
        (
            {"created_at": created, "intake": intake, "task": task}
            for _id, dismissed, created, intake, task in view.project(
                "request", ("dismissed", "created_at", "intake", "task"), {"state": "running"}
            )
            if not dismissed
        ),
        key=lambda d: str(d.get("created_at") or ""),
    )
    from engine import acquisition

    found = acquisition.snapshot(store, cfg, now)

    def word(d: dict) -> str:
        # Work read from a source's older mail is told apart from mail that arrived from now on.
        return OLDER_WORK if d.get("intake") else WORK_WORDS.get(d["task"], OTHER_WORK)

    working_on = word(running[0]) if running else None
    working_count = sum(word(d) == working_on for d in running)

    paused = sorted(Pauses(pauses_path(store), lambda: now).active().items(), key=lambda x: (x[1], x[0]))
    return AssistantState(
        last_run_at=_at(newest["started_at"]).astimezone(here) if newest else None,
        # The account that took the latest work is failing by the accounts' one readiness (its own runs under its
        # present settings), the value the Settings row shows. A paused account isn't failing: the pause says why.
        last_run_failed=bool(
            status_run
            and status_run["provider"] not in dict(paused)
            and _failing(store, cfg, status_run["provider"], now)
        ),
        runs_today=runs_today,
        queued=len(queued),
        oldest_queued_since=oldest.astimezone(here) if oldest else None,
        chains=chains(cfg),
        paused=[
            Paused(account, until.astimezone(here), is_flat(cfg, account), _held(store, account))
            for account, until in paused
        ],
        loop_restarted_at=(
            loop_restarted_at.astimezone(here)
            if loop_restarted_at and now - loop_restarted_at <= RESTARTED_WINDOW
            else None
        ),
        loop_stuck_since=loop_stuck_since.astimezone(here) if loop_stuck_since else None,
        working_on=working_on,
        working_count=working_count,
        older_waiting=found.first_window.waiting + found.history.counts.waiting,
        older_held=found.first_window.held + found.history.counts.held,
        new_waiting=found.new_mail.waiting,
        reading=asdict(found.standing),
    )


def _held(store: Store, account: str) -> str | None:
    """Why an account is held when it isn't a usage limit: a refused key or sign-in, a key not found, a program the
    service no longer lets run, or a lock-down check that hasn't passed; None otherwise."""
    from engine.ai.pauses import hold_cause
    from engine.legacy_names import private_dir

    return hold_cause(private_dir(store.path.parent), account)
