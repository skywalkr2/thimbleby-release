"""Watchers (design 6.4): each source in `watch.yaml` is read on its schedule through its connector, compared with
what was seen last time, and every real difference is handed in for the assistant to read, like something the person
pasted, but marked as outside content.

- A source's first read is taken in quietly (`first_run: intake`, see `engine/source_intake.py`): nothing is reported
  as new one by one. `baseline` only notes what is there, so connecting a full folder doesn't hand in everything it
  holds; `recent` also hands in the last hours; `all` hands everything in.
- A changed item is handed in with a readable diff and its text now; a new one with its text; one that disappeared
  from a complete listing, as gone (unless the source turns that off).
- No network is not a failure and files nothing. A source that fails `failures_before_asking` reads in a row files one
  question to the person, not one per read; a read that works again ends it.
"""

from __future__ import annotations

import contextlib
import difflib
import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import time
import unicodedata
from collections.abc import Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from engine import audience, clock, entry_rules, message_copies, provenance, version_choices, versions
from engine.app_log import log_place
from engine.connectors import (
    CAPTURE,
    COMPUTER_FAULTS,
    CORE,
    Connector,
    ConnectorContext,
    ConnectorError,
    FirstWindow,
    SourceItem,
    Unreadable,
    UnreadFile,
    checked_poll,
    declared_reads,
    feed_keys,
    reads,
    skipped_counts,
    unreadable_dicts,
)
from engine.data_levels import DATA_LEVELS, data_level_of
from engine.data_levels import data_level_source as data_level_source
from engine.data_levels import side_data_level as side_data_level
from engine.extract.attached import with_files_read
from engine.gate import reason_code
from engine.html_text import as_text
from engine.intake import mail_times
from engine.language_words import language_words
from engine.local_day import zone_of
from engine.names import People
from engine.net import AnswerTooLarge
from engine.own_accounts import own_names
from engine.plain_errors import reason_of
from engine.records import WatchRun
from engine.route_words import said
from engine.sides import word
from engine.state_file import write_whole
from engine.storage import StoreError, WriteContext, quiet_reads
from engine.storage.store import id_number
from engine.triage import classify, classify_placed
from engine.web_address import readable

#: The name a close carries when the change is to an older copy of a document's versions.
VERSION_RULE = "Older version"
#: The name a close carries when an item's content matches a version of that same item seen before.
CAME_BACK_RULE = "Older version came back"
_WATCHER = WriteContext(actor="watcher", trust="untrusted", op="watch.read")
_SORTER = WriteContext(actor="engine", trust="trusted", op="watch.sort")
#: Lines of unchanged text shown around each change in a diff.
CONTEXT_LINES = 2
#: What a request waits on when it has just been handed in and the assistant is about to take it.
STARTING = "With the assistant, starting now"

log = logging.getLogger(__name__)


@dataclass
class Result:
    source: str
    outcome: str
    new: list[str] = field(default_factory=list)  # request ids handed in
    changed: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    taken_in: list[str] = field(default_factory=list)  # request ids a first read took in quietly (not reported as new)
    problem: str | None = None
    note: str | None = None  # something to tell the person that isn't a problem with the source
    late_window: bool = False  # mail dated inside the source's first import window reached it after its first read
    held: list[str] = field(default_factory=list)  # items a folder read lacked that were not taken as removed (held)
    known: int = 0  # how many items the source held before the read, for the share a hold is judged by
    unreadable: list[Unreadable] = field(default_factory=list)  # items the comparison couldn't read, set aside


#: Where an absence calendar's read keeps the names that matched nobody, in the read's saved state.
ABSENCE_NAMES = "absence_names"

_reading: dict[tuple[str, str], threading.Lock] = {}
_reading_guard = threading.Lock()


def _read_lock(ws: Any, source_id: str) -> threading.Lock:
    """The one lock for a source in a workspace, shared by every caller in this process."""
    with _reading_guard:
        return _reading.setdefault((str(ws.db_path), source_id), threading.Lock())


def connectors(store: Any) -> dict[str, Connector]:
    """Every connector this install has: the core's and running plugins'."""
    return {**CORE, **store.plugins.connectors()}


class AddonMissing(ConnectorError):
    """The connector a source names isn't running here. The detail says which add-on and what to do, so no other
    advice is added to it."""

    def __init__(self, detail: str) -> None:
        super().__init__("not_found", detail)
        self.kind = "addon"  # type: ignore[assignment]


def missing_connector(store: Any, cfg: Any, connector: str) -> str:
    """Why a source's connector isn't running, and what to do, in plain words: the add-on that provides it isn't
    installed, is turned off, or stopped; or this install has nothing by that name."""
    plugin = connector.split("/", 1)[0] if "/" in connector else ""
    if not plugin:
        return _said("sources.missing.no_plugin")
    host = store.plugins
    status = getattr(host, "status", {}).get(plugin)
    if plugin not in getattr(host, "candidates", {}):
        return _said("sources.missing.not_installed", plugin=plugin)
    if plugin not in cfg.workspace.plugins.enabled:
        return _said("sources.missing.turned_off", plugin=plugin)
    if status is not None and status.state == "disabled":
        return _said("sources.missing.stopped", plugin=plugin, reason=status.reason)
    return _said("sources.missing.not_read", plugin=plugin)


#: What a read that found nothing new has of its own: its time, how long it took, and what the source and the connector
#: said of the moment. `_OWN_NONE` is what it handed in: nothing.
_OWN_FACTS = ("seconds", "state", "generated_at", "last_change_seen")
_OWN_NONE = {"new": 0, "changed": 0, "removed": 0, "unsorted": None}
#: What a read that worked says about the source beyond that: one that says anything else than the read before it is
#: news, and gets a run record.
_SAID_OF_SOURCE = (
    "unreadable",
    "skipped",
    "readable",
    "old_data",
    "older_copy",
    "copy_made_at",
    "removal_hold",
    "freshness_verified",
)


def _as_last_read(view: Any, runs: list[Any]) -> list[Any]:
    """Runs as the latest reads of their sources left them: a run followed by reads that found nothing new says the
    time of the last of those, and what that read had of its own. Everything else is the run record's."""
    if not runs:
        return runs
    asked = [(run.data["source"], run.id) for run in runs]
    quiet = view.derived(("quiet reads", *asked), lambda: quiet_reads.latest(view, asked))
    if not quiet:
        return runs
    out = []
    for run in runs:
        if run.id not in quiet:
            out.append(run)
            continue
        at, facts = quiet[run.id]
        nothing = {"outcome": "ok", **_OWN_NONE} if run.data["outcome"] in _WORKED else {}
        out.append(replace(run, data={**run.data, **nothing, **facts, "started_at": at}))
    return out


def last_run(store: Any, source: str) -> Any | None:
    """The latest try at a source and what came of it."""
    return _last_run(store.read(), source)


def _last_run(view: Any, source: str) -> Any | None:
    found = view.last_watch_run(source)
    return None if found is None else _as_last_read(view, [found])[0]


def runs_of(view: Any, source: str) -> list[Any]:
    """The runs of a source, in the order they were made, each as the last read that said the same left it."""
    return _as_last_read(view, view.find("watch_run", {"source": source}))


def problem_text(store: Any, source: str) -> str | None:
    """Why the latest try at a source failed and what to do about it, in plain words; None when it didn't fail."""
    last = last_run(store, source)
    if last is None or last.data["outcome"] != "failed":
        return None
    kind = last.data.get("error_kind") or ""
    return problem_sentence(
        plain_what(kind, last.data.get("error"), bool(last.data.get("error_own"))),
        advice_for(kind, last.data.get("error_advice")),
    )


def last_read(store: Any, source: str) -> Any | None:
    """The latest run that actually read the source (not one that found no network or failed)."""
    return worked_latest(store.read()).get(source)


def latest_runs(view: Any) -> dict[str, Any]:
    """The latest run of each source, by source, built once for a read scope."""
    return view.derived(
        "the latest run of each source", lambda: _each_as_last_read(view, view.latest_by("watch_run", "source", "id"))
    )


def _each_as_last_read(view: Any, runs: dict[str, Any]) -> dict[str, Any]:
    return dict(zip(runs, _as_last_read(view, list(runs.values())), strict=True))


def failing_runs(view: Any) -> dict[str, list[Any]]:
    """The runs of every source whose latest run did not read it, by source, in the order they were made: found in one
    statement for all such sources, and built once for a read scope. `unread` takes a source's runs from it, so a
    computer that is offline costs one read for all its sources, not one for each."""

    def build() -> dict[str, list[Any]]:
        ids = sorted(s for s, run in latest_runs(view).items() if run.data["outcome"] in _NOT_READ)
        found: dict[str, list[Any]] = {}
        if ids:
            for run in view.find_any("watch_run", "source", ids):
                found.setdefault(run.data["source"], []).append(run)
        return found

    return view.derived("the runs of each source whose latest run did not read it", build)


def worked_latest(view: Any) -> dict[str, Any]:
    """The latest run of each source that actually read it, by source, built once for a read scope: a source whose
    latest run read it is answered by that run, and only when some source's latest run did not is the index walked again
    for the runs that did."""

    def build() -> dict[str, Any]:
        latest = latest_runs(view)
        found = {source: run for source, run in latest.items() if run.data["outcome"] in ("ok", "baseline")}
        if len(found) < len(latest):
            found = _each_as_last_read(
                view, view.latest_by("watch_run", "source", "id", only=("outcome", ("ok", "baseline")))
            )
        return found

    return view.derived("the latest worked run of each source", build)


#: The core's plain mailbox connector, and where its state keeps the new messages a read left for the next.
MAILBOX = "mailbox"
_MORE = "waiting"

#: The outcomes of a run that read the source.
_WORKED = ("ok", "baseline")

#: The outcomes of a run that did not read the source: it failed, found no network, or was told to wait.
_NOT_READ = ("failed", "offline", "throttled")


@dataclass(frozen=True)
class Unread:
    """A source that has been failing for longer than its usual gap: when it was last read (or first tried, when it
    never was), the kind of failure and what went wrong with what to do, in plain words."""

    since: str
    kind: str
    problem: str
    days: int = 0  # for old data: how many days old it is


#: The colors a calendar's mark can have, in the order the app gives them to calendars the person gave none.
CALENDAR_COLORS = ("blue", "teal", "green", "orange", "red", "pink", "purple", "gray")


def calendar_colors(cfg: Any, declared: Any) -> dict[str, str]:
    """The color of each calendar source's mark on the schedule, by source id: the one the person picked, else the first
    color of the list no calendar holds yet, so the first eight calendars never share one (after that the list starts
    over). A source that isn't a calendar has none."""
    from engine.connectors import reads

    calendars = [s for s in cfg.watch.sources if "calendar" in reads(s.connector, declared)]
    taken = [s.color for s in calendars if s.color]
    out: dict[str, str] = {}
    spare = [c for c in CALENDAR_COLORS if c not in taken]
    given = 0
    for source in calendars:
        if source.color:
            out[source.id] = source.color
            continue
        out[source.id] = spare[given] if given < len(spare) else CALENDAR_COLORS[given % len(CALENDAR_COLORS)]
        given += 1
    return out


def interval_minutes(store: Any, cfg: Any, source: Any) -> int:
    """How often a source is read, in minutes: its own interval when one was set by hand, else the mail or calendar
    interval the settings give, whatever add-on made the source. A source that reads neither uses the mail one."""
    if source.every_minutes:
        return int(source.every_minutes)
    return int(cfg.watch.calendar_read_minutes if is_calendar(store, source) else cfg.watch.mail_read_minutes)


def is_calendar(store: Any, source: Any) -> bool:
    """Whether a source reads a calendar, and no mail."""
    return reads(source.connector, declared_reads(connectors(store))) == ["calendar"]


def lately(store: Any, cfg: Any, source: Any, at: str | None, now: datetime) -> bool:
    """Whether a time is so recent that one failed read after it is not yet a gap: within `watch.unread_gap_factor`
    times the source's own read interval, the time `unread` gives a run of failures too."""
    if not at:
        return False
    allowed = timedelta(minutes=interval_minutes(store, cfg, source) * cfg.watch.unread_gap_factor)
    return now - datetime.fromisoformat(at) <= allowed


#: A latest run or latest read the caller has not looked up (None means it looked and there is none).
_NOT_LOOKED_UP: Any = object()


def unread(
    store: Any,
    cfg: Any,
    source: Any,
    now: datetime,
    *,
    latest: Any = _NOT_LOOKED_UP,
    runs_of: dict[str, list[Any]] | None = None,
) -> Unread | None:
    """Whether a source that is on has been failing for longer than `watch.unread_gap_factor` times its own read
    interval, counted from its first failed read in the current run of failures (so one failed read after a long quiet
    gap is not yet a failure). It says `since` the last good read (its first try when it never had one). A read that
    found no network or was throttled neither starts nor ends a failure, so a source that is only offline is never
    reported. A caller that asks for many sources passes `runs_of` (`failing_runs`), read once for all of them."""
    if not source.enabled:
        return None
    # With the latest run known: a source with no run, or whose latest run read it, is not failing.
    if latest is not _NOT_LOOKED_UP and (latest is None or latest.data["outcome"] not in _NOT_READ):
        return None
    if latest is _NOT_LOOKED_UP:
        newest = latest_runs(store.read()).get(source.id)  # built once for a read scope, not once for each source
        if newest is None or newest.data["outcome"] not in _NOT_READ:
            return None
    runs = (runs_of or {}).get(source.id) or store.read().find("watch_run", {"source": source.id})
    failing = next((r for r in reversed(runs) if r.data["outcome"] not in ("offline", "throttled")), None)
    if failing is None or failing.data["outcome"] != "failed":
        return _unread_for_waiting(store, cfg, source, runs, now)
    read = last_read(store, source.id)
    since = str((read or runs[0]).data["started_at"])
    began = failing
    for earlier in reversed(runs[: runs.index(failing)]):
        if earlier.data["outcome"] in ("offline", "throttled"):
            continue
        if earlier.data["outcome"] != "failed":
            break
        began = earlier
    if now - datetime.fromisoformat(str(began.data["started_at"])) <= timedelta(
        minutes=interval_minutes(store, cfg, source) * cfg.watch.unread_gap_factor
    ):
        return None
    kind = failing.data.get("error_kind") or ""
    problem = problem_sentence(
        plain_what(kind, failing.data.get("error"), bool(failing.data.get("error_own"))),
        advice_for(kind, failing.data.get("error_advice")),
    )
    return Unread(since=since, kind=kind, problem=problem)


def _unread_for_waiting(store: Any, cfg: Any, source: Any, runs: list[Any], now: datetime) -> Unread | None:
    """A source whose latest reads found no network or were told to wait for longer than the gap its own interval allows
    (`watch.unread_gap_factor` times it, from the first try of the current run of waits): it is named,
    with when it was last read and why, never as failing. Shorter than the gap it is only a source that waited."""
    if not runs or runs[-1].data["outcome"] not in ("offline", "throttled"):
        return None
    kind = runs[-1].data["outcome"]
    read = last_read(store, source.id)
    since = str((read or runs[0]).data["started_at"])
    # The gap is counted from the first try of the current run of waits, as for failed reads: a computer that slept
    # through its reads and wakes with no network isn't named at its first try.
    began = runs[-1]
    for run in reversed(runs):
        if run.data["outcome"] not in ("offline", "throttled"):
            break
        began = run
    if now - datetime.fromisoformat(str(began.data["started_at"])) <= timedelta(
        minutes=interval_minutes(store, cfg, source) * cfg.watch.unread_gap_factor
    ):
        return None
    return Unread(since=since, kind=kind, problem=word(cfg, f"read.unread_{kind}"))


def stale_since(store: Any, cfg: Any, source: Any, now: datetime, *, read: Any = _NOT_LOOKED_UP) -> str | None:
    """When a source that is on was last read, when that was more than `watch.stale_after_hours` ago, so a screen that
    would say nothing needs the person names it. None for a source that is off, one never read (it is not read yet, a
    state of its own) and one read within the time."""
    if not source.enabled:
        return None
    if read is _NOT_LOOKED_UP:
        read = last_read(store, source.id)
    if read is None:
        return None
    since = str(read.data["started_at"])
    if now - datetime.fromisoformat(since) <= timedelta(hours=cfg.watch.stale_after_hours):
        return None
    return since


def _is_old(source: Any, generated_at: str | None, now: datetime) -> bool:
    """Whether the data a source says it was made at is older than its normal refresh (`data_fresh_hours`). A source
    that says no time, or one that can't be read, is not old: nothing is known."""
    if not generated_at:
        return False
    try:
        made = datetime.fromisoformat(generated_at.replace("Z", "+00:00"))
    except ValueError:
        return False
    if made.tzinfo is None:
        return False
    return now - made > timedelta(hours=source.data_fresh_hours)


@dataclass(frozen=True)
class OldData:
    """A source whose latest read served data older than its normal refresh: when the data was made and how many whole
    days old it is now."""

    generated_at: str
    days: int


