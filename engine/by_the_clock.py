"""What on Today changes only because time passed (design 6.28): the moments it does, and which of the page's reads show
it. Nothing is written when a reminder comes due or a day begins, so the live stream, which tells of writes, would say
nothing; the worker keeps the next of these moments and tells the open screens when it comes (`Worker.clock_pass`).

Everything here reads. A moment is a guess on the safe side: one that turns out to change nothing costs one read."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any

from engine import meeting_dates, reminder_lines, routines
from engine.meeting_prep import opens_at, prepared_by_role
from engine.today import zone

#: The reads a line that comes or goes on Today is in: Today's own list, and the status its count is in.
LINES = frozenset({"today/queue", "status"})
#: The reads a new day changes on Today: every one of its parts, the brief and the week it opens on, and an add-on's
#: lines there.
DAY = frozenset({"today", "status", "brief", "week-ahead", "plugin-today"})

#: The kinds of record none of these moments comes from. A write of only these leaves the next moment as it was.
NOT_TIMED = frozenset({"changeset", "job_run", "mail_header", "request", "run", "signal", "snapshot", "watch_run"})


@dataclass(frozen=True)
class Turn:
    """A moment Today changes by itself, and the page's reads that show it."""

    at: datetime
    reads: frozenset[str]


def turns(store: Any, cfg: Any, after: datetime) -> list[Turn]:
    """The moments after `after` at which Today changes by itself, soonest first, as far as the next midnight on the
    person's clock and always that one: a reminder that reaches them (after quiet hours and the routines they kept), a
    dated fact's reminder, the end of quiet hours, a meeting's preparation and its end, and the new day, which is when
    a to-do becomes overdue and a hold with a day ends."""
    here = zone(cfg)
    local = after.astimezone(here)
    midnight = datetime.combine(local.date() + timedelta(days=1), time.min, here)
    found = [Turn(midnight, DAY)]
    quiet_end = reminder_lines.rules(cfg).quiet.end
    found += [Turn(datetime.combine(local.date(), quiet_end, here), DAY)]
    with store.read_scope():
        view = store.read()
        found += [Turn(at, LINES) for at in reminder_lines.arrivals(view, cfg)]
        found += [Turn(at, LINES) for at in _facts(view, here)]
        found += [Turn(at, LINES) for at in _meetings(view, cfg, after, midnight)]
    return sorted((t for t in found if after < t.at <= midnight), key=lambda t: t.at)


def _facts(view: Any, here: Any) -> list[datetime]:
    slots = routines.kept(view)
    return [
        routines.clear_of(slots, datetime.fromisoformat(str(f.data["remind_at"])), here)
        for f in view.shared_having("fact", ("remind_at",))
        if f.data.get("remind_at")
    ]


def _meetings(view: Any, cfg: Any, after: datetime, until: datetime) -> list[datetime]:
    """When each meeting's line to prepare for it opens and goes, and when the one to write it down does."""
    here = zone(cfg)
    rules = cfg.steward.meetings
    write_down = timedelta(hours=rules.capture_hours_after)
    reach = until + timedelta(days=max(2, rules.prep_hours_before // 24 + 4))
    found: list[datetime] = []
    for one in meeting_dates.between(view, here, after - write_down, reach):
        opens = opens_at(one.start, rules.prep_hours_before, here, prepared_by_role(one.entry.data))
        found += [opens, one.start, one.end, one.end + write_down]
    return found


def stamp(cfg: Any) -> tuple[Any, ...]:
    """What the moments are worked out from beside the records: the person's time zone, their reminder settings and the
    meetings', and the accounts that may act. When it is another one, they are worked out again."""
    return (
        str(zone(cfg)),
        cfg.steward.reminders.model_dump_json(),
        cfg.steward.meetings.model_dump_json(),
        tuple(cfg.watch.acting),
    )
