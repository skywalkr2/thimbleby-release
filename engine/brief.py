"""The morning brief, the evening wrap-up and the Monday briefing (design 6.32), built from the records by rules.

Nothing here calls AI or reaches a service, and building a brief writes nothing (`mark_brief_seen` is the one write,
made when the person is shown it). The brief reads what the other parts already work out (Today's
queue, what changed since yesterday, this week's days, the clash finder, what an invitation changed) and does not
repeat their logic. Every line is data: a kind and its values for the screen to word from the wording sheet, with the
record or Today line it opens. No line reports status or progress.

**The morning brief** summarises and never repeats Today. Its sections, in this order: *today* (counts that link to
the lines Today already has: "2 things need you", "1 thing is late", "3 to-dos are due today", "1 clash today", and a
day off in the next two working days), *changed* overnight (what someone else did to the person's own things, and what
changed in an invitation, a meeting that repeats in one line whatever its dates), *risk* (what Today has no line for:
a to-do due today whose line was put off, the day's squeeze), and *yes* (a reminder offered, and what the attention
rules saved for the brief). An empty section is left out and a quiet day is one line.

**The evening wrap-up** has *tomorrow* (a day off tomorrow), *done* today (credited to whoever did it), *moved* (a
date moved ahead today), *carried* (what is due today and still open, and one line counting the person's own to-dos
that were already late, as the to-dos list counts them) and *waiting* (what others owe the person, and the questions
sent that nobody has answered). It is quiet when none of those but *done* has a line: nothing of the person's own is
open from today or before.

**The Monday briefing** is the weekly form: the person's promises through the end of the week (weekend days
included), what others promised them, the questions held to send, the answers to chase and the decisions waiting,
overdue first. A promise Today already has a line for stays in the list, marked `on_today_line`; questions Today holds
are counted in `on_today`. It carries the goals for the week, proposed from what is
due and open until the person confirms them, and the message to whoever the person reports to. It is never quiet: it
has no sections, and its card shows the week ahead.

**Evidence.** Every form carries the coverage it was built on (`engine/brief_coverage.py`, read from the verified
acquisition state, never from the sources again), when it was put together (`prepared_at`, apart from each source's
own last check) and a `revision` that changes exactly when its content or coverage changes. A quiet day is quiet only
when the sources are verified: with one waiting, failing, partial or still being worked it is never plainly quiet.
Each line says what kind of statement it is (`STATEMENTS`): a confirmed fact, a consequence worked out by rules from
two records, a proposal waiting for the person, or applied work. A changed line carries its consequence (`related`)
only where two records say it. The morning brief's *prepare* section lists the day's meetings with what is open with
their attendees, and its *risk* section flags a claim of a project summary that linked evidence calls into question
(`engine/doubted_claims.py`). Opening a brief makes no AI call and writes nothing."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from engine import (
    action_reads,
    brief_coverage,
    dated_facts,
    day_capacity,
    day_clashes,
    doubted_claims,
    invitation_changes,
    invitation_history,
    meeting_dates,
    since_yesterday,
    suggestions,
    to_you,
    todo_changes,
    todo_now,
    week_goals,
    week_plan,
)
from engine.blocked import overdue_day, standing_hold
from engine.config.schema import WEEKDAYS
from engine.day_calendar import OPEN_ENDED_MINUTES
from engine.due_phrases import named_entry
from engine.entry_state import takes_time
from engine.firm_due import firm_due
from engine.local_day import day_of
from engine.meeting_guests import window
from engine.names import People
from engine.records import entry_time
from engine.reminder_lines import rules
from engine.storage import WriteContext
from engine.today import zone

FORMS = ("morning", "evening", "monday")

#: What kind of statement a line is: a `confirmed` fact with its source, a `consequence` worked out by rules from two
#: records, a `proposed` draft or held change waiting for the person, or `done` (applied work, with its receipt).
STATEMENTS = ("confirmed", "consequence", "proposed", "done")
#: The statement each kind of line makes. A new kind of line is given one here, or building a brief refuses it.
STATEMENT_OF = {
    "invitation": "confirmed",
    "fact": "confirmed",
    "requested_action": "confirmed",
    "closed": "confirmed",
    "moved": "confirmed",
    "news": "confirmed",
    "standup": "confirmed",
    "own_due": "confirmed",
    "owed_late": "confirmed",
    "dated": "confirmed",
    "doubted_claim": "confirmed",
    "evidence": "confirmed",
    "days_off": "confirmed",
    "on_today": "confirmed",
    "commitment": "confirmed",
    "moved_ahead": "confirmed",
    "carried": "confirmed",
    "carried_late": "confirmed",
    "waiting": "confirmed",
    "waiting_answer": "confirmed",
    "clash": "consequence",
    "capacity": "consequence",
    "meeting_wait": "consequence",
    "prepare": "consequence",
    "meeting": "confirmed",
    "consequence": "consequence",
    "yes": "proposed",
    "digest": "proposed",
    "done": "done",
}

#: The kinds of Today line that wait for the person's yes: a decision, a question or a held change, and a message
#: ready to send or a reply drafted.
YES_KINDS = ("decision", "question", "who_is", "owner", "held", "endings", "reply", "send", "nudge", "escalate")
#: Of those, the kinds whose line carries a message the assistant already wrote.
READY_KINDS = ("send", "nudge", "escalate")
#: What a change to an invitation says in the brief; the others (who replied, who was added) are not news.
INVITATION_NEWS = (
    "cancelled",
    "restored",
    "moved",
    "now_timed",
    "now_all_day",
    "end_changed",
    "location_changed",
    "location_removed",
    "title_changed",
    "organizer_changed",
)


@dataclass
class Line:
    """One thing in a section: its `kind` (and `change`, `state` or `on` when the kind has variants), the words it
    names (`text`, `person_name`, `other`, `detail`), the days and times it is about (`day`, `at`, and for a move
    `from_day` and `from_at`), how many days (`days`) or minutes (`minutes`) or things (`count`), for a clash with too
    little travel time the minutes the travel needs (`needed_minutes`) and where each meeting is (`place`,
    `other_place`), the Today line it
    opens (`queue`) or the record it opens (`link`), `ready` when a message is already drafted for it and `you` when it
    is the person themselves who owns it or did it. `quieted` is the kind of suggestion the person chose to keep for the
    brief (`steward.attention.quieted_kinds`) that this line is one of, so the brief can offer to show the kind on Today
    again; none for a line that waits for the brief for another reason (quiet hours, the day's cap). A count of what
    needs the person (`on_today`, change `need`) names each of those things in `subjects`, so the brief says what they
    are about and not only how many there are. `also` names, for a meeting that repeats on several days of the week, the
    first date (`day` and `at`) on each of the others. `statement` is the kind of statement the line makes
    (`STATEMENTS`), and `related` the lines that explain it: what follows from a change (kind `consequence`, with
    `change` saying which) or, under a meeting to prepare for, what is open with its attendees (kind `commitment`,
    `state` `due_before` when it falls due on or before the meeting's day). `todo` is the to-do the line is about when
    `link` opens something else, and `closed` says that to-do is done or dropped by now, though what the line tells
    happened: such a line takes no room from the open ones."""

    key: str
    kind: str
    text: str | None = None
    person: str | None = None
    person_name: str | None = None
    other: str | None = None
    detail: str | None = None
    change: str | None = None
    state: str | None = None
    day: str | None = None
    at: str | None = None
    from_day: str | None = None
    from_at: str | None = None
    days: int | None = None
    minutes: int | None = None
    needed_minutes: int | None = None
    place: str | None = None
    other_place: str | None = None
    when: str | None = None
    count: int | None = None
    queue: str | None = None
    link: tuple[str, str] | None = None
    ready: bool = False
    you: bool = False
    on_today_line: bool = False
    quieted: str | None = None
    subjects: list[str] = field(default_factory=list)
    also: list[dict[str, str | None]] = field(default_factory=list)
    statement: str = "confirmed"
    related: list[Line] = field(default_factory=list)
    todo: str | None = None
    closed: bool = False
    #: For a commitment: whether somebody said they would do it (`promises.promised`), or it was only asked for.
    promised: bool | None = None


def statement_of(line: Line) -> str:
    """The kind of statement a line makes, from its kind of line."""
    return STATEMENT_OF[line.kind]


def _stated(lines: list[Line]) -> None:
    for line in lines:
        line.statement = statement_of(line)
        _stated(line.related)


@dataclass
class Section:
    """A heading's lines, `more` being how many more there are than the configured most a section shows."""

    key: str
    lines: list[Line] = field(default_factory=list)
    more: int = 0


@dataclass
class Goals:
    """The week's goals: `confirmed` ones the person gave, else `proposed` by the assistant's offer
    (`engine/week_goals.py`), between `fewest` and `most`. `offer` says where the offer stands: offered (`proposed`
    holds it), empty (the assistant read the week and offered none), working, needs_go (held for the person's go, about
    `offer_estimate_usd`) or none; `can_offer` is whether the person may ask for one now. `editable` is whether they may
    be confirmed or changed here: one side's brief holds only that side's part of the list, so it shows them
    read-only."""

    first: date
    last: date
    confirmed: bool
    goals: list[str]
    proposed: list[str]
    fewest: int
    most: int
    #: The side each proposed goal's to-do is on, in `proposed`'s order (None: on no side, shown under every choice).
    proposed_sides: list[str | None] = field(default_factory=list)
    offer: str = "none"
    offer_estimate_usd: float | None = None
    can_offer: bool = False
    editable: bool = True
    #: What became of the to-do a goal came from, for the goals it changed for, by the goal's words.
    changed: dict[str, week_plan.Change] = field(default_factory=dict)


@dataclass
class Brief:
    """A form of the brief as of a day. `forms` are the forms that can show now, the one shown first; `form` is none
    when nothing is due yet. `quiet` is a day with nothing to say that rests on verified sources (its one line is the
    wording sheet's): with a source waiting, failing, partial or still being worked it is never quiet, whatever the
    sections hold. `on_today` counts what the Monday briefing left out because Today holds it. `coverage`,
    `prepared_at` is when it was put together (never a source's check time, which `coverage` carries) and `revision`
    its stamp."""

    form: str | None
    day: date
    forms: list[str] = field(default_factory=list)
    sections: list[Section] = field(default_factory=list)
    quiet: bool = False
    on_today: int = 0
    #: The day's next meeting, on a morning whose only news is a detail read in a mail: the day opens with the meeting.
    next_meeting: Line | None = None
    goals: Goals | None = None
    message: week_plan.Message | None = None
    #: What the brief was built on, when it was put together, and a revision that changes exactly when its
    #: content or coverage does.
    coverage: brief_coverage.Coverage = field(default_factory=brief_coverage.Coverage)
    prepared_at: str | None = None
    revision: str = ""


def _clock(text: str) -> time:
    hour, minute = text.split(":")
    return time(int(hour), int(minute))


def available(cfg: Any, now: datetime, goals_confirmed: bool = False, offer_dismissed: bool = False) -> list[str]:
    """The forms that can show at `now`, the one to open with first: the evening wrap-up from its time on; before it,
    the Monday briefing on its day and then the morning brief, or the morning brief with the weekly form beside it on
    any later working day of the week until the week's goals are confirmed (it is offered on the first day the app is
    opened that week, whichever day that is) or the person dismisses the offer; or only the morning brief; none before
    the morning time."""
    rule = cfg.steward.brief
    if not rule.enabled:
        return []
    local = now.astimezone(zone(cfg))
    clock = local.time().replace(second=0, microsecond=0)
    if clock >= _clock(rule.evening_from):
        return ["evening"]
    if clock < _clock(rule.morning_from):
        return []
    weekly = WEEKDAYS.index(rule.weekly_day)
    if local.weekday() == weekly:
        return ["morning"] if offer_dismissed else ["monday", "morning"]
    first = WEEKDAYS.index(cfg.steward.reminders.working_first_day)
    last = WEEKDAYS.index(cfg.steward.reminders.working_last_day)
    since = (local.weekday() - weekly) % 7
    settled = goals_confirmed or offer_dismissed
    return ["morning", "monday"] if 0 < since <= (last - first) % 7 and not settled else ["morning"]


def overnight_start(cfg: Any, now: datetime) -> datetime:
    """The evening time on the last working day before today: what changed since then is what changed overnight."""
    here = zone(cfg)
    today = now.astimezone(here).date()
    first = WEEKDAYS.index(cfg.steward.reminders.working_first_day)
    last = WEEKDAYS.index(cfg.steward.reminders.working_last_day)
    span = (last - first) % 7
    day = today - timedelta(days=1)
    for _ in range(7):
        if (day.weekday() - first) % 7 <= span:
            break
        day -= timedelta(days=1)
    return datetime.combine(day, _clock(cfg.steward.brief.overnight_from), tzinfo=here)


#: The `screen_look` names under which the moment the brief was first shown on a day is kept, and the one before it.
BRIEF_LOOK = "brief"
BRIEF_LOOK_BEFORE = "brief_before"
_LOOK = WriteContext(actor="pm", trust="trusted", op="brief.look")


def _look(view: Any, person: str | None, screen: str) -> datetime | None:
    for record in view.list("screen_look"):
        if record.data.get("person") == person and record.data.get("screen") == screen:
            return _stamp(record.data.get("at"))
    return None


def last_brief_at(view: Any, cfg: Any, person: str | None, now: datetime) -> datetime | None:
    """When the brief was last first shown on an earlier day than today, so a brief opened late (after a weekend, or a
    laptop shut for days) covers everything since then. None when it never was."""
    here = zone(cfg)
    latest = _look(view, person, BRIEF_LOOK)
    if latest is not None and latest.astimezone(here).date() == now.astimezone(here).date():
        return _look(view, person, BRIEF_LOOK_BEFORE)
    return latest


def mark_brief_seen(store: Any, cfg: Any, now: datetime) -> None:
    """The person was shown the brief at `now`. The first showing on a day is kept (with the one before it, which is
    what that day's brief covers back to); later showings the same day change nothing, so the brief does not shrink
    when looked at again."""
    here = zone(cfg)
    person = People(store, cfg).pm
    stamp = (now if now.tzinfo else now.replace(tzinfo=UTC)).astimezone(UTC)
    with store.transaction() as tx:
        rows = {
            r.data.get("screen"): r
            for r in tx.list("screen_look")
            if r.data.get("person") == person and r.data.get("screen") in (BRIEF_LOOK, BRIEF_LOOK_BEFORE)
        }
        current = rows.get(BRIEF_LOOK)
        if current is None:
            tx.create("screen_look", {"person": person, "screen": BRIEF_LOOK, "at": stamp.isoformat()}, _LOOK)
            return
        before = _stamp(current.data.get("at"))
        if before is not None and before.astimezone(here).date() >= stamp.astimezone(here).date():
            return
        held = rows.get(BRIEF_LOOK_BEFORE)
        if held is None:
            tx.create("screen_look", {"person": person, "screen": BRIEF_LOOK_BEFORE, "at": current.data["at"]}, _LOOK)
        else:
            tx.update("screen_look", held.id, {"at": current.data["at"]}, _LOOK, read_version=held.version)
        tx.update("screen_look", current.id, {"at": stamp.isoformat()}, _LOOK, read_version=current.version)


def _stamp(value: Any) -> datetime | None:
    try:
        found = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return found if found.tzinfo else found.replace(tzinfo=UTC)


class _Day:
    """What every form reads: the records, the people, the person's clock and Today's lines."""

    def __init__(self, ws: Any, store: Any, cfg: Any, now: datetime, side: str | None = None) -> None:
        self.ws, self.store, self.cfg, self.now = ws, store, cfg, now
        #: The side the brief is for (none for every side) and what keeps a line on it (`engine/brief_scope.py`).
        self.side = side
        self.scope: Any = None
        self.view = store.read()
        self.people = People(store, cfg)
        self.pm = self.people.pm
        self.here = zone(cfg)
        self.today = now.astimezone(self.here).date()
        self.first, self.last = week_plan.week_bounds(cfg, self.today)
        self._split: suggestions.Split | None = None
        self._clash_groups: list[day_clashes.Group] | None = None
        self._today_clash: dict[str, str] = {}
        self._open_actions: list[Any] | None = None

    @property
    def clash_groups(self) -> list[day_clashes.Group]:
        """The groups of meetings that clash from today through the configured days ahead, as the clash finder and
        Today count them (a pair said to be fine is left out). For one side, only the clashes whose two meetings are on
        it, left out before they are grouped (`engine/brief_scope.py`)."""
        if self._clash_groups is None:
            fine = suggestions.fine_clashes(self.view)
            found = day_clashes.upcoming(self.store, self.cfg, self.now)
            self._today_clash = {key: g.key for g in day_clashes.groups(found, fine) for key in g.pair_keys}
            if self.side is not None:
                from engine import brief_scope

                found = brief_scope.clashes(self.view, self.cfg, found, self.side)
            self._clash_groups = day_clashes.groups(found, fine)
        return self._clash_groups

    def today_clash(self, key: str) -> str | None:
        """The key of Today's line that holds the clash a brief's clash line leads with (its `key`): Today draws one
        line for a run of clashes that share meetings, which can reach beyond what one side's brief keeps. The brief
        links by the clash's own key, which that line `holds`."""
        _ = self.clash_groups
        return self._today_clash.get(key)

    def on_side(self, link: tuple[str, str]) -> bool:
        """Whether the record a line would open is on the side the brief is for (always, for every side)."""
        if self.side is None:
            return True
        from engine import brief_scope

        return brief_scope.record_on(self.view, self.cfg, link, self.side)

    @property
    def split(self) -> suggestions.Split:
        """Today's lines as the attention rules leave them: what shows now, and the suggestions saved for the brief."""
        if self._split is None:
            from engine.today_queue import queue_split

            self._split = queue_split(self.ws, self.store, self.cfg, self.now, side=self.side)
        return self._split

    @property
    def queue(self) -> list[Any]:
        return self.split.shown

    def name(self, person: str | None) -> str | None:
        return self.people.name(person) if person else None

    def mine(self, data: dict[str, Any]) -> bool:
        return self.pm is not None and any(o.get("person") == self.pm for o in data.get("owners") or [])

    def open_actions(self) -> list[Any]:
        """The open actions that are not on hold and not a reply owed (which is a line on Today of its own). Worked out
        once for the brief: every part of it asks for the same list."""
        if self._open_actions is None:
            self._open_actions = [
                a
                for a in action_reads.open_only(self.view)
                if not a.data.get("reply_owed") and not standing_hold(self.view, a.data, self.people, now=self.now)
            ]
        return list(self._open_actions)

    def local_day(self, stamp: datetime) -> date:
        return stamp.astimezone(self.here).date()

    def clock_of(self, stamp: datetime) -> str:
        return stamp.astimezone(self.here).strftime("%H:%M")


def _cap(c: _Day, lines: list[Line], key: str, rule: Any) -> Section:
    """A section's lines, up to the configured most; for one side, only the lines on it, before they are counted. A
    line about a to-do that is closed by now keeps its place among them and counts toward neither."""
    if c.scope is not None:
        lines = [kept for line in lines if (kept := c.scope(line)) is not None]
    shown: list[Line] = []
    room = rule.max_lines
    for line in lines:
        if not line.closed and room == 0:
            break
        room -= not line.closed
        shown.append(line)
    more = sum(not line.closed for line in lines) - sum(not line.closed for line in shown)
    return Section(key, shown, more)


# ---- the morning brief ---------------------------------------------------------------------------------------------


def _event_state(data: dict[str, Any], here: Any) -> invitation_changes.Invitation:
    """An event record as an invitation (attendees are left out: who replied is not news)."""
    return invitation_history.event_state(data, here)


def _local_parts(value: Any) -> tuple[str | None, str | None]:
    """A change's time as a day and a clock time (none for an all-day date)."""
    return invitation_history.local_parts(value)


def _span(start: Any, end: Any, here: Any) -> tuple[datetime, datetime] | None:
    """When a timed entry starts and ends as moments; none for an all-day or unreadable one. An entry with no end, or
    one that ends before it starts, lasts the clash finder's open-ended minutes."""
    if not isinstance(start, datetime):
        return None
    begin = start if start.tzinfo else start.replace(tzinfo=here)
    finish = end if isinstance(end, datetime) else None
    if finish is not None and not finish.tzinfo:
        finish = finish.replace(tzinfo=here)
    if finish is None or finish <= begin:
        finish = begin + timedelta(minutes=OPEN_ENDED_MINUTES)
    return begin, finish


def _overlapping(c: _Day, event_id: str, span: tuple[datetime, datetime]) -> list[Any]:
    """The other timed entries that take the person's time (`engine.entry_state.takes_time`) and overlap `span`, each
    date of a repeating one read, earliest first. Empty when the entry itself never took any."""
    this = c.view.get("event", event_id)
    if this is not None and not takes_time({**this.data, "cancelled": False, "dropped": None, "response": None}):
        return []
    found = []
    days = span[0].astimezone(c.here).date(), span[1].astimezone(c.here).date()
    for other in c.view.list("event"):
        data = other.data
        if other.id == event_id or not takes_time(data) or len(str(data.get("start") or "")) <= 10:
            continue
        for start, end, _ in meeting_dates.occurrences(data, c.here, *days):
            there = _span(start, end, c.here)
            if there is not None and there[0] < span[1] and span[0] < there[1]:
                found.append((there[0], other.id, other))
                break
    return [e for _, _, e in sorted(found, key=lambda t: (t[0], t[1]))]


def _dependents(c: _Day, action_ids: list[str], old_day: date | None, new_day: date | None) -> list[Line]:
    """The open commitments held on one of these actions (`on_hold.on`) whose own day falls between the day it had and
    the day it has now: moving it passes them. Linked through the hold; nothing else makes one."""
    if new_day is None:
        return []
    ours = set(action_ids)
    found = []
    for a in c.view.list("action"):
        d = a.data
        if d.get("status") != "open" or (d.get("on_hold") or {}).get("on") not in ours:
            continue
        due = firm_due(d)
        if due is None or due >= new_day or (old_day is not None and due < old_day):
            continue
        found.append((due, a.id, d))
    return [
        Line(
            f"consequence:{a_id}:passes",
            "consequence",
            change="passes",
            text=d["text"],
            other=c.view.get("action", (d.get("on_hold") or {}).get("on")).data["text"],
            day=due.isoformat(),
            link=("action", a_id),
        )
        for due, a_id, d in sorted(found, key=lambda t: (t[0], t[1]))
    ]


def _event_move_consequences(
    c: _Day, event_id: str, title: str, old: invitation_changes.Invitation, new: invitation_changes.Invitation
) -> list[Line]:
    """What moving a meeting makes or clears: a clash it now has with another meeting, the clash its old time had that
    it no longer has, and the commitments held on a to-do due at it that the new day passes."""
    lines: list[Line] = []
    shown = {q.key for q in c.queue}
    made: set[str] = set()
    for group in c.clash_groups:
        for pair in group.pairs:
            ids = (entry_link_id(pair.first), entry_link_id(pair.second))
            if event_id not in ids:
                continue
            theirs = pair.second if ids[0] == event_id else pair.first
            other_id = ids[1] if ids[0] == event_id else ids[0]
            if other_id is None or other_id in made:
                continue
            made.add(other_id)
            lines.append(
                Line(
                    f"consequence:{event_id}:{other_id}:clash_made",
                    "consequence",
                    change="clash_made",
                    text=title,
                    other=theirs.item.title,
                    state=pair.state,
                    day=pair.day.isoformat(),
                    at=pair.at.strftime("%H:%M"),
                    queue=group.key if c.today_clash(group.key) in shown else None,
                    link=("event", other_id),
                )
            )
    was = _span(old.start, old.end, c.here)
    now = _span(new.start, new.end, c.here)
    if was is not None and was[1] > c.now:
        for other in _overlapping(c, event_id, was):
            if other.id in made or (now is not None and other in _overlapping(c, event_id, now)):
                continue
            if not c.on_side(("event", other.id)):
                continue  # a clash cleared with another side's meeting is that side's
            lines.append(
                Line(
                    f"consequence:{event_id}:{other.id}:clash_cleared",
                    "consequence",
                    change="clash_cleared",
                    text=title,
                    other=other.data["title"],
                    day=was[0].astimezone(c.here).date().isoformat(),
                    at=was[0].astimezone(c.here).strftime("%H:%M"),
                    link=("event", other.id),
                )
            )
    due_here = [a.id for a in c.view.list("action") if a.data.get("due_event") == event_id]
    if due_here and isinstance(new.start, (date, datetime)):
        lines += _dependents(c, due_here, _local_day(old.start, c.here), _local_day(new.start, c.here))
    return lines


def entry_link_id(timed: Any) -> str | None:
    link = day_clashes.entry_link(timed)
    return link[1] if link else None


def _local_day(value: Any, here: Any) -> date | None:
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=here)).astimezone(here).date()
    return value if isinstance(value, date) else None


