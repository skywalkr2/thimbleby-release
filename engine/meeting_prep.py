"""Prep before a calendar entry and capture after it (design 6.32), for any entry with other people on it, not only a
series' meeting.

- **Prep** is worked out by rules from the records: who is coming (a person id when the workspace knows them), the
  open things with each of them (promises both ways, questions, replies owed), the last time in touch, and what the last
  entry with them left open. It is the entry's page and a line on Today `steward.meetings.prep_hours_before` before the
  entry starts. A prep note is a draft the assistant writes on request (the `meeting-prep` kind, filed as a pending
  draft of the entry's `prep` text), estimated and held for the person's go like every draft.
- **Capture** is a line on Today after the entry ends, asking what happened. The person's words are handed in like any
  note typed on a record, so the promises, questions and facts in them come out through the usual extraction with their
  evidence and are tied to the entry. Saying there is nothing to note ends the line with no run.

Nothing here reaches a service, and nothing but the prep note calls AI."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from engine import agenda as agenda_module
from engine import areas, entry_rules, meeting_dates, own_repeats, provenance
from engine.entry_state import stands
from engine.local_day import asked_at, day_of, maybe_day
from engine.meeting_dates import MeetingDate, hand_made, occurrences
from engine.meeting_guests import Guest, guests, window, with_others
from engine.names import PacketPeople, People
from engine.people_memory import Item, OpenIndex, Touch, action_item, last_in_touch, open_index, open_with
from engine.records import entry_time
from engine.storage import StoreError, WriteContext
from engine.texts import current, read_text, versions
from engine.today import zone
from engine.untrusted import neutralize

TASK = "meeting-prep"
_CAPTURE = WriteContext(actor="pm", trust="trusted", op="meeting.capture")
_UNCAPTURE = WriteContext(actor="pm", trust="trusted", op="meeting.uncapture")
_ASK = WriteContext(actor="pm", trust="trusted", op="meeting.prep_note")
#: The request states in which the assistant still has the note, or the person has to act before it can go on.
IN_HAND = ("queued", "running", "needs_you")


@dataclass(frozen=True)
class LeftOpen:
    """The latest entry before this one that a person was on, with what it left open: the open actions and questions
    tied to it that aren't already among what is open with that person."""

    event: str
    title: str
    on: date
    items: list[Item]
    untrusted: bool = False


@dataclass(frozen=True)
class PersonPrep:
    """One person coming: what is open with them (at most `steward.meetings.max_items`, `more` counts the rest), the
    last time in touch and what the last entry with them left open."""

    person: str
    asked_of: list[Item]
    asked_by: list[Item]
    promised_to: list[Item]
    promised_by: list[Item]
    more: int
    last_in_touch: Touch | None
    left_open: LeftOpen | None

    @property
    def open(self) -> int:
        return len(self.asked_of) + len(self.asked_by) + len(self.promised_to) + len(self.promised_by) + self.more


@dataclass(frozen=True)
class Prep:
    """The prep for one entry. `coming` lists everyone else on it who hasn't declined (a person id when known, else the
    name or address as the calendar wrote it); `people` is what rules found for the known ones. `untrusted` marks a
    title that came from outside."""

    event: str
    title: str
    start: str
    end: str | None
    where: str | None
    untrusted: bool
    over: bool
    coming: list[Guest]
    people: list[PersonPrep]
    #: For an entry the person added: what they do at it (`run`, `attend` or `brief_only`; none reads as attend).
    role: str | None = None
    #: For a date of a repeating entry: when its rule had it, so the page is that date's.
    occurrence: str | None = None
    #: A date of a repeating entry leads with what changed since the date before it: what is open on the entry that was
    #: made or heard of after that date.
    since_last: list[Item] = field(default_factory=list)
    #: The outline the role gives: for one the person runs, what to write down after (`decisions`, `actions`,
    #: `questions`); for one they attend, what to raise, ask and listen for, each with what rules found for it.
    guide: list[Guide] = field(default_factory=list)
    #: Nothing is on the agenda of an entry the person added.
    no_agenda: bool = False
    #: What is known about the entry and what is not (confirmed time, agenda, availability).
    known: Known | None = None


@dataclass(frozen=True)
class Known:
    """What the page can state as fact and what it cannot. `time` says where the entry's time stands: `checked` (read
    from a connected source, as of its last successful check `checked_at`, with that `source`'s label and its
    `source_status`, which can be a wait or a failure since), `yours` (the person's own entry) or `unchecked` (its
    source was never read). `agenda` is `known` when something is on it and `unknown` when nothing says;
    `availability` is `nobody` with no one else on it, `known` when everyone has answered and `unknown` when someone
    has not. The commitments and who is coming are facts as last checked; the outline and the note are suggestions."""

    time: str
    checked_at: str | None
    source: str | None
    source_status: str | None
    agenda: str
    availability: str


