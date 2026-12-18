"""What a day's brief rests on: the verified state of the sources that could change it, told as readiness (design 6.32).

The brief reads `acquisition.snapshot` and never the sources a second time, so it agrees with the header, Connections,
setup and Today. Readiness looks only at what could materially change this day's briefing: the sources that feed today's
records, work read from them and not yet processed, and a request that would file into today's records. Older mail's
reading (a hold, a backfill or a partial window on it) and a calendar that was checked and holds nothing today could
not change today and are never a gap; a calendar whose current check has not succeeded could hold today's entries and
is. An older item already read that a record link (`about`, or its `project`) ties to one of today's meetings or
commitments, and that is still waiting or running, is relevant work (`tied_older`); the tie is never decided from words
or a shared date. Each relevant source has one status (`STATUSES`), when it was last successfully checked, the retry
time or the action it needs, and how many relevant items wait to be processed. A source that is off is left out and
never counted as covered. The brief is `ready` when every relevant source is current and nothing relevant waits;
`preparing` otherwise, with the gaps, while what the last usable evidence gives still shows; `none` when nothing
relevant is on.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from engine import acquisition, action_reads, watch
from engine.connectors import declared_reads, reads
from engine.meeting_guests import window
from engine.today import zone

#: How one relevant source stands for the day: its latest check read it and nothing waits (`current`); read longer ago
#: than the configured time, or serving a copy that cannot be compared (`stale`); not read yet, or waiting for a retry
#: or for work to start (`waiting`); read, with relevant items still being worked (`processing`); only partly in
#: (`partial`); its reads fail (`failed`); or it waits for something the person has to do (`needs_action`).
STATUSES = ("current", "stale", "waiting", "processing", "partial", "failed", "needs_action")
#: The reasons of a hold that wait on the person.
_PERSON_HOLDS = (acquisition.CHOICE, acquisition.GO, acquisition.BLOCKED, acquisition.PAUSE)


@dataclass
class SourceCoverage:
    """One relevant source: its label, its `status`, when it was last successfully checked (none when it never was),
    why it waits and until when (`why`, `until`), the request or account it needs the person to open (`item`), and how
    many relevant items read from it are not yet processed."""

    source: str
    label: str
    status: str
    last_checked_at: str | None = None
    why: str | None = None
    until: str | None = None
    item: str | None = None
    unprocessed: int = 0
    #: Of `unprocessed`, older items already read that a record link ties to one of today's meetings or commitments.
    tied_older: int = 0


@dataclass
class Coverage:
    """Readiness for the day. `state` is ready, preparing or none; `gaps` the ids of the relevant sources that keep it
    from being ready; `checked_by` the earliest last successful check among the relevant sources (everything relevant
    was read at or after it, and never when the brief was put together); `unprocessed` how many relevant items were
    read and are not yet processed, `new_unprocessed` of them mail that arrived from now on and belongs to no one
    source."""

    state: str = "none"
    sources: list[SourceCoverage] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)
    checked_by: str | None = None
    unprocessed: int = 0
    new_unprocessed: int = 0


def moment(value: Any) -> datetime | None:
    try:
        found = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return found if found.tzinfo else found.replace(tzinfo=UTC)


def _unworked(progress: acquisition.SourceProgress) -> int:
    """Relevant items read from the source and not yet processed: those of the days now, never older mail's."""
    c = progress.first_window
    return c.waiting + c.running + c.held


def status_of(progress: acquisition.SourceProgress) -> tuple[str, str | None, str | None, str | None]:
    """The status a source's progress tells the day, with why, until when and the item to open. Only the latest check
    and the work of the first window count; a hold on older mail does not."""
    hold = progress.first_hold
    if hold in _PERSON_HOLDS:
        return "needs_action", hold, progress.first_hold_until, progress.first_hold_item
    if progress.read_state == "failed":
        return "failed", None, None, None
    if progress.check in ("throttled", "offline"):
        return "waiting", f"check_{progress.check}", progress.check_until, None
    if progress.check == "never" or progress.last_read_at is None:
        return "waiting", None, None, None
    if progress.check == "failed":
        return "waiting", "check_failed", None, None
    if hold is not None:
        return "waiting", hold, progress.first_hold_until, None
    if _unworked(progress):
        return "processing", None, None, None
    if progress.first_window.failed:
        return "partial", None, None, None
    return ("stale" if progress.read_state in ("stale", "older_copy", "quiet") else "current"), None, None, None


def _has_entry_today(store: Any, cfg: Any, source_id: str, now: datetime) -> bool:
    """Whether the source's calendar entries include one on today's day (on the person's clock)."""
    here = zone(cfg)
    start = datetime.combine(now.astimezone(here).date(), datetime.min.time(), tzinfo=here)
    end = start + timedelta(days=1)
    for entry in store.read().find("event", {"source": source_id}):
        spans = window(entry.data, here)
        if spans is not None and spans[0] < end and start < max(spans[1], spans[0] + timedelta(seconds=1)):
            return True
    return False