def _action_move_consequences(c: _Day, action_id: str) -> list[Line]:
    """The commitments held on an action whose date moved that its new date passes."""
    found = c.view.get("action", action_id)
    if found is None:
        return []
    old: date | None = None
    for row in c.view.ledger(kind="action", record_id=action_id, fields=("due",)):
        if row["version"] != 1 and row["before"] is not None:
            old = _day_of(row["before"])
    return _dependents(c, [action_id], old, firm_due(found.data))


@dataclass
class _DateNews:
    """What one change to one date of an invitation says: when it was heard of, the kind of change, what makes two
    dates' changes the same one (`same`), and the date as it is now and as it was."""

    entry: Any
    when: datetime
    kind: str
    same: tuple[Any, ...]
    line: Line
    old: Any = None
    new: Any = None


def _first_reads(view: Any) -> dict[str, int]:
    """For each watched source, where in the ledger its first read that worked ends: what is kept before that was on
    the calendar already when it was connected."""
    runs: dict[str, dict[str, Any]] = {}
    ended: dict[str, int] = {}
    for row in view.ledger(kind="watch_run", op="watch.run", fields=("source", "outcome")):
        if row["version"] == 1:
            runs.setdefault(row["record_id"], {})[row["field"]] = row["after"]
            ended[row["record_id"]] = row["seq"]
    found: dict[str, int] = {}
    for run, said in runs.items():
        if said.get("outcome") in ("ok", "baseline") and said.get("source"):
            source = said["source"]
            found[source] = min(found.get(source, ended[run]), ended[run])
    return found