def _known(store: Any, cfg: Any, view: Any, entry: Any, coming: list[Guest], now: datetime) -> Known:
    from engine import acquisition

    here = zone(cfg)
    data = entry.data
    source = next((s for s in cfg.watch.sources if s.id == data.get("source")), None)
    label = status = checked = None
    if source is not None:
        progress = acquisition.source_progress(store, cfg, source, now)
        label, status = progress.label, acquisition.today_status(progress)[0]
        checked = progress.last_read_at
        when = "checked" if checked else "unchecked"
    else:
        when = "yours" if hand_made(data) else "unchecked"
    answered = [g for g in coming if (g.response or "").strip().casefold() not in ("", "needs_action", "none")]
    return Known(
        when,
        datetime.fromisoformat(str(checked)).isoformat() if checked else None,
        label,
        status,
        "known" if agenda_module.for_entry(view, entry, now.astimezone(here).date(), here) else "unknown",
        "nobody" if not coming else ("known" if len(answered) == len(coming) else "unknown"),
    )


@dataclass(frozen=True)
class Guide:
    """One part of the outline a role gives (`key`), with the open things that belong under it (none for the outline of
    notes to write after an entry the person runs)."""

    key: str
    items: list[Item] = field(default_factory=list)


@dataclass(frozen=True)
class Line:
    """An entry that needs a line on Today: its id and title, when it starts and ends, the known people coming
    (`people`), how many others are on it (`others`) and how many things are open with them (`open`)."""

    event: str
    title: str
    start: datetime
    end: datetime
    people: list[str]
    others: int
    open: int
    untrusted: bool = False
    #: For a date of a repeating entry: when its rule had it (each date has its own line).
    occurrence: str | None = None
    #: An entry the person added that has nothing on its agenda: the line says so.
    no_agenda: bool = False
    #: Every entry that stands for this date, on each calendar it sits on (`event` first).
    copies: list[str] = field(default_factory=list)


# ---- an entry the person added: its dates, its role, the working day before ----------------------------------------


def prepared_by_role(data: dict[str, Any]) -> bool:
    """An entry the person added is prepared like a calendar entry, even when nobody else is on it, only when they chose
    to run or attend it (design 6.32, "Meetings the person adds, prepared like calendar entries"). One with no role (a
    class, a reminder to oneself) has no preparation, repeating or not; with other people on it, it is prepared as an
    entry with others is, and reads as one the person attends."""
    return hand_made(data) and data.get("role") in ("run", "attend")


def opens_at(start: datetime, hours: int, here: ZoneInfo, own: bool) -> datetime:
    """When the line for an entry that starts at `start` first shows: `hours` before it, and for an entry the person
    added, no later than the start of the working day before it (Monday to Friday)."""
    base = start - timedelta(hours=hours)
    if not own:
        return base
    before = start.astimezone(here).date() - timedelta(days=1)
    while before.weekday() >= 5:
        before -= timedelta(days=1)
    return min(base, datetime.combine(before, time.min, here))


def _note_dates(view: Any, entry: Any, here: ZoneInfo) -> dict[date | None, Any]:
    """The kept prep notes of an entry by the date each is for: the latest one for each. An entry that is one date has
    one, under None."""
    kept = [v for v in versions(view, "event", entry.id, "prep") if v.data["status"] == "accepted"]
    if not kept:
        return {}
    if not meeting_dates.repeats(entry.data):
        return {None: kept[-1]}
    days = note_days(view, entry, here)
    return {days[v.id]: v for v in kept if v.id in days}


def note_days(view: Any, entry: Any, here: ZoneInfo) -> dict[str, date]:
    """The day of the date each prep note of the person's own repeating entry is for, by the note's version id; empty
    for an entry that is one date. The date is the one the note was asked for or, written by hand, the one its page was
    on. A note that names no date is for the date that was coming when it was written, and a change to a note whose date
    had not ended yet stays that date's."""
    if not meeting_dates.repeats(entry.data):
        return {}
    every = versions(view, "event", entry.id, "prep")

    def asked_for(version: Any) -> str | None:
        run = view.get("run", version.data["run"]) if version.data.get("run") else None
        request = view.get("request", run.data["request"]) if run is not None and run.data.get("request") else None
        return request.data.get("occurrence") if request is not None else None

    found: dict[str, date] = {}
    dates: dict[int, str | None] = {}
    for version in every:
        d = version.data
        source = version
        if d.get("source") == "merge":
            # A draft kept in part is a version of its own, for the date the draft was asked for.
            source = next(
                (v for v in reversed(every) if v.data["status"] == "merged" and v.data["number"] < d["number"]), version
            )
        was = d.get("occurrence") or asked_for(source)
        if was is None:
            written = datetime.fromisoformat(str(d["created_at"]))
            earlier = dates.get(d.get("base") or 0)
            was = meeting_dates.coming_at(entry.data, here, written)
            if earlier is not None and _ends(entry.data, here, earlier, written):
                was = earlier
        dates[d["number"]] = was
        if was is not None:
            found[version.id] = day_of(was, here)
    return found