def old_data(store: Any, cfg: Any, source: Any, now: datetime) -> OldData | None:
    """The old-data state of a source that is on: its latest read served data stamped older than `data_fresh_hours`,
    and it still is. None for a source that is off, one never read, one whose data says no time, and one that is fresh.
    A source that is failing is the unread line's, not this one's."""
    if not source.enabled:
        return None
    read = last_read(store, source.id)
    if read is None or not read.data.get("old_data") or not read.data.get("generated_at"):
        return None
    made = str(read.data["generated_at"])
    if not _is_old(source, made, now):
        return None
    return OldData(made, max(1, (now - datetime.fromisoformat(made)).days))


def worked_runs(view: Any, source_id: str) -> list[Any]:
    """The reads of a source that worked, in the order they were made."""
    return [r for r in runs_of(view, source_id) if r.data["outcome"] in ("ok", "baseline")]


@dataclass(frozen=True)
class OlderCopy:
    """A source whose latest read served an older copy that nothing was compared with: when that copy was made (none
    when the read didn't say), when the newer copy was last read, and the run to accept it on."""

    made_at: str | None
    newer_seen_at: str | None
    run: str


def older_copy(view: Any, source: Any, *, read: Any = _NOT_LOOKED_UP) -> OlderCopy | None:
    """The older-copy state of a source that is on: its latest read served a copy made before the newest one it has
    served, and the person hasn't chosen to use that copy from now on. None for a source that is off, one whose latest
    read was an ordinary one, and one whose older copy was accepted."""
    if not source.enabled:
        return None
    worked = None
    if read is _NOT_LOOKED_UP:
        read = worked_latest(view).get(source.id)
    if read is None or not read.data.get("older_copy") or read.data.get("copy_baseline"):
        return None
    if worked is None:
        worked = worked_runs(view, source.id)
    newest = newest_copy_mark(worked)
    newer = next(
        (
            str(r.data["started_at"])
            for r in reversed(worked)
            if not r.data.get("older_copy") and newest is not None and _moment(r.data.get("generated_at")) == newest
        ),
        None,
    )
    made = read.data.get("copy_made_at")
    return OlderCopy(str(made) if made else None, newer, read.id)


def quiet_since(store: Any, cfg: Any, source: Any, now: datetime, *, read: Any = _NOT_LOOKED_UP) -> str | None:
    """When the newest file of a watched folder was changed, when that is longer ago than the source's own read
    interval times `watch.unread_gap_factor`, and at least `watch.stale_after_hours`, and the source can't say its data
    is fresh. A folder that has no new file says only that: whether it is still being kept in step with its cloud drive
    can't be seen from here, so it is never "nothing new" and never verified coverage. None for a source that is off,
    one that isn't a folder, one whose latest read wasn't whole, one that verifies its own freshness, and one that
    changed lately."""
    if not source.enabled or source.connector not in versions.FOLDER_CONNECTORS:
        return None
    if read is _NOT_LOOKED_UP:
        read = last_read(store, source.id)
    if read is None or read.data.get("freshness_verified") or read.data.get("readable") is False:
        return None
    changed = _moment(read.data.get("last_change_seen"))
    if changed is None:
        return None
    # The gap is the source's own allowance, never less than a day (`watch.stale_after_hours`): a folder is quiet
    # after a day without a new file, not minutes after its last one.
    gap = max(
        timedelta(minutes=interval_minutes(store, cfg, source) * cfg.watch.unread_gap_factor),
        timedelta(hours=cfg.watch.stale_after_hours),
    )
    if now - changed <= gap:
        return None
    return changed.isoformat()


def expected_change_missing(store: Any, cfg: Any, source: Any, now: datetime) -> str | None:
    """When a source that expects change (`expect_change_days`) last had any, if that is longer ago than the days it
    expects: the newest time its latest read found on an item, or the latest read that handed something in, whichever
    is later. None when it expects none, or change came in time."""
    if not source.enabled or not source.expect_change_days:
        return None
    read = last_read(store, source.id)
    if read is None:
        return None
    moments = [m for m in (_moment(read.data.get("last_change_seen")),) if m is not None]
    for run in reversed(store.read().find("watch_run", {"source": source.id})):
        if run.data["outcome"] in ("ok", "baseline") and (run.data.get("new") or run.data.get("changed")):
            if (made := _moment(run.data["started_at"])) is not None:
                moments.append(made)
            break
    if not moments:
        return None
    latest = max(moments)
    if now - latest <= timedelta(days=source.expect_change_days):
        return None
    return latest.isoformat()


@dataclass(frozen=True)
class RemovalHold:
    """A folder read that was held instead of taken as removals: how many files it lacked, how many it held before,
    since when, and whether the person chose to wait for them to come back."""

    count: int
    known: int
    since: str
    waiting: bool
    run: str


def removal_hold(view: Any, source: Any) -> RemovalHold | None:
    """What a source's latest read held back, if anything, for a source that is on."""
    if not source.enabled:
        return None
    read = worked_latest(view).get(source.id)
    held = (read.data.get("removal_hold") if read is not None else None) or None
    if not held or not held.get("keys"):
        return None
    return RemovalHold(
        len(held["keys"]),
        int(held.get("known") or 0),
        str(held.get("since") or read.data["started_at"]),
        held.get("answered") == "wait",
        read.id,
    )


def confirm_removals(ws: Any, store: Any, cfg: Any, source_id: str, now: datetime | None = None) -> list[str]:
    """The person's answer "They were removed": hand in the removals a read held back, now. Returns the requests made.
    Nothing happens when nothing is held. The files that came back since stay as they are."""
    now = now or datetime.now(UTC)
    source = next((s for s in cfg.watch.sources if s.id == source_id), None)
    if source is None:
        raise StoreError(_said("sources.no_source", source=source_id))
    with _read_lock(ws, source_id):
        held = removal_hold(store.read(), source)
        if held is None:
            return []
        run = store.read().get("watch_run", held.run)
        keys = list(run.data["removal_hold"]["keys"])
        seen = {
            s.data["key"]: s
            for s in store.read().find("snapshot", {"source": source_id})
            if not s.data["gone"] and s.data["key"] in keys
        }
        made = _conclude_removals(ws, store, cfg, source, seen, [k for k in keys if k in seen], now, False)
        with store.transaction() as tx:
            tx.update(
                "watch_run",
                run.id,
                {"removal_hold": None, "removed": int(run.data.get("removed") or 0) + len(made)},
                WriteContext(actor="pm", trust="trusted", op="watch.removals_confirmed"),
                read_version=store.read().get("watch_run", run.id).version,
            )
        return made


def wait_for_files(store: Any, cfg: Any, source_id: str) -> bool:
    """The person's answer "Wait for them to come back": the hold stays and says no more. Returns whether one was
    held."""
    source = next((s for s in cfg.watch.sources if s.id == source_id), None)
    if source is None:
        raise StoreError(_said("sources.no_source", source=source_id))
    held = removal_hold(store.read(), source)
    if held is None:
        return False
    run = store.read().get("watch_run", held.run)
    with store.transaction() as tx:
        tx.update(
            "watch_run",
            run.id,
            {"removal_hold": {**run.data["removal_hold"], "answered": "wait"}},
            WriteContext(actor="pm", trust="trusted", op="watch.removals_wait"),
            read_version=run.version,
        )
    return True


def more_waits(run: Any | None) -> bool:
    """Whether a source's read left new messages for the next one: a core mailbox takes the newest first, up to the
    most one read takes, and keeps where the rest are in its state. None of it is lost while the rest waits: the state
    of the last read that worked is what the next starts from."""
    return (
        run is not None and run.data["outcome"] in ("ok", "baseline") and bool((run.data.get("state") or {}).get(_MORE))
    )


def due(store: Any, cfg: Any, now: datetime) -> list[str]:
    """Sources that are on and whose time has come: a source whose last read left new messages behind is due at once."""
    found = []
    for source in cfg.watch.sources:
        if not source.enabled:
            continue
        last = last_run(store, source.id)
        started = datetime.fromisoformat(str(last.data["started_at"])) if last else None
        retry_at = last.data.get("retry_at") if last else None
        if retry_at:
            # The service asked to wait: the source is read again when that time comes, not a whole interval later.
            if now < datetime.fromisoformat(str(retry_at)):
                continue
        elif (
            started is not None
            and now - started < timedelta(minutes=interval_minutes(store, cfg, source))
            and not (source.connector == MAILBOX and more_waits(last))
        ):
            continue
        found.append(source.id)
    return sent_mail_first(cfg, found)


def sent_mail_first(cfg: Any, sources: list[str]) -> list[str]:
    """These sources with the person's sent mail before the rest, so an answer read in the same pass is known to be
    one."""
    from engine.own_conversations import sending

    theirs = sending(cfg)
    return sorted(sources, key=lambda source: source not in theirs)


def next_retry_in(store: Any, cfg: Any, now: datetime) -> float | None:
    """Seconds until the earliest wait a service asked for runs out on a source that is on, 0 when one has run out
    already and the source hasn't been read since; None when no source is waiting."""
    soonest: float | None = None
    for source in cfg.watch.sources:
        if not source.enabled:
            continue
        last = last_run(store, source.id)
        retry_at = last.data.get("retry_at") if last else None
        if not retry_at:
            continue
        left = max(0.0, (datetime.fromisoformat(str(retry_at)) - now).total_seconds())
        soonest = left if soonest is None else min(soonest, left)
    return soonest


def failures_in_a_row(store: Any, source: str) -> int:
    count = 0
    for run in reversed(store.read().find("watch_run", {"source": source})):
        if run.data["outcome"] in ("offline", "throttled"):
            continue
        if run.data["outcome"] != "failed":
            break
        count += 1
    return count


def refresh(ws: Any, store: Any, cfg: Any, source_id: str, now: datetime | None = None, router: Any = None) -> Result:
    """Read one source now, compare and hand in what changed. Returns what happened. A source is never read twice at
    the same moment: when another read of it is under way this one does nothing and says so (outcome "busy"). The
    router makes the assistant's sorting run for mail the rules can't place; left out, one is made when it is needed."""
    if not any(s.id == source_id for s in cfg.watch.sources):
        raise StoreError(_said("sources.no_source", source=source_id))
    lock = _read_lock(ws, source_id)
    if not lock.acquire(blocking=False):
        return Result(source_id, "busy", note=_said("sources.busy"))
    try:
        result = _refresh(ws, store, cfg, source_id, now, router)
    finally:
        lock.release()
    _follow_account_answer(ws, store, cfg, source_id, now, router)
    return result


def _follow_account_answer(ws: Any, store: Any, cfg: Any, source_id: str, now: Any, router: Any) -> None:
    """After a source's first read, give it the answer already given to the full-read question for its account (outside
    the read lock, which the read of older mail takes). A failure here never fails the read."""
    from engine import source_intake

    try:
        source_intake.follow_account_answer(ws, store, cfg, source_id, now, router)
    except Exception:  # the source keeps its open question, which the person can still answer
        log.exception("applying the account's full-read answer to %s failed", source_id)


def _refresh(ws: Any, store: Any, cfg: Any, source_id: str, now: datetime | None, router: Any = None) -> Result:
    now = now or datetime.now(UTC)
    clock = time.monotonic()
    source = next((s for s in cfg.watch.sources if s.id == source_id), None)
    if source is None:
        raise StoreError(_said("sources.no_source", source=source_id))
    runs = runs_of(store.read(), source.id)
    worked = [r for r in runs if r.data["outcome"] in ("ok", "baseline")]
    # A read that failed keeps nothing, so the next one starts from the last read that worked; one the service cut
    # short before it gave anything says what it learned (which message it was cut short on), and that is the start.
    start = next((r for r in reversed(runs) if r.data["outcome"] in ("ok", "baseline") or r.data.get("state")), None)
    state = dict(start.data.get("state") or {}) if start is not None else {}
    connector = connectors(store).get(source.connector)
    try:
        if connector is None:
            raise AddonMissing(missing_connector(store, cfg, source.connector))
        try:
            settings = connector.settings.model_validate(source.settings)
        except ValidationError as err:
            first = err.errors()[0]
            where = ".".join(str(p) for p in first["loc"]) or "settings"
            raise AddonMissing(
                _said("sources.settings_dont_fit", where=where, reason=reason_of(first), advice=advice_for("no_access"))
            ) from None
        window = _first_window(source, now) if not worked else None
        poll = _poll(store, connector, settings, state, ws, cfg, now, source.account, window)
    except ConnectorError as err:
        return _failed_read(store, cfg, source, err, now, clock)
    if poll.stopped is not None and not (poll.items or poll.unreadable):
        return _failed_read(store, cfg, source, poll.stopped, now, clock, poll.state)
    if source.holds == "absence":
        return _read_absence(store, cfg, source, poll, settings, now, clock)
    if _served_older_copy(worked, poll.generated_at):
        return _record_older_copy(store, source, worked, poll, now, clock)
    if worked and _is_old(source, poll.generated_at, now):
        return _record_stale_copy(store, source, worked, poll, now, clock)
    read_before = any(
        r.data["outcome"] in ("ok", "baseline") for r in store.read().find("watch_run", {"source": source.id})
    )
    old = _is_old(source, poll.generated_at, now)
    # The first fresh read after one that served old data brings in what it missed together.
    catching_up = bool(worked) and bool(worked[-1].data.get("old_data")) and not old
    from engine import capture

    # A capture folder holds the person's own words: everything in it is handed in, the first read included.
    own = capture.is_capture(source)
    taking_in = not read_before and not own and source.first_run == "intake"
    baseline = not read_before and not own and source.first_run in ("baseline", "recent", "intake")
    recent = timedelta(hours=source.first_run_hours) if baseline and source.first_run == "recent" else None
    mine = capture.own_mail_keys(cfg, source, poll.items)
    if own:
        result = capture.compare(ws, store, cfg, source, poll, now)
    elif mine:
        # Mail the person put in a capture folder or sent to a capture address from their own address is their own
        # words; everything else the source read goes through the ordinary comparison, as outside content.
        rest = replace(poll, items=[i for i in poll.items if i.key not in mine])
        result = _compare(ws, store, cfg, source, rest, now, baseline, recent, router, catching_up)
        taken = capture.compare(
            ws,
            store,
            cfg,
            source,
            replace(poll, items=[i for i in poll.items if i.key in mine], complete=poll.complete),
            now,
            everything={i.key for i in poll.items},
        )
        result.new.extend(taken.new)
        result.changed.extend(taken.changed)
        result.unreadable.extend(taken.unreadable)
    else:
        from engine import source_intake as _intake

        late = None if baseline else _intake.first_window_of(store, source.id)
        result = _compare(ws, store, cfg, source, poll, now, baseline, recent, router, catching_up, late)
    if result.unreadable:
        # What the comparison set aside is recorded and told like what the connector couldn't read.
        poll = replace(poll, unreadable=[*poll.unreadable, *result.unreadable])
    if source.connector in FILE_FOLDERS:
        poll = replace(poll, state=_unread_state(poll))
    from engine import source_entries, source_intake

    in_part = {u.key for u in poll.unreadable}  # an item both listed and unreadable is listed only in part
    source_entries.keep(store, cfg, source, poll.items, now, _dates_to(source, poll), in_part)

    covers = source_intake.from_now_covers(ws, store, cfg, source) if taking_in else None
    from_now = covers is not None
    back_to = (
        source_intake.looked_back_to(source, poll.items, now, poll.capped or bool(poll.state.get("capped")))
        if taking_in
        else None
    )
    if from_now and back_to is not None:
        back_to = now.astimezone(UTC).date()  # nothing older than this read was looked at
    # A first read that stopped at its cap part-way through a day: that day's earlier mail is read by the older reads.
    partial = (
        source_intake.partial_day(source, poll.items, now, poll.capped or bool(poll.state.get("capped")))
        if back_to is not None and not from_now
        else None
    )
    _record(
        store,
        source.id,
        now,
        clock,
        "baseline" if baseline else "ok",
        new=len(result.new),
        changed=len(result.changed),
        removed=len(result.removed),
        unsorted=result.note,
        unreadable=unreadable_dicts(poll.unreadable[:_UNREAD_RECORDED]),
        skipped=skipped_counts(poll.unreadable),
        state=poll.state,
        generated_at=poll.generated_at,
        **_read_facts(poll, old),
        removal_hold=_hold_of(store, source, result, now),
        old_data=old,
        looked_back_to=back_to.isoformat() if back_to else None,
        **({"partial_day": partial.isoformat()} if partial else {}),
        asks_full_read=bool(back_to),
        **({"from_now": back_to.isoformat(), "from_now_covers": covers} if from_now and back_to and covers else {}),
    )
    if taking_in:
        result.taken_in = source_intake.take_in(ws, store, cfg, source, now, router, back_to, from_now)
    elif result.late_window:
        result.taken_in = source_intake.take_late(ws, store, cfg, source, now, router)
    _close_question(store, source.id)
    _tell_unreadable(store, cfg, source, poll.unreadable, now)
    if baseline:
        # A mail account's first read is followed by a sample of its newest headers (no assistant work, nothing handed
        # in); the rest of the year is read later in the account's lane.
        from engine import mail_headers

        headers_before = back_to + timedelta(days=1) if partial else back_to  # the whole of a day read in part
        mail_headers.read_after_first(ws, store, cfg, source, now, clock, headers_before)
    _after_mail(ws, store, cfg, now)
    result.outcome = "baseline" if baseline else "ok"
    if poll.stopped is not None:
        # The service cut the read short: what it gave is kept as a read of its own, above, and the stop is recorded
        # after it, so the source says so and is read again at its usual time, from where this read got to.
        failed = _failed_read(store, cfg, source, poll.stopped, now, clock)
        result.outcome, result.problem = failed.outcome, failed.problem
    return result