def _shift(old: Any, new: Any, here: Any) -> tuple[Any, ...]:
    """How far a start or an end moved, on the person's clock, so the dates of a series that all moved alike say one
    thing, on both sides of a clock change too."""

    def local(value: Any) -> datetime | None:
        if isinstance(value, datetime):
            return (value if value.tzinfo else value.replace(tzinfo=here)).astimezone(here).replace(tzinfo=None)
        return datetime.combine(value, datetime.min.time()) if isinstance(value, date) else None

    before, after = local(old), local(new)
    return (after - before if before is not None and after is not None else None, isinstance(new, datetime))


def _invitation_lines(c: _Day, since: datetime) -> list[tuple[datetime, Line]]:
    """What changed in the invitations the calendar entries came from, since `since`: a new invitation, and for one
    that was already there the changes `describe_change` names that matter.

    A series is one invitation, whatever number of its dates the calendar shows and on however many calendars: it is
    new once, never again as later dates come into reach, and never when a source's first read brought it in (it was on
    the calendar already). Dates it was given among the ones it had are told (`_added_dates`). A change that every date
    of it had alike is one line too, and one that only a second calendar still had to follow is none (`_told_once`)."""
    recent: dict[str, list[dict[str, Any]]] = {}
    # A time is written with its offset, so a day of margin keeps the edge; nothing older is read.
    from_day = (since.astimezone(UTC) - timedelta(days=1)).date().isoformat()
    for row in c.view.ledger(kind="event", op=since_yesterday.CALENDAR_RULE, from_day=from_day):
        if (_stamp(row["at"]) or since) > since:
            recent.setdefault(row["record_id"], []).append(row)
    if not recent:
        return []
    entries = {e.id: e for e in c.view.shared_list("event")}
    family = meeting_dates.family_of_all(c.view)
    made: dict[str, list[Any]] = {}  # the new dates of each meeting
    changed: dict[str, list[_DateNews]] = {}
    for event_id, mine in recent.items():
        event = entries.get(event_id)
        if event is None or not event.data.get("invitation") or not event.data.get("start"):
            continue
        if not c.on_side(("event", event_id)):
            continue
        try:
            if _local_day(entry_time(str(event.data["start"])), c.here) < c.today:  # type: ignore[operator]
                continue
            if any(x["version"] == 1 for x in mine):
                if not event.data.get("cancelled"):
                    made.setdefault(family[event_id], []).append(event)
                continue
            changed.setdefault(family[event_id], []).extend(_date_news(c, event, mine))
        except (ValueError, KeyError, TypeError, OverflowError):
            continue
    found: list[tuple[datetime, Line]] = []
    kept: dict[str, list[Any]] = {}
    for event_id, name in family.items():
        if name in made or name in changed:
            kept.setdefault(name, []).append(entries[event_id])
    in_place: dict[str, set[datetime]] = {}  # when each meeting's new dates told as the place it moved to start
    for name, news in changed.items():
        ids = {e.id for e in made.get(name, [])}
        news = _told_once(c, news, kept[name], ids)
        lines, placed = _changed_invitation(c, news, made.get(name, []), [e for e in kept[name] if e.id not in ids])
        found += lines
        in_place[name] = placed
    told = [when for when, _ in found]
    first_reads = _first_reads(c.view) if made else {}
    for name, new in made.items():
        births = {
            e.id: min((x["seq"] for x in recent.get(e.id, []) if x["version"] == 1), default=None) for e in kept[name]
        }
        # It was there before when a date of it was kept before, or a calendar already had it when it was first read.
        had = [
            e
            for e in kept[name]
            if (seq := births[e.id]) is None or seq < first_reads.get(str(e.data.get("source")), -1)
        ]
        change = "new"
        if had:
            known, placed = {e.id for e in had}, in_place.get(name, set())
            new = [e for e in new if e.id not in known and _start_of(e, c.here) not in placed]
            change, new = _added_dates(c, new, had, changed.get(name, []), recent)
            if not new:
                continue
        ahead = sorted(new, key=lambda e: (_start_of(e, c.here), _id_order(e.id)))
        first = ahead[0]
        when = max(_stamp(x["at"]) or since for e in new for x in recent[e.id])
        dates = len({_start_of(e, c.here) for e in new})
        day, at = _when_parts(first, c.here)
        line = Line(
            f"invitation:{first.id}:{change}",
            "invitation",
            change=change,
            also=_other_days(c, ahead) if had else [],
            state="series" if dates > 1 else None,
            text=first.data["title"],
            person_name=(first.data.get("organizer") or {}).get("name"),
            day=day,
            at=at,
            link=("event", first.id),
        )
        # A new invitation comes after every change to one already there, so the most a section lists never leaves out
        # a move or a cancellation for it.
        found.append((min([when, *(t - timedelta(microseconds=1) for t in told)]), line))
    return found