def _ties(store: Any, cfg: Any, now: datetime) -> tuple[set[tuple[str, str]], set[str]]:
    """The records an older item can be tied to by a link: today's entries and the day's commitments (the open
    to-dos due today or earlier, and those open with the people at today's meetings), and the projects those records
    are on. A tie is only ever a record link, never words or a shared date."""
    from engine import entry_rules
    from engine.meeting_guests import with_others
    from engine.people_memory import open_with

    view = store.read()
    here = zone(cfg)
    today = now.astimezone(here).date()
    start = datetime.combine(today, datetime.min.time(), tzinfo=here)
    end = start + timedelta(days=1)
    pm = cfg.workspace.user.person
    mine = entry_rules.identity(view, cfg)
    records: list[Any] = []
    people: set[str] = set()
    for entry in view.list("event"):
        spans = window(entry.data, here)
        if entry.data.get("dropped") or spans is None or not (spans[0] < end and start < max(spans[1], start)):
            continue
        records.append(entry)
        people.update(g.person for g in with_others(view, cfg, entry, mine=mine) if g.person)
    # The open to-dos are read once for a request (the list of them every part of it shares).
    open_items: dict[str, Any] = {}
    for item in action_reads.open_only(view):
        due = item.data.get("due")
        if due and not item.data.get("due_check") and str(due) <= today.isoformat():
            open_items[item.id] = item.data.get("project")
    for person in people:
        for kind in ("promised_to", "promised_by"):
            for item in open_with(view, pm, person, today, here)[kind]:
                found = view.get("action", item.id)
                if found is not None:
                    open_items[item.id] = found.data.get("project")
    ids = {("event", r.id) for r in records} | {("action", item_id) for item_id in open_items}
    projects = {str(r.data["project"]) for r in records if r.data.get("project")}
    projects |= {str(project) for project in open_items.values() if project}
    return ids, projects


def _tied_older(store: Any, ids: set[tuple[str, str]], projects: set[str]) -> dict[str, int]:
    """For each source, how many older items read from it, still waiting or running, a record link ties to today's
    records."""
    found: dict[str, int] = {}
    for req in store.read().requests_unfinished():
        d = req.data
        if d.get("state") not in ("queued", "running", "needs_you") or not d.get("intake"):
            continue
        if d.get("dismissed") or d.get("scope") not in ("reach", "look_back") and not d.get("intake_older"):
            continue
        about = d.get("about") or {}
        if (about.get("kind"), about.get("id")) in ids or (d.get("project") and d["project"] in projects):
            found[d["intake"]] = found.get(d["intake"], 0) + 1
    return found


def relevant(
    store: Any, cfg: Any, source: Any, progress: acquisition.SourceProgress, now: datetime, tied: int = 0
) -> bool:
    """Whether a source could change today's briefing. A source that is off is not. A calendar counts when it has an
    entry today, work waiting, or a current check that has not succeeded (it could hold today's entries); any other
    source counts."""
    if progress.phase == acquisition.OFF:
        return False
    if reads(source.connector, declared_reads(watch.connectors(store))) != ["calendar"]:
        return True
    # A calendar whose current check has not succeeded could hold today's entries: no events yet is not a clear day.
    return (
        bool(_unworked(progress)) or status_of(progress)[0] != "current" or _has_entry_today(store, cfg, source.id, now)
    )


def of_snapshot(store: Any, cfg: Any, found: acquisition.Acquisition, now: datetime) -> Coverage:
    """The readiness of a snapshot of the sources for the day."""
    by_id = {s.id: s for s in cfg.watch.sources}
    ids, projects = _ties(store, cfg, now)
    rows: list[SourceCoverage] = []
    tied_by_source = _tied_older(store, ids, projects)
    for p in found.sources:
        source = by_id.get(p.source)
        if source is None or p.phase == acquisition.OFF:
            continue
        tied = tied_by_source.get(p.source, 0)
        if not relevant(store, cfg, source, p, now, tied):
            continue
        status, why, until, item = status_of(p)
        if tied and status in ("current", "stale"):
            status = "processing"
        read = moment(p.last_read_at)
        rows.append(
            SourceCoverage(
                p.source,
                p.label,
                status,
                read.isoformat() if read else None,
                why,
                until,
                item,
                _unworked(p) + tied,
                tied,
            )
        )
    new = found.new_mail.waiting + found.new_mail.running + found.new_mail.held
    if not rows and not new:
        return Coverage()
    gaps = [r.source for r in rows if r.status != "current"]
    checks = [r.last_checked_at for r in rows if r.last_checked_at]
    return Coverage(
        state="preparing" if gaps or new else "ready",
        sources=rows,
        gaps=gaps,
        checked_by=min(checks, key=moment) if checks else None,  # type: ignore[arg-type]
        unprocessed=sum(r.unprocessed for r in rows) + new,
        new_unprocessed=new,
    )


def of(store: Any, cfg: Any, now: datetime) -> Coverage:
    return of_snapshot(store, cfg, acquisition.snapshot(store, cfg, now, skip_off=True), now)