def _moment(value: Any) -> datetime | None:
    """A time a source or a saved read gave, as an aware time; none when it says none or can't be read."""
    if isinstance(value, datetime):
        made = value
    else:
        try:
            made = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    return made if made.tzinfo is not None else None


def _read_facts(poll: Any, old: bool) -> dict[str, Any]:
    """Three facts a read keeps apart: `readable` (it listed everything the source holds), `last_change_seen` (the
    newest time on any item it found) and `freshness_verified` (the source gave its own time, and the data was not
    old). Sync failure is never inferred from the age of the items alone."""
    seen = [m for i in poll.items if (m := _moment(i.changed_at)) is not None]
    return {
        "readable": bool(poll.complete),
        "last_change_seen": max(seen).isoformat() if seen else None,
        "freshness_verified": bool(poll.generated_at) and not old,
    }


def _hold_of(store: Any, source: Any, result: Result, now: datetime) -> dict[str, Any] | None:
    """What a folder read holds back: the items it lacked that were not taken as removed, with how many items the
    folder held, since when it was held and whether the person chose to wait. None when nothing is held."""
    if not result.held:
        return None
    before = last_run(store, source.id)  # this source's own latest run, so its read looks at no other source
    if before is not None and before.data["outcome"] not in ("ok", "baseline"):
        before = last_read(store, source.id)
    prior = (before.data.get("removal_hold") if before is not None else None) or {}
    same = bool(prior) and set(result.held) <= set(prior.get("keys") or [])
    return {
        "keys": sorted(result.held),
        "known": result.known,
        "since": prior["since"] if same and prior.get("since") else now.isoformat(),
        "answered": prior.get("answered") if same else None,
    }


def newest_copy_mark(worked: list[Any]) -> datetime | None:
    """The newest time a source's own data was made, over the reads that worked, in the order they were made. A read
    the person accepted as the copy to use from now on (`copy_baseline`) sets the mark to that copy's time, whatever it
    was before; the reads after it count from there."""
    mark: datetime | None = None
    for r in worked:
        accepted = _moment(r.data.get("copy_baseline"))
        if accepted is not None:
            mark = accepted
            continue
        made = _moment(r.data.get("generated_at"))
        if made is not None and (mark is None or made > mark):
            mark = made
    return mark


def _served_older_copy(worked: list[Any], generated_at: str | None) -> bool:
    """Whether the source says its data was made before the newest copy it has served: a restore or a cache. A source
    that says no time is read at the time of the read, which never goes back."""
    made, newest = _moment(generated_at), newest_copy_mark(worked)
    return made is not None and newest is not None and made < newest


def _record_older_copy(store: Any, source: Any, worked: list[Any], poll: Any, now: datetime, clock: float) -> Result:
    """Keep the read as one that compared nothing: the newest copy's state and time stay as they were, so the older copy
    is never compared, stored or filed, and the next read of the newest copy compares with what it did before."""
    last = worked[-1].data
    newest = newest_copy_mark(worked)
    _record(
        store,
        source.id,
        now,
        clock,
        "ok",
        older_copy=True,
        copy_made_at=poll.generated_at,
        state=dict(last.get("state") or {}),
        generated_at=newest.isoformat() if newest else None,
        old_data=bool(last.get("old_data")),
    )
    _close_question(store, source.id)  # the source was read, so the question that it can't be is closed
    return Result(source.id, "ok", note=word(None, "read.older_copy"))


def _record_stale_copy(store: Any, source: Any, worked: list[Any], poll: Any, now: datetime, clock: float) -> Result:
    """Keep a read of data older than the source's normal refresh as one that compared nothing: it is never filed as
    news, the state stays as the last good read left it, and the read after it that finds fresh data files what was
    missed together. The read says its data is old, which is what Today's line is made from."""
    _record(
        store,
        source.id,
        now,
        clock,
        "ok",
        state=dict(worked[-1].data.get("state") or {}),
        generated_at=poll.generated_at,
        old_data=True,
        unreadable=unreadable_dicts(poll.unreadable),
        skipped=skipped_counts(poll.unreadable),
    )
    _close_question(store, source.id)  # the source was read, so the question that it can't be is closed
    return Result(source.id, "ok")


def _seen_before(store: Any, before: Any, digest: str) -> bool:
    """Whether an item's content (by its hash) is one the same item had at an earlier read, other than the copy it has
    now: the saved copy's history holds it."""
    now = before.data["content_hash"]
    kept = {
        row.get("after")
        for row in store.read().ledger(kind="snapshot", record_id=before.id, fields=["content_hash"])
        if row.get("after") != now
    }
    return digest in kept


def _older_item(before: Any, item: Any) -> bool:
    """Whether a source lists an item with a time earlier than the one its saved copy has: it may be an older copy of
    that item (a file put back from a backup), which its packet says; it is still filed. Items that carry no time are
    never older."""
    made, kept = _moment(item.changed_at), _moment(before.data.get("changed_at"))
    return made is not None and kept is not None and made < kept


def _newer_item(before: Any, item: Any) -> bool:
    """Whether a source lists an item with a time later than the one its saved copy has: it was saved again since, so
    content seen before is a change made now (a revert), not an old copy put back. Items that carry no time are never
    newer."""
    made, kept = _moment(item.changed_at), _moment(before.data.get("changed_at"))
    return made is not None and kept is not None and made > kept


def refusal(err: ConnectorError) -> dict[str, Any]:
    """What a refusing answer is kept as: its status code and its reason, the error's kind and the add-on's short
    reason code if it gave one, never the service's own words."""
    return {"refused_status": err.status, "refused_reason": reason_code(err)}


def _failed_read(
    store: Any,
    cfg: Any,
    source: Any,
    err: ConnectorError,
    now: datetime,
    clock: float,
    state: dict[str, Any] | None = None,
) -> Result:
    """Record a read that a connector refused, as the person is told of it: the kind of failure, the wait a throttled
    read asked for, and the problem in words (one question to the person at the configured count of failures). `state`
    is where the next read starts, for a read cut short before it gave anything; none leaves it where it was."""
    err.advice_key = _sign_in_advice(store, source.connector, err.advice_key)
    if isinstance(err, AnswerTooLarge):
        # An answer over the limit says so in the app's own words, never the service's text or the size.
        err.detail = word(None, "read.failed.too_large")
    outcome = {"offline": "offline", "throttled": "throttled"}.get(err.kind, "failed")
    wait = err.retry_after if err.retry_after is not None else interval_minutes(store, cfg, source) * 60
    refused = refusal(err)
    log.info(
        "read of %s refused: %s, status %s, wait %s",
        source.id,
        refused["refused_reason"],
        refused["refused_status"],
        err.retry_after,
    )
    _record(
        store,
        source.id,
        now,
        clock,
        outcome,
        error_kind=err.kind if outcome == "failed" else None,
        error=err.detail or None,
        error_own=_own_words(source, err),
        error_advice=err.advice_key if outcome == "failed" else None,
        **({"state": state} if state else {}),
        **refused,
        **({"wait_seconds": err.retry_after} if outcome == "throttled" and err.retry_after is not None else {}),
        **({"retry_at": (now + timedelta(seconds=wait)).isoformat()} if outcome == "throttled" else {}),
    )
    problem = None
    if outcome == "failed":
        problem = _maybe_ask(store, cfg, source, err)
    return Result(source.id, outcome, problem=problem)


def _read_absence(store: Any, cfg: Any, source: Any, poll: Any, settings: Any, now: datetime, clock: float) -> Result:
    """Read a calendar that holds who is away (design 5.1): its entries become days away by rules, never calendar
    entries, meetings or work handed to the assistant. The names that matched nobody are kept with the read, for the
    source's row."""
    from engine import absence

    report = absence.read(store, cfg, source, poll, settings, now)
    _record(
        store,
        source.id,
        now,
        clock,
        "ok",
        new=0,
        changed=report.written,
        removed=0,
        state={**poll.state, ABSENCE_NAMES: report.names},
        unreadable=unreadable_dicts(poll.unreadable[:_UNREAD_RECORDED]),
        skipped=skipped_counts(poll.unreadable),
    )
    _close_question(store, source.id)
    _tell_unreadable(store, cfg, source, poll.unreadable, now)
    return Result(source.id, "ok")


def unmatched_names(store: Any, source: str) -> list[str]:
    """The names an absence calendar's last read gave that matched no known person."""
    last = last_read(store, source)
    return list((last.data.get("state") or {}).get(ABSENCE_NAMES) or []) if last is not None else []


def _after_mail(ws: Any, store: Any, cfg: Any, now: datetime) -> None:
    """After mail is taken in, use what the person's own sent mail shows (design 6.35): note on each sent message which
    open replies owed it may answer, for the assistant to read, and match each sent message to the message they copied,
    recording what they changed before sending. Mail an offered area holds goes to that offer
    (6.32). The rules find candidates and matches, never decide that a reply answers, and a failure here never fails
    the read."""
    from engine import offer_mail, reply_lines, sent_version

    with contextlib.suppress(StoreError):
        reply_lines.mark_candidates(ws, store, cfg)
    with contextlib.suppress(StoreError):
        sent_version.match_sent(ws, store, cfg, now)
    with contextlib.suppress(StoreError):
        offer_mail.settle(store, cfg, now, ws)


def _another_message(before: Any, item: SourceItem) -> bool:
    """Whether a saved mail snapshot is a different message from this item with the same key: a message's date and its
    sender's address never change (a display name can, so it isn't compared), so a different one of either, when both
    are known, is another message. A snapshot whose content was deleted keeps only a marker, so it is never compared."""
    from engine.mail_addresses import name_and_address

    saved = before.data.get("message")
    if saved is None or item.message is None or before.data.get("deleted"):
        return False
    # The same message can carry two times received when one read took its sender's date and a later one the time it
    # arrived; the date its sender wrote (`changed_at`) is the same for one message either way.
    same_date = bool(before.data.get("changed_at")) and before.data.get("changed_at") == item.changed_at
    if saved.get("received") and item.message.received and saved["received"] != item.message.received and not same_date:
        return True
    was, now = (name_and_address(sender)[1].lower() for sender in (saved.get("sender"), item.message.sender))
    return bool(was and now and was != now)


def _own_key(seen: dict[str, Any], item: SourceItem) -> SourceItem:
    """The item under the key that is its own: its key when nothing saved under it is another message, else the key with
    `#2`, `#3` and so on after it, the first of those that holds nothing, or that holds this very message. Anyone on a
    thread can write a Message-ID they have seen, so the second message to carry one never replaces the first."""
    if item.message is None:
        return item
    key, number = item.key, 1
    while (before := seen.get(key)) is not None and _another_message(before, item):
        number += 1
        key = f"{item.key}#{number}"
    return item if key == item.key else replace(item, key=key)


def _first_window(source: Any, now: datetime) -> FirstWindow | None:
    """The window a first read that takes in quietly is limited to, as the core applies it (`source_intake`); None for
    a source read in another first-read mode, or a folder of the person's own words, which is taken in whole."""
    from engine import capture
    from engine.config.schema import MAIL_IMPORT_MAX_DAYS, MAIL_IMPORT_MAX_ITEMS

    if source.first_run != "intake" or capture.is_capture(source):
        return None
    days = min(int(source.first_run_days), MAIL_IMPORT_MAX_DAYS)
    return FirstWindow(
        since=now - timedelta(days=days), days=days, max_days=MAIL_IMPORT_MAX_DAYS, max_items=MAIL_IMPORT_MAX_ITEMS
    )


def _poll(
    store: Any,
    connector: Connector,
    settings: Any,
    state: dict[str, Any],
    ws: Any,
    cfg: Any,
    now: datetime,
    account: str | None = None,
    first_window: FirstWindow | None = None,
) -> Any:
    context = ConnectorContext(
        workspace_root=ws.root,
        now=now,
        timezone=cfg.workspace.user.timezone,
        hosted=cfg.server.mode == "hosted",
        fetch_deadline_seconds=cfg.steward.fetch_deadline_minutes * 60.0,
        first_window=first_window,
        file_max_bytes=int(cfg.storage.files.read_max_mb * 1024 * 1024),
    )
    if "/" not in connector.name:
        # The core's own connectors keep the same contract as an add-on's: an answer that breaks it (a key listed
        # twice, say) stops the read before anything is compared, never part-way through saving it.
        return checked_poll(connector.poll(settings, state, context))
    return store.plugins.poll_connector(connector, settings, state, context, account)


def is_recent(details: dict[str, Any], changed_at: str | None, now: datetime, window: timedelta) -> bool:
    """Whether an item belongs to the recent past or near future: a message received within the window, an event
    starting within it (before or after now), or else an item changed within it. An item with no time isn't."""
    from engine.connectors import moment

    message, event = details.get("message") or {}, details.get("event") or {}
    try:
        if message.get("received"):
            return now - window <= moment(message["received"]) <= now + timedelta(minutes=5)
        if event.get("start"):
            start = moment(event["start"], all_day=bool(event.get("all_day")))
            if not isinstance(start, datetime):
                start = datetime(start.year, start.month, start.day, tzinfo=now.tzinfo)
            return now - window <= start <= now + window
        if changed_at:
            return now - window <= moment(changed_at) <= now + timedelta(minutes=5)
    except (ValueError, TypeError):
        return False
    return False


@dataclass
class _Entry:
    """One item of a read that is new or changed: what the read found, and how the rules placed it."""

    item: SourceItem
    digest: str
    before: Any
    details: dict[str, Any]
    change: str
    old: str | None
    closed: dict[str, str] | None
    handed: bool  # it is handed in now, not only noted
    replaces: str | None = None  # for the current copy of a document's versions: the version it replaces
    personal: bool = False  # a rule says the mail is personal: handed in and filed under the Personal project
    older: bool = False  # its time is earlier than its saved copy's: it may be an older copy, said in its packet
    note: str | None = None  # what the assistant is told about it first, beside what it says
    said: str | None = None  # for an item that went: the whole of what is said about it
    waited: list[Any] = field(default_factory=list)  # and the requests for earlier changes whose words `said` holds


def _now_in_full(item: SourceItem, old: str | None) -> bool:
    """Whether a message read before by its headers alone is read with its text now: nothing was saved but header lines,
    and each of them still stands, in order. It is handed in whole, as a new message is, for nobody has read what it
    says. A message whose text was read before and says more now is a change to it."""
    if item.message is None or old is None:
        return False
    from engine import reply_lines

    head = reply_lines.leading_headers(old)
    if head is None or not head[0].get("from") or head[1].strip():
        return False
    lines = iter(item.text.splitlines())
    return all(line in lines for line in old.splitlines() if line.strip())


#: What the assistant is told first about a message of the person's sent mail that went out from here.
SENT_HERE = (
    "You wrote this message for the user, who approved it, and it was sent from here. What it asks or promises may "
    "already be recorded: record only what no open item says."
)


#: What the assistant is told first about a message from one of the person's own mailboxes to another.
TO_THEMSELVES = (
    "The user wrote this message to themselves, from one of their own mailboxes to another. Nobody else waits for an "
    "answer. What it asks for, a question in it too, is a to-do of the user's own, to do or to find out: add it with "
    "`action.add`, in those words and with the user as its owner, never as a question, a reply or a message to anyone."
)


def _sent_here(store: Any, cfg: Any, source: Any, item: SourceItem) -> str | None:
    """`_told_first` for a read that holds no transaction."""
    return _told_first(store.read(), cfg, source, item) if item.message is not None else None


def _told_first(view: Any, cfg: Any, source: Any, item: SourceItem) -> str | None:
    """What is said before a message of the person's own: one the app sent on their yes, so nothing in it is recorded
    twice, and one they sent to themselves, so nobody is asked to answer it; None for any other."""
    if item.message is None:
        return None
    told = []
    if is_own_work(cfg, source, item, view):
        ids = {item.key, item.message.message_id} - {None, ""}
        if any(view.find("act", {"service_id": i, "status": "sent"}) for i in ids):
            told.append(SENT_HERE)
    if message_copies.to_themselves(view, cfg, source, item):
        told.append(TO_THEMSELVES)
    return "\n".join(told) or None


def _own_mail_ids(store: Any) -> set[str]:
    """The Message-IDs of the notices and reminders the app itself sent to the person by mail, as the channel recorded
    them on each sent act, so one that comes back into a read inbox is known."""
    return {
        str(a.data["service_id"])
        for a in store.read().list("act")
        if a.data.get("made_by") in ("notices", "reminders") and a.data.get("service_id")
    }