def _moment_of(value: Any, here: Any) -> datetime | None:
    """A date's start as a moment: a day starts at midnight where the person is."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=here)
    return datetime.combine(value, datetime.min.time(), tzinfo=here) if isinstance(value, date) else None


def _listed_at(entry: Any, here: Any) -> datetime:
    """When the rule of its series had a date, wherever it was moved to since: its key says so. Its own start for an
    entry that is no date of a series."""
    try:
        found = _moment_of(entry_time(str(entry.data.get("key") or "").rpartition("#")[2]), here)
    except ValueError:
        found = None
    return found or _start_of(entry, here)


def _added_dates(
    c: _Day, new: list[Any], had: list[Any], news: list[_DateNews], recent: dict[str, list[dict[str, Any]]]
) -> tuple[str, list[Any]]:
    """The dates a meeting the person knew was given, and what to call it: `repeats` for a single meeting that became a
    series, `added` for more dates among the ones it had. `new` are the dates kept now and `had` those from before.
    Not told: a date it had already on another calendar, or had until one of the changes told beside it (`news`), and
    a date of a series later than all it had, which only came into reach as the days passed."""
    stood = {_start_of(e, c.here) for e in had if not e.data.get("cancelled")}
    stood |= {_start_of(n.entry, c.here) for n in news if n.kind == "cancelled"}
    stood |= {at for n in news if n.old is not None and (at := _moment_of(n.old.start, c.here)) is not None}
    new = [e for e in new if _start_of(e, c.here) not in stood]

    def was_single(entry: Any) -> bool:
        """Kept under the event's own key until it repeated, and under the key of one of its dates since."""
        rows = [r for r in recent.get(entry.id, []) if r["field"] == "key" and r["version"] != 1]
        return any(str(entry.data.get("key") or "").startswith(f"{r['before']}#") for r in rows)

    turned = [was_single(e) for e in had]
    if any(turned) and all(t or not e.data.get("series") for t, e in zip(turned, had, strict=True)):
        return "repeats", new
    reach = max(_listed_at(e, c.here) for e in had)
    return "added", [e for e in new if _listed_at(e, c.here) <= reach]


#: How many days of the week a line about a meeting names. One on more of them is told by its first date alone.
MOST_DAYS = 3


def _other_days(c: _Day, dates: list[Any]) -> list[dict[str, str | None]]:
    """The first date on each other day of the week (or at each other time) a meeting now repeats on. `dates` are the
    dates told, soonest first; only a day it comes back to counts."""
    slots: dict[tuple[int, str | None], dict[datetime, Any]] = {}
    for entry in dates:
        start = _start_of(entry, c.here)
        slots.setdefault((start.astimezone(c.here).weekday(), _when_parts(entry, c.here)[1]), {}).setdefault(
            start, entry
        )
    if len(slots) > MOST_DAYS or any(len(found) < 2 for found in slots.values()):
        return []
    firsts = [_when_parts(next(iter(found.values())), c.here) for found in slots.values()]
    return [{"day": day, "at": at} for day, at in firsts[1:]]


def _told_once(c: _Day, news: list[_DateNews], entries: list[Any], new: set[str]) -> list[_DateNews]:
    """The changes that are any for the person, whatever calendars the meeting sits on. A date called off on one
    calendar isn't called off while another entry still has the meeting on at that moment. A change another calendar
    showed before the span asked about was told then, so the calendar that follows it later says nothing. `entries` are
    the meeting's, and `new` the ids of those kept for the first time."""
    at: dict[datetime, list[Any]] = {}
    for entry in entries:
        if not entry.data.get("cancelled") and not entry.data.get("dropped"):
            at.setdefault(_start_of(entry, c.here), []).append(entry)
    changed = {(n.entry.id, n.kind) for n in news}

    def said_before(one: _DateNews) -> bool:
        others = [e for e in at.get(_start_of(one.entry, c.here), []) if e.id != one.entry.id]
        if one.kind == "cancelled":
            return bool(others)
        now = _CHANGED_VALUE.get(one.kind)
        return any(
            other.id not in new
            and (other.id, one.kind) not in changed
            and other.data.get("source") != one.entry.data.get("source")
            and (now is None or now(other.data) == now(one.entry.data))
            for other in others
        )

    return [one for one in news if not said_before(one)]


#: What of an entry each change that leaves its start alone is about.
_CHANGED_VALUE: dict[str, Callable[[dict[str, Any]], Any]] = {
    "end_changed": lambda data: data.get("end"),
    "location_changed": lambda data: data.get("where"),
    "location_removed": lambda data: data.get("where"),
    "title_changed": lambda data: data.get("title"),
    "organizer_changed": lambda data: (data.get("organizer") or {}).get("address"),
}


def _id_order(record_id: str) -> tuple[int, str]:
    number = record_id.rpartition("-")[2]
    return (int(number) if number.isdigit() else 0, record_id)


def _start_of(entry: Any, here: Any) -> datetime:
    spans = window(entry.data, here)
    return spans[0] if spans is not None else datetime.max.replace(tzinfo=UTC)


def _when_parts(entry: Any, here: Any) -> tuple[str | None, str | None]:
    """The day and the clock time an entry starts, on the person's clock (no time for a whole day)."""
    start = _event_state(entry.data, here).start
    return _local_parts({"at": start.astimezone(here)} if isinstance(start, datetime) else {"date": start})


def _date_news(c: _Day, event: Any, recent: list[dict[str, Any]]) -> list[_DateNews]:
    """The changes to one kept date of an invitation, each with the line it would have alone."""
    data = event.data
    when = max(_stamp(r["at"]) for r in recent)  # type: ignore[type-var]
    before = dict(data)
    for row in sorted(recent, key=lambda r: r["seq"], reverse=True):
        if row["field"] is not None:
            before[row["field"]] = row["before"]
    old, new = _event_state(before, c.here), _event_state(data, c.here)
    changes = invitation_changes.describe_change(old, new, c.here)
    moved_start = any(x.kind in MOVED for x in changes)
    found = []
    for change in changes:
        if change.kind not in INVITATION_NEWS or (change.kind == "end_changed" and moved_start):
            continue
        values = change.values
        if change.kind in MOVED:
            day, at = _local_parts(values.get("after") or values.get("start"))
            from_day, from_at = _local_parts(values.get("before"))
            same = _shift(old.start, new.start, c.here)
        elif change.kind == "end_changed":
            day, at = _local_parts(values.get("after"))
            from_day, from_at = _local_parts(values.get("before"))
            same = _shift(old.end, new.end, c.here)
        else:
            (day, at), from_day, from_at = _when_parts(event, c.here), None, None
            same = (values.get("location") or values.get("title") or values.get("name"),)
        line = Line(
            f"invitation:{event.id}:{change.kind}",
            "invitation",
            change=change.kind,
            text=data["title"],
            person_name=(data.get("organizer") or {}).get("name"),
            detail=values.get("location") or values.get("title") or values.get("name"),
            day=day,
            at=at,
            from_day=from_day,
            from_at=from_at,
            link=("event", event.id),
        )
        found.append(_DateNews(event, when, change.kind, same, line, old, new))
    return found


#: The changes to an invitation that put it at another time.
MOVED = ("moved", "now_timed", "now_all_day")