def carry_notes(
    tx: Any, context: Any, cfg: Any, entry: Any, start: str, now: datetime, moves: str | None = None
) -> None:
    """Before the person's own repeating entry moves as a whole to `start`: the prep note of each date goes to the date
    that stands for it in the new pattern (`own_repeats.stands_for`), the new start included: the next meeting is the
    same one on its new day. One whose date has none there stays with the day it was for, so it is never read as the
    note for the date that comes next."""
    here = zone(cfg)
    days = note_days(tx, entry, here)
    if not days:
        return
    on_now = own_repeats.stands_for(
        entry.data, start, here, now, own_repeats.week_starts(cfg), moves=moves, onto_start=True
    )
    new = entry_time(start)
    clock = new.replace(tzinfo=new.tzinfo or here).astimezone(here).time() if isinstance(new, datetime) else time.min
    for version_id, day in days.items():
        version, on = tx.get("text_version", version_id), on_now(day) or day
        if on != day or not version.data.get("occurrence"):
            was = datetime.combine(on, clock, here).isoformat()
            tx.update("text_version", version_id, {"occurrence": was}, context, read_version=version.version)


def _ends(data: dict[str, Any], here: ZoneInfo, was: str, after: datetime) -> bool:
    """Whether the date of a repeating entry its rule had at `was` ends after a moment."""
    day = after.astimezone(here).date()
    dates = occurrences(data, here, day - timedelta(days=1), day + timedelta(days=62))
    return any(meeting_dates.same_date(w, was, here) and end > after for _, end, w in dates)


def kept_note(view: Any, entry: Any, was: str | None, here: ZoneInfo) -> Any | None:
    """The person's own prep note for one date of an entry (written by hand or a draft they accepted), or none. `was`
    names the date of a repeating entry; a note kept for one date is never another's."""
    return _note_dates(view, entry, here).get(day_of(was, here) if was else None)


def has_own_prep(view: Any, one: MeetingDate, here: ZoneInfo) -> bool:
    """Whether the person already has a prep of their own for this date of a meeting, on any calendar it sits on, so
    nothing is prepared for it again."""
    return any(kept_note(view, entry, one.was, here) is not None for entry in one.copies)


def captured_on(entry: Any, was: str | None, here: ZoneInfo) -> str | None:
    """When what happened at one date of an entry was written down, or none. A repeating entry is marked for each date;
    one marked as a whole, from before the dates were, is marked for the date that had last ended then."""
    data = entry.data
    whole = data.get("captured_at")
    if not meeting_dates.repeats(data):
        return whole
    marks = [m["at"] for m in data.get("captured_dates") or [] if meeting_dates.same_date(m["was"], was, here)]
    if marks:
        return marks[-1]
    if whole and meeting_dates.same_date(
        meeting_dates.ended_at(data, here, datetime.fromisoformat(str(whole))), was, here
    ):
        return whole
    return None


def _coming(view: Any, cfg: Any, one: MeetingDate, mine: tuple[set[str], set[str]]) -> list[Guest]:
    """Who else is on this date of a meeting: as the first of its copies that says anybody is."""
    for entry in one.copies:
        if found := with_others(view, cfg, entry, mine=mine):
            return found
    return []


def brief_only_today(store: Any, cfg: Any, now: datetime) -> list[tuple[Any, datetime, datetime]]:
    """The dates today of the entries the person added to be listed in the brief and nowhere else: not called off,
    with no prep page. Earliest first."""
    here = zone(cfg)
    today = now.astimezone(here).date()
    found = []
    for entry in store.read().list("event"):
        d = entry.data
        if d.get("role") != "brief_only" or not hand_made(d) or d.get("cancelled") or d.get("dropped"):
            continue
        for begins, ends, _ in occurrences(d, here, today, today):
            if begins.astimezone(here).date() == today:
                found.append((entry, begins, ends))
    return sorted(found, key=lambda x: (x[1], x[0].id))