def _held_by_twins(store: Any, cfg: Any, source: Any) -> set[str]:
    """The keys of the items another source of the same add-on connector and account already holds. A message is named
    by the account's own id for it, so two sources reading folders that both list it (or the same folder twice) see one
    message, which is taken in once: by whichever source read it first."""
    if "/" not in source.connector:
        return set()
    twins = [
        s.id
        for s in cfg.watch.sources
        if s.id != source.id and s.connector == source.connector and s.account == source.account
    ]
    return {snap.data["key"] for sid in twins for snap in store.read().find("snapshot", {"source": sid})}


def _headers_alone(ws: Any, copy: Any) -> bool:
    """Whether a saved copy of a message is header lines alone; one saved before that was marked is told by its saved
    text."""
    marked = copy.data.get("headers_only")
    if marked is None:
        return message_copies.headers_alone(_read_text(ws, copy.data["content_hash"]) or "")
    return bool(marked)


def _copy_stands(ws: Any, cfg: Any, copy: Any, *, of: str, by: str, words: str | None) -> bool:
    """Whether a saved copy of a message may be read in the place of the one that `of` holds, from the sender `by`, with
    these words (none when it is header lines alone)."""

    def same_words() -> bool:
        return message_copies.holds_words_of(_read_text(ws, copy.data["content_hash"]) or "", words or "")

    return message_copies.stands_for(
        cfg,
        copy.data["source"],
        message_copies.saved_sender(copy),
        (copy.data.get("message") or {}).get("sender_verified"),
        of=of,
        by=by,
        same_words=same_words if words is not None else None,
    )


class _HeldMessageIds:
    """Whether another source already holds a message, by its Message-ID, whatever its account: a message sent to
    several mailboxes of one person (or sent by them to themselves) is held by each under that mailbox's own key but
    with one Message-ID, and is one message, taken in once by whichever source read it first. Each Message-ID asked
    about is looked up through its index, so a read of a few new messages never goes over every saved one. A plain
    mailbox keys its messages by their Message-ID, so one it saved before Message-IDs were kept is found by its key. A
    copy that is header lines alone never stands for one that has the text."""

    def __init__(self, ws: Any, store: Any, cfg: Any, source: Any) -> None:
        self.ws, self.cfg, self.view, self.source = ws, cfg, store.read(), source.id
        self.mailboxes = [s.id for s in cfg.watch.sources if s.connector == MAILBOX and s.id != source.id]
        self.known: dict[tuple[str, bool], bool] = {}

    def holds(self, item: SourceItem) -> bool:
        if item.message is None or not item.message.message_id:
            return False
        key, alone = str(item.message.message_id), message_copies.headers_alone(item.text)
        if (key, alone) not in self.known:
            by_key = self.view.snapshots_by_key((other, key) for other in self.mailboxes)
            copies = [
                *message_copies.other_copies(self.view, self.source, key),
                *(copy for held in by_key.values() for copy in held),
            ]
            self.known[(key, alone)] = any(
                (alone or not _headers_alone(self.ws, copy)) and self._stands(copy, item, None if alone else item.text)
                for copy in copies
            )
        return self.known[(key, alone)]

    def _stands(self, copy: Any, item: SourceItem, words: str | None) -> bool:
        sender = message_copies.sender_of_item(item)
        return _copy_stands(self.ws, self.cfg, copy, of=self.source, by=sender, words=words)

    def _read(self, copy: Any) -> bool:
        """Whether a saved copy was given to the assistant to read: handed in, and not closed or set aside unread."""
        pair = (copy.data["source"], copy.data["key"])
        if not self.view.watched_handed_in(*pair):
            return False
        made = self.view.requests_of_watched([pair]).get(pair) or []
        return not made or any(not (r.data.get("auto_closed") or r.data.get("set_aside")) for r in made)

    def taken_in(self, item: SourceItem) -> bool:
        """Whether another source handed in this message, from the same sender, with its text. A copy that was only
        saved, or that a rule of its own mailbox closed, doesn't count: this one's text would then be read by nobody."""
        if item.message is None or not item.message.message_id:
            return False
        return any(
            message_copies.same_message(copy, item)
            and not _headers_alone(self.ws, copy)
            and self._read(copy)
            and self._stands(copy, item, item.text)
            for copy in message_copies.other_copies(self.view, self.source, item.message.message_id)
        )


class MessageIndex:
    """Which snapshots hold a Message-ID and whether an item was handed in, each looked up through its own index as a
    message is asked about, so a pass over a source's items never goes over every snapshot or saved input."""

    def __init__(self, ws: Any, cfg: Any, view: Any) -> None:
        self.ws, self.cfg, self.view = ws, cfg, view

    def _stands(self, other: Any, snap: Any, alone: bool) -> bool:
        words = None if alone else _read_text(self.ws, snap.data["content_hash"]) or ""
        by = message_copies.saved_sender(snap)
        return _copy_stands(self.ws, self.cfg, other, of=snap.data["source"], by=by, words=words)

    def taken_elsewhere(self, snap: Any) -> bool:
        """Whether the message a snapshot holds is already another source's to take in: a message sent to several
        mailboxes of one person (or by them to themselves) is held by each under that mailbox's own key with one
        Message-ID, and is one message, handed in once by the source that already handed it in, or else by whichever
        read it first (the earlier snapshot). A copy that is header lines alone gives way to one from the same sender
        that has the text."""
        message_id = (snap.data.get("message") or {}).get("message_id")
        if not message_id:
            return False

        def order(record_id: str) -> int:
            tail = record_id.rpartition("-")[2]
            return int(tail) if tail.isdigit() else 0

        for other in self.view.snapshots_of_message(str(message_id)):
            if other.id == snap.id or other.data["source"] == snap.data["source"]:
                continue
            if other.data.get("gone") or other.data.get("deleted"):
                continue
            alone = _headers_alone(self.ws, snap)
            if _headers_alone(self.ws, other) != alone:
                same = message_copies.saved_sender(other) == message_copies.saved_sender(snap)
                if alone and same and self._stands(other, snap, alone):
                    return True
                continue
            if not self._stands(other, snap, alone):
                continue
            if order(other.id) < order(snap.id) or self.view.watched_handed_in(other.data["source"], other.data["key"]):
                return True
        return False


def _burst_keys(cfg: Any, source: Any, entries: list[_Entry], catching_up: bool = False) -> set[str]:
    """The keys of the items one read hands in as a burst (design 6.2): a page, feed or tracker (never mail, a calendar
    or a folder, whose items stay one input each) that hands in more than `watch.burst_items` open items at once. An
    item a rule closes makes no run and isn't counted. Empty when the read is not a burst. The read that brings back
    fresh data after old data (`catching_up`) also files a calendar's events this way, so what was missed is one
    catch-up item, not one input each."""
    if source.connector in versions.FOLDER_CONNECTORS or source.connector == "capture":
        return set()
    open_items = [
        e
        for e in entries
        if e.handed
        and e.closed is None
        and e.item.message is None
        and (e.item.event is None or catching_up)
        and e.replaces is None
    ]
    return {e.item.key for e in open_items} if len(open_items) > cfg.watch.burst_items else set()


#: What joins the blocks of a burst's input.
_BURST_JOIN = "\n\n---\n\n"


def _burst_block(source: Any, entry: _Entry, number: int, count: int) -> str:
    name = " ".join(entry.item.title.split())[:200]
    head = f'Item {number} of {count} (watch: {source.id}; item: "{name}")'
    return f"{head}\n\n{_entry_text(source, entry)}"


def _entry_text(source: Any, entry: _Entry) -> str:
    if entry.said is not None:
        return entry.said
    return _input_text(source, entry.item, entry.change, entry.old, entry.replaces, entry.note)


def _burst_parts(source: Any, entries: list[_Entry], limit: int) -> list[list[_Entry]]:
    """The entries of one project's burst in parts, in order, each part's joined text no longer than `limit`
    characters (`dispatch.max_input_chars`), so every input made from them is read in one call. An entry too long to
    share a part is a part of its own, handed in singly."""
    count = len(entries)
    parts: list[list[_Entry]] = []
    size = 0
    for entry in entries:
        # Measured with the widest numbering it can get, so the numbered text is never longer than counted.
        length = len(_burst_block(source, entry, count, count))
        if parts and size + len(_BURST_JOIN) + length <= limit:
            parts[-1].append(entry)
            size += len(_BURST_JOIN) + length
        else:
            parts.append([entry])
            size = length
    return parts


def _hand_in_burst(
    ws: Any,
    store: Any,
    cfg: Any,
    source: Any,
    burst: list[_Entry],
    now: datetime,
    home: str | None,
    personal_keys: set[str],
    save: Any,
    catching_up: bool = False,
) -> list[tuple[str, str]]:
    """File a burst as one input for each project (design 6.2): the source's own project when it has one, else the
    project the rules place the item under (the Personal project for an item a rule says is personal), else one input
    for the items nobody placed. An input's text holds each item as its own block, with its watch and item names, so a
    claim quotes the block it came from; it is one source record, so one input per AI call holds. A project's items
    whose joined text would pass `dispatch.max_input_chars` are filed as several inputs, each short enough to read in
    one call, and an item too long to share one is handed in singly. The items one read lost are handed in the same way
    (their `change` is "removed"; one alone is handed in singly), with the earlier changes to them that still wait.
    Returns each new request's change ("new" for a burst's input, "removed" for one of items that went, the item's own
    for one handed in singly) and id, none when there was no burst. `save` writes an item's snapshot inside the same
    transaction as the input it joins, so a failure leaves none of them marked as seen."""
    groups: dict[str | None, list[_Entry]] = {}
    for entry in burst:
        placed = source.project or (home if home and (entry.personal or entry.item.key in personal_keys) else None)
        groups.setdefault(placed, []).append(entry)
    made: list[tuple[str, str]] = []
    for placed, grouped in groups.items():
        extra = {"project": placed} if placed and not source.project else None
        for entries in _burst_parts(source, grouped, cfg.dispatch.max_input_chars):
            went = entries[0].change == "removed"
            waited = [r for entry in entries for r in entry.waited] if went else None
            if len(entries) == 1 and (went or len(grouped) > 1):
                (entry,) = entries
                text = _entry_text(source, entry)
                with store.transaction() as tx:
                    save(tx, entry)
                    made.append(
                        (
                            entry.change,
                            _hand_in(
                                ws,
                                store,
                                tx,
                                cfg,
                                source,
                                entry.item,
                                entry.change,
                                text,
                                now,
                                None,
                                extra=extra,
                                waited=waited,
                            ),
                        )
                    )
                continue
            blocks = [_burst_block(source, entry, number, len(entries)) for number, entry in enumerate(entries, 1)]
            what = "missed changes" if catching_up else "changes"
            title = f"{len(entries)} {what} in {source.label or source.id}"[:120]
            if went:
                title = word(cfg, "read.went").format(count=len(entries), source=source.label or source.id)[:120]
            change = "removed" if went else "new"
            whole = SourceItem(f"burst:{placed or ''}", title, "", author=None)
            with store.transaction() as tx:
                for entry in entries:
                    save(tx, entry)
                made.append(
                    (
                        change,
                        _hand_in(
                            ws,
                            store,
                            tx,
                            cfg,
                            source,
                            whole,
                            change,
                            _BURST_JOIN.join(blocks),
                            now,
                            None,
                            extra=extra,
                            burst=True,
                            waited=waited,
                        ),
                    )
                )
    return made


#: The core's connectors that read the files of a folder on this computer.
FILE_FOLDERS = versions.FOLDER_CONNECTORS | {CAPTURE}
#: The core's connector that reads feeds.
FEED = "feed"
#: Where a folder's state keeps the documents its last read couldn't read: each by its key, with its mark and why.
_UNREAD = "unread"


def unread_before(source: Any, poll: Any) -> dict[str, Any] | None:
    """The documents the last read of a folder couldn't read, by key; None for a source that isn't a folder."""
    return dict(poll.state.get(_UNREAD) or {}) if source.connector in FILE_FOLDERS else None


def _unread_state(poll: Any) -> dict[str, Any]:
    """A folder's state with the documents this read couldn't read, for the next one."""
    unread = {u.key: [u.mark, u.reason] for u in poll.unreadable if isinstance(u, UnreadFile) and u.mark}
    return {**{k: v for k, v in poll.state.items() if k != _UNREAD}, **({_UNREAD: unread} if unread else {})}


def _file_mark(store: Any, cfg: Any, item: SourceItem) -> str:
    """What a document's bytes, and all that decides whether they can be read (the limits, this version of the app and
    the running add-ons), come to: while it stays the same, reading it again would end the same way."""
    from engine import __version__

    host = store.plugins
    addons = sorted(p for p in host.registrars if host.active(p))
    told = "\0".join([__version__, cfg.storage.files.model_dump_json(), *addons, *(f.name for f in item.files)])
    digest = hashlib.sha256(told.encode("utf-8"))
    for file in item.files:
        digest.update(hashlib.sha256(file.data).digest())
    return digest.hexdigest()[:32]


def files_read_or_aside(
    ws: Any,
    store: Any,
    cfg: Any,
    item: SourceItem,
    where: str,
    result: Result,
    unread: dict[str, Any] | None = None,
    **how: Any,
) -> SourceItem | None:
    """The item with its text and files read (`with_files_read`), or None when reading it fails: it is then set aside
    on `result` as unreadable, so one item that can't be read never stops the read of the rest, as a mail connector
    sets aside a message it can't parse. The reason is plain words, never the error's text, and the log says where in
    the code it failed. A fault of the app's own store or of this computer (`COMPUTER_FAULTS`) is no fault of the
    item's: it stops the read, which is tried again. Nothing here opens a file of the item's own (the connector handed
    over its bytes, and names a file it can't open itself), so an error of the operating system is always the
    computer's. For a folder, whose item is a file and nothing else, `unread` is what `unread_before` gives: a document
    whose words can't be read is set aside with the reason, so no input is made of a file nobody read, and one that
    couldn't be read last time and is still the same isn't opened again."""
    document = unread is not None and bool(item.files) and not item.text.strip()
    mark = _file_mark(store, cfg, item) if document else ""

    def aside(reason: str) -> None:
        size = sum(len(f.data) for f in item.files)
        result.unreadable.append(UnreadFile(item.key, reason, size=size, mark=mark))

    if document and (last := unread.get(item.key)) and last[0] == mark:
        return aside(last[1])
    failed: list[str] = []
    try:
        read = with_files_read(ws, store, cfg, item, where, **how, **({"unread": failed} if document else {}))
        return aside("; ".join(dict.fromkeys(failed))) if document and len(failed) >= len(item.files) else read
    except (StoreError, sqlite3.Error, *COMPUTER_FAULTS):
        raise
    except Exception as err:  # whatever else one item's text or files do, only that item is set aside
        log_place(log, "An item of a watched source couldn't be read, so it is set aside", err)
        if document:
            return aside(word(cfg, "read.item_unreadable"))
        result.unreadable.append(SetAside(item.key, word(cfg, "read.item_unreadable"), named=_named(cfg, item)))
        return None


#: The most characters of an outside name or subject a question to the person shows, and of an item's id (a file's
#: path in its folder is one).
_NAMED_CHARS = 80
_KEY_CHARS = 200


@dataclass(frozen=True)
class SetAside(Unreadable):
    """An item the comparison set aside, with what the person knows it by (`named`: its sender, subject and day). They
    are the item's own words from outside, so they go only into the question to the person, never on the read's
    record."""

    named: str = ""