def _changed_invitation(
    c: _Day, news: list[_DateNews], new: list[Any], earlier: list[Any]
) -> tuple[list[tuple[datetime, Line]], set[datetime]]:
    """The lines for the changes to one meeting: one for each change its dates had alike, and one saying it moved when
    the dates it had were called off and others came in their place. `new` are the dates that came with the changes and
    `earlier` the ones it had. Also when the new dates told as that place start: another calendar has a copy of each."""
    found = []
    off = sorted((n for n in news if n.kind == "cancelled"), key=lambda n: _start_of(n.entry, c.here))
    placed = _in_their_place(c, off, new, earlier)
    if placed:
        first, last = off[0], placed[0]
        day, at = _when_parts(last, c.here)
        line = Line(
            f"invitation:{last.id}:moved",
            "invitation",
            change="moved",
            state="series" if len(placed) > 1 else None,
            also=_other_days(c, placed),
            text=last.data["title"],
            person_name=(last.data.get("organizer") or {}).get("name"),
            from_day=first.line.day,
            from_at=first.line.at,
            day=day,
            at=at,
            link=("event", last.id),
        )
        gone = {_start_of(n.entry, c.here): n for n in reversed(off)}  # one of the copies on several calendars
        pairs = list(zip([gone[s] for s in sorted(gone)], placed, strict=False))
        line.related = _each_once(
            r
            for n, e in pairs
            for r in _event_move_consequences(c, e.id, e.data["title"], n.old, _event_state(e.data, c.here))
        )
        found.append((max(n.when for n in off), line))
        news = [n for n in news if n.kind != "cancelled"]
    alike: dict[tuple[Any, ...], list[_DateNews]] = {}
    for one in news:
        alike.setdefault((one.kind, *one.same), []).append(one)
    for group in alike.values():
        group.sort(key=lambda n: (_start_of(n.entry, c.here), _id_order(n.entry.id)))
        first = group[0]
        line = first.line
        dates = len({_start_of(n.entry, c.here) for n in group})
        if dates > 1:
            line.state, line.count = "series", dates
        if first.kind in MOVED:
            line.related = _each_once(
                r
                for n in group
                if not n.entry.data.get("cancelled")
                for r in _event_move_consequences(c, n.entry.id, n.entry.data["title"], n.old, n.new)
            )
        found.append((max(n.when for n in group), line))
    return found, {_start_of(e, c.here) for e in placed}


def _each_once(lines: Any) -> list[Line]:
    """Lines that say the same of the same things once: the dates of a series meet the dates of another alike."""
    found: dict[tuple[Any, ...], Line] = {}
    for line in lines:
        same = (line.kind, line.change, line.state, line.text, line.other, line.at)
        found.setdefault(same if line.kind == "consequence" else (line.key,), line)
    return list(found.values())


def _in_their_place(c: _Day, off: list[_DateNews], new: list[Any], earlier: list[Any]) -> list[Any]:
    """The new dates of a meeting that stand in the place of the ones called off, soonest first: a series that moved to
    another day. None when it still has a date it had at or after the first one called off (single dates were called
    off), or when the new dates only came into reach as the days passed: those are later than all it had."""
    if not off or not new:
        return []
    sources = {n.entry.data.get("source") for n in off}
    earlier = [e for e in earlier if e.data.get("source") in sources]
    first = _start_of(off[0].entry, c.here)
    if any(not e.data.get("cancelled") and _start_of(e, c.here) >= first for e in earlier):
        return []
    had = sorted({_start_of(e, c.here) for e in earlier})
    step = min((b - a for a, b in zip(had, had[1:], strict=False)), default=timedelta(days=14))
    placed = {_start_of(e, c.here): e for e in sorted(new, key=lambda e: _id_order(e.id), reverse=True)}
    return [placed[s] for s in sorted(placed)] if min(placed) < had[-1] + step else []


def _touches_mine(c: _Day, facts: list[Any]) -> set[str]:
    """Which of `facts` touch something of the person's that is open: a day still ahead that it was recorded for, a
    meeting still to come, a to-do of theirs that came from the same message, or a project (never a whole side) one of
    their open to-dos is in."""
    from engine import sides

    if not facts:
        return set()
    mine = [a.data for a in c.open_actions() if c.mine(a.data)]
    messages = {d["source"] for d in mine if d.get("source")}
    projects = {p for d in mine for p in sides.projects_of(d)} - set(sides.side_ids(c.view, c.cfg))
    found = set()
    for fact in facts:
        event = c.view.get("event", fact.data["event"]) if fact.data.get("event") else None
        ahead = event is not None and not event.data.get("cancelled") and _start_of(event, c.here).date() >= c.today
        dated = str(fact.data.get("on") or "") >= c.today.isoformat()
        if ahead or dated or fact.data.get("source") in messages or projects & set(sides.projects_of(fact.data)):
            found.add(fact.id)
    return found


def _fact_lines(c: _Day, since: datetime) -> list[tuple[datetime, Line]]:
    """The details read in outside mail since the last brief that touch something of the person's that is open. Any
    other is on Taken care of alone: it asks nothing and changes nothing of their day."""
    news = []
    said = to_you.speaker(c.view, c.cfg)
    for fact in c.view.shared_having("fact", ("evidence",)):
        data = fact.data
        evidence = data.get("evidence") or {}
        if data.get("trust") != "untrusted" or not evidence.get("quote"):
            continue
        history = c.view.ledger(kind="fact", record_id=fact.id)
        when = _stamp(history[0]["at"]) if history else None
        if when is not None and since < when <= c.now:
            news.append((when, fact))
    touching = _touches_mine(c, [fact for _, fact in news])
    return [
        (
            when,
            Line(
                f"fact:{fact.id}",
                "fact",
                text=said(fact.data["text"]),
                detail=fact.data["evidence"]["quote"],
                day=fact.data.get("on"),
                link=("fact", fact.id),
            ),
        )
        for when, fact in news
        if fact.id in touching
    ]


def _requested_action_lines(c: _Day, since: datetime) -> list[tuple[datetime, Line]]:
    """To-dos someone else asked of the person, filed since the last brief from an outside message and tied to a
    calendar entry. It starts from the messages that arrived in the window, so it never reads the whole history."""
    arrived: dict[str, datetime] = {}
    # Only the requests made on or after the day before the window opens can be in it (a time is written with its
    # offset, so a day of margin keeps the edge); every other request is never read.
    first_day = (since.astimezone(UTC) - timedelta(days=1)).date().isoformat()
    for request in c.view.shared_since("request", "created_at", first_day):
        data = request.data
        when = _stamp(data.get("created_at") or "")
        if data.get("origin") != "input" or not data.get("source") or when is None or not since < when <= c.now:
            continue
        source = c.view.get("source", data["source"])
        if source is not None and source.data.get("trust") == "untrusted":
            arrived[data["source"]] = when
    if not arrived:
        return []
    found = []
    # Only the to-dos filed from one of those messages are read.
    asked = [action_id for action_id, _ in c.view.referring("action", "source", arrived)]
    for action in c.view.shared_among("action", asked):
        data = action.data
        when = arrived.get(data.get("source") or "")
        asker = data.get("said_by")
        if when is None or not c.mine(data) or not data.get("event") or not asker or asker == c.pm:
            continue
        found.append(
            (
                when,
                Line(
                    f"requested:{action.id}",
                    "requested_action",
                    text=data["text"],
                    person=asker,
                    person_name=c.people.name(asker),
                    link=("event", data["event"]),
                    todo=action.id,
                ),
            )
        )
    return found


#: The acts of What changed since yesterday that the brief's "changed" part keeps.
CHANGED_ACTS = frozenset({"closed", "moved", "news"})
#: The kinds of changed line that tell something about a to-do that only matters while the to-do is open.
OPEN_ONLY_KINDS = frozenset({"moved", "news", "requested_action"})
#: The statuses of a to-do that is over.
CLOSED = ("done", "dropped")


def _mark_closed(c: _Day, lines: list[Line]) -> None:
    """Marks the lines about a to-do that is done or dropped by now, judged from the to-do's own record. A line saying
    that someone closed it is the news itself and is never marked."""
    about: dict[str, list[Line]] = {}
    for line in lines:
        todo = line.todo or (line.link[1] if line.link and line.link[0] == "action" else None)
        if todo and line.kind in OPEN_ONLY_KINDS:
            about.setdefault(todo, []).append(line)
    for todo in closed_among(c.view, list(about)):
        for line in about[todo]:
            line.closed = True


def closed_among(view: Any, todos: list[str]) -> dict[str, str]:
    """Which of these to-dos are over, by id, with how each ended (`CLOSED`): a screen that keeps the lines it drew asks
    it about the ones the brief no longer has."""
    found = view.shared_among("action", todos) if todos else []
    return {a.id: a.data["status"] for a in found if a.data["status"] in CLOSED}


def _changed(c: _Day) -> list[Line]:
    since = overnight_start(c.cfg, c.now)
    last = last_brief_at(c.view, c.cfg, c.pm, c.now)
    if last is not None:
        since = min(since, last)
    found: list[tuple[datetime, Line]] = []
    # Only the entries of the acts below are read, so who said what is worked out for those alone.
    plan = since_yesterday.build(c.ws, c.view, c.cfg, c.people, c.now, since=since, named_acts=CHANGED_ACTS)
    for e in plan.entries:
        when = _stamp(e.when)
        if when is None or when <= since or e.by_you or e.act not in CHANGED_ACTS:
            continue
        if e.act == "moved" and e.changed_since:
            continue  # the day it was moved to is not its day any more
        line = Line(
            f"since:{e.ref}",
            e.act,
            text=e.title,
            person=e.said_by,
            person_name=e.said_by_name,
            change=e.because,
            day=e.day,
            detail=e.detail,
            state="part" if e.part else None,
            link=e.record,
        )
        if e.act == "moved" and e.record and e.record[0] == "action":
            line.related = _action_move_consequences(c, e.record[1])
        found.append((when, line))
    invitations = _invitation_lines(c, since)
    found += invitations
    found += _requested_action_lines(c, since)
    found.sort(key=lambda pair: (pair[0], pair[1].key), reverse=True)
    # What moved in the person's own day comes before a detail read in a mail, however late the detail came.
    details = sorted(_fact_lines(c, since), key=lambda pair: (pair[0], pair[1].key), reverse=True)
    lines = [line for _, line in found + details]
    _mark_closed(c, lines)
    return lines