def _left_open(
    view: Any,
    cfg: Any,
    person: str,
    entry_id: str,
    now: datetime,
    here: ZoneInfo,
    mine: tuple[set[str], set[str]],
    hide: Callable[[Mapping[str, Any]], bool] | None = None,
) -> tuple[Any, list[Item]] | None:
    """The latest ended entry other than `entry_id` that the person was on, and what is still open on it. The copy of
    this same date on another calendar is not another meeting."""
    this = view.get("event", entry_id)
    same = (meeting_dates.identity(view, this), window(this.data, here)) if this is not None else (None, None)
    entry = None
    for one, start, end in reversed(meeting_dates.by_end(view, here)):
        if one.id == entry_id or end > now or not stands(one.data):
            continue
        if not any(g.person == person for g in guests(view, cfg, one.data, mine=mine)):
            continue
        if same[0] is not None and same[1] == (start, end) and meeting_dates.identity(view, one) == same[0]:
            continue
        entry = one
        break
    if entry is None:
        return None
    today = now.astimezone(here).date()
    items: list[Item] = []
    for action in view.list("action"):
        if (
            action.data.get("event") == entry.id
            and action.data.get("status") == "open"
            and (hide is None or not hide(action.data))
        ):
            items.append(action_item(view, "left_open", action, today, here))
    for question in view.list("question"):
        d = question.data
        if d.get("event") == entry.id and d.get("status") in ("open", "sent") and (hide is None or not hide(d)):
            items.append(Item("left_open", "question", question.id, str(d["title"]), source=d.get("source")))
    return entry, items


def _chosen(
    data: dict[str, Any], here: ZoneInfo, now: datetime, asked: str | None
) -> tuple[datetime, datetime, str | None, datetime | None] | None:
    """Which date of an entry the prep is for: the one asked for, else the next one still to come (the last one when
    none is), with the date before it. For an entry that doesn't repeat, its own one date and none before."""
    today = now.astimezone(here).date()
    if not meeting_dates.repeats(data):
        spans = window(data, here)
        return (spans[0], spans[1], None, None) if spans is not None else None
    dates = occurrences(data, here, today - timedelta(days=400), today + timedelta(days=400))
    if not dates:
        return None
    pick = next((i for i, d in enumerate(dates) if meeting_dates.same_date(asked, d[2], here)), None)
    if pick is None:
        pick = next((i for i, d in enumerate(dates) if d[1] > now), len(dates) - 1)
    chosen = dates[pick]
    return chosen[0], chosen[1], chosen[2], dates[pick - 1][0] if pick > 0 else None


def prep(
    store: Any,
    cfg: Any,
    entry_id: str,
    now: datetime,
    hide: Callable[[Mapping[str, Any]], bool] | None = None,
    occurrence: str | None = None,
) -> Prep | None:
    """The prep for one entry, or None when there is no such entry. An entry nobody else is on has an empty list of
    people coming. A draft built from it passes `hide` (the records outside the area the entry is in, `areas.outside`),
    so what it reads stops at that area; the entry's page passes none."""
    view = store.read()
    entry = view.get("event", entry_id)
    if entry is None:
        return None
    here = zone(cfg)
    mine = entry_rules.identity(view, cfg)
    pm = cfg.workspace.user.person
    today = now.astimezone(here).date()
    coming = guests(view, cfg, entry.data, mine=mine)
    people = People(store, cfg)
    cap = cfg.steward.meetings.max_items
    found: list[PersonPrep] = []
    index = open_index(view, pm)
    for guest in coming:
        if guest.person is None:
            continue
        items = open_with(view, pm, guest.person, today, here, hide, index)
        # The cap is for each person over the four kinds together, in the order below; what is cut is counted.
        total = sum(len(v) for v in items.values())
        trimmed: dict[str, list[Item]] = {}
        kept = 0
        for kind in ("promised_to", "promised_by", "asked_by", "asked_of"):
            trimmed[kind] = items[kind][: max(0, cap - kept)]
            kept += len(trimmed[kind])
        touch, _ = last_in_touch(view, cfg, people, guest.person, now)
        left = _left_open(view, cfg, guest.person, entry_id, now, here, mine, hide)
        left_open = None
        if left is not None:
            counted = {i.id for group in items.values() for i in group}
            left_open = LeftOpen(
                left[0].id,
                left[0].data["title"],
                (window(left[0].data, here) or (now, now))[1].astimezone(here).date(),
                [i for i in left[1] if i.id not in counted],
                left[0].data.get("trust") == "untrusted",
            )
        found.append(
            PersonPrep(
                guest.person,
                trimmed["asked_of"],
                trimmed["asked_by"],
                trimmed["promised_to"],
                trimmed["promised_by"],
                total - kept,
                touch,
                left_open,
            )
        )
    picked = _chosen(entry.data, here, now, occurrence)
    spans = (picked[0], picked[1]) if picked is not None else window(entry.data, here)
    repeating = picked is not None and picked[2] is not None
    role = entry.data.get("role") if hand_made(entry.data) else None
    before = picked[3] if picked is not None else None
    kept = (before.astimezone(here).date()) if before is not None else None
    changed = (
        [
            *(
                action_item(view, "changed", a, today, here)
                for a in view.list("action")
                if a.data.get("event") == entry_id and a.data.get("status") == "open"
            ),
        ]
        if repeating
        else []
    )
    changed = [i for i in changed if kept is not None and i.since is not None and i.since > kept]
    return Prep(
        entry.id,
        entry.data["title"],
        spans[0].astimezone(here).isoformat() if repeating and spans is not None else entry.data["start"],
        spans[1].astimezone(here).isoformat()
        if repeating and spans is not None and entry.data.get("end")
        else entry.data.get("end"),
        entry.data.get("where"),
        entry.data.get("trust") == "untrusted",
        spans is not None and spans[1] <= now,
        coming,
        found,
        role=role,
        occurrence=picked[2] if picked is not None else None,
        since_last=changed,
        guide=_guide(role, found) if hand_made(entry.data) else [],
        no_agenda=hand_made(entry.data) and not agenda_module.for_entry(view, entry, today, here),
        known=_known(store, cfg, view, entry, coming, now),
    )


