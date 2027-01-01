"""How far the reading of a person's sources has got: the one place it is worked out (design 6.32).

The header, the learning notice, the walkthrough's reading step and Came in all read `snapshot`, so they never disagree.
It is a pure read of the records that exist: each source's first read (its authorization and the stop a read of older
mail carries on from) and the requests the intake made, by scope and state. Everything is counted in messages (one
request is one message). Mail that is being read because it was found by looking back (history) is kept apart from mail
that arrives from now on (new mail).
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from engine import source_intake as intake
from engine.legacy_names import private_dir
from engine.state_file import changing, write_whole

#: What a source's reading covers: the first window, the reach the person chose, a look further back, or only mail from
#: now on (a window of no days).
READING = ("first_window", "reach", "look_back", "from_now", "none")

#: Why work is held, from the one that waits on the person to the ones that carry on by themselves.
CHOICE, GO, LIMIT, PAUSE, RETRY, RESTART, BLOCKED, CARRY_ON, GAVE_UP = (
    "choice",
    "go",
    "limit",
    "pause",
    "retry",
    "restart",
    "blocked",
    "carry_on",
    "gave_up",
)
_PRIORITY = (CHOICE, GO, LIMIT, PAUSE, RETRY, RESTART, BLOCKED)
#: The holds of the first window that are told as a hold on the reading: a wait that carries on by itself or at the
#: person's change of a setting. A hold on the person's choice, go or an item is told by its own line.
_AUTOMATIC = (LIMIT, PAUSE, RETRY, RESTART)

#: Request states that count as finished work.
_DONE = ("done", "review")
#: What the cause of a waiting request says about why it is held.
_CAUSES = {"budget": LIMIT, "paused": PAUSE, "retry": RETRY, "offline": RETRY}
#: A `go` hold's `item` when the read waits for the workspace's first go, not for the source's own go: the first go
#: starts everything waiting in the workspace, so a screen offers it only under that name, never as the source's go.
FIRST_GO_ITEM = "first_go"

_FILE = "last-check.json"

#: Where one source's reading stands, in the order a source moves through them: its authorization is saved and
#: nothing is read yet, its older mail waits its turn, the older mail is being found, being read, held (with why and
#: until when), partly complete (not all in: a cap, a failed request, or a service that stopped answering), or complete.
SAVED, QUEUED, DISCOVERING, READING, HELD, PARTIAL, COMPLETE, OFF = (
    "saved",
    "queued",
    "discovering",
    "reading",
    "held",
    "partial",
    "complete",
    "off",
)
#: `off` is a source the person turned off or left out: nothing is read, nothing nags, and it is never counted as
#: covered.
PHASES = (SAVED, QUEUED, DISCOVERING, READING, HELD, PARTIAL, COMPLETE, OFF)


@dataclass
class Counts:
    """Messages by where they stand: found so far, done, waiting for the assistant, running, held and failed."""

    found: int = 0
    done: int = 0
    waiting: int = 0
    running: int = 0
    held: int = 0
    failed: int = 0

    def add(self, other: Counts) -> None:
        for name in ("found", "done", "waiting", "running", "held", "failed"):
            setattr(self, name, getattr(self, name) + getattr(other, name))


@dataclass
class SourceProgress:
    source: str
    label: str
    #: What is being read: one of `READING`, with how many `days` back and the day it reaches back to.
    reading: str = "none"
    days: int | None = None
    back_to: str | None = None
    #: Whether finding the older mail is still going (`finding`), is over (`finished`), stopped at the cap the person
    #: agreed to (`capped`), or there is no older mail to find (`none`).
    discovery: str = "none"
    first_window: Counts = field(default_factory=Counts)
    history: Counts = field(default_factory=Counts)
    #: Why this source's older mail is held, and until when (none when it isn't held or the wait has no end).
    held_reason: str | None = None
    held_until: str | None = None
    #: What the person has to open for the hold: the request that blocks the read (`blocked`), the paused AI account
    #: it waits for (`pause`), or `FIRST_GO_ITEM` when a `go` is the workspace's first go; none for any other hold.
    held_item: str | None = None
    #: How the source's reads stand: ok, never (not read yet), stale, failed, offline, throttled, older_copy (it served
    #: a copy older than one it served before, so nothing was compared) or quiet (a folder with no new file for longer
    #: than its read interval allows: whether it is still syncing can't be seen from here). Neither of the last two is
    #: counted as verified coverage.
    read_state: str = "ok"
    last_read_at: str | None = None
    #: The one phase every screen tells (one of `PHASES`), and, while it is held, why (a hold's reason, or for a wait on
    #: the service the kind of stop: throttled, outage or offline) and until when. `taken` and `about` are the items a
    #: stopped read of older mail kept and about how many there will be.
    phase: str = SAVED
    why: str | None = None
    until: str | None = None
    #: While held on `blocked`, `pause` or `go`: the request, the AI account, or `FIRST_GO_ITEM` (see SourceProgress).
    item: str | None = None
    taken: int = 0
    about: int | None = None
    #: How far the older mail's window stands, apart from whether the latest check succeeded: none (no older mail was
    #: asked for), partial (some of it is not in: it is held, being found or read, capped or failed) or complete; and
    #: when the read of it ended. A good current check never makes a partial window complete.
    window: str = "none"
    window_finished_at: str | None = None
    #: How the latest check of the source went, apart from any hold on older mail: ok, failed, offline, throttled or
    #: never (no check yet), and for a throttled one the time it is tried again.
    check: str = "never"
    check_until: str | None = None
    #: Why work of the first window (what is read for the days now) is held, and until when; for a hold on a request
    #: or an AI account, which one (see `item`). None when none of it is held. Older mail's hold is `held_reason`.
    first_hold: str | None = None
    #: Whether the person answered "not now" to how far back to read: the older mail that waits is no news then.
    put_off: bool = False
    first_hold_until: str | None = None
    first_hold_item: str | None = None
    #: How many requests of the first window are held by a wait that carries on by itself (a spending limit, a paused
    #: account, a retry, a restart), counted with the older mail still to read.
    first_held_auto: int = 0
    #: Whether the last good read is recent enough that one failed check after it is not yet a gap.
    lately: bool = False


@dataclass
class History:
    counts: Counts = field(default_factory=Counts)
    #: True while any source is still finding older mail; the total is then not known and no fraction is told.
    finding: bool = False
    active: bool = False
    complete: bool = False
    #: Messages of the days now and of older mail still to read: waiting, running, or held by a wait that carries on
    #: by itself. "Done" is told only when this is none.
    left: int = 0
    #: Why nothing is moving (the reason of the first held source) and until when; none while something moves.
    stopped_reason: str | None = None
    stopped_until: str | None = None
    #: For a stop that waits on the service, its kind (throttled, outage or offline), as the held source's `why`.
    stopped_why: str | None = None
    #: When the latest reading of older mail ended, for saying it is done on that day.
    finished_at: str | None = None


@dataclass
class NewMail:
    waiting: int = 0
    running: int = 0
    held: int = 0
    #: The labels of the sources whose last read left new messages for the next: the newest are in, and the rest is
    #: being read, so what is on screen is not all that came in.
    more: list[str] = field(default_factory=list)


@dataclass
class Problem:
    """A source a check could not read: `kind` is failed, offline, throttled or behind (not read for much longer than
    the others), `source` its label, `why` the plain
    reason for a failed one. `until` is when a source the service asked to wait on is tried again; `last_read` is when
    the source was last actually read, so a held source says how far its coverage goes."""

    kind: str
    source: str
    why: str | None = None
    until: str | None = None
    last_read: str | None = None


@dataclass
class LastCheck:
    at: str
    new: int = 0
    changed: int = 0
    removed: int = 0
    older_found: int = 0
    read: int = 0
    failed: int = 0
    offline: int = 0
    throttled: int = 0
    busy: int = 0
    problems: list[Problem] = field(default_factory=list)


@dataclass
class Hold:
    """A source whose reading is held: its label, why (`SourceProgress.why`) and until when."""

    source: str
    label: str
    why: str
    until: str | None = None
    #: With `blocked`, `pause` or `go`: the request, the AI account, or `FIRST_GO_ITEM` (see SourceProgress).
    item: str | None = None


@dataclass
class Standing:
    """All the sources' phases in one: the phase the header, Today and setup tell (a hold wins over work that moves,
    work over a partial, a partial over saved), which sources are held, which wait their turn beside a held one,
    which are partly complete, and the latest successful check across sources."""

    phase: str = "none"
    held: list[Hold] = field(default_factory=list)
    queued: list[str] = field(default_factory=list)
    partial: list[str] = field(default_factory=list)
    #: The labels of the sources that are not up to date for the day (`today_status`) and not only being worked on:
    #: what the Morning brief calls not up to date, the header tells too.
    behind: list[str] = field(default_factory=list)
    last_read_at: str | None = None


@dataclass
class Acquisition:
    sources: list[SourceProgress] = field(default_factory=list)
    standing: Standing = field(default_factory=Standing)
    first_window: Counts = field(default_factory=Counts)
    history: History = field(default_factory=History)
    new_mail: NewMail = field(default_factory=NewMail)
    last_check: LastCheck | None = None


# ---- the last check -----------------------------------------------------------------------------------------------


def _path(store: Any) -> Path:
    return private_dir(store.path.parent) / _FILE


def load_last_check(store: Any) -> LastCheck | None:
    """The last "check now" kept on this computer, or None when none was made (or the file can't be read)."""
    try:
        raw = json.loads(_path(store).read_text(encoding="utf-8"))
        problems = [Problem(**p) for p in raw.pop("problems", [])]
        return LastCheck(**raw, problems=problems)
    except (OSError, ValueError, TypeError):
        return None


def keep_last_check(store: Any, check: LastCheck) -> None:
    """Keep the result of a check, replacing the one before it."""
    path = _path(store)
    with changing(path):
        write_whole(path, json.dumps(asdict(check), sort_keys=True))


def latest_check(store: Any, cfg: Any, found: Acquisition, kept: LastCheck | None, now: datetime) -> LastCheck | None:
    """What Came in says of the last time the mailboxes were read: the check the person asked for, or, once a mailbox
    was read by itself after it, that reading. `new` is then what each mailbox's own last reading found, leaving out
    what the person sent. A mailbox the others have left behind is named with when it was last read, unless its own
    state already says it can't be read (`SourceProgress.read_state`)."""
    from engine import watch
    from engine.connectors import declared_reads, reads

    kinds = declared_reads(watch.connectors(store))
    sources = {s.id: s for s in cfg.watch.sources if s.enabled and s.role is None}
    mailboxes = {i: s for i, s in sources.items() if "mail" in reads(s.connector, kinds)}
    read = [(datetime.fromisoformat(p.last_read_at), p) for p in found.sources if p.last_read_at]
    read = [(when, p) for when, p in read if p.source in mailboxes]
    if not read:
        return kept
    at = max(when for when, _ in read)
    if kept is not None and datetime.fromisoformat(kept.at) >= at:
        return kept
    here = ZoneInfo(cfg.workspace.user.timezone)
    check = LastCheck(at=at.astimezone(here).isoformat())
    for when, p in read:
        if watch.lately(store, cfg, mailboxes[p.source], when.isoformat(), at):
            run = watch.last_read(store, p.source)
            check.read += 1
            check.new += (run.data.get("new") or 0) if run is not None else 0
        elif p.read_state == "ok":
            check.problems.append(Problem("behind", p.label, last_read=when.astimezone(here).isoformat()))
    return check


# ---- the snapshot -------------------------------------------------------------------------------------------------


def _waits_on_first_go(data: dict[str, Any]) -> bool:
    from engine.dispatcher import waits_on_first_go

    return waits_on_first_go(data)


def _hold(data: dict[str, Any]) -> tuple[str, datetime | None] | None:
    """Why an unfinished request is held, and until when; None when it only waits its turn."""
    from engine.dispatcher import waits_on_first_go
    from engine.worker import held_for_restart

    if data["state"] == "needs_you":
        if data.get("awaits_reach") and intake.waits_on_go(data):
            return CHOICE, None  # older mail waits for the person's answer to how far back, not for a go
        return (GO, None) if intake.waits_on_go(data) or waits_on_first_go(data) else (BLOCKED, None)
    if data["state"] != "queued":
        return None
    if data.get("approval") == "required":
        return GO, None
    cause = data.get("cause") or {}
    if cause.get("kind"):
        until = cause.get("until")
        return _CAUSES.get(cause["kind"], BLOCKED), (datetime.fromisoformat(str(until)) if until else None)
    if held_for_restart(data.get("waiting")):
        return RESTART, None
    return None


def _scope(data: dict[str, Any]) -> str:
    """Which scope a request of an intake belongs to; one made before scopes were kept is told by `intake_older`."""
    return data.get("scope") or ("reach" if data.get("intake_older") else "first_window")


def _finished(view: Any, source_id: str, tally: dict[tuple[Any, ...], int] | None = None) -> dict[str, int]:
    """Finished requests of a source by scope, counted in the database (or from the count of its requests by state,
    scope and older mail, when the caller has it already)."""
    if tally is None:
        tally = view.tally("request", {"intake": source_id}, ("state", "scope", "intake_older"))
    done = {"first_window": 0, "reach": 0, "look_back": 0}
    for (state, scope, older), count in tally.items():
        if state not in _DONE:
            continue
        if scope in done:
            done[scope] += count
        elif scope is None:
            # A request from before scopes were kept: older mail when it says so, else the first window.
            done["reach" if older == 1 else "first_window"] += count
    return done


class _Reads:
    """What `_source_progress` reads from the records for each source, so a snapshot of many sources reads each kind
    once: the unfinished requests of each intake, the count of each intake's requests by state and scope, and each
    source's latest run, latest run that read it and the run that took it in. `grouped` reads them for every source
    in a few reads however many sources there are; `of_one` reads one source's by looking it up, and gives the same."""

    def __init__(self, view: Any) -> None:
        self.view = view
        self.unfinished: dict[str, list[Any]] = {}
        self.tallies: dict[str, dict[tuple[Any, ...], int]] = {}
        self.latest: dict[str, Any] = {}
        self.read: dict[str, Any] = {}
        self.intake: dict[str, Any] = {}
        self.failing: dict[str, list[Any]] | None = None

    @classmethod
    def grouped(cls, view: Any, unfinished: list[Any], source_ids: list[str]) -> _Reads:
        from engine import watch

        found = cls(view)
        for req in unfinished:
            if (source := req.data.get("intake")) is not None:
                found.unfinished.setdefault(source, []).append(req)
        found.tallies = view.tally_each("request", "intake", ("state", "scope", "intake_older"), among=source_ids)
        found.latest = watch.latest_runs(view)
        found.read = watch.worked_latest(view)
        found.failing = watch.failing_runs(view)
        for run in view.marked("watch_run", "looked_back_to"):
            if run.data.get("looked_back_to"):
                found.intake.setdefault(run.data["source"], run)
        return found

    @classmethod
    def of_one(cls, view: Any, source_id: str) -> _Reads:
        from engine import watch

        found = cls(view)
        found.unfinished[source_id] = [
            r for r in view.find("request", {"intake": source_id}) if r.data["state"] != "done"
        ]
        found.tallies[source_id] = view.tally("request", {"intake": source_id}, ("state", "scope", "intake_older"))
        runs = watch.runs_of(view, source_id)
        if runs:
            found.latest[source_id] = runs[-1]
        worked = [r for r in runs if r.data["outcome"] in ("ok", "baseline")]
        if worked:
            found.read[source_id] = worked[-1]
        if (taken := next((r for r in runs if r.data.get("looked_back_to")), None)) is not None:
            found.intake[source_id] = taken
        return found


def _source_progress(store: Any, cfg: Any, source: Any, now: datetime, reads: _Reads) -> SourceProgress:
    from engine import source_intake, watch

    view = reads.view
    progress = SourceProgress(source.id, source.label or source.id)
    held: dict[str, datetime | None] = {}
    first_held: dict[str, datetime | None] = {}
    first_blocker: str | None = None
    first_paused: str | None = None
    blocker: str | None = None
    paused: str | None = None
    # Whether a held request waits for the source's own go, and whether one waits for the workspace's first go.
    own_go = first_go = False
    first, history = progress.first_window, progress.history
    kept = {"first_window": first, "reach": history, "look_back": history}
    scopes_seen: set[str] = set()
    unfinished = reads.unfinished.get(source.id, [])
    for state in ("queued", "running", "needs_you", "failed"):
        for req in (r for r in unfinished if r.data.get("state") == state):
            data = req.data
            if data.get("dismissed"):
                continue
            scope = _scope(data)
            counts = kept[scope]
            counts.found += 1
            if scope != "first_window":
                scopes_seen.add(scope)
            if state == "failed":
                counts.failed += 1
            elif state == "running":
                counts.running += 1
            elif (why := _hold(data)) is not None:
                counts.held += 1
                if scope == "first_window":
                    first_held.setdefault(why[0], why[1])
                    if why[0] in _AUTOMATIC:
                        progress.first_held_auto += 1
                    if why[0] == BLOCKED and first_blocker is None:
                        first_blocker = req.id
                    if why[0] == PAUSE and first_paused is None:
                        first_paused = (data.get("cause") or {}).get("account")
                if scope != "first_window":
                    held.setdefault(why[0], why[1])
                    if why[0] == BLOCKED and blocker is None:
                        blocker = req.id
                    if why[0] == PAUSE and paused is None:
                        paused = (data.get("cause") or {}).get("account")
                    if why[0] == GO:
                        if _waits_on_first_go(data):
                            first_go = True
                        else:
                            own_go = True
            else:
                counts.waiting += 1
    for scope, count in _finished(view, source.id, reads.tallies.get(source.id, {})).items():
        kept[scope].found += count
        kept[scope].done += count
        if count and scope != "first_window":
            scopes_seen.add(scope)

    run = reads.intake.get(source.id)
    auth = (run.data.get("authorization") or {}) if run is not None else {}
    older = intake.older_read_of(run)
    back = intake.back_to_from(run) if run is not None else None
    progress.back_to = back.isoformat() if back else None
    first_entry, reach_entry = auth.get(intake.FIRST_WINDOW), auth.get(intake.REACH)
    if older:
        progress.reading = "reach" if older.get("reach") is not None else "look_back"
        progress.days = older.get("reach")
    elif scopes_seen:
        progress.reading = "reach" if "reach" in scopes_seen else "look_back"
        progress.days = int(reach_entry["days"]) if reach_entry and progress.reading == "reach" else None
    elif reach_entry:
        progress.reading, progress.days = "reach", int(reach_entry["days"])
    elif first_entry:
        days = int(first_entry["days"])
        progress.reading, progress.days = ("first_window", days) if days > 0 else ("from_now", 0)
    if older:
        progress.discovery = "finding"
        if older.get("gave_up"):
            held.setdefault(GAVE_UP, None)
        elif older.get("kind") in (*intake.CONTINUES, intake.SLICE_FAILED):
            until = datetime.fromisoformat(str(older["at"])) if older.get("at") else None
            # A page that couldn't be worked through here is tried again; it isn't the mail service that is waited for.
            held.setdefault(RETRY if older["kind"] == intake.SLICE_FAILED else CARRY_ON, until)
    elif progress.reading in ("reach", "look_back"):
        cap = int(reach_entry["max_items"]) if reach_entry and progress.reading == "reach" else None
        progress.discovery = "capped" if cap is not None and history.found >= cap else "finished"
    elif progress.reading in ("first_window", "from_now"):
        progress.discovery = "finished"

    reason = next((r for r in (*_PRIORITY, CARRY_ON, GAVE_UP) if r in held), None) if history.held or older else None
    if reason is None and progress.first_held_auto:
        # The days now are held by a limit, a pause or a retry: told as the source's hold, as one on older mail is.
        reason = next(r for r in _AUTOMATIC if r in first_held)
        held[reason] = first_held[reason]
        paused = paused or first_paused
    if reason is not None:
        progress.held_reason = reason
        progress.held_until = held[reason].isoformat() if held[reason] else None
        # The source's own go comes first: it starts only this source. The first go is named only when it is all that
        # waits.
        go = FIRST_GO_ITEM if first_go and not own_go else None
        progress.held_item = {BLOCKED: blocker, PAUSE: paused, GO: go}.get(reason)

    first_why = next((r for r in _PRIORITY if r in first_held), None)
    if first_why is not None:
        progress.first_hold = first_why
        progress.put_off = first_why == CHOICE and source_intake.full_read_later(cfg, store, source)
        progress.first_hold_until = first_held[first_why].isoformat() if first_held[first_why] else None
        progress.first_hold_item = {BLOCKED: first_blocker, PAUSE: first_paused}.get(first_why)
    latest = reads.latest.get(source.id)
    if latest is not None:
        outcome = str(latest.data["outcome"])
        progress.check = "ok" if outcome == "baseline" else outcome
        retry = latest.data.get("retry_at")
        progress.check_until = str(retry) if retry and outcome == "throttled" else None

    last = reads.read.get(source.id)
    progress.last_read_at = str(last.data["started_at"]) if last is not None else None
    progress.lately = watch.lately(store, cfg, source, progress.last_read_at, now)
    if source.enabled:
        unread = watch.unread(store, cfg, source, now, latest=latest, runs_of=reads.failing)
        if unread is not None:
            progress.read_state = unread.kind if unread.kind in ("offline", "throttled") else "failed"
        elif last is None:
            progress.read_state = "never"
        elif watch.stale_since(store, cfg, source, now, read=last):
            progress.read_state = "stale"
        elif watch.older_copy(view, source, read=last) is not None:
            progress.read_state = "older_copy"
        elif watch.quiet_since(store, cfg, source, now, read=last):
            progress.read_state = "quiet"
    _tell_phase(progress, older, source.enabled, run, latest)
    return progress


def _tell_phase(
    progress: SourceProgress, older: dict[str, Any] | None, enabled: bool, run: Any | None, latest: Any | None
) -> None:
    """Set the source's one phase (with why and until when while held) from the records `progress` already holds. A hold
    on the older mail wins; a source never read that the service asked to wait on is held too, with the time its read
    records. A source that is off is `off`: nothing is read, so nothing is said to wait, and nothing counts it as
    covered. `run` is the read that took the source in and `latest` its latest read."""
    if progress.reading in ("reach", "look_back"):
        done = not older and progress.discovery != "capped" and not progress.history.failed
        done = done and (progress.history.waiting + progress.history.running + progress.history.held) == 0
        progress.window = "complete" if done else "partial"
        if done and run is not None and run.data.get("older_finished_at"):
            progress.window_finished_at = str(run.data["older_finished_at"])
    progress.taken = int(older.get("taken") or 0) if older else 0
    progress.about = older.get("about") if older else None
    moving = (
        progress.first_window.running
        + progress.first_window.waiting
        + progress.history.running
        + progress.history.waiting
    ) > 0
    if not enabled:
        progress.phase = OFF
    elif older and older.get("kind") == "queued" and progress.held_reason is None:
        progress.phase = QUEUED
    elif progress.held_reason is not None:
        progress.phase, progress.until, progress.item = HELD, progress.held_until, progress.held_item
        progress.why = str(older["kind"]) if progress.held_reason == CARRY_ON and older else progress.held_reason
    elif latest is not None and latest.data["outcome"] in ("throttled", "offline"):
        # The latest check could not read the source (the service asked to wait, or there was no network): it is held
        # for that check, with the retry time its record keeps. `check_` tells it from a hold on older mail.
        retry = latest.data.get("retry_at")
        progress.phase, progress.why = HELD, f"check_{latest.data['outcome']}"
        progress.until = str(retry) if retry else None
    elif progress.last_read_at is None and not moving and progress.reading == "none":
        progress.phase = SAVED
    elif older or moving:
        progress.phase = READING if moving else DISCOVERING
    elif (
        progress.discovery == "capped"
        or progress.history.failed
        or progress.first_window.failed
        or progress.read_state in ("failed", "offline", "throttled")
    ):
        progress.phase = PARTIAL
    else:
        progress.phase = COMPLETE


def touched_families(store: Any, after: int, kinds: list[str]) -> list[str]:
    """The screen families the writes after ledger position `after` touch beyond what their kinds name: the sources,
    when a request that reads what a source brought in was written (the source says how far its reading is). A request
    of any other origin leaves them as they were."""
    if "request" not in kinds:
        return []
    view = store.read()
    changed = view.get_many("request", view.changed_ids(after, "request")).values()
    return ["watch"] if any(request.data.get("intake") for request in changed) else []


def source_progress(store: Any, cfg: Any, source: Any, now: datetime) -> SourceProgress:
    """One source's progress, worked out as `snapshot` works out each of its sources (for the account card)."""
    return _source_progress(store, cfg, source, now, _Reads.of_one(store.read(), source.id))


def snapshot(
    store: Any, cfg: Any, now: datetime, last_check: LastCheck | None = None, *, skip_off: bool = False
) -> Acquisition:
    """Where the reading stands now, from the records alone (read through the store, which also says which connectors
    exist). `last_check` is the kept result of the last check. With `skip_off` a source that is off is listed as off
    without its records being read, for a reader that leaves such a source out."""
    from engine import watch

    view = store.read()
    found = Acquisition(last_check=last_check)
    history = found.history
    finished: list[str] = []
    source_ids = [s.id for s in cfg.watch.sources]
    unfinished = view.requests_unfinished_for(source_ids)
    reads = _Reads.grouped(view, unfinished, source_ids)
    for source in cfg.watch.sources:
        if skip_off and not source.enabled:
            found.sources.append(SourceProgress(source.id, source.label or source.id, phase=OFF))
            continue
        progress = _source_progress(store, cfg, source, now, reads)
        found.sources.append(progress)
        if source.enabled and source.connector == watch.MAILBOX and watch.more_waits(reads.read.get(source.id)):
            found.new_mail.more.append(progress.label)
        found.first_window.add(progress.first_window)
        history.counts.add(progress.history)
        if progress.discovery == "finding":
            history.finding = True
        run = reads.intake.get(source.id)
        if run is not None and run.data.get("older_finished_at"):
            finished.append(str(run.data["older_finished_at"]))
    c = history.counts
    f = found.first_window
    first_left = f.waiting + f.running + sum(p.first_held_auto for p in found.sources)
    history.left = c.waiting + c.running + c.held + first_left
    history.active = history.finding or history.left > 0
    history.complete = not history.active and any(
        p.reading in ("reach", "look_back") and p.history.found > 0 for p in found.sources
    )
    if history.complete and finished:
        history.finished_at = max(finished)
    # A source that waits its turn behind a held one moves nothing, so it never hides the hold; only a read that carries
    # on between its slices does.
    between_slices = any(
        p.discovery == "finding" and p.held_reason is None and p.phase != QUEUED for p in found.sources
    )
    if history.active and c.running + f.running == 0 and c.waiting + f.waiting == 0 and not between_slices:
        stopped = next((p for p in found.sources if p.held_reason), None)
        if stopped is not None:
            history.stopped_reason, history.stopped_until = stopped.held_reason, stopped.held_until
            history.stopped_why = stopped.why
    found.standing = _standing(found.sources)
    for req in _new_mail(unfinished):
        state = _hold(req)
        if state is not None:
            found.new_mail.held += 1
        elif req["state"] == "running":
            found.new_mail.running += 1
        else:
            found.new_mail.waiting += 1
    return found


#: The reasons of a hold that wait on the person.
_PERSON_HOLDS = (CHOICE, GO, BLOCKED, PAUSE)


def unworked(progress: SourceProgress) -> int:
    """Items read from the source for the days now and not yet processed, never older mail's."""
    c = progress.first_window
    return c.waiting + c.running + (0 if progress.put_off else c.held)


def today_status(progress: SourceProgress) -> tuple[str, str | None, str | None, str | None]:
    """How the source stands for the day (one of `brief_coverage.STATUSES`), with why, until when and the item to open.
    The one judgment the Morning brief and the header both tell. Only the latest check and the work of the first window
    count; a hold on older mail does not, nor what the person put off. One failed check soon after a good read is no
    gap: the next one is due."""
    hold = None if progress.put_off else progress.first_hold
    if hold in _PERSON_HOLDS:
        return "needs_action", hold, progress.first_hold_until, progress.first_hold_item
    if progress.read_state == "failed":
        return "failed", None, None, None
    if progress.check in ("throttled", "offline"):
        return "waiting", f"check_{progress.check}", progress.check_until, None
    if progress.check == "never" or progress.last_read_at is None:
        return "waiting", None, None, None
    if progress.check == "failed" and not progress.lately:
        return "waiting", "check_failed", None, None
    if hold is not None:
        return "waiting", hold, progress.first_hold_until, None
    if unworked(progress):
        return "processing", None, None, None
    if progress.first_window.failed:
        return "partial", None, None, None
    return ("stale" if progress.read_state in ("stale", "older_copy", "quiet") else "current"), None, None, None


def _standing(sources: list[SourceProgress]) -> Standing:
    """The sources' phases in one (`Standing`). A source that is off takes no part: it is neither waited on nor
    covered."""
    sources = [p for p in sources if p.phase != OFF]
    held = [Hold(p.source, p.label, p.why or "", p.until, p.item) for p in sources if p.phase == HELD]
    phases = {p.phase for p in sources}
    phase = next((x for x in (HELD, READING, DISCOVERING, QUEUED, PARTIAL, SAVED, COMPLETE) if x in phases), "none")
    reads = [p.last_read_at for p in sources if p.last_read_at]
    return Standing(
        phase="reading" if phase in (DISCOVERING, QUEUED) else phase,
        held=held,
        queued=[p.label for p in sources if p.phase == QUEUED],
        partial=[p.label for p in sources if p.phase == PARTIAL],
        behind=[p.label for p in sources if today_status(p)[0] not in ("current", "processing")],
        last_read_at=max(reads) if reads else None,
    )


def _new_mail(unfinished: list[Any]) -> list[dict[str, Any]]:
    """The requests reading mail that arrived from now on: queued or running, never part of an intake."""
    out = []
    for state in ("queued", "running"):
        for req in (r for r in unfinished if r.data.get("origin") == "input" and r.data.get("state") == state):
            d = req.data
            if d.get("intake") or d.get("dismissed") or d.get("set_aside") or d.get("task") != "notes":
                continue
            out.append(d)
    return out


def current(store: Any, cfg: Any, now: datetime | None = None) -> Acquisition:
    """The snapshot of a store with its kept last check: what the screens' routes serve."""
    now = now or datetime.now(UTC)
    kept = load_last_check(store)
    found = snapshot(store, cfg, now, kept)
    found.last_check = latest_check(store, cfg, found, kept, now)
    return found