def _meeting_time(c: _Day, event_id: str | None, day: date) -> str | None:
    """The clock time of the meeting an action is due at, when it is on that day."""
    found = c.view.get("event", event_id) if event_id else None
    if found is None or not found.data.get("start"):
        return None
    try:
        start = entry_time(str(found.data["start"]))
    except ValueError:
        return None
    if not isinstance(start, datetime):
        return None
    local = start if start.tzinfo else start.replace(tzinfo=c.here)
    local = local.astimezone(c.here)
    return local.strftime("%H:%M") if local.date() == day else None


def _clashes(c: _Day) -> list[Line]:
    """Meetings that overlap or leave too little travel time, from today through the configured days ahead."""
    lines = []
    # One line for each group of clashes that share meetings, as on Today (pairs said to be fine are left out first,
    # and for one side the clashes with another side's meeting).
    for group in c.clash_groups:
        clash = group.lead
        link = clash.link
        lines.append(
            Line(
                group.key,
                "clash",
                text=clash.first.item.title,
                other=clash.second.item.title,
                state=clash.state,
                minutes=clash.minutes,
                needed_minutes=clash.travel if clash.state == "travel" else None,
                place=clash.first.item.where if clash.state == "travel" else None,
                other_place=clash.second.item.where if clash.state == "travel" else None,
                day=clash.day.isoformat(),
                at=clash.at.strftime("%H:%M"),
                link=link,
            )
        )
    return lines


def _standups(c: _Day) -> list[Line]:
    """The meetings today that the person marked to be in the brief and nowhere else (a daily stand-up), earliest first,
    each with its time. They have no prep page and no line on Today."""
    from engine import meeting_prep

    return [
        Line(
            f"standup:{entry.id}:{begins.astimezone(c.here).date().isoformat()}",
            "standup",
            text=entry.data["title"],
            day=begins.astimezone(c.here).date().isoformat(),
            at=None if _all_day(entry.data) else begins.astimezone(c.here).strftime("%H:%M"),
            place=entry.data.get("where"),
        )
        for entry, begins, _ in meeting_prep.brief_only_today(c.store, c.cfg, c.now)
    ]


def _all_day(data: dict[str, Any]) -> bool:
    return len(str(data.get("start") or "")) == 10


def _capacity(c: _Day) -> list[Line]:
    """The one line saying today's to-dos need more than the calendar leaves; it opens Today's line with the moves."""
    held = day_capacity.check(c.store, c.cfg, c.now)
    if held is None:
        return []
    return [
        Line(
            "capacity",
            "capacity",
            minutes=held.free_minutes,
            needed_minutes=held.needed_minutes,
            count=len(held.moves),
            queue="capacity",
        )
    ]


#: The kinds of dated fact the brief lists as at risk: a day by which the person has to act or lose something.
AT_RISK_KINDS = ("deadline", "renewal", "expiry")


def _dated(c: _Day) -> list[Line]:
    """The deadlines, renewals and expiries that facts record (from a mail, a booking or a document), from today through
    `steward.brief.dated_risk_days` days ahead, soonest first. A fact a newer one replaced is left out."""
    window = c.cfg.steward.brief.dated_risk_days
    if window <= 0:
        return []
    last = c.today + timedelta(days=window)
    replaced = {f.data["supersedes"] for f in c.view.shared_having("fact", ("supersedes",)) if f.data.get("supersedes")}
    replaced |= dated_facts.off(c.view, c.cfg, c.today)
    found: list[tuple[date, str, Line]] = []
    said = to_you.speaker(c.view, c.cfg)
    ahead = [
        fact
        for fact in c.view.shared_having("fact", ("on",))
        if fact.data.get("on")
        and fact.data.get("on_kind") in AT_RISK_KINDS
        and fact.id not in replaced
        and c.today <= date.fromisoformat(str(fact.data["on"])) <= last
    ]
    for told in dated_facts.one_each(c.view, c.cfg, ahead):
        asks = dated_facts.asks(told)
        if asks == dated_facts.NOTHING:
            continue
        fact = max(told, key=lambda f: len(f.data["text"]))
        d = fact.data
        day = date.fromisoformat(str(d["on"]))
        found.append(
            (
                day,
                fact.id,
                Line(
                    f"dated:{fact.id}",
                    "dated",
                    # An offer that runs out is no deadline to meet.
                    change="expiry" if asks == dated_facts.USE else d["on_kind"],
                    text=said(d["text"]),
                    day=day.isoformat(),
                    days=(day - c.today).days,
                    link=("fact", fact.id),
                ),
            )
        )
    return [line for _, _, line in sorted(found, key=lambda t: (t[0], t[1]))]


def _meetings_today(c: _Day) -> list[Any]:
    """The timed dates of meetings that start today and are not over, each once, soonest first."""
    end = datetime.combine(c.today + timedelta(days=1), datetime.min.time(), tzinfo=c.here)
    ours = None if c.side is None else lambda entry: c.on_side(("event", entry.id))
    return [
        one
        for one in meeting_dates.between(c.view, c.here, c.now, end, ours=ours)
        if one.start.astimezone(c.here).date() == c.today and one.end > c.now and not _all_day(one.entry.data)
    ]


def _next_meeting(c: _Day) -> Line | None:
    """The day's next timed meeting that is not over, whether or not anything is open with the people coming."""
    for one in _meetings_today(c):
        data = one.entry.data
        if data.get("dropped") or data.get("role") == "brief_only":
            continue
        start = one.start.astimezone(c.here)
        return Line(
            f"meeting:{one.entry.id}:{start.date().isoformat()}",
            "meeting",
            text=data["title"],
            day=start.date().isoformat(),
            at=start.strftime("%H:%M"),
            link=("event", one.entry.id),
        )
    return None


def _prepare(c: _Day) -> list[Line]:
    """The day's timed meetings that are not over, with what is open between the person and the known people coming:
    what they promised each other, each linking its own prep page. A meeting is one line on however many calendars it
    sits. One with nothing open has no line, and a commitment falling due on or before the meeting's day is marked
    `due_before`."""
    from engine import entry_rules
    from engine.meeting_guests import with_others
    from engine.people_memory import open_index, open_with

    mine = entry_rules.identity(c.view, c.cfg)
    index = None
    found: list[Line] = []
    for one in _meetings_today(c):
        entry, data = one.entry, one.entry.data
        if data.get("dropped") or data.get("role") == "brief_only":
            continue
        others = next((g for e in one.copies if (g := with_others(c.view, c.cfg, e, mine=mine))), [])
        people = [g.person for g in others if g.person]
        if not people:
            continue
        index = index if index is not None else open_index(c.view, c.pm)
        local = one.start.astimezone(c.here)
        related: list[Line] = []
        seen: set[str] = set()
        for person in people:
            items = open_with(c.view, c.pm, person, c.today, c.here, index=index)
            for kind in ("promised_to", "promised_by"):
                for item in items[kind]:
                    if item.id in seen:
                        continue
                    seen.add(item.id)
                    related.append(
                        Line(
                            f"commitment:{entry.id}:{item.id}",
                            "commitment",
                            text=item.text,
                            person=person,
                            person_name=c.name(person),
                            change=kind,
                            promised=item.promised,
                            state="due_before" if item.due is not None and item.due <= c.today else None,
                            day=item.due.isoformat() if item.due else None,
                            link=(item.record, item.id),
                        )
                    )
        if not related:
            continue
        found.append(
            Line(
                f"prepare:{entry.id}:{local.date().isoformat()}",
                "prepare",
                text=data["title"],
                day=local.date().isoformat(),
                at=local.strftime("%H:%M"),
                place=data.get("where"),
                count=len(related),
                link=("event", entry.id),
                related=related,
            )
        )
    return found


def _doubted(c: _Day) -> list[Line]:
    """The claims of open projects' summaries that linked evidence calls into question (`engine/doubted_claims.py`):
    the claim's own sentence, and under it the evidence with its link and day. A claim no evidence decides is not
    here."""
    return [
        Line(
            f"doubt:{d.project}:{d.claimed.isoformat()}",
            "doubted_claim",
            change=d.reason,
            text=d.name,
            detail=d.quote,
            day=d.claimed.isoformat(),
            link=("project", d.project),
            related=[
                Line(
                    f"evidence:{d.evidence[1]}",
                    "evidence",
                    change=d.reason,
                    text=d.text or None,
                    day=d.day.isoformat() if d.day else None,
                    when=d.when.isoformat(),
                    link=d.evidence,
                )
            ],
        )
        for d in doubted_claims.find(c.view, c.cfg, c.today)
    ]


def _named_today(c: _Day, data: dict[str, Any], today: list[Any]) -> Any | None:
    """The one of `today`'s meetings (`_meetings_today`, called off ones left out) that an open to-do's words name: its
    text, the words its day was read from and the quoted words it came from. None when the words name none or several,
    or the to-do is already due at an entry."""
    if data.get("due_event") or not today:
        return None
    from engine.provenance import kept_to, sides_of_data

    dates = {entry.id: one for one in today for entry in one.copies if not entry.data.get("cancelled")}
    entries = [entry for one in today for entry in one.copies if entry.id in dates]
    own_side = kept_to(c.view, c.cfg, sides_of_data(c.view, c.cfg, data), "event")
    for phrase in (data.get("text"), data.get("due_words"), (data.get("evidence") or {}).get("quote")):
        found = named_entry(entries, str(phrase), "", c.here, own_side) if phrase else None
        if found is not None:
            return dates[found.id]
    return None