def _outside_words(text: Any, most: int = _NAMED_CHARS) -> str:
    """A few words from outside as plain text inside a sentence of the app's: on one line, with no mark that hides or
    turns text around and no double quote that could end the quote they stand in, cut at `most` characters."""
    shown = "".join(" " if c.isspace() else c for c in str(text or ""))
    shown = "".join(c for c in shown if unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co", "Cn"))
    shown = " ".join(shown.replace('"', "'").split())
    return shown if len(shown) <= most else shown[: most - 3].rstrip() + "..."


def _named(cfg: Any, item: SourceItem) -> str:
    """What a person knows an item by: who it is from, its title in quotes and its day in their time zone, as far as the
    item says them. Empty when it says no more than its key does (a file's name)."""
    message = item.message
    sender = _outside_words((message.sender if message is not None else None) or item.author)
    title = "" if item.key.endswith(item.title) else _outside_words(item.title)
    moment = _moment((message.received if message is not None else None) or item.changed_at)
    if not sender and not title:
        return ""
    day = ""
    if moment is not None:
        with contextlib.suppress(OverflowError):  # a day at the very end of the calendar has none in another zone
            day = moment.astimezone(zone_of(cfg)).date().isoformat()
    return ", ".join(part for part in (sender, f'"{title}"' if title else "", day) if part)


def _compare(
    ws: Any,
    store: Any,
    cfg: Any,
    source: Any,
    poll: Any,
    now: datetime,
    baseline: bool,
    recent: timedelta | None = None,
    router: Any = None,
    catching_up: bool = False,
    window: Any = None,
) -> Result:
    from engine import capture, learned_words, source_intake

    result = Result(source.id, "ok")
    # Mail handed in as the person's own capture is not this comparison's: it isn't outside content to compare again.
    seen = {
        s.data["key"]: s
        for s in store.read().find("snapshot", {"source": source.id})
        if not s.data["gone"] and s.data.get("closed_by") != capture.CAPTURED
    }
    listed = set()
    from engine.config.schema import MAIL_IMPORT_MAX_DAYS, MAIL_IMPORT_MAX_ITEMS

    entries: list[_Entry] = []
    own_ids: set[str] | None = None
    unplaced: dict[str, dict[str, Any]] = {}
    held_by_twins = _held_by_twins(store, cfg, source)
    held_ids = _HeldMessageIds(ws, store, cfg, source)
    # Before anything is judged or taken as gone: the later dates of a series the calendar cut in two are the new one's.
    goes_on = _carried(store, source, poll)
    notes = {**{old: SPLIT_OLD for olds in goes_on.values() for old in olds}, **dict.fromkeys(goes_on, SPLIT_NEW)}
    plain = entry_rules.Plain(store.read(), cfg, source.id)
    folder = source.connector in versions.FOLDER_CONNECTORS and cfg.watch.versions.enabled
    asking = People(store, cfg).pm if folder else None
    read_items: list[tuple[SourceItem, str]] = []
    unread_files = unread_before(source, poll)
    if source.connector == FEED:
        # An entry saved under the key an earlier version gave it is that entry, never a new one.
        poll = feed_keys.with_saved_keys(poll, seen)
    for listed_item in poll.items:
        # A message whose Message-ID a saved, different message already has is its own item, never that one's change.
        polled = _own_key(seen, listed_item)
        listed.add(polled.key)
        # Files an item carries are read as text first, so the item is compared and handed in with their words.
        read = files_read_or_aside(
            ws,
            store,
            cfg,
            polled,
            source.label or source.id,
            result,
            unread_files,
            keep_at_level=data_level_of(cfg, source),
            mark=source.id,
        )
        if read is None:
            continue  # set aside: it is still there, so it is never taken as gone
        if unread_files is not None and read.key not in seen and not read.text.strip("\ufeff \t\r\n"):
            continue  # an empty file: nothing to read, and no snapshot, so it is new once it holds something
        read_items.append((read, _keep_text(ws, read.text)))
    families = None
    if folder:
        # A choice names a file by the hash of its text as read (a document's, spreadsheet's or PDF's after its file is
        # read, never the empty text the listing gives it): one edited in place since keeps its choices, for this read
        # and, written back, for the next.
        found = [versions.Listed(item.key, item.changed_at, digest) for item, digest in read_items]
        followed = versions.edits_followed(found, {k: s.data["content_hash"] for k, s in seen.items()})
        version_choices.follow_edits(ws, cfg, store, source.id, followed)
        families = versions.Families(
            found,
            cfg.watch.versions,
            source.id,
            followed=followed,
        )
    full_left = MAIL_IMPORT_MAX_ITEMS
    full_window = timedelta(days=min(int(source.first_run_days), MAIL_IMPORT_MAX_DAYS))
    for item, digest in read_items:
        before = seen.get(item.key)
        if before is not None and before.data.get("deleted"):
            continue  # the person had its content deleted; only its marker is kept, so it isn't handed in again
        details = _details(item)
        if before is not None and _same_words(ws, before, item.text, digest):
            # Only what it is changed (a message was opened, say): kept for Today, nothing to read again. The text
            # saved before markup was turned into text is the same words, so its hash moves to the new one.
            kept_now = {**details, "content_hash": digest}
            if before.data["content_hash"] != digest:
                _keep_text(ws, item.text)  # the hash moves to text that must be there for the next comparison
            if any(before.data.get(k) != v for k, v in kept_now.items()):
                with store.transaction() as tx:
                    tx.update("snapshot", before.id, kept_now, _WATCHER, read_version=before.version)
            continue
        old = _read_text(ws, before.data["content_hash"]) if before is not None else None
        in_full = _now_in_full(item, old)
        change = "new" if before is None or in_full else "changed"
        facts = _change(cfg, source, item, change, old)
        closed, kept, personal = classify_placed(store, cfg, facts)
        if (
            closed is None
            and before is not None
            and item.event is None
            and not _newer_item(before, item)
            and _seen_before(store, before, digest)
        ):
            # Its content is a version of this same item already seen, with no newer time of its own (a restored or
            # re-synced older copy): not news, so nothing is read again, and What changed says it came back. Content
            # seen before but saved now (a meeting moved back, a figure put back) is a real change and is handed in, and
            # so is a calendar entry back as it was: a calendar is the service's own state, never a copy put back, so
            # its entry carries no time and a meeting moved back is the organizer's change.
            closed = {"rule": CAME_BACK_RULE, "reason": word(cfg, "read.version_came_back")}
        older_item = before is not None and _older_item(before, item)
        older = families.older_than_current(item.key, item.changed_at) if families else None
        if older and closed is None:
            closed = {"rule": VERSION_RULE, "reason": older}
        replaces = families.replaces(item.key) if families and not older else None
        handed = not baseline or (recent is not None and is_recent(details, item.changed_at, now, recent))
        if handed and before is None and item.message is not None and window is not None:
            # Mail dated before this source's first read belongs to its first import, never to what is new: inside
            # the window it is handed in under the first window's go and cap, before the window it is only noted.
            where = source_intake.window_kind(window, item)
            if where is not None:
                handed = False
                result.late_window = result.late_window or where == "window"
        if handed and in_full:
            # Read again with its text, bounded like a first import whatever the connector lists: by days and by count.
            handed = full_left > 0 and is_recent(details, item.changed_at, now, full_window)
            full_left -= handed
        if handed and before is None and item.message is not None and item.key in held_by_twins:
            handed = False  # another source of this account took this message in already: one message, one item
        if handed and before is None and held_ids.holds(item):
            handed = False  # another mailbox took the same message in already (its Message-ID): one message, one item
        if handed and in_full and held_ids.taken_in(item):
            handed = False  # its text was read from another mailbox while this one gave header lines alone
        if handed and plain.of(item):
            handed = False  # a plain calendar entry is kept by rule, with no run and no line (design 6.32)
        if handed and item.message is not None and item.message.message_id:
            if own_ids is None:
                own_ids = _own_mail_ids(store)
            if item.message.message_id in own_ids:
                handed = False  # a notice or reminder the app sent to the person comes back: nothing new (design 7.19)
        if closed is None and not kept:
            closed = _carried_sorting(before)
        if handed and closed is None and not kept and before is None and item.message is not None:
            unplaced[item.key] = facts
        entries.append(
            _Entry(
                item,
                digest,
                before,
                details,
                change,
                old,
                closed,
                handed,
                replaces,
                personal,
                older_item,
                note=notes.get(item.key)
                or (_draft_note(families, item.key) if families and not older else None)
                or _sent_here(store, cfg, source, item),
            )
        )
    marks, personal_keys, result.note, unsorted_keys, kinds = _assistant_sorted(
        ws, store, cfg, source, router, unplaced
    )
    home = _personal_home(store, cfg)
    grouped = _burst_keys(cfg, source, entries, catching_up)
    burst: list[_Entry] = []

    def save(tx: Any, entry: _Entry) -> None:
        """The item's snapshot, so the next read compares with what this one found."""
        item, before = entry.item, entry.before
        closed = entry.closed or marks.get(item.key)
        data = {
            "source": source.id,
            "key": item.key,
            "title": item.title,
            "content_hash": entry.digest,
            "author": item.author,
            "seen_at": now.isoformat(),
            **entry.details,
            "closed_by": closed["rule"] if closed and not closed.get("section") else None,
            "set_aside": _set_aside_of(closed) or _kept_set_aside(before),
        }
        if before is None:
            tx.create("snapshot", data, _WATCHER)
            message_copies.note_copy(tx, source, item, _WATCHER)
            learned_words.met(tx, "\n".join((item.title, item.text or "")), now, cfg)
        else:
            tx.update("snapshot", before.id, data, _WATCHER, read_version=before.version)
            if entry.change == "new" and not entry.handed:
                message_copies.note_copy(tx, source, item, _WATCHER)  # its text came later than another mailbox's

    for entry in entries:
        item, closed = entry.item, entry.closed or marks.get(entry.item.key)
        if entry.handed and item.key in grouped:
            burst.append(entry)  # saved with its input, in one transaction, so a failure never marks it seen unread
            continue
        with store.transaction() as tx:
            save(tx, entry)
            if not entry.handed:
                continue
            if families and asking and (unclear := families.unclear(item.key)):
                version_choices.ask(tx, source.id, asking, *unclear, cfg=cfg)
            text = _entry_text(source, entry)
            filed = {"project": home} if home and (entry.personal or item.key in personal_keys) else None
            if item.key in unsorted_keys and not closed:
                filed = {**(filed or {}), "sort_pending": True}
            if item.key in kinds:
                filed = {**(filed or {}), "mail_kind": kinds[item.key]}
            if entry.older and not closed:
                filed = {**(filed or {}), "older_item": True}
            request = _hand_in(ws, store, tx, cfg, source, item, entry.change, text, now, closed, extra=filed)
        (result.new if entry.change == "new" else result.changed).append(request)
    for change, request in _hand_in_burst(ws, store, cfg, source, burst, now, home, personal_keys, save, catching_up):
        (result.new if change == "new" else result.changed).append(request)
    gone_keys = [k for k in seen if k not in listed] if poll.complete else [k for k in poll.removed if k in seen]
    # Something the read listed but couldn't read is still there.
    unreadable = {u.key for u in [*poll.unreadable, *result.unreadable]}
    gone_keys = [k for k in gone_keys if k not in unreadable]
    calendar = not poll.complete and source.connector in _CALENDAR_CONNECTORS
    missing, known = gone_keys, len(seen)
    sure: set[str] = set()  # what the calendar itself says is cancelled, or cut in two: never in doubt
    over: set[str] = set()
    if calendar:
        # A calendar's read lists only its window, so what it held is what this read lists or misses there. What it
        # misses past the end of its list isn't taken as gone, and counts here: a file that holds only its first few
        # events is asked about.
        from engine.connectors.calendar import called_off_of, goes_on_with, kept_back_of, missing_of

        over = {old for olds in goes_on.values() for old in olds}
        cut = {old for olds in goes_on_with(poll.state).values() for old in olds}
        sure = {*called_off_of(poll.state), *cut} & set(gone_keys)
        off = {k for k in missing_of(poll.state) if k in seen and k not in unreadable}
        missing = [k for k in [*gone_keys, *sorted(off - set(gone_keys))] if k not in sure]
        there = listed | unreadable | set(kept_back_of(poll.state))
        known = len({k for k in seen if k in there} | set(missing))
    if not baseline and (poll.complete or calendar) and _doubtful(store, cfg, source, known, missing):
        # What a read lacks is not concluded gone when it is nearly all the folder or calendar held (a drive that
        # disconnected lists nothing, a calendar file cut short): the last trusted baseline stays and the person
        # chooses.
        result.held, result.known = missing, known
        gone_keys = [k for k in gone_keys if k in sure]
        if not gone_keys:
            return result
    from engine.source_entries import dates_listed

    dates = dates_listed(poll.items) if calendar else ()
    result.removed.extend(
        _conclude_removals(ws, store, cfg, source, seen, gone_keys, now, baseline, families, dates, over)
    )
    return result


#: The core connectors whose removals are held like a folder's when nearly everything it held went at once.
_CALENDAR_CONNECTORS = frozenset({"calendar"})


#: What the assistant is told first about the two halves of a series its calendar cut in two, so neither the end of the
#: old one nor the new one is read as a meeting called off.
SPLIT_NEW = (
    "This goes on with an earlier repeating event of the same name: the calendar ended that one and lists its later "
    "dates here. A date listed here was not called off."
)
SPLIT_OLD = (
    "The calendar ended this repeating event and lists later dates of it as a new one of the same name. A date listed "
    "there was not called off."
)


def _carried(store: Any, source: Any, poll: Any) -> dict[str, list[str]]:
    """The new series of a calendar's read that go on with dates of earlier ones, whose kept dates are moved to them
    here, each with the keys of the earlier ones (`source_entries.carry`)."""
    if source.connector not in _CALENDAR_CONNECTORS:
        return {}
    from engine.connectors.calendar import goes_on_with
    from engine.source_entries import carry

    goes_on = goes_on_with(poll.state)
    return {new: goes_on[new] for new in carry(store, source, poll.items, goes_on)}


def _dates_to(source: Any, poll: Any) -> datetime | None:
    """How far ahead a calendar's read listed the dates of repeating events; None for a source that doesn't say."""
    if source.connector not in _CALENDAR_CONNECTORS:
        return None
    from engine.connectors.calendar import dates_to

    return dates_to(poll.state)


#: How many items that hand in nothing are marked gone in one write, so other writers get in between.
_GONE_AT_ONCE = 100


def held_kind(source: Any) -> str | None:
    """What a source's held removals are, for the words that ask about them: `event` for a calendar's; None for a
    folder's files."""
    return "event" if source.connector in _CALENDAR_CONNECTORS else None


def _doubtful(store: Any, cfg: Any, source: Any, known: int, gone: list[str]) -> bool:
    """Whether the removal of `gone` of the `known` items of a folder is too much to take on trust: every item it held
    (one file included), at least `watch.mass_removal_share` of them and at least five, or any of what an earlier read
    already held for the person while that hold stands. A calendar's removals are held the same way."""
    if not gone or source.connector not in versions.FOLDER_CONNECTORS | _CALENDAR_CONNECTORS:
        return False
    if len(gone) >= known:
        return True
    if len(gone) >= 5 and len(gone) / known >= cfg.watch.mass_removal_share:
        return True
    before = last_read(store, source.id)
    prior = (before.data.get("removal_hold") if before is not None else None) or {}
    return bool(prior) and set(gone) <= set(prior.get("keys") or [])


def _conclude_removals(
    ws: Any,
    store: Any,
    cfg: Any,
    source: Any,
    seen: dict[str, Any],
    keys: list[str],
    now: datetime,
    baseline: bool,
    families: Any = None,
    dates: Collection[str] = (),
    over: Collection[str] = (),
) -> list[str]:
    """Mark each of these saved items gone and, when the source reports removals, hand them in as removed: together, as
    one input (`_hand_in_burst`), whatever their number. A calendar entry kept from an item that went is called off, and
    a promise due at it told, unless it is a date of a series this read lists (`dates`, the entries' keys); a calendar
    event that nothing hangs on (`source_entries.hung_on`) and that has no earlier change waiting to be read is done
    with there, and handed in to nobody, and so is a series that goes on as another (`over`). An item a rule closes is
    recorded on its own and makes no run. Returns the requests made."""
    from engine import source_entries

    view = store.read()
    kept = source_entries.of_items(view, source, [k for k in keys if seen[k].data.get("message") is None])
    off = {key: source_entries.coming_off(key, entries, now, cfg, dates) for key, entries in kept.items()}
    hung = source_entries.hung_on(view, source, off) if off else set()
    # One another calendar still has on is no news for what hangs on it (`source_entries._hand_over`).
    elsewhere = source_entries.Elsewhere(view)
    hung = {key for key in hung if not all(elsewhere.of(e) for e in off[key])}
    reports = source.report_removed and not baseline
    waiting = _waiting_by_key(view, source.id, keys) if reports else {}

    # The entries a promise is due at and what other calendars still have on, read once in each write.
    promised: tuple[Any, set[str], Any] = (None, set(), None)

    def let_go(tx: Any, entry: _Entry) -> None:
        nonlocal promised
        tx.update("snapshot", entry.before.id, {"gone": True}, _WATCHER, read_version=entry.before.version)
        if entries := off.get(entry.item.key):
            if promised[0] is not tx:
                promised = (tx, source_entries.promised_at(tx), source_entries.Elsewhere(tx))
            source_entries.gone(tx, cfg, source, entries, now, promised[1], promised[2])

    quiet: list[_Entry] = []
    closed: list[_Entry] = []
    asked: list[_Entry] = []
    for key in keys:
        snapshot = seen[key]
        item = SourceItem(key, snapshot.data["title"], "", author=None)
        text = f"{snapshot.data['title']} is no longer in {source.label or source.id}."
        entry = _Entry(item, "", snapshot, {}, "removed", None, None, True, said=text)
        idle = key in over or snapshot.data.get("event") is not None and key not in hung and key not in waiting
        if not reports or idle or snapshot.data.get("message") is not None:
            quiet.append(entry)  # a message leaving its folder (filed, archived, deleted) is routine, never handed in
            continue
        facts = _change(cfg, source, item, "removed", _read_text(ws, snapshot.data["content_hash"]))
        entry.closed = classify(store, cfg, facts)[0]
        older = families.older_than_current(key, snapshot.data.get("changed_at"), gone=True) if families else None
        if older and entry.closed is None:
            entry.closed = {"rule": VERSION_RULE, "reason": older}
        if entry.closed is None:
            entry.waited = waiting.get(key, [])
            earlier = [_read_text(ws, view.get("source", r.data["source"]).data["content_hash"]) for r in entry.waited]
            entry.said = _THEN.join([*earlier, text])
        (asked if entry.closed is None else closed).append(entry)
    for start in range(0, len(quiet), _GONE_AT_ONCE):
        with store.transaction() as tx:
            for entry in quiet[start : start + _GONE_AT_ONCE]:
                let_go(tx, entry)
    made: list[str] = []
    for entry in closed:
        with store.transaction() as tx:
            let_go(tx, entry)
            made.append(
                _hand_in(ws, store, tx, cfg, source, entry.item, "removed", entry.said or "", now, entry.closed)
            )
    made += [request for _, request in _hand_in_burst(ws, store, cfg, source, asked, now, None, set(), let_go)]
    return made


def _sorted_reason(cfg: Any, what: str) -> str:
    """Why the assistant set a message aside, from the wording sheet and naming the assistant by its name."""
    from engine.sides import word

    name = (cfg.workspace.assistant_name or "").strip()
    return word(cfg, "setaside.sorted_as" if name else "setaside.sorted_as.unnamed").format(assistant=name, what=what)


def _assistant_sorted(
    ws: Any,
    store: Any,
    cfg: Any,
    source: Any,
    router: Any,
    unplaced: dict[str, dict[str, Any]],
    go: bool = False,
    requests: dict[str, str] | None = None,
) -> tuple[dict[str, dict[str, str]], set[str], str | None, set[str], dict[str, str]]:
    """The assistant's sorting (design 6.5, step 3) of the mail the rules couldn't place, as {item key: facts}: one
    run per batch of headers, never the text. Returns, by item key, the set-aside match of each message it set aside,
    the keys it answered personal (handed in and filed under the Personal project, never set aside), a note when
    some mail wasn't sorted by it, the keys of the mail the run couldn't be made for (handed in, waiting for the
    sorting before any other run), and the kind the run gave each message it answered (kept on its request).
    `requests` names the request of each message that has one, so what the person removes meanwhile isn't sent."""
    from engine import mail_sorting, offer_mail
    from engine.set_aside import SECTION_WORDS
    from engine.sides import word

    if cfg.watch.sorting != "ai" or not unplaced:
        return {}, set(), None, set(), {}
    sorted_ = mail_sorting.sort(
        ws,
        store,
        cfg,
        router,
        [mail_sorting.header_of(key, facts, cfg.watch.mail_kinds, cfg) for key, facts in unplaced.items()],
        data_level_of(cfg, source),
        go,
        provenance.sides_of_source(store.read(), cfg, source.id),
        source.id,
        requests,
    )
    turned_down = offer_mail.turned_down_for(store.read(), cfg, unplaced) if sorted_.sections else {}

    def why(key: str, section: str) -> str:
        """Why it was set aside: what the person said they don't need tracked, else what it was sorted as."""
        if interest := turned_down.get(key):
            return word(cfg, "areas.mail_declined_for").format(interest=interest)
        return _sorted_reason(cfg, SECTION_WORDS[section])

    marks = {
        key: {
            "rule": mail_sorting.RULE,
            "reason": why(key, section),
            "section": section,
            "by": "assistant",
        }
        for key, section in sorted_.sections.items()
    }
    return marks, sorted_.personal, sorted_.note, sorted_.unsorted, sorted_.kinds


def _personal_home(store: Any, cfg: Any) -> str | None:
    """The Personal project mail that is personal is filed under, when the workspace has one."""
    from engine import sides

    return sides.personal_project(store.read(), cfg)


def _awaiting_sorting(
    ws: Any,
    store: Any,
    cfg: Any,
    only: str | None = None,
    pending_only: bool = False,
    requests: set[str] | None = None,
) -> dict[str, list[tuple[Any, Any, SourceItem, dict[str, Any]]]]:
    """The mail the first go's sorting covers, by source id: each as (request, snapshot, item, facts). Mail handed in
    unsorted while the go was pending, still waiting for it or queued, whose message was never sorted. Mail the person
    pulled back as work, mail a rule now places or keeps, and changed messages are left out. Mail a new source's
    intake holds for its own go is covered too; `only` limits it to one source. `pending_only` keeps just the requests
    still marked `sort_pending`: mail the sorting couldn't be run for when it was handed in."""
    from engine import source_intake
    from engine.connectors import EventDetails
    from engine.dispatcher import waits_on_first_go

    if cfg.watch.sorting != "ai":
        return {}
    view = store.read()
    pulled = {ref for s in view.find("signal", {"kind": "pulled_back"}) for ref in s.data.get("refs", [])}
    sources = {s.id: s for s in cfg.watch.sources}
    waiting: dict[str, list[tuple[Any, Any, SourceItem, dict[str, Any]]]] = {}
    # Only what could still be sorted is read: the requests named, else those not finished, then their own inputs and
    # those inputs' items.
    asked: list[Any] = []
    for req in _requests_named(view, requests):
        data = req.data
        if data["task"] != "notes" or data["origin"] != "input" or not data.get("source") or req.id in pulled:
            continue
        if data.get("set_aside") or data.get("auto_closed") or data.get("folded_into") or data.get("dismissed"):
            continue
        if pending_only and not data.get("sort_pending"):
            continue
        if data["state"] == "queued" or waits_on_first_go(data) or source_intake.waits_on_go(data):
            asked.append(req)
    inputs = view.get_many("source", (req.data["source"] for req in asked))
    named = {sid: record.data.get("watched") or {} for sid, record in inputs.items()}
    pairs = {(w.get("source"), w.get("key")) for w in named.values() if only is None or w.get("source") == only}
    snaps = {
        pair: found[-1] for pair, found in view.snapshots_by_key(p for p in pairs if p[0] and p[1]).items() if found
    }
    for req in asked:
        watched = named.get(req.data["source"]) or {}
        snap = snaps.get((watched.get("source"), watched.get("key")))
        source = sources.get(watched.get("source", ""))
        if watched.get("change") != "new" or snap is None or source is None or (only and source.id != only):
            continue
        sd = snap.data
        if not sd.get("message") or sd.get("set_aside") or sd.get("gone") or sd.get("deleted"):
            continue
        item = SourceItem(
            sd["key"],
            sd["title"],
            _read_text(ws, sd["content_hash"]),
            author=sd.get("author"),
            changed_at=sd.get("changed_at"),
            link=sd.get("link"),
            event=EventDetails.from_dict(sd["event"]) if sd.get("event") else None,
            message=_message_of(sd.get("message")),
        )
        facts = _change(cfg, source, item, "new", None)
        closed, kept = classify(store, cfg, facts)
        if closed is None and not kept:
            waiting.setdefault(source.id, []).append((req, snap, item, facts))
    return waiting


def _requests_named(view: Any, requests: Collection[str] | None) -> list[Any]:
    """These requests, or every request that isn't finished, in id order."""
    if requests is None:
        return view.requests_unfinished()
    return sorted(view.get_many("request", requests).values(), key=lambda r: (id_number(r.id) or 0, r.id))


def awaiting_sorting_ids(
    ws: Any, store: Any, cfg: Any, only: str | None = None, requests: set[str] | None = None
) -> set[str]:
    """The requests whose mail a go's sorting covers (never sorted, still waiting or queued); of one source with
    `only`, and among `requests` when they are given, so a go for a few reads only those. A go marks them
    `sort_pending`, and the worker sorts them before any of them runs: nothing here asks the assistant."""
    waiting = _awaiting_sorting(ws, store, cfg, only, requests=requests)
    return {req.id for found in waiting.values() for req, _, _, _ in found}


def first_go_sorting(
    ws: Any, store: Any, cfg: Any, router: Any = None, only: str | None = None
) -> tuple[int, float | None, int]:
    """What the first go's sorting run adds to the spend: how many runs it makes, what the runs that have a price cost
    together (None when none has one) and how many have no price. Nothing when no mail waits for the sorting.
    `only` limits it to the mail of one source (a new source's intake). The cost is the most: every run at the full
    price (`first_go_sorting_range` also gives the likely price)."""
    runs, _likely, at_most, unpriced = first_go_sorting_range(ws, store, cfg, router, only)
    return runs, at_most, unpriced


def first_go_sorting_range(
    ws: Any,
    store: Any,
    cfg: Any,
    router: Any = None,
    only: str | None = None,
    found: dict[str, list[tuple[Any, Any, SourceItem, dict[str, Any]]]] | None = None,
) -> tuple[int, float | None, float | None, int]:
    """The first go's sorting as `first_go_sorting` counts it, in two figures: (runs, likely, at most, runs with no
    price). The likely price has the runs after the first charged with the packet's stable part at the account's cached
    price; the most has every run at the full price. Both None when no run has a price. `found`: what the sorting
    covers (`_awaiting_sorting`), when the caller has read it already."""
    from engine import mail_sorting

    if found is None:
        found = _awaiting_sorting(ws, store, cfg, only)
    if not found:
        return 0, None, None, 0
    if router is None:
        from engine.ai.router import Router

        router = Router(cfg, store, env=os.environ)
    sources = {s.id: s for s in cfg.watch.sources}
    runs, likely, at_most, unpriced = 0, 0.0, 0.0, 0
    for source_id, items in found.items():
        headers = [mail_sorting.header_of(item.key, facts, cfg.watch.mail_kinds, cfg) for _, _, item, facts in items]
        level = data_level_of(cfg, sources[source_id])
        soon, most, missing = mail_sorting.estimate_range(
            ws,
            cfg,
            router,
            headers,
            level,
            store.read(),
            provenance.sides_of_source(store.read(), cfg, source_id),
            source_id,
        )
        runs += -(-len(headers) // cfg.watch.sorting_batch)
        likely += soon
        at_most += most
        unpriced += missing
    priced = runs > unpriced
    return runs, (likely if priced else None), (at_most if priced else None), unpriced


def sort_before_first_go(
    ws: Any,
    store: Any,
    cfg: Any,
    router: Any = None,
    now: datetime | None = None,
    only: str | None = None,
    go: bool = True,
    pending_only: bool = False,
    requests: set[str] | None = None,
) -> int:
    """The person's first go covers the sorting of the mail that was handed in unsorted while it was pending: the
    mail requests still waiting for the go (or queued) whose message was never sorted go through the sorting run first,
    in the usual batches. Those it sets aside are closed as set aside, with the snapshot marked, and don't run; the
    rest are left for the go to start. Mail the person pulled back as work, mail a rule now places or keeps, and
    changed messages are left alone. Returns how many were set aside. Call it before the go is granted. `only`
    limits it to one source's mail (a new source's intake); `go` is False when nobody has given a go, so the
    sorting keeps the checks that wait for one. `pending_only` sorts just the mail whose requests are marked
    `sort_pending` (the worker's sorting before any other run); every request the sorting answers loses the mark, and
    one it couldn't be run for keeps it. Marked mail whose request the person's go already approved is sorted under
    that go, apart from marked mail nobody gave a go for. `requests` limits the sorting to those requests (a batch of
    the worker's pass), and the mark is cleared only on them."""
    waiting = _awaiting_sorting(ws, store, cfg, only, pending_only, requests)
    sources = {s.id: s for s in cfg.watch.sources}
    set_aside = 0
    still_waiting: set[str] = set()
    groups: list[tuple[str, list[tuple[Any, Any, SourceItem, dict[str, Any]]], bool]] = []
    for source_id, every in waiting.items():
        granted = [f for f in every if pending_only and not go and f[0].data.get("approval") == "granted"]
        rest = [f for f in every if f not in granted]
        groups += [(source_id, part, part_go) for part, part_go in ((granted, True), (rest, go)) if part]
    for source_id, every, with_go in groups:
        still = store.read().get_many("request", [req.id for req, _, _, _ in every])
        found = [f for f in every if f[0].id in still and still[f[0].id].data["state"] != "done"]
        if not found:
            continue  # the person removed them since they were read: nothing of them is sent
        marks, personal_keys, _note, unsorted, kinds = _assistant_sorted(
            ws,
            store,
            cfg,
            sources[source_id],
            router,
            {item.key: facts for _, _, item, facts in found},
            go=with_go,
            requests={item.key: req.id for req, _, item, _ in found},
        )
        home = _personal_home(store, cfg)
        for req, snap, item, _facts in found:
            if item.key in unsorted:
                still_waiting.add(req.id)
                continue  # the sorting couldn't be run for it: it stays marked and waits for it
            mark = marks.get(item.key)
            if mark is None:
                personal = home if home and item.key in personal_keys else None
                if personal or req.data.get("sort_pending") or item.key in kinds:
                    _file_under(store, req.id, personal, kinds.get(item.key))
                continue
            try:
                with store.transaction() as tx:
                    current, shot = tx.get("request", req.id), tx.get("snapshot", snap.id)
                    if current is None or current.data["state"] == "done":
                        continue  # the person removed it while the sorting ran: its answer changes nothing
                    tx.update(
                        "snapshot", shot.id, {"set_aside": _set_aside_of(mark)}, _SORTER, read_version=shot.version
                    )
                    tx.update(
                        "request",
                        current.id,
                        {
                            "state": "done",
                            "waiting": f"Set aside: {mark['reason']}",
                            "cause": None,
                            "approval": None,
                            "estimate_usd": None,
                            "set_aside": _set_aside_of(mark),
                            "sort_pending": False,
                        },
                        _SORTER,
                        read_version=current.version,
                    )
                set_aside += 1
            except StoreError:
                continue  # it changed meanwhile (the worker took it, or the person acted); it stays as work
    if pending_only and only is None:
        # A marked request the sorting no longer covers (a rule places it now, the person pulled it back, or the
        # sorting is off) has nothing to wait for.
        for req in _requests_named(store.read(), requests):
            if req.data.get("sort_pending") and req.data["state"] == "queued" and req.id not in still_waiting:
                _file_under(store, req.id, None)
    if set_aside:
        from engine import offer_mail

        offer_mail.settle(store, cfg, now, ws)
    return set_aside


def _file_under(store: Any, request_id: str, project: str | None, kind: str | None = None) -> None:
    """The sorting answered for a request it isn't setting aside: file it under this project when it names none, as
    the sorting's personal answer does for mail handed in before the first go, keep the kind the sorting gave it
    (`mail_kind`), and clear its `sort_pending` mark. A request that changed meanwhile, or that the person removed, is
    left as it is, so its Undo still finds it."""
    try:
        with store.transaction() as tx:
            current = tx.get("request", request_id)
            if current is None or current.data["state"] == "done":
                return
            changes: dict[str, Any] = {}
            if project and not current.data.get("project"):
                changes["project"] = project
            if current.data.get("sort_pending"):
                changes["sort_pending"] = False
            if kind is not None and current.data.get("mail_kind") != kind:
                changes["mail_kind"] = kind
            if changes:
                tx.update("request", current.id, changes, _SORTER, read_version=current.version)
    except StoreError:
        pass


def _carried_sorting(before: Any) -> dict[str, str] | None:
    """What the assistant set aside stays set aside when the item changes: its mark, as a match."""
    mark = before.data.get("set_aside") if before is not None else None
    if mark and mark.get("by") == "assistant" and mark.get("section"):
        return {"rule": mark["rule"], "reason": mark["reason"], "section": mark["section"], "by": "assistant"}
    return None


def _input_text(
    source: Any, item: SourceItem, change: str, old: str | None, replaces: str | None = None, note: str | None = None
) -> str:
    where = source.label or source.id
    if note:
        # Right under the line that says it is new, so what follows still starts with the message's own header lines.
        first, _, rest = _input_text(source, item, change, old, replaces).partition("\n\n")
        return f"{first}\n{note}\n\n{rest}"
    if replaces:
        first = f"This is the current version of the document. It replaces the earlier version {replaces}; it wins.\n\n"
        return first + _input_text(source, item, change, old)
    if change == "new":
        return f"New in {where}: {item.title}\n\n{item.text}"
    diff = difflib.unified_diff(
        (old or "").splitlines(), item.text.splitlines(), "before", "now", n=CONTEXT_LINES, lineterm=""
    )
    shown = "\n".join(list(diff)[2:])
    return f"Changed in {where}: {item.title}\n\nWhat changed:\n{shown}\n\nIt now reads:\n{item.text}"


#: What the assistant is told first about files of one name with different dates, one of them marked as finished. The
#: names can't tell a document's draft from another week's minutes, so it is left to the assistant.
_EITHER = "as weekly minutes are. Judge by what each says."


def _draft_note(families: versions.Families, key: str) -> str | None:
    """What is said before a finished file about the earlier ones that may be its drafts, and before such an earlier
    file about the finished one after it; None when the names say nothing of the kind."""
    if drafts := families.drafts_before(key):
        if len(drafts) == 1:
            return f"An earlier file, {drafts[0]}, may be a draft of this one, or a document of its own, {_EITHER}"
        named = f"{', '.join(drafts[:-1])} and {drafts[-1]}"
        return f"Earlier files, {named}, may be drafts of this one, or documents of their own, {_EITHER}"
    if final := families.final_after(key):
        return (
            f"A later file, {final}, is marked as finished. This one may be a draft of it, or a document of its own, "
            f"{_EITHER}"
        )
    return None


def _message_dict(message: Any) -> dict[str, Any] | None:
    """A message's details as plain data, the way the snapshot keeps them (each list of several as a list)."""
    from dataclasses import asdict

    if message is None:
        return None
    from engine.connectors import MESSAGE_PLACES

    return {
        **asdict(message),
        "categories": list(message.categories),
        "participants": list(message.participants),
        "references": list(message.references),
        "reply_to": list(message.reply_to),
        "where": message.where if message.where in MESSAGE_PLACES else None,
    }


def _set_aside_of(closed: dict[str, str] | None) -> dict[str, str] | None:
    """A match that sets mail aside, as the snapshot keeps it: {section, rule, reason}, and `by` when the assistant's
    sorting made it."""
    if not closed or not closed.get("section"):
        return None
    mark = {"section": closed["section"], "rule": closed["rule"], "reason": closed["reason"]}
    return {**mark, "by": closed["by"]} if closed.get("by") else mark


def _kept_set_aside(before: Any) -> dict[str, str] | None:
    """What the person set aside by hand stays set aside when the item changes."""
    mark = before.data.get("set_aside") if before is not None else None
    return mark if mark and mark.get("by") == "person" else None


def _details(item: SourceItem) -> dict[str, Any]:
    """What a calendar or mail item is, as the snapshot keeps it."""
    return {
        "link": readable(item.link),
        "changed_at": item.changed_at,
        "event": _event_dict(item.event),
        "message": _message_dict(item.message),
        "headers_only": item.message is not None and message_copies.headers_alone(item.text),
    }


def _event_dict(event: Any) -> dict[str, Any] | None:
    """An event's details as plain data, the way the snapshot keeps them (its lists as lists)."""
    from dataclasses import asdict

    return json.loads(json.dumps(asdict(event))) if event is not None else None


def _change(cfg: Any, source: Any, item: SourceItem, change: str, old: str | None) -> dict[str, Any]:
    """What triage matchers see about a change."""
    before, now = old or "", item.text
    diff = list(difflib.ndiff(before.splitlines(), now.splitlines())) if change == "changed" else []
    return {
        "source": source.id,
        "key": item.key,
        "title": item.title,
        "change": change,
        "author": item.author,
        "before": before,
        "now": now,
        "added": [line[2:] for line in diff if line.startswith("+ ")],
        "removed": [line[2:] for line in diff if line.startswith("- ")],
        "our_accounts": list(cfg.workspace.our_accounts),
        "message": _message_dict(item.message),
    }


def _named_in(name: str | None, accounts: Any) -> bool:
    """Whether a name an item's author is given by is one of these account names, ignoring case and spacing."""
    return bool(name) and " ".join(name.split()).lower() in {" ".join(a.split()).lower() for a in accounts}


def is_own_work(cfg: Any, source: Any, item: SourceItem, view: Any = None) -> bool:
    """Whether a change is the person's own work: the source is the person's (its author is the person's id, or it is
    read from the sent role), or the change was made under one of the names the person uses where a service signed the
    author in (never a calendar invitation's organizer or a feed's author). A message is theirs only
    when it is proven to be (`capture.proven_own`: the service proved the sender and a copy is in their sent mail); one
    that only says it is from them is like anyone else's. With a `view`, so is one that a mailbox they send from holds
    among its sent mail, received here with its sender proved (`message_copies.sent_by_person`). The app's own names are
    kept apart, so what the app published never reads as the person's edit."""
    from engine.capture import proven_own

    person = cfg.workspace.user.person
    if person and (source.author == person or getattr(source, "role", None) == "sent"):
        return True
    if item.message is not None:
        return proven_own(cfg, item) or (view is not None and message_copies.sent_by_person(view, cfg, item))
    if item.event is not None or getattr(source, "connector", None) in AUTHOR_NOT_PROVEN:
        # An invitation's organizer and a feed's author are written by whoever made the file: a name there proves
        # nothing about who it is.
        return False
    return _named_in(item.author, own_names(cfg))


#: The core connectors whose items carry an author that whoever wrote the file chose, never one a service signed in.
AUTHOR_NOT_PROVEN = frozenset({"feed", "calendar"})


def _hand_in(
    ws: Any,
    store: Any,
    tx: Any,
    cfg: Any,
    source: Any,
    item: SourceItem,
    change: str,
    text: str,
    now: datetime,
    closed: dict[str, Any] | None,
    ctx: WriteContext = _WATCHER,
    extra: dict[str, Any] | None = None,
    burst: bool = False,
    waited: list[Any] | None = None,
) -> str:
    """Save the input's text and queue it for the assistant, as outside content: closed at once when a triage rule
    matches, and with any older change to the same item that is still waiting folded in, so they are read once, in
    order. The records are written as `ctx`. `extra`: more fields for the request (a first read taking a source in
    holds it for one go); a request closed at once keeps only its `intake` mark. `waited`: the requests for earlier
    changes to fold in, when the caller found them and `text` already holds their words."""
    if waited is not None:
        again = [tx.get("request", r.id) for r in waited]
        folded = [r for r in again if r is not None and r.data["state"] == "queued"]
    else:
        folded = [] if closed or burst else _waiting_by_key(tx, source.id, [item.key]).get(item.key, [])
    earlier = [_read_text(ws, tx.get("source", r.data["source"]).data["content_hash"]) for r in folded]
    # A sender's limit on any of the messages read together limits them all, to the people every limit holds.
    known = People.from_records(
        {p.id: p.data for p in tx.list("person")},
        cfg.workspace.user.person,
        self_words=language_words(cfg.language, "self_words"),
    )
    kept = {
        "reply_to": list(item.message.reply_to) if item.message is not None else [],
        "automatic": item.message.automatic if item.message is not None else None,
    }
    limit = audience.narrowest(
        audience.limit_of(t, language_words(cfg.language, "limit_markings"), known, kept) for t in (text, *earlier)
    )
    if folded and waited is None and change != "new":
        text = _THEN.join([*earlier, text])  # a message read with its text at last holds all its headers said
    digest = _keep_text(ws, text)
    received = item.message.received if item.message is not None and mail_times(item.message.received, now) else None
    by_you = is_own_work(cfg, source, item, tx)
    by_us = not by_you and _named_in(item.author, cfg.workspace.our_accounts)
    record = tx.create(
        "source",
        {
            "received_at": received or now.isoformat(),
            "sent_at": received,
            "kind": f"watched:{source.connector}",
            "title": f"{item.title}"[:120],
            "content_hash": digest,
            "trust": "untrusted",
            "projects": [source.project] if source.project else [],
            "sensitivity": data_level_of(cfg, source),
            "url": readable(item.link),
            **({"audience": limit} if limit else {}),
            "watched": {
                "source": source.id,
                "key": item.key,
                "change": change,
                "author": item.author,
                "sender_verified": item.message.sender_verified if item.message is not None else None,
                **kept,
                "by_us": by_us,
                "by_you": by_you,
                "also_in": message_copies.also_held(tx, source.id, item),
                "credited_to": source.author,
            },
        },
        ctx,
    )
    data: dict[str, Any] = {
        "task": "notes",
        "source": record.id,
        "origin": "input",
        "state": "queued",
        "waiting": STARTING,
        "created_at": now.isoformat(),
    }
    if closed and closed.get("section"):
        data.update(
            state="done",
            waiting=f"Set aside: {closed['reason']}",
            set_aside=_set_aside_of(closed),
        )
    elif closed:
        data.update(state="done", waiting=f"Closed by {closed['rule']}: {closed['reason']}", auto_closed=closed)
    if getattr(source, "role", None) == "deleted":
        data["source_role"] = "deleted"
        if item.event is not None and entry_rules.carries_invitation(item.event, *entry_rules.identity(tx, cfg)):
            data["source_invitation"] = True
    if extra:
        data.update({k: v for k, v in extra.items() if not closed or k in ("intake", "scope")})
    request = tx.create("request", data, ctx)
    for older in [*folded, *([] if closed else message_copies.headers_waiting(tx, cfg, source.id, item))]:
        tx.update(
            "request",
            older.id,
            {"state": "done", "waiting": FOLDED, "folded_into": request.id},
            ctx,
            read_version=older.version,
        )
    return request.id


#: What an input says that a newer change to the same item took the place of.
FOLDED = "Folded into a newer change to the same item"

#: What joins the words of several changes to one item that are read together.
_THEN = "\n\nThen:\n\n"


def _waiting_by_key(view: Any, source: str, keys: Iterable[str]) -> dict[str, list[Any]]:
    """The requests for changes to these items of a source that the assistant hasn't started, by the item's key, oldest
    first. They are found from the items, through the indexes on them, so the requests waiting for anything else are
    never read, however many there are."""
    found: dict[str, list[Any]] = {}
    for (_, key), requests in view.requests_of_watched((source, key) for key in keys).items():
        if queued := [r for r in requests if r.data["state"] == "queued"]:
            found[key] = sorted(queued, key=lambda r: str(r.data["created_at"]))
    return found


def _same_words(ws: Any, before: Any, text: str, digest: str) -> bool:
    """Whether an item read again says what was saved: the same hash, or saved text that was markup and reads as this
    text."""
    if before.data["content_hash"] == digest:
        return True
    saved = _read_text(ws, before.data["content_hash"])
    return bool(saved) and as_text(saved) == text


def _keep_text(ws: Any, text: str) -> str:
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    ws.sources_dir.mkdir(parents=True, exist_ok=True)
    path = ws.sources_dir / f"{digest}.txt"
    if not path.exists():
        write_whole(path, text)
    return digest


def _text_path(ws: Any, digest: str) -> Path:
    return ws.sources_dir / f"{digest}.txt"


def _read_text(ws: Any, digest: str) -> str:
    path = _text_path(ws, digest)
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _record(store: Any, source: str, now: datetime, clock: float, outcome: str, **values: Any) -> None:
    """Keep one read of a source: a run record for a read that found or changed something, or failed; for one that found
    nothing new, only its time and what it had of its own, beside the records (`engine.storage.quiet_reads`)."""
    data = {
        "source": source,
        "started_at": now.isoformat(),
        "seconds": round(time.monotonic() - clock, 3),
        "outcome": outcome,
        **values,
    }
    with store.transaction() as tx:
        last = _last_run(tx, source)
        facts = _nothing_new(last, data)
        if facts is not None:
            quiet_reads.keep(tx, source, last.id, now, facts, worked=outcome in _WORKED)
            return
        tx.create("watch_run", data, WriteContext(actor="watcher", trust="trusted", op="watch.run"))


def _nothing_new(last: Any | None, data: dict[str, Any]) -> dict[str, Any] | None:
    """What a read has of its own when it says nothing the source's latest run did not say already, else None: a read
    that worked after one that worked, handed nothing in and says the same of the source; or no network after no
    network. A failed read, one told to wait and a first read always say something."""
    if last is None:
        return None
    read = WatchRun.model_validate({**data, "id": last.id}).model_dump(mode="json")
    if data["outcome"] == "offline":
        same = ("outcome", "error", "refused_status", "refused_reason")
        return {"seconds": read["seconds"]} if all(read[k] == last.data.get(k) for k in same) else None
    if data["outcome"] != "ok" or last.data["outcome"] not in _WORKED:
        return None
    if any(read[k] != none for k, none in _OWN_NONE.items()):
        return None
    before = WatchRun.model_validate(last.data).model_dump(mode="json")
    if any(read[k] != before[k] for k in _SAID_OF_SOURCE):
        return None
    return {k: read[k] for k in _OWN_FACTS}


def plain_what(kind: str, detail: str | None, own: bool = False) -> str:
    """The first sentence of a problem: the detail when it is in the app's own words (it found the fault itself, or a
    connector it ships wrote it), else the kind's usual sentence."""
    if (own or kind == "addon") and detail:
        return detail
    return advice_sentence("sources.what." + kind) or advice_sentence("sources.what.generic")


ADVICE_FILE = Path(__file__).parent / "defaults" / "source_advice.yaml"


@lru_cache(maxsize=1)
def _advice() -> dict[str, str]:
    return yaml.safe_load(ADVICE_FILE.read_text(encoding="utf-8")) or {}


#: The advice that sends the person to a password box: it fits a connection with a password, never one that signed in on
#: the service's own page.
PASSWORD_ADVICE = frozenset(
    f"sources.advice.{key}"
    for key in ("check_credentials", "check_password", "create_app_password", "review_server_message")
)
SIGN_IN_AGAIN = "sources.advice.sign_in_again"


def _sign_in_advice(store: Any, connector: str, advice_key: str | None) -> str | None:
    """The advice a failed read of this connector carries: a connector of an add-on that signs in as the person never
    sends them to a password box (it has none); it says to sign in again."""
    if advice_key in PASSWORD_ADVICE and _signs_in(store, connector):
        return SIGN_IN_AGAIN
    return advice_key


def _signs_in(store: Any, connector: str) -> bool:
    """Whether this connector belongs to an add-on that signs in as the person on the service's own page."""
    if "/" not in connector:
        return False
    plugin = connector.split("/", 1)[0]
    return any(sign.plugin == plugin for sign in store.plugins.sign_ins().values())


def advice_for(kind: str, advice_key: str | None = None) -> str:
    """What to do about a source that failed: the sentence the connector named by wording key, else the kind's usual
    one. The screen words the same key from its own sheet."""
    if advice_key and advice_key in _advice():
        return _advice()[advice_key]
    return advice_sentence("sources.todo." + kind)


def advice_sentence(key: str) -> str:
    """One sentence of the advice sheet by its wording key; empty when there is none."""
    return _advice().get(key, "")


def _said(key: str, /, **values: Any) -> str:
    """A sentence of the advice sheet with its places filled in."""
    return advice_sentence(key).format(**values)


def problem_sentence(what: str, advice: str) -> str:
    """What went wrong and what to do, as sentences (no second full stop when the words already end one)."""
    what = what if what.endswith((".", "!", "?")) else what + "."
    what = what[:1].upper() + what[1:]  # a service's own words begin lower case; a sentence begins with a capital
    return " ".join([what, advice]).strip()


def _own_words(source: Any, err: ConnectorError) -> bool:
    """Whether a failure's detail is in the app's own words (the app found the fault, a connector it ships wrote it, or
    it is the answer-too-large notice), so a screen may say it as a sentence."""
    return bool(err.detail) and (source.connector in CORE or isinstance(err, AddonMissing | AnswerTooLarge))


def _maybe_ask(store: Any, cfg: Any, source: Any, err: ConnectorError) -> str:
    """The problem in words; at the configured count of failures in a row, one question to the person."""
    where = source.label or source.id
    own = _own_words(source, err)
    what = (
        _said("sources.cant_read_why", where=where, detail=err.detail)
        if own
        else _said("sources.cant_read", where=where)
    )
    problem = problem_sentence(what, advice_for(err.kind, err.advice_key))
    if failures_in_a_row(store, source.id) != cfg.watch.failures_before_asking:
        return problem
    # A connection that signs in as the person is told on Today as its account's one line, with the button that signs in
    # again: a question for each of its connections would say the same thing again.
    if source.account or _signs_in(store, source.connector):
        return problem
    pm = cfg.workspace.user.person
    if not pm or store.read().get("person", pm) is None:
        return problem
    with store.transaction() as tx:
        tx.create(
            "question",
            {
                "to": pm,
                "title": _said("sources.cant_read", where=where),
                "text": problem,
                "kind": "decision",
                "resolves": {"kind": "watch", "source": source.id},
            },
            WriteContext(actor="watcher", trust="trusted", op="watch.problem"),
        )
    return problem


#: The most files one reason of a folder's question names; it says how many more there are.
_FILES_NAMED = 50
#: The most unread things one read's record lists; `skipped` counts them all.
_UNREAD_RECORDED = 500


#: What a connector adds to its reason for its own use: the kind of the fault and the service's status.
_FAULT_KIND = re.compile(r"\s*\((?:outage|no_access|not_found|offline|throttled|auth)(?:, status \d+)?\)")


def _machine_made(key: str) -> bool:
    """Whether a service's name for a thing is a code no person knows it by: one long run holding digits. A number made
    of parts that are each all letters or all digits, like PROJ-2026-00123, is one people use."""
    if len(key) < 12 or re.search(r"\s", key) or sum(c.isdigit() for c in key) < 4:
        return False
    parts = [p for p in re.split(r"[-_./#]", key) if p]
    return not (len(parts) > 1 and any(p.isalpha() for p in parts) and all(p.isalpha() or p.isdigit() for p in parts))


def _inside_a_sentence(reason: str) -> str:
    """A reason as it goes on from other words: a small first letter, unless its first word is an abbreviation."""
    return reason if re.match(r"[A-Z](?:\w*[A-Z]|\b(?!\s))|I\b", reason) else reason[:1].lower() + reason[1:]


def _items_text(items: Sequence[dict[str, Any]], where: str) -> str:
    """What the question about a service's unread items says: each with why, by what a person knows it by. One the
    service names only by a code is told by when it was tried, and says that this is what the time is."""

    def told(item: dict[str, Any]) -> str:
        which = "named" if item.get("named") else "seen" if item.get("seen") else "item"
        reason = _FAULT_KIND.sub("", item["reason"]).strip().rstrip(".")
        return _said(
            f"sources.unreadable.{which}",
            key=_outside_words(item["key"], _KEY_CHARS),
            named=item.get("named"),
            seen=item.get("seen"),
            reason=_inside_a_sentence(reason),
        )

    listed = "; ".join(told(i) for i in items)
    return _said("sources.unreadable.text", items=listed, where=where)


def _files_text(items: Sequence[dict[str, Any]], where: str) -> str:
    """What the question about a folder's unread files says: one line for each reason, with the files it is true of."""
    by_reason: dict[str, list[str]] = {}
    for i in items:
        by_reason.setdefault(i["reason"], []).append(_outside_words(i["key"], _KEY_CHARS))
    groups = []
    for reason, names in by_reason.items():
        listed = ", ".join(names[:_FILES_NAMED])
        if len(names) > _FILES_NAMED:
            listed = _said("sources.unreadable.files.more", names=listed, count=len(names) - _FILES_NAMED)
        told = reason[:1].upper() + reason[1:]
        groups.append(_said("sources.unreadable.files.group", reason=told, names=listed))
    return _said("sources.unreadable.files.text", groups="\n".join(groups), where=where)


def _tell_unreadable(store: Any, cfg: Any, source: Any, unreadable: Sequence[Any], now: datetime) -> None:
    """What a read found but couldn't read is never a silent skip: one open decision for the person per source names
    each item and why, kept until the person drops it (a later read adds what it finds to the same one). An item a
    question the person already closed named is not asked about again, so a file a folder still holds unread is told
    once, not at every read. For a folder a question the person closed also holds for the reasons it named there, so the
    next picture isn't asked about again, while a file that can't be read for another reason is; the read's record
    still counts every file. A folder's file is known by its name and size, so another file put in its place takes its
    place in an open question. Nothing is written when the person isn't known, or when the open one
    already names every item."""
    if not unreadable:
        return
    pm = cfg.workspace.user.person
    if not pm or store.read().get("person", pm) is None:
        return
    asked = [
        q
        for q in store.read().list("question")
        if (q.data.get("resolves") or {}).get("kind") == "watch_unreadable"
        and q.data["resolves"].get("source") == source.id
    ]
    open_one = next((q for q in asked if q.data["status"] == "open"), None)
    closed = [i for q in asked if q.data["status"] != "open" for i in q.data["resolves"].get("items") or []]
    settled = {i["reason"] for i in closed} if source.connector in FILE_FOLDERS else set()
    before = {i["key"]: i for i in (open_one.data["resolves"].get("items") or [] if open_one else [])}
    found = dict(before)
    told_of: dict[str, list[Any]] = {}
    for i in closed:
        told_of.setdefault(i["key"], []).append(i)
    for u in unreadable:
        size = u.size if isinstance(u, UnreadFile) else None
        named = u.named if isinstance(u, SetAside) else ""
        item = {
            "key": u.key,
            "reason": u.reason,
            **({"named": named} if named else {}),
            **({"seen": clock.moment_words(now, cfg)} if not named and _machine_made(u.key) else {}),
            **({"size": size} if size is not None else {}),
        }
        told = any(size is None or i.get("size") in (None, size) for i in told_of.get(u.key, ()))
        if u.key in before and (size is None or before[u.key].get("size") == size):
            continue
        if u.key in before or not (told or u.reason in settled):
            found[u.key] = item
    if found == before:
        return
    items = list(found.values())
    where = source.label or source.id
    count = len(items)
    title = _said("sources.unreadable.title." + ("one" if count == 1 else "other"), count=count, where=where)
    text = _files_text(items, where) if source.connector in FILE_FOLDERS else _items_text(items, where)
    resolves = {"kind": "watch_unreadable", "source": source.id, "items": items}
    # The items' names and ids are words from outside, so a run that is given this question gets them marked so.
    context = WriteContext(actor="watcher", trust="untrusted", op="watch.unreadable")
    with store.transaction() as tx:
        if open_one is None:
            tx.create(
                "question",
                {"to": pm, "title": title, "text": text, "kind": "decision", "resolves": resolves},
                context,
            )
        else:
            tx.update(
                "question",
                open_one.id,
                {"title": title, "text": text, "resolves": resolves},
                context,
                read_version=open_one.version,
            )


#: What a read that stopped with an error nothing expected says, and its advice: what the person can do about it. A
#: fault of this computer's is said as that, never as something the source holds.
CRASH = ("sources.crash", "sources.todo.unreadable")
COMPUTER_CRASH = ("sources.crash.computer", "sources.todo.computer")


def crash_wait(cfg: Any, interval: float, failures: int) -> timedelta:
    """How long a source waits after a read that stopped with an error nothing expected: one read interval (in minutes)
    after the first, doubled for each such failure in a row after it, never more than `watch.crash_wait_max_hours`."""
    longest = timedelta(hours=cfg.watch.crash_wait_max_hours)
    return min(timedelta(minutes=interval) * 2 ** min(max(failures - 1, 0), 16), longest)


def record_crash(store: Any, source_id: str, now: datetime, err: BaseException, cfg: Any = None) -> None:
    """A read that stopped with an error nothing expected, recorded as a failed read of its source (so the line that
    says a source can't be read, and the count of failures in a row, apply) and never as a stop of the other sources.
    The error's own words are not kept: they may quote what was being read; its type is, so it can be reported. With
    the config, it counts toward the one question about the source at `watch.failures_before_asking` failures in a row,
    and the source waits longer after each such failure in a row (`crash_wait`)."""
    log.error("Reading source %s failed: %s", source_id, type(err).__name__, exc_info=err)
    source = next((s for s in cfg.watch.sources if s.id == source_id), None) if cfg is not None else None
    computers = isinstance(err, COMPUTER_FAULTS)
    said, advice = COMPUTER_CRASH if computers else CRASH
    wait: dict[str, Any] = {}
    if source is not None:
        failures = len(_crashes_in_a_row(store, source_id)) + 1
        after = crash_wait(cfg, interval_minutes(store, cfg, source), failures)
        wait = {"retry_at": (now + after).isoformat()}
    _record(
        store,
        source_id,
        now,
        time.monotonic(),
        "failed",
        error_kind="unreadable",
        error=_said(said),
        error_type=type(err).__name__[:80],
        **({"error_own": True, "error_advice": advice} if computers else {}),
        **wait,
    )
    if source is not None:
        _maybe_ask(store, cfg, source, ConnectorError("outage", _said(said), advice_key=advice))


def _crashes_in_a_row(store: Any, source: str) -> list[Any]:
    """The latest reads of a source that stopped with an error nothing expected, newest first, up to the first read
    that didn't (offline and throttled reads are passed over, as `failures_in_a_row` does)."""
    found = []
    for run in reversed(store.read().find("watch_run", {"source": source})):
        if run.data["outcome"] in ("offline", "throttled"):
            continue
        if run.data["outcome"] != "failed" or run.data.get("error_kind") != "unreadable":
            break
        found.append(run)
    return found


def _close_question(store: Any, source: str) -> None:
    """A read that works ends the question about that source."""
    open_ones = [
        q
        for q in store.read().list("question")
        if (q.data.get("resolves") or {}).get("kind") == "watch"
        and q.data["resolves"].get("source") == source
        and q.data["status"] == "open"
    ]
    if not open_ones:
        return
    with store.transaction() as tx:
        for question in open_ones:
            tx.update(
                "question",
                question.id,
                {"status": "dropped"},
                WriteContext(actor="watcher", trust="trusted", op="watch.recovered"),
                read_version=question.version,
            )


def hand_in_recent(
    ws: Any, store: Any, cfg: Any, source_id: str, now: datetime | None = None, router: Any = None
) -> list[str]:
    """Hand the assistant what a source already holds from the recent past or near future (its `first_run_hours`
    around now) that it hasn't been handed yet: the person asks for this after a first read that only noted what was
    there. Triage rules and the assistant's sorting of mail apply as for any change. Returns the requests made. It
    waits for a read of the same source under way, and holds that source's lock while it works, so the same item is
    never handed in twice: a press that must answer at once runs it through `Worker.do_apart`."""
    with _read_lock(ws, source_id):
        made = _hand_in_recent(ws, store, cfg, source_id, now, router)
        _after_mail(ws, store, cfg, now or datetime.now(UTC))
        return made


def hand_in_snapshot(ws: Any, store: Any, cfg: Any, snapshot_id: str, now: datetime | None = None) -> str | None:
    """Hand the assistant an item the source holds that was never handed in (it was noted on a first read, or set
    aside), whatever its age. Returns the request made, or None when the item isn't there. A message is handed in from
    the copy kept here, also when its mailbox isn't set up any more."""
    snap = store.read().get("snapshot", snapshot_id)
    if snap is None or hand_in_problem(ws, cfg, snap):
        return None
    with handing_in(ws, store, cfg, snapshot_id, now) as tx:
        return hand_in_snapshot_in(ws, store, tx, cfg, snapshot_id, now)


@contextlib.contextmanager
def handing_in(ws: Any, store: Any, cfg: Any, snapshot_id: str, now: datetime | None = None) -> Iterator[Any]:
    """One transaction in which a held item is handed in (`hand_in_snapshot_in`) with whatever goes with it, followed by
    what comes after mail is taken in. A request for an item already waiting is folded into the new one, so a read of
    the same source under way can't make it twice: the source's lock is taken when it is free and never waited for, so
    the press doesn't stand behind a long reading."""
    snap = store.read().get("snapshot", snapshot_id)
    lock = _read_lock(ws, snap.data["source"] if snap is not None else "")
    held = lock.acquire(blocking=False)
    try:
        with store.transaction() as tx:
            yield tx
        _after_mail(ws, store, cfg, now or datetime.now(UTC))
    finally:
        if held:
            lock.release()


def hand_in_problem(ws: Any, cfg: Any, snap: Any) -> str | None:
    """Why an item a source holds can't be handed in, or None. A message needs only the copy kept here; anything else
    needs its source, which says whose work it is."""
    if snap.data.get("deleted") or not (ws.sources_dir / f"{snap.data['content_hash']}.txt").exists():
        return said("routes.this_message_isnt_kept_so_cant_be_read")
    if not snap.data.get("message") and all(s.id != snap.data["source"] for s in cfg.watch.sources):
        return said("routes.the_source_this_came_from_is_gone")
    return None


def _source_of_kept(tx: Any, cfg: Any, source_id: str) -> Any:
    """The source a kept message came from. For a mailbox that isn't set up any more, one that stands in for it: it is
    as private as the most private thing ever handed in from that mailbox, and restricted when nothing was, so a
    message never becomes less private because its mailbox was removed."""
    if found := next((s for s in cfg.watch.sources if s.id == source_id), None):
        return found
    from engine.config.schema import WatchSource

    known = tx.watched_levels(source_id)
    level = max((v for v in known if v in DATA_LEVELS), key=DATA_LEVELS.index, default="restricted")
    connector = known.get(level, "").removeprefix("watched:") or "mailbox"
    return WatchSource(id=source_id, connector=connector, data_level=level)


def hand_in_snapshot_in(
    ws: Any,
    store: Any,
    tx: Any,
    cfg: Any,
    snapshot_id: str,
    now: datetime | None = None,
    ctx: WriteContext = _WATCHER,
) -> str | None:
    """`hand_in_snapshot` inside a transaction the caller holds, so it commits or rolls back with the caller's other
    changes, and its records are written as `ctx` (so a change that holds them can undo them). `handing_in` is such a
    transaction."""
    snap = tx.get("snapshot", snapshot_id)
    if snap is None or hand_in_problem(ws, cfg, snap):
        return None
    data = snap.data
    source = _source_of_kept(tx, cfg, data["source"])
    from engine.connectors import EventDetails

    item = SourceItem(
        data["key"],
        data["title"],
        _read_text(ws, data["content_hash"]),
        author=data.get("author"),
        changed_at=data.get("changed_at"),
        link=data.get("link"),
        event=EventDetails.from_dict(data["event"]) if data.get("event") else None,
        message=_message_of(data.get("message")),
    )
    return _hand_in(
        ws,
        store,
        tx,
        cfg,
        source,
        item,
        "new",
        _input_text(source, item, "new", None, note=_told_first(tx, cfg, source, item)),
        now or datetime.now(UTC),
        None,
        ctx,
    )


def item_of_snapshot(ws: Any, data: dict[str, Any]) -> SourceItem:
    """A noted item as the connector's own type, with its saved text."""
    from engine.connectors import EventDetails

    return SourceItem(
        data["key"],
        data["title"],
        _read_text(ws, data["content_hash"]),
        author=data.get("author"),
        changed_at=data.get("changed_at"),
        link=data.get("link"),
        event=EventDetails.from_dict(data["event"]) if data.get("event") else None,
        message=_message_of(data.get("message")),
    )


def _message_of(details: dict[str, Any] | None) -> Any:
    """A snapshot's kept message details as the connector's own type."""
    from engine.connectors import MessageDetails

    if not details:
        return None
    several = ("categories", "reply_to")
    return MessageDetails(**{**details, **{name: tuple(details.get(name) or ()) for name in several}})


def _hand_in_recent(
    ws: Any, store: Any, cfg: Any, source_id: str, now: datetime | None, router: Any = None
) -> list[str]:
    now = now or datetime.now(UTC)
    source = next((s for s in cfg.watch.sources if s.id == source_id), None)
    if source is None:
        raise StoreError(_said("sources.no_source", source=source_id))
    window = timedelta(hours=source.first_run_hours)
    return _hand_in_window(
        ws, store, cfg, source_id, now, router, lambda data: is_recent(data, data.get("changed_at"), now, window)
    )


def _hand_in_window(
    ws: Any,
    store: Any,
    cfg: Any,
    source_id: str,
    now: datetime,
    router: Any,
    accept: Any,
    extra: dict[str, Any] | None = None,
    sort: bool = True,
) -> list[str]:
    """Hand the assistant the items a source holds that were never handed in and that `accept` takes (it is given
    the snapshot's data), with the usual triage and, when `sort`, the assistant's sorting of mail. `extra` goes on
    each request made. What was handed in before is left out in the database, never read."""
    from engine import capture
    from engine.connectors import EventDetails

    source = next((s for s in cfg.watch.sources if s.id == source_id), None)
    if source is None:
        raise StoreError(_said("sources.no_source", source=source_id))
    pending: list[tuple[Any, SourceItem, dict[str, str] | None, bool]] = []
    messages = MessageIndex(ws, cfg, store.read())
    unplaced: dict[str, dict[str, Any]] = {}
    plain = entry_rules.Plain(store.read(), cfg, source_id)
    for snap in store.read().snapshots_not_handed_in(source_id):
        data = snap.data
        if data.get("gone") or data.get("deleted") or data.get("set_aside"):
            continue
        if data.get("closed_by") == capture.CAPTURED:
            continue  # handed in already, as the person's own capture
        if not accept(data):
            continue
        item = SourceItem(
            data["key"],
            data["title"],
            _read_text(ws, data["content_hash"]),
            author=data.get("author"),
            changed_at=data.get("changed_at"),
            link=data.get("link"),
            event=EventDetails.from_dict(data["event"]) if data.get("event") else None,
            message=_message_of(data.get("message")),
        )
        if plain.of(item):
            continue  # a plain calendar entry is kept by rule, so the assistant has nothing to read
        if item.message is not None and messages.taken_elsewhere(snap):
            continue  # another mailbox holds this same message (its Message-ID): one message, one item
        facts = _change(cfg, source, item, "new", None)
        closed, kept, personal = classify_placed(store, cfg, facts)
        if closed is None and not kept and item.message is not None:
            unplaced[item.key] = facts
        pending.append((snap, item, closed, personal))
    marks, personal_keys, _note, unsorted_keys, kinds = (
        _assistant_sorted(ws, store, cfg, source, router, unplaced) if sort else ({}, set(), None, set(), {})
    )
    home = _personal_home(store, cfg)
    made = []
    for snap, item, closed, by_rule in pending:
        sorted_aside = marks.get(item.key) if closed is None else None
        filed = {"project": home} if home and (by_rule or item.key in personal_keys) else None
        if item.key in unsorted_keys and closed is None and not sorted_aside:
            filed = {**(filed or {}), "sort_pending": True}
        if item.key in kinds and closed is None and not sorted_aside:
            filed = {**(filed or {}), "mail_kind": kinds[item.key]}
        with store.transaction() as tx:
            if sorted_aside:
                tx.update(
                    "snapshot", snap.id, {"set_aside": _set_aside_of(sorted_aside)}, _WATCHER, read_version=snap.version
                )
            made.append(
                _hand_in(
                    ws,
                    store,
                    tx,
                    cfg,
                    source,
                    item,
                    "new",
                    _input_text(source, item, "new", None, note=_told_first(tx, cfg, source, item)),
                    now,
                    closed or sorted_aside,
                    extra={**(extra or {}), **(filed or {})} or None,
                )
            )
    return made