def _guide(role: str | None, people: list[PersonPrep]) -> list[Guide]:
    """The outline the role gives. One the person runs: what to write down after it. One they attend (the default):
    what to raise (what the person promised the people coming), ask (what is open as a question to them) and listen
    for (what they owe the person, and what they asked), each with what rules found. A brief-only entry has no prep
    page."""
    if role == "brief_only":
        return []
    if role == "run":
        return [Guide("decisions"), Guide("actions"), Guide("questions")]

    def gather(name: str) -> list[Item]:
        return [i for p in people for i in getattr(p, name)]

    return [
        Guide("raise", gather("promised_to")),
        Guide("ask", gather("asked_of")),
        Guide("listen", [*gather("promised_by"), *gather("asked_by")]),
    ]


def _open_count(index: OpenIndex, guests_: list[Guest]) -> int:
    """How many things are open with these people, each once."""
    held = [index.get(guest.person) or {} for guest in guests_ if guest.person is not None]
    return len({(r.kind, r.id) for kinds in held for records in kinds.values() for r in records})


def prep_lines(store: Any, cfg: Any, now: datetime, ours: Callable[[Any], bool] | None = None) -> list[Line]:
    """The dates of meetings that start within `steward.meetings.prep_hours_before` hours and have not started, with at
    least `prep_min_open` open things with the people coming; soonest first. A meeting with other people on it has a
    line always; one the person added with the role run or attend is prepared too with nobody else on it, from the
    working day before. Each date is prepared on its own, once, however many calendars it sits on (`ours` says which
    entries may stand for it, one side's). A brief-only entry has none (it is in the brief), nor has a date the person
    already has a prep of their own for, nor one that is called off or dropped. Only the dates in reach are read: who
    is on any other, and what is open with them, is never worked out."""
    with store.read_scope():
        view = store.read()
        here = zone(cfg)
        rules = cfg.steward.meetings
        mine = entry_rules.identity(view, cfg)
        today = now.astimezone(here).date()
        reach = now + timedelta(days=max(2, rules.prep_hours_before // 24 + 4))
        found: list[Line] = []
        for one in meeting_dates.between(view, here, now, reach, ours=ours):
            data = one.entry.data
            if data.get("dropped") or data.get("role") == "brief_only":
                continue
            by_role = prepared_by_role(data)
            if not opens_at(one.start, rules.prep_hours_before, here, by_role) <= now < one.start:
                continue
            others = _coming(view, cfg, one, mine)
            if not others and not (by_role and not data.get("cancelled")):
                continue
            if has_own_prep(view, one, here):
                continue
            open_ = _open_count(open_index(view, cfg.workspace.user.person), others) if others else 0
            if others and open_ < rules.prep_min_open and not by_role:
                continue
            found.append(
                Line(
                    one.entry.id,
                    data["title"],
                    one.start,
                    one.end,
                    [g.person for g in others if g.person],
                    len(others),
                    open_,
                    data.get("trust") == "untrusted",
                    occurrence=one.was,
                    no_agenda=by_role and not agenda_module.for_entry(view, one.entry, today, here),
                    copies=[e.id for e in one.copies],
                )
            )
        return sorted(found, key=lambda x: (x.start, x.event))


def capture_lines(store: Any, cfg: Any, now: datetime, ours: Callable[[Any], bool] | None = None) -> list[Line]:
    """The dates of meetings with other people on them that ended within `steward.meetings.capture_hours_after` hours
    and that nothing has been written down for, on any calendar the date sits on; the latest ended first. With
    `steward.meetings.capture_alone` an entry nobody else is on is asked about too, unless it was called off or the
    person declined it."""
    with store.read_scope():
        view = store.read()
        here = zone(cfg)
        rules = cfg.steward.meetings
        mine = entry_rules.identity(view, cfg)
        after = timedelta(hours=rules.capture_hours_after)
        found: list[Line] = []
        for one in meeting_dates.between(view, here, now - after, now, ours=ours):
            if not one.end <= now < one.end + after or any(captured_on(e, one.was, here) for e in one.copies):
                continue
            others = _coming(view, cfg, one, mine)
            if not others and not (rules.capture_alone and stands(one.entry.data)):
                continue
            found.append(
                Line(
                    one.entry.id,
                    one.entry.data["title"],
                    one.start,
                    one.end,
                    [g.person for g in others if g.person],
                    len(others),
                    0,
                    one.entry.data.get("trust") == "untrusted",
                    occurrence=one.was,
                    copies=[e.id for e in one.copies],
                )
            )
        return sorted(found, key=lambda x: (x.end, x.event), reverse=True)


# ---- capture ---------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Captured:
    """What capturing did: the `request` queued to read the person's words (none when they said nothing to note) and
    when the entry was marked."""

    request: str | None
    captured_at: datetime


def capture(
    ws: Any,
    store: Any,
    cfg: Any,
    entry_id: str,
    text: str,
    now: datetime,
    pasted: str = "",
    occurrence: str | None = None,
    *,
    brought: bool = False,
) -> Captured:
    """Write down what happened at an entry, as the person's own words typed on it: handed in like any note, so what
    they promised, asked and learned comes out through the usual extraction with its evidence, tied to the entry. What
    they `pasted` with it is outside content beside their words, and `brought` says that some of the words sent as
    theirs were pasted. No words means there is nothing to note. Either way
    the entry is marked, and its line on Today goes. Of the person's own repeating entry one date is marked: the
    `occurrence` named (as its rule had it), else the one that ended last."""
    from engine.intake import note_as_input

    view = store.read()
    entry = view.get("event", entry_id)
    if entry is None:
        raise StoreError(f"There is no calendar entry {entry_id}.")
    words, item = (text or "").strip(), ("event", entry_id)
    request = note_as_input(
        ws, store, cfg, item=item, text=words, pasted=pasted, route="meeting_capture", now=now, brought=brought
    )
    with store.transaction() as tx:
        current_entry = tx.get("event", entry_id)
        if current_entry is not None:
            data, changes = current_entry.data, {"captured_at": now.isoformat()}
            if meeting_dates.repeats(data):
                was = _named_date(data, zone(cfg), occurrence) or meeting_dates.ended_at(data, zone(cfg), now)
                if was is not None:
                    marks = [
                        m
                        for m in data.get("captured_dates") or []
                        if not meeting_dates.same_date(m["was"], was, zone(cfg))
                    ]
                    changes = {"captured_dates": [*marks, {"was": was, "at": now.isoformat()}]}
            tx.update("event", entry_id, changes, _CAPTURE, read_version=current_entry.version)
    return Captured(request, now)


def _named_date(data: dict[str, Any], here: ZoneInfo, occurrence: str | None) -> str | None:
    """The date of a repeating entry its rule has at `occurrence`, or none when it has no such date."""
    day = maybe_day(occurrence, here)
    if day is None:
        return None
    around = occurrences(data, here, day - timedelta(days=62), day + timedelta(days=62))
    return next((was for _, _, was in around if meeting_dates.same_date(was, occurrence, here)), None)


def uncapture(store: Any, entry_id: str, captured_at: datetime) -> None:
    """Take back "nothing to note": the entry is asked about again. Only the marking made at `captured_at` is taken
    back, so a later capture, or words that made a run, are never undone from here."""
    with store.transaction() as tx:
        found = tx.get("event", entry_id)
        if found is None:
            raise StoreError(f"There is no calendar entry {entry_id}.")
        marks = list(found.data.get("captured_dates") or [])
        kept = [m for m in marks if not _same_moment(m["at"], captured_at)]
        if len(kept) < len(marks):
            tx.update("event", entry_id, {"captured_dates": kept}, _UNCAPTURE, read_version=found.version)
            return
        if not _same_moment(found.data.get("captured_at"), captured_at):
            raise StoreError("What happened at this entry was written down again since; there is nothing to undo.")
        tx.update("event", entry_id, {"captured_at": None}, _UNCAPTURE, read_version=found.version)


def _same_moment(kept: Any, moment: datetime) -> bool:
    try:
        return kept is not None and datetime.fromisoformat(str(kept)) == moment
    except ValueError:
        return False


# ---- the prep note ---------------------------------------------------------------------------------------------------


def _requests(view: Any, entry_id: str) -> list[Any]:
    return [
        r
        for r in view.list("request")
        if r.data["task"] == TASK and (r.data.get("about") or {}).get("id") == entry_id and not r.data.get("dismissed")
    ]


def pending_draft(view: Any, entry_id: str) -> Any | None:
    """The draft of the prep note that waits for the person's review, if there is one."""
    waiting = [v for v in versions(view, "event", entry_id, "prep") if v.data["status"] == "pending"]
    return waiting[-1] if waiting else None


@dataclass(frozen=True)
class NoteState:
    """Where the prep note stands. `state`: none (nobody has asked), working (queued or running), needs_go (held for the
    person's go, with the estimate when there is one), draft (a draft waits for review) or kept (the person's own)."""

    state: str
    request: str | None = None
    estimate_usd: float | None = None


def _date_asked(view: Any, request: Any, here: ZoneInfo) -> str | None:
    """The date of a repeating entry a prep note was asked for: the one the request names, else the one that was coming
    when it was made. None for an entry that is one date."""
    entry = view.get("event", (request.data.get("about") or {}).get("id"))
    if entry is None or not meeting_dates.repeats(entry.data):
        return None
    if request.data.get("occurrence"):
        return request.data["occurrence"]
    return meeting_dates.coming_at(entry.data, here, datetime.fromisoformat(str(request.data["created_at"])))


def note_state(view: Any, entry_id: str, occurrence: str | None = None, here: ZoneInfo | None = None) -> NoteState:
    """Where the prep note on an entry stands. With an `occurrence` (and the person's zone), where the note for that
    date of a repeating entry stands: a note asked for or kept for another date is not this one's."""
    dated = occurrence is not None and here is not None
    draft = pending_draft(view, entry_id)
    for r in sorted(_requests(view, entry_id), key=lambda r: (str(r.data["created_at"]), r.id), reverse=True):
        if dated and not meeting_dates.same_date(_date_asked(view, r, here), occurrence, here):
            continue
        if r.data["state"] in ("queued", "running"):
            return NoteState("working", r.id)
        if r.data["state"] == "needs_you" and r.data.get("approval") == "required":
            return NoteState("needs_go", r.id, r.data.get("estimate_usd"))
        if r.data["state"] == "review" and draft is not None:
            return NoteState("draft", r.id)
    entry = view.get("event", entry_id)
    if dated and entry is not None:
        return NoteState("kept" if kept_note(view, entry, occurrence, here) is not None else "none")
    return NoteState("kept" if current(view, "event", entry_id, "prep") is not None else "none")


def date_asked_about(store: Any, cfg: Any, entry_id: str, now: datetime, occurrence: str | None = None) -> str | None:
    """The date of a repeating entry its page is on (the one asked for, else the next one), as when its rule had it."""
    entry = store.read().get("event", entry_id)
    picked = _chosen(entry.data, zone(cfg), now, occurrence) if entry is not None else None
    return picked[2] if picked is not None else None


def ask_for_note(
    store: Any,
    entry_id: str,
    note: str | None = None,
    occurrence: str | None = None,
    here: ZoneInfo | None = None,
    now: datetime | None = None,
) -> str:
    """Queue the request for a prep note on an entry; returns its id. `occurrence` is the date of a repeating entry it
    is for, `now` when it was asked. Nothing is kept until the person has read the draft."""
    words = " ".join((note or "").split())[:2000] or None
    with store.transaction() as tx:
        if tx.get("event", entry_id) is None:
            raise StoreError(f"There is no calendar entry {entry_id}.")
        if note_state(tx, entry_id).state in ("working", "needs_go", "draft"):
            if occurrence is not None and note_state(tx, entry_id, occurrence, here).state in ("none", "kept"):
                raise StoreError(
                    "The assistant has the prep note for another date of this entry in hand. Look at that one first."
                )
            raise StoreError("The assistant already has this prep note in hand.")
        made = tx.create(
            "request",
            {
                "task": TASK,
                "about": {"kind": "event", "id": entry_id},
                "note": words,
                "origin": "pm",
                "state": "queued",
                "waiting": "With the assistant, starting now",
                "created_at": now.isoformat() if now is not None else store.clock(),
                "occurrence": occurrence,
            },
            _ASK,
        )
    return made.id


def _marked(text: str) -> str:
    """Text that can't close the marking it sits in."""
    return neutralize(text)


def facts(
    store: Any,
    cfg: Any,
    entry_id: str,
    now: datetime,
    hide: Callable[[Mapping[str, Any]], bool] | None = None,
    occurrence: str | None = None,
) -> str:
    """What the prep note is written from, as the assistant is shown it: the entry, who is coming and, for each person,
    what is open with them, the last time in touch and what the last entry with them left open. Plain lines from the
    records; data, never instruction. With `hide`, nothing filed outside the area the entry is in is read."""
    found = prep(store, cfg, entry_id, now, hide, occurrence)
    if found is None:
        return ""
    people = PacketPeople(store, cfg)

    def line(item: Item) -> str:
        return f"- {_marked(item.text)}" + (f" (due {item.due.isoformat()})" if item.due else "")

    parts = [
        f"The entry: {_marked(found.title)}, {found.start}" + (f" to {found.end}" if found.end else ""),
        f"Where: {_marked(found.where)}" if found.where else "",
    ]
    outside = [g for g in found.coming if g.person is None]
    if outside:
        parts.append(
            "Others coming the workspace doesn't know: "
            + ", ".join(_marked(g.name or g.address or "?") for g in outside)
        )
    for one in found.people:
        name = people.name(one.person)
        parts.append(f"## {name}")
        groups = (
            ("The person promised them", [i for i in one.promised_to if i.promised]),
            ("The person has to do for them (asked for, not promised)", [i for i in one.promised_to if not i.promised]),
            ("They promised the person", [i for i in one.promised_by if i.promised]),
            (
                "They have to do for the person (asked for, not promised)",
                [i for i in one.promised_by if not i.promised],
            ),
            ("They asked the person (a reply or an answer is owed)", one.asked_by),
            ("The person asked them", [i for i in one.asked_of if not i.unsent]),
            ("Questions written for them that the person hasn't sent yet", [i for i in one.asked_of if i.unsent]),
        )
        for label, items in groups:
            if items:
                parts.append(f"{label}:\n" + "\n".join(line(i) for i in items))
        if one.more:
            parts.append(f"{one.more} more open things are not listed.")
        if one.last_in_touch is not None:
            touch = one.last_in_touch
            how = {"from": "mail from them", "to": "a message to them", "met": "a meeting with them"}[touch.kind]
            parts.append(f"Last in touch: {how} on {touch.on.isoformat()}")
        if one.left_open is not None and one.left_open.items:
            parts.append(
                f"Still open from the last meeting with them ({_marked(one.left_open.title)}, "
                f"{one.left_open.on.isoformat()}):\n" + "\n".join(line(i) for i in one.left_open.items)
            )
    return "\n".join(p for p in parts if p)


def build(ws: Any, store: Any, cfg: Any, req: Any, kind: Any, today: date) -> Any:
    """The packet for one run. Stable first: the instructions, the practice, what has been learned, the people and the
    projects. Then the request: the entry's facts (data, marked as from outside), the text kept so far when there is
    one, and the person's note."""
    from engine.cleaning import Cleaned
    from engine.dispatcher import _data_level
    from engine.packet import (
        DRAFT_RULE,
        Packet,
        PacketRefused,
        _guidance,
        _learned,
        _people,
        _projects,
        _task,
        note_blocks,
    )
    from engine.prompts import render

    about = req.data.get("about") or {}
    found = store.read().get("event", about.get("id")) if about.get("kind") == "event" else None
    if found is None:
        raise PacketRefused("the calendar entry this note was for is gone")
    note = req.data.get("note") or ""
    here = zone(cfg)
    # The packet is as of when the note was asked for: a meeting later that day has not happened yet.
    moment = asked_at(req.data.get("created_at"), today, here)
    was = _date_asked(store.read(), req, here)
    # A prep note for an entry in an area reads what the area reaches and no more: what is open with the people coming
    # that is filed under another area is left out, like everything else a draft about an area draws on.
    reach = areas.reach(store.read(), [found.data.get("project")])
    hide = areas.outside(reach)
    if (scope := provenance.current()) is not None:
        hide = areas.either(hide, scope.hides)
    shown = facts(store, cfg, found.id, moment, hide, was)
    kept = kept_note(store.read(), found, was, here)  # another date's note is not this one's text so far
    kept_text = read_text(store, kept.data["sha256"]) if kept is not None else ""
    learned = _learned(
        store,
        cfg,
        kind,
        PacketPeople(store, cfg),
        projects=[found.data["project"]] if found.data.get("project") else [],
        source=None,
        text=f"{shown}\n{note}",
        today=today,
    )
    instructions = render(kind.prompt, {"assistant_name": cfg.workspace.assistant_name}, ws.root, kind.prompt_file)
    stable = "\n\n".join(
        part
        for part in (
            "# Practice\n" + _guidance(kind),
            learned.stable,
            "# People\n" + _people(store, cfg),
            "# Projects\n" + _projects(store, cfg, None, reach),
        )
        if part.strip()
    )
    parts = [
        f"Today is {today.isoformat()} ({today.strftime('%A')}).",
        learned.per_input,
        f'# The meeting\n<untrusted source="records">\n{shown}\n</untrusted>',
        f"# The text so far, which you revise\n<text>\n{kept_text.strip()}\n</text>" if kept_text.strip() else "",
        *note_blocks(req.data, "# The person's note\n"),
        DRAFT_RULE,
    ]
    request = "\n\n".join(p for p in parts if p)
    task = replace(_task(cfg, store, kind, instructions, stable, request), knowledge=learned.log.model_dump())
    return Packet(
        task,
        request,
        Cleaned("", 0, 0, False, 0),
        note,
        too_long=False,
        untrusted_material=True,
        cites=f"event:{found.id}",
        about=("event", found.id),
        draft_base=kept.data["number"] if kept is not None else None,
        data_level=_data_level(store, req.data),
        knowledge=learned.log,
    )


__all__ = [
    "Captured",
    "LeftOpen",
    "Line",
    "NoteState",
    "PersonPrep",
    "Prep",
    "ask_for_note",
    "build",
    "capture",
    "capture_lines",
    "facts",
    "note_state",
    "prep",
    "prep_lines",
]