def _meeting_waits(c: _Day) -> list[Line]:
    """What someone else still owes the person and whose words name a meeting today that is not yet over: the thing
    is at risk at that meeting, soonest meeting first. The meeting is named only in words: the to-do isn't due at it."""
    found: list[tuple[datetime, str, Line]] = []
    today = _meetings_today(c)  # read once, for every to-do
    for a in c.open_actions() if today else []:
        d = a.data
        if c.mine(d) or c.pm not in (d.get("promised_to") or []):
            continue
        one = _named_today(c, d, today)
        if one is None:
            continue
        who = next((o["person"] for o in d.get("owners") or [] if o.get("person")), None)
        start = one.start.astimezone(c.here)
        found.append(
            (
                start,
                a.id,
                Line(
                    f"meeting_wait:{a.id}",
                    "meeting_wait",
                    text=d["text"],
                    person=who,
                    person_name=c.name(who),
                    other=one.entry.data["title"],
                    day=start.date().isoformat(),
                    at=start.strftime("%H:%M"),
                    link=("action", a.id),
                ),
            )
        )
    return [line for _, _, line in sorted(found, key=lambda t: (t[0], t[1]))]


def _risk(c: _Day) -> list[Line]:
    # What doesn't fit today comes first: it is the reason the to-dos below it are at risk.
    lines: list[Line] = _capacity(c)
    due: list[tuple[date, str, Line]] = []
    for a in c.open_actions():
        d = a.data
        day = firm_due(d)
        if day is None or day > c.today or not c.mine(d):
            continue
        to = next((p for p in d.get("promised_to") or [] if p != c.pm), None)
        due.append(
            (
                day,
                d["text"].lower(),
                Line(
                    f"own:{a.id}",
                    "own_due",
                    text=d["text"],
                    person=to,
                    person_name=c.name(to),
                    state="today" if day == c.today else "overdue",
                    day=day.isoformat(),
                    days=(c.today - day).days,
                    at=_meeting_time(c, d.get("due_event"), day),
                    link=("action", a.id),
                ),
            )
        )
    lines += [line for _, _, line in sorted(due, key=lambda t: (t[0], t[1], t[2].key))]
    seen: set[str] = set()
    for q in c.queue:
        if q.kind not in ("promise", "nudge", "escalate"):
            continue
        for action_id in q.actions:
            found = c.view.get("action", action_id)
            if found is None or action_id in seen or found.data.get("status") != "open" or c.mine(found.data):
                continue
            day = firm_due(found.data)
            if day is None or day >= c.today:
                continue
            seen.add(action_id)
            who = next((o["person"] for o in found.data.get("owners") or [] if o.get("person")), None)
            lines.append(
                Line(
                    f"owed:{action_id}",
                    "owed_late",
                    text=found.data["text"],
                    person=who,
                    person_name=c.name(who),
                    day=day.isoformat(),
                    days=(c.today - day).days,
                    queue=q.key,
                    link=("action", action_id),
                )
            )
    lines += _meeting_waits(c)
    lines += _clashes(c)
    lines += _dated(c)
    lines += _doubted(c)
    return lines


def _yes(c: _Day) -> list[Line]:
    lines = []
    for q in c.queue:
        if q.kind not in YES_KINDS:
            continue
        lines.append(
            Line(
                f"yes:{q.key}",
                "yes",
                change=q.kind,
                text=q.text,
                person=q.person,
                person_name=c.name(q.person),
                count=q.count,
                queue=q.key,
                ready=q.kind in READY_KINDS or (q.kind == "reply" and bool(q.reply)),
            )
        )
    return lines


def _digest(c: _Day) -> list[Line]:
    """The suggestions the attention rules saved for the brief (quiet hours, the day's cap, or the person's choice to
    keep a kind for it), most important first."""
    from engine import attention_learning

    chosen = attention_learning.verdicts(c.cfg)
    return [
        Line(
            f"digest:{q.key}",
            "digest",
            change=f"pattern_{q.state}" if q.kind == "pattern" else q.kind,
            text=q.text or q.subject,
            person=q.person,
            person_name=c.name(q.person),
            count=q.count,
            queue=q.key,
            todo=q.actions[0] if len(q.actions) == 1 else None,
            quieted=q.kind if chosen.get(q.kind) == attention_learning.QUIET else None,
        )
        for q in c.split.digest
    ]


def _offers(c: _Day) -> list[Line]:
    """A reminder offered for each of the person's own to-dos with a day coming up and no reminder: for the working
    morning before it is due (or the morning it is due, when that one has passed)."""
    rule = c.cfg.steward.brief
    if not rule.offer_reminders:
        return []
    working = rules(c.cfg).working
    ahead = c.today + timedelta(days=rule.remind_within_days)
    found: list[tuple[date, str, Line]] = []
    for a in c.open_actions():
        d = a.data
        day = firm_due(d)
        if day is None or not c.today < day <= ahead or d.get("remind_at") or not c.mine(d):
            continue
        before = day - timedelta(days=1)
        while before.weekday() not in working.days and before > c.today:
            before -= timedelta(days=1)
        at = next(
            (
                moment
                for moment in (
                    datetime.combine(before, working.start, c.here),
                    datetime.combine(day, working.start, c.here),
                )
                if moment > c.now
            ),
            None,
        )
        if at is None:
            continue
        found.append(
            (
                day,
                d["text"].lower(),
                Line(
                    f"remind:{a.id}",
                    "yes",
                    change="reminder_offer",
                    text=d["text"],
                    day=at.date().isoformat(),
                    at=at.strftime("%H:%M"),
                    when=at.isoformat(),
                    link=("action", a.id),
                ),
            )
        )
    return [line for _, _, line in sorted(found, key=lambda t: (t[0], t[1], t[2].key))]


def _subject(line: Any) -> str | None:
    """What a line of Today is about, in its own words: a waiting decision is given by its subject, not only counted."""
    if line is None:
        return None
    words = " ".join(str(getattr(line, "text", None) or getattr(line, "subject", None) or "").split())
    return words or None


def _on_today_counts(c: _Day, risk: list[Line], yes: list[Line]) -> tuple[list[Line], list[Line], list[Line]]:
    """What Today already has a line for is counted and never listed again: the lines of `risk` and `yes` whose own
    line is on Today now leave them, and come back as one count for each kind that links to the first of those lines
    ("2 things need you", "1 thing is late", "3 to-dos are due today", "1 clash today"). What Today has no line for (a
    reminder offered, what the attention rules saved for the brief) stays listed. Returns the counts and the two
    sections without them."""
    shown = {q.key: q for q in c.queue}
    overdue = {a for q in c.queue if q.kind == "overdue" for a in q.actions}
    # The line of a to-do due today: its own, the one that holds several, or another that is about it.
    for_today = {
        a: q.key for q in reversed(c.queue) if q.kind == todo_now.KIND or q.kind in todo_now.ABOUT for a in q.actions
    }
    # What needs the person is counted by Today's lines, so a late promise whose line is one of them is that line once.
    needing = {line.queue for line in yes if line.kind == "yes" and line.change in YES_KINDS and line.queue in shown}

    def bucket(line: Line) -> tuple[str, str, str] | None:
        """Which count a line goes in, the Today line it links to and what is counted (a line, a to-do)."""
        if line.kind == "yes" and line.change in YES_KINDS and line.queue in shown:
            return "need", line.queue, line.queue
        if line.kind == "owed_late" and line.queue in shown:
            return ("need", line.queue, line.queue) if line.queue in needing else ("late", line.queue, line.link[1])
        if line.kind == "own_due" and line.state == "overdue" and line.link and line.link[1] in overdue:
            return "late", "overdue", line.link[1]
        if line.kind == "own_due" and line.state == "today" and line.link and line.link[1] in for_today:
            return "due", for_today[line.link[1]], line.link[1]
        if line.kind == "clash" and c.today_clash(line.key) in shown:
            # Linked by the clash's own key, which Today's line for its run holds: never by a key that names a meeting
            # the brief left out.
            return "clash", line.key, line.key
        return None

    counted: dict[str, tuple[set[str], str]] = {}
    named: list[str] = []
    keep: tuple[list[Line], list[Line]] = ([], [])
    for into, lines in zip(keep, (risk, yes), strict=True):
        for line in lines:
            found = bucket(line)
            if found is None:
                into.append(line)
                continue
            kind, key, unit = found
            units, first = counted.get(kind, (set(), key))
            units.add(unit)
            counted[kind] = (units, first)
            if kind == "need":
                subject = _subject(shown.get(key))
                if subject and subject not in named:
                    named.append(subject)
    counts = [
        Line(
            f"today:{kind}",
            "on_today",
            change=kind,
            count=len(counted[kind][0]),
            queue=counted[kind][1],
            subjects=named if kind == "need" else [],
        )
        for kind in ("need", "late", "due", "clash")
        if kind in counted
    ]
    return counts, keep[0], keep[1]


#: How many working days ahead the morning brief looks for a day off.
DAYS_OFF_AHEAD = 2


def _days_off(c: _Day, working_days: int) -> list[Line]:
    """The one line naming the days off that fall in the next `working_days` days of the workspace's working week
    (the workspace's and the person's teams' holidays and closures; the full week's list is the Monday briefing's).
    `subjects` holds the days, `state` is "tomorrow" when the first is tomorrow, and `text` the reason when there is
    one day. None when there is no day off in that range."""
    from engine import days_off
    from engine.schedule import work_days

    week = work_days(c.cfg)
    last = c.today
    found = 0
    while found < working_days:
        last += timedelta(days=1)
        found += last.weekday() in week
        if (last - c.today).days > 14:
            break
    off = days_off.week_days_off(c.view, c.cfg, c.pm, c.today + timedelta(days=1), last)
    if not off:
        return []
    tomorrow = c.today + timedelta(days=1)
    return [
        Line(
            "days_off",
            "days_off",
            text=off[0][1] if len(off) == 1 else None,
            day=off[0][0].isoformat(),
            state="tomorrow" if off[0][0] == tomorrow else "later",
            subjects=[d.isoformat() for d, _ in off],
        )
    ]


def _morning(c: _Day) -> Brief:
    rule = c.cfg.steward.brief
    counts, risk, yes = _on_today_counts(c, _risk(c), _yes(c))
    sections = [
        _cap(c, _days_off(c, DAYS_OFF_AHEAD) + counts + _standups(c), "today", rule),
        _cap(c, _changed(c), "changed", rule),
        _cap(c, _prepare(c), "prepare", rule),
        _cap(c, risk, "risk", rule),
        _cap(c, yes + _offers(c) + _digest(c), "yes", rule),
    ]
    sections = [s for s in sections if s.lines]
    # What is left of the news once a to-do is closed is nothing to say, so it makes no day busy.
    quiet = all(line.closed for s in sections for line in s.lines)
    brief = Brief("morning", c.today, sections=sections, quiet=quiet)
    news = [line for s in sections if s.key == "changed" for line in s.lines if not line.closed]
    if news and all(line.kind == "fact" for line in news):
        brief.next_meeting = _next_meeting(c)
    confirmed = week_plan.goals_of(c.view, c.pm, c.first)
    if confirmed:
        brief.goals = Goals(c.first, c.last, True, confirmed, [], rule.goals_min, rule.goals_max)
    return brief


# ---- the evening wrap-up -------------------------------------------------------------------------------------------


def _done(c: _Day) -> list[Line]:
    lines: list[Line] = []
    for one in todo_changes.finished(c.view, lambda when: c.local_day(when) == c.today):
        action = one.action
        d = action.data
        if not (c.mine(d) or c.pm in (d.get("promised_to") or [])):
            continue
        doers = list(d.get("done_by") or [])
        if not doers and d.get("reported_by") and d["reported_by"] != c.pm:
            doers = [d["reported_by"]]
        you = c.pm in doers or (not doers and c.mine(d))
        who = None
        if not you:
            who = next(iter(doers), None) or next((o["person"] for o in d.get("owners") or [] if o.get("person")), None)
        line = Line(
            f"done:{action.id}",
            "done",
            text=d["text"],
            person=who,
            person_name=c.name(who),
            you=you,
            link=("action", action.id),
        )
        lines.append(line)
    return lines


def _moved(c: _Day) -> list[Line]:
    """The person's own to-dos put off today: moved to a later day that is still ahead. One moved earlier was not put
    off."""
    return [
        Line(
            f"moved:{m.action.id}",
            "moved_ahead",
            text=m.action.data["text"],
            day=m.day.isoformat(),
            link=("action", m.action.id),
        )
        for m in todo_changes.moved(c.view, lambda when: c.local_day(when) == c.today)
        if m.day is not None and m.day > c.today and m.before < m.day and c.mine(m.action.data)
    ]


def _carried(c: _Day, moved: list[Line]) -> list[Line]:
    """What is due today and still open, with no date moved: it was not put off, so it is not in the moved section. A
    reply the person owes is theirs to carry too."""
    seen = {line.link[1] for line in moved if line.link}
    return [
        Line(f"carried:{a.id}", "carried", text=a.data["text"], day=c.today.isoformat(), link=("action", a.id))
        for a in action_reads.open_only(c.view)
        if a.id not in seen
        and c.mine(a.data)
        and firm_due(a.data) == c.today
        and not standing_hold(c.view, a.data, c.people, now=c.now)
    ]


def _carried_late(c: _Day) -> list[Line]:
    """One line counting the person's own to-dos that were late before today, by the rule the to-dos list marks its
    rows overdue with, so the list it opens holds as many. A side's brief counts the side's alone."""
    late = [
        a
        for a in action_reads.open_only(c.view)
        if c.mine(a.data)
        and overdue_day(c.view, a.data, c.today, c.people, c.here) is not None
        and c.on_side(("action", a.id))
    ]
    return [Line("carried_late", "carried_late", person=c.pm, you=True, count=len(late))] if late else []


def _day_of(value: Any) -> date | None:
    """The day a stored date or moment names, or none when it names no day."""
    try:
        return day_of(value, UTC)
    except ValueError:
        return None


def _waiting(c: _Day) -> list[Line]:
    lines: list[tuple[date, str, Line]] = []
    far = date.max
    for a in c.open_actions():
        d = a.data
        if c.mine(d) or c.pm not in (d.get("promised_to") or []):
            continue
        who = next((o["person"] for o in d.get("owners") or [] if o.get("person")), None)
        day = firm_due(d)
        lines.append(
            (
                day or far,
                d["text"].lower(),
                Line(
                    f"waiting:{a.id}",
                    "waiting",
                    text=d["text"],
                    person=who,
                    person_name=c.name(who),
                    day=day.isoformat() if day else None,
                    link=("action", a.id),
                ),
            )
        )
    for q in c.view.list("question"):
        d = q.data
        if d.get("status") != "sent" or d.get("to") == c.pm or not d.get("sent_at"):
            continue
        sent = _stamp(d["sent_at"])
        lines.append(
            (
                far,
                d["title"].lower(),
                Line(
                    f"waiting:{q.id}",
                    "waiting_answer",
                    text=d["title"],
                    person=d["to"],
                    person_name=c.name(d["to"]),
                    days=(c.today - c.local_day(sent)).days if sent else None,
                    link=("question", q.id),
                ),
            )
        )
    return [line for _, _, line in sorted(lines, key=lambda t: (t[0], t[1], t[2].key))]


def _evening(c: _Day) -> Brief:
    rule = c.cfg.steward.brief
    moved, waiting = _moved(c), _waiting(c)
    carried = _carried(c, moved)
    tomorrow = [line for line in _days_off(c, 1) if line.state == "tomorrow"]
    still_open = _cap(c, carried, "carried", rule)
    still_open.lines += _carried_late(c)  # a count, so it is shown whatever the most a section lists
    sections = [
        _cap(c, tomorrow, "tomorrow", rule),
        _cap(c, _done(c), "done", rule),
        _cap(c, moved, "moved", rule),
        still_open,
        _cap(c, waiting, "waiting", rule),
    ]
    return Brief(
        "evening",
        c.today,
        sections=[s for s in sections if s.lines],
        quiet=not any(s.lines for s in sections if s.key != "done"),
    )


# ---- the Monday briefing -------------------------------------------------------------------------------------------


def _on_today(c: _Day) -> set[str]:
    """The ids of the actions and questions Today already holds a line for."""
    ids: set[str] = set()
    for q in c.queue:
        ids.update(q.actions)
        ids.update(q.questions)
        if q.question:
            ids.add(q.question)
    return ids


def _monday(c: _Day) -> Brief:
    """The Monday briefing: the week's goals and the message to whoever the person reports to. Neither is built here by
    rules. The goals are confirmed by the person, or offered by the assistant (`engine/week_goals.py`). What happens in
    the week is the week ahead, the assistant's reading of the week (`engine/week_ahead.py`), which the screen shows as
    one card in the briefing's place for "This week"."""
    rule = c.cfg.steward.brief
    confirmed = week_plan.goals_of(c.view, c.pm, c.first)
    offer = week_goals.offer_of(c.store, c.cfg, c.now) if not confirmed else None
    goals = Goals(
        c.first,
        c.last,
        bool(confirmed),
        confirmed,
        list(offer.goals) if offer else [],
        rule.goals_min,
        rule.goals_max,
        list(offer.sides) if offer else [],
        offer.state if offer else "none",
        offer.estimate_usd if offer else None,
        offer.can_ask if offer else False,
    )
    goals.changed = week_plan.changes(
        c.view, c.cfg, week_plan.plan_of(c.view, c.pm, c.first), [*goals.goals, *goals.proposed]
    )
    return Brief(
        "monday",
        c.today,
        sections=[],
        quiet=False,
        goals=goals,
        message=week_plan.message_of(c.view, c.cfg, c.store, c.now),
    )


def build(ws: Any, store: Any, cfg: Any, now: datetime, form: str | None = None, side: str | None = None) -> Brief:
    """A form of the brief as of `now`: the one due now when none is named, or the one asked for. With `side` (a side's
    id, or the unassigned choice), the brief for that side alone (`engine/brief_scope.py`). Reads only."""
    c = _Day(ws, store, cfg, now, side)
    if side is not None:
        from engine import brief_scope

        c.scope = brief_scope.line_scope(c.view, cfg, side, {k for line in c.queue for k in (line.key, *line.holds)})
    forms = available(
        cfg,
        now,
        bool(week_plan.goals_of(c.view, c.pm, c.first)),
        week_plan.offer_dismissed(c.view, c.pm, c.first),
    )
    chosen = form if form is not None else (forms[0] if forms else None)
    if chosen is None:
        return Brief(None, c.today, forms=forms)
    if chosen not in FORMS:
        raise ValueError(f"there is no {chosen} form of the brief")
    made = {"morning": _morning, "evening": _evening, "monday": _monday}[chosen](c)
    made.forms = forms or [chosen]
    made.coverage = brief_coverage.of(store, cfg, now)
    if side is not None:
        from engine import brief_scope

        made.coverage = brief_scope.coverage(c.view, cfg, made.coverage, side)
        made.goals = brief_scope.goals(c.view, cfg, c.pm, made.goals, side)
        made.message = None  # the message to whoever the person reports to is for every side
        if not made.sections and chosen != "monday":
            # What made it say something was on another side. The Monday form has no sections on any side: it is the
            # week's goals and the week ahead, so it is never quiet for that.
            made.quiet = True
    made.prepared_at = now.isoformat()
    if made.coverage.state == "preparing":
        made.quiet = False  # never plainly quiet while a relevant source waits, fails, is partial or is still worked
    for section in made.sections:
        _stated(section.lines)
    if made.next_meeting is not None:
        _stated([made.next_meeting])
    made.revision = revision_of(made)
    return made


def revision_of(found: Brief) -> str:
    """A short stamp of everything a brief holds that a person reads: it is the same for the same content and coverage,
    and changes when either does, so a screen can offer the newer brief instead of swapping the page under the
    person."""
    data = asdict(found)
    data.pop("revision", None)
    data.pop("prepared_at", None)  # when it was put together is not what the person reads
    return hashlib.sha256(json.dumps(data, default=str, sort_keys=True).encode()).hexdigest()[:16]
