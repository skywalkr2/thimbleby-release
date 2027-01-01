"""The schedule (design 7.7, the schedule screen): a run of days, each with its all-day entries apart and its timed
entries in time order. It reads the same agenda as Today's card (`engine/today.py`), so a booking already on a calendar
is one entry here too, and adds only the part of each entry that falls on each day: when it begins and ends there. Days
are the person's days, in `workspace.user.timezone`. Nothing here reaches a service or calls AI.

`standing` is the one list of what stands on the days: calendar entries, to-dos and promises with a day, projects'
target days and saved days (a renewal, a deadline, a bill). Day, Week and Month (`schedule`) and the Timeline
(`engine.timeline`) all draw from it, so a day holds the same things whichever view is open."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

from engine import dated_facts, day_clashes, promises, same_order, same_payment, suggestions, to_you
from engine.blocked import overdue_day, standing_hold
from engine.config.schema import WEEKDAYS
from engine.connectors import moment
from engine.facts import replaced_ids
from engine.firm_due import firm_due
from engine.sides import projects_of, side_ids, side_of_agenda_item, side_of_item, side_of_project, sides_of_entries
from engine.today import AgendaItem, agenda, event_dates, zone
from engine.views import views_of_agenda_item, views_of_item, views_of_project

#: The most days one request may ask for: six weeks, what a month view needs.
MOST_DAYS = 42

Kind = Literal["event", "own", "delivery", "due", "target", "fact"]
#: Where a to-do with a day stands: on hold is open with its date waiting on something, and to check is open on a day
#: the person hasn't confirmed, which is no deadline.
State = Literal["open", "on_hold", "overdue", "done", "to_check"]


@dataclass
class Place:
    """Another place one payment was read from, beside the entry it stands as: what it is there, the calendar or the
    input it is in, which one it is there and its words there."""

    kind: Kind
    source: str
    id: str
    title: str
    quote: str | None = None


@dataclass
class Entry:
    """One agenda item on one day. `begins` is when it starts if that is on this day (a time on the person's clock);
    `ends` is when it ends if that is on this day. An item that neither begins nor ends on the day, or has no time of
    day, is an all-day entry there."""

    item: AgendaItem
    slot: Literal["all_day", "timed"]
    begins: str | None = None
    ends: str | None = None
    kind: Kind = "event"
    side: str | None = None
    #: Every side the entry is on when its calendar serves more than one and the entry sits on none of them in
    #: particular; empty otherwise. The side filter shows it under each of them and under no other.
    sides: list[str] = field(default_factory=list)
    views: list[str] = field(default_factory=list)
    in_project: bool = False  # filed under a project, not on a side itself or on nothing
    action: str | None = None  # for a due date: the to-do it is the date of
    state: State = "open"  # for a due date: where the to-do stands
    #: For a due date: the owners of a to-do that isn't the person's own, as the record has them; empty for theirs.
    whose: list[dict[str, Any]] = field(default_factory=list)
    day_kind: str | None = None  # for a saved day: what kind of day it is (`dated_facts.KINDS`, `PROJECT_DAYS`)
    quote: str | None = None  # for a saved day: the words it was read from, in the input `item.source` names
    #: For a payment told in more places than this one (`engine.same_payment`): the others.
    also: list[Place] = field(default_factory=list)


@dataclass
class Standing:
    """One thing that stands on some of the days asked for, once however many days it covers. `id` is the id of the
    record it is: the calendar entry's (or the connected event's), the to-do's, the project's for its target day, the
    fact's. `due` is the day a to-do was given, which a to-do past due no longer stands on: it stands at today."""

    kind: Literal["entry", "todo", "promise", "target", "fact"]
    id: str
    title: str
    days: list[date]
    item: AgendaItem
    record: Any = None  # the record it is filed by; None for a connected event the app keeps no entry for
    state: State = "open"
    owners: list[dict[str, Any]] = field(default_factory=list)
    due: date | None = None
    day_kind: str | None = None
    quote: str | None = None
    side: str | None = None
    sides: list[str] = field(default_factory=list)
    views: list[str] = field(default_factory=list)
    in_project: bool = False
    #: The same payment in other places (`_one_payment_each`): it stands once, as this one, and names them.
    joined: list[Standing] = field(default_factory=list)


@dataclass
class Day:
    date: date
    all_day: list[Entry] = field(default_factory=list)
    timed: list[Entry] = field(default_factory=list)


def _kind(item: AgendaItem) -> Kind:
    if item.delivery is not None:
        return "delivery"
    return "own" if item.own else "event"


def _on_a_day(record_id: str, title: str, day: date, days: list[date], source: str = "") -> AgendaItem:
    """An agenda item for a thing that is no calendar entry: all day, on `days`, its start the day it was given."""
    return AgendaItem(record_id, source, title, day.isoformat(), None, True, None, None, False, days=days)


def _entries(store: Any, cfg: Any, now: datetime, first: date, last: date, view: Any) -> list[Standing]:
    found = []
    for item in agenda(store, cfg, now, through=last, start=first):
        if not item.days:
            continue
        kept = item.snapshot if item.own else item.entry
        found.append(
            Standing(
                "entry",
                item.snapshot,
                item.title,
                item.days,
                item,
                record=view.get("event", kept) if kept else None,
                side=side_of_agenda_item(view, cfg, item),
                sides=sides_of_entries(view, cfg, [item]),
                views=views_of_agenda_item(view, item),
            )
        )
    return found


def _to_dos(cfg: Any, now: datetime, first: date, last: date, view: Any) -> list[Standing]:
    """The to-dos and promises with a day, whoever owns them: an open or finished one on its day, and everything past
    due as one stack at today, whenever it was due. One whose date is still to be checked is not a deadline yet: it
    stands on its day, past or not, and says that the day is to be checked."""
    here = zone(cfg)
    today = now.astimezone(here).date()
    me = cfg.workspace.user.person
    found = []
    for a in view.shared_having("action", ("due",)):
        data = a.data
        if data.get("status") not in ("open", "done") or not data.get("due"):
            continue
        done = data["status"] == "done"
        due = date.fromisoformat(str(data["due"]))
        if due > last:
            continue
        state: State = "done" if done else "open"
        if not done and firm_due(data) is None:
            state = "to_check"
        elif overdue_day(view, data, today, here=here, pm=me):
            state = "overdue"
        elif not done and data.get("on_hold") and standing_hold(view, data, here=here, pm=me, today=today):
            state = "on_hold"
        day = today if state == "overdue" else due
        if not first <= day <= last:
            continue
        found.append(
            Standing(
                "promise" if data.get("promised_to") and promises.promised(data) else "todo",
                a.id,
                data["text"],
                [day],
                _on_a_day(a.id, data["text"], due, [day]),
                record=a,
                state=state,
                owners=list(data.get("owners") or []),
                due=due,
                side=side_of_item(view, cfg, a),
                views=views_of_item(view, a),
            )
        )
    return found


def _target_days(cfg: Any, first: date, last: date, view: Any) -> list[Standing]:
    """The target days of the projects (not areas)."""
    found = []
    for p in view.list("project"):
        target = p.data.get("target")
        if not target or p.data.get("area"):
            continue
        day = date.fromisoformat(str(target))
        if first <= day <= last:
            name = str(p.data.get("name") or "")
            found.append(
                Standing(
                    "target",
                    p.id,
                    name,
                    [day],
                    _on_a_day(p.id, name, day, [day]),
                    record=p,
                    owners=[{"person": p.data["owner"]}] if p.data.get("owner") else [],
                    side=side_of_project(view, cfg, p.id),
                    views=views_of_project(view, p.id),
                )
            )
    return found


def _saved_days(cfg: Any, first: date, last: date, view: Any, to_dos: list[Standing]) -> list[Standing]:
    """The dated facts no newer one replaced, one for each thing (`dated_facts.one_each`), in its fuller words. What one
    of the `to_dos` already says of the day is left out: one names the other, or the to-do stands in the same views and
    was made from the same message in words of the fact's own. Another thing of that message keeps its day."""
    facts = [
        f
        for f in view.shared_having("fact", ("on",))
        if f.data.get("on") and first <= date.fromisoformat(str(f.data["on"])) <= last
    ]
    if not facts:
        return []
    replaced = replaced_ids(view.shared_having("fact", ("supersedes",)))
    beside = [t for t in to_dos if t.state != "overdue"]  # one past due stands at today, not beside the day it was due
    messages = defaultdict(list)
    for t in beside:
        if t.record.data.get("source"):
            messages[t.record.data["source"], t.due].append(t)
    due = {t.id: t.due for t in beside}
    used = {(f, t.due) for t in beside for f in t.record.data.get("reply_from") or []}
    said = to_you.speaker(view, cfg)

    def told_by_a_to_do(fact: Any) -> bool:
        day = date.fromisoformat(str(fact.data["on"]))
        about = fact.data.get("about")
        if (fact.id, day) in used or (about in due and due[about] == day):
            return True
        same = messages.get((fact.data.get("source"), day))
        if not same:
            return False
        side, words = side_of_item(view, cfg, fact), same_order.says(fact.data["text"], cfg)[0]
        for t in same:
            theirs = same_order.says(t.record.data["text"], cfg)[0]
            # A day on no side stands in every side's view, and so does a to-do on none.
            if (side is None or t.side in (side, None)) and 2 * len(words & theirs) >= min(len(words), len(theirs)):
                return True
        return False

    found = []
    for group in dated_facts.one_each(view, cfg, [f for f in facts if f.id not in replaced]):
        if any(told_by_a_to_do(f) for f in group):
            continue
        fact = max(group, key=lambda f: len(f.data["text"]))
        day = date.fromisoformat(str(fact.data["on"]))
        text = said(fact.data["text"])
        found.append(
            Standing(
                "fact",
                fact.id,
                text,
                [day],
                _on_a_day(fact.id, text, day, [day], fact.data.get("source") or ""),
                record=fact,
                # A day the other side set for its own part is no deadline of the person's.
                day_kind=None
                if fact.data.get("on_kind") == "deadline" and dated_facts.asks(group) == dated_facts.NOTHING
                else fact.data.get("on_kind"),
                quote=(fact.data.get("evidence") or {}).get("quote"),
                side=side_of_item(view, cfg, fact),
                views=views_of_item(view, fact),
            )
        )
    return found


#: The order of a day's to-dos: what is late first, what is finished last.
_TO_DO_ORDER: tuple[State, ...] = ("overdue", "open", "to_check", "on_hold", "done")


def _to_do_order(cfg: Any, thing: Standing) -> tuple[Any, ...]:
    """Where a to-do goes among a day's: the person's own first, then other people's, and what is finished last."""
    return (
        thing.state == "done",
        bool(_others(cfg, thing)),
        _TO_DO_ORDER.index(thing.state),
        thing.due,
        thing.title.casefold(),
        thing.id,
    )


def _others(cfg: Any, thing: Standing) -> list[dict[str, Any]]:
    """Who owns a to-do that isn't the person's own; empty for theirs, and for one nobody owns."""
    me = cfg.workspace.user.person
    return [] if any(o.get("person") == me for o in thing.owners) else thing.owners


def _one_payment_each(
    view: Any, cfg: Any, entries: list[Standing], saved: list[Standing]
) -> tuple[list[Standing], list[Standing]]:
    """The calendar entries and the saved days with each payment once: one that two calendars hold, or a calendar and a
    saved day, stands as the calendar's entry (one with a time before one without) and names the other places. What is
    on another side is never the same one, so no side's words are read under another. Two
    entries of one calendar are two, as are two saved days (`dated_facts.one_each` has joined those it is sure of), a
    parcel, and anything called off or on several days. Nothing in the store changes."""
    by_day = defaultdict(list)
    for thing in [*entries, *saved]:
        if same_payment.may_be_one(thing.item):
            by_day[thing.days[0]].append(thing)
    gone: set[int] = set()
    for things in by_day.values():
        things.sort(key=lambda s: (s.kind == "fact", same_payment.first_told(s.item)))
        for first, *others in same_payment.one_each(
            cfg,
            things,
            lambda s: ("fact" if s.kind == "fact" else same_payment.where(s.item), s.title),
            lambda s: same_payment.on_sides(
                view,
                cfg,
                "fact" if s.kind == "fact" else "event",
                s.record.id if s.record is not None else None,
                [s.side] if s.side else s.sides,
            ),
        ):
            first.joined = others
            gone.update(id(s) for s in others)
            _filtered_as_all(first)
    return [s for s in entries if id(s) not in gone], [s for s in saved if id(s) not in gone]


def _filtered_as_all(thing: Standing) -> None:
    """A payment told in several places is on the sides and in every view those places name; a place on no side adds
    none."""
    together = [thing, *thing.joined]
    named = list(dict.fromkeys(s for t in together for s in [t.side, *t.sides] if s is not None))
    if thing.joined and named:
        thing.side = thing.side or named[0]
        thing.sides = named if len(named) > 1 else []
        thing.views = list(dict.fromkeys(v for t in together for v in t.views))


def _places(thing: Standing) -> list[Place]:
    found = []
    for t in thing.joined:
        kind: Kind = "fact" if t.kind == "fact" else _kind(t.item)
        found.append(Place(kind, t.item.source or "", t.id, t.title, t.quote))
        found += [Place(kind, other, t.id, t.title) for other in t.item.also_in]
    return found


def standing(store: Any, cfg: Any, now: datetime, first: date, last: date) -> list[Standing]:
    """Everything that stands on the days from `first` through `last`, each thing once: the calendar entries in the
    agenda's order, then the target days, the saved days and the to-dos. A payment told in two places is one thing
    (`_one_payment_each`). Only a calendar entry takes time: the rest
    never clash and are never counted as meetings, and what reads the calendar alone reads the agenda, not this."""
    view = store.read()
    to_dos = _to_dos(cfg, now, first, last, view)
    entries, saved = _one_payment_each(
        view, cfg, _entries(store, cfg, now, first, last, view), _saved_days(cfg, first, last, view, to_dos)
    )
    found = [
        *entries,
        *sorted(_target_days(cfg, first, last, view), key=lambda s: (s.days[0], s.title.casefold(), s.id)),
        *sorted(saved, key=lambda s: (s.days[0], s.title.casefold(), s.id)),
        *sorted(to_dos, key=lambda s: _to_do_order(cfg, s)),
    ]
    sides = set(side_ids(view, cfg))
    for thing in found:
        records = [t.record for t in [thing, *thing.joined] if t.record is not None]
        named = [thing.id] if thing.kind == "target" else [p for r in records for p in projects_of(r.data)]
        thing.in_project = any(p not in sides and view.get("project", p) is not None for p in named)
    return found


def _local(value: str, here: ZoneInfo) -> datetime | None:
    try:
        found = moment(value)
    except (TypeError, ValueError):
        return None
    return found.astimezone(here) if isinstance(found, datetime) else None


def _entry(item: AgendaItem, day: date, here: ZoneInfo) -> Entry:
    if item.all_day:
        return Entry(item, "all_day")
    start = _local(item.start, here)
    if start is None:
        return Entry(item, "all_day")
    end = _local(item.end, here) if item.end else None
    day_start = datetime.combine(day, time.min, here)
    day_end = day_start + timedelta(days=1)
    begins = start if start >= day_start else None
    ends = end if end is not None and end > start and end <= day_end else None
    if begins is None and ends is None:
        return Entry(item, "all_day")
    return Entry(item, "timed", begins.isoformat() if begins else None, ends.isoformat() if ends else None)


def entry_on(cfg: Any, thing: Standing, day: date) -> Entry:
    """One thing as it falls on a day: the part of it on that day, its kind, and the side and views it is filtered by.
    Every view draws this, so a thing says the same of itself in each."""
    entry = _entry(thing.item, day, zone(cfg))
    entry.side, entry.sides, entry.views = thing.side, thing.sides, thing.views
    entry.in_project = thing.in_project
    if thing.kind == "entry":
        entry.kind, entry.also = _kind(thing.item), _places(thing)
    elif thing.kind in ("target", "fact"):
        entry.kind = "target" if thing.kind == "target" else "fact"
        entry.day_kind, entry.quote = thing.day_kind, thing.quote
    else:
        entry.kind, entry.action, entry.state = "due", thing.id, thing.state
        entry.whose = _others(cfg, thing)
    return entry


def _at(entry: Entry, day: date, here: ZoneInfo) -> datetime:
    """Where a timed entry sorts: its start, or the start of the day for one that came in from the day before."""
    return datetime.fromisoformat(entry.begins) if entry.begins else datetime.combine(day, time.min, here)


def schedule(store: Any, cfg: Any, now: datetime, start: date | None = None, days: int | None = None) -> list[Day]:
    """The days from `start` (today when none) for `days` days (`ui.today.schedule_days` when none), in order. Timed
    entries sort by when they begin on the day, the connected calendars' and the app's own together; an entry that goes
    on over several days is on each of them."""
    here = zone(cfg)
    first = start or now.astimezone(here).date()
    count = max(1, min(MOST_DAYS, days if days is not None else cfg.ui.today.schedule_days))
    out = [Day(first + timedelta(days=n)) for n in range(count)]
    for thing in standing(store, cfg, now, first, out[-1].date):
        for on in thing.days:
            day, entry = out[(on - first).days], entry_on(cfg, thing, on)
            (day.all_day if entry.slot == "all_day" else day.timed).append(entry)
    for day in out:
        # Connected calendars' all-day entries come before the app's own; the target days, saved days and to-dos follow
        # in the order `standing` gives.
        day.all_day.sort(key=lambda e: (e.kind in ("target", "fact", "due"), e.item.own))
        day.timed.sort(key=lambda e: (_at(e, day.date, here), e.item.title.casefold()))
    return out


def clashes(
    store: Any, cfg: Any, now: datetime, start: date | None = None, days: int | None = None
) -> list[day_clashes.Found]:
    """The clashes among the entries of the days `schedule` gives for the same `start` and `days`, by the rules Today's
    clash lines follow (`engine.day_clashes`): overlaps and too little travel time between places, never an all-day
    entry, one called off or declined, or one the person hasn't accepted, and never a clash the person said is fine."""
    here = zone(cfg)
    first = start or now.astimezone(here).date()
    count = max(1, min(MOST_DAYS, days if days is not None else cfg.ui.today.schedule_days))
    return clashes_between(store, cfg, now, first, first + timedelta(days=count - 1))


def clashes_between(store: Any, cfg: Any, now: datetime, first: date, last: date) -> list[day_clashes.Found]:
    """The clashes of every day from `first` through `last`, by the same rules, with no limit on how many days (the
    timeline's ranges run past the schedule's longest read)."""
    found = day_clashes.in_range(store, cfg, now, first, last)
    fine = suggestions.fine_clashes(store.read())
    return [f for f in found if f.key not in fine]


def clashes_and_left_out(
    store: Any, cfg: Any, now: datetime, start: date | None = None, days: int | None = None
) -> tuple[list[day_clashes.Found], list[day_clashes.LeftOut]]:
    """The clashes `clashes` gives, and the pairs of entries on the same days that are on at the same time but make no
    clash, each with why (`engine.day_clashes.LeftOut`), so a screen that draws two entries over one another can say
    why they are not a clash. A clash the person said is fine is one of those pairs, named `fine`."""
    here = zone(cfg)
    first = start or now.astimezone(here).date()
    count = max(1, min(MOST_DAYS, days if days is not None else cfg.ui.today.schedule_days))
    found, left = day_clashes.in_range_with_left_out(store, cfg, now, first, first + timedelta(days=count - 1))
    fine = suggestions.fine_clashes(store.read())
    left += [
        day_clashes.LeftOut(f.first, f.second, f.day, "fine") for f in found if f.key in fine and f.state == "overlap"
    ]
    left.sort(key=lambda p: (p.first.start, p.second.start, p.first.item.snapshot, p.second.item.snapshot))
    return [f for f in found if f.key not in fine], left


def work_days(cfg: Any) -> list[int]:
    """The days of the working week, Monday as 0, from the configured first day through the last (a week that runs past
    Sunday wraps round to Monday)."""
    rules = cfg.steward.reminders
    first, last = WEEKDAYS.index(rules.working_first_day), WEEKDAYS.index(rules.working_last_day)
    return [d % 7 for d in range(first, last + 1 + (7 if last < first else 0))]


def on_its_way(store: Any, cfg: Any, now: datetime) -> list[Entry]:
    """The deliveries with no date yet: on no day, so the schedule lists them apart."""
    view = store.read()
    return [
        Entry(
            item,
            "all_day",
            kind="delivery",
            side=side_of_agenda_item(view, cfg, item),
            views=views_of_agenda_item(view, item),
        )
        for item in agenda(store, cfg, now, undated=True)
        if item.delivery is not None and not item.days
    ]


@dataclass
class Someone:
    """A person on a connected event, as its calendar names them."""

    address: str | None = None
    name: str | None = None
    response: str | None = None


@dataclass
class ConnectedEvent:
    """What a connected calendar says about one date of an event the app keeps no entry for. Times are on the person's
    clock; an all-day event has days, its end the last day included."""

    snapshot: str
    source: str
    title: str
    start: str
    end: str | None
    all_day: bool
    where: str | None
    cancelled: bool
    link: str | None
    repeats: str | None
    organizer: Someone | None
    attendees: list[Someone]


def _someone(raw: Any) -> Someone | None:
    if not isinstance(raw, dict):
        return None
    return Someone(raw.get("address"), raw.get("name"), raw.get("response"))


def connected_event(store: Any, cfg: Any, snapshot: str, start: str | None = None) -> ConnectedEvent | None:
    """The page of a connected calendar's event: the date of it that begins at `start` (the first date when none, or
    when none begins there), or None when there is no such event, it is gone from its calendar, or the item is not a
    calendar event. Nothing here reaches the service."""
    snap = store.read().get("snapshot", snapshot)
    if snap is None or snap.data.get("gone") or not snap.data.get("event"):
        return None
    data, event = snap.data, snap.data["event"]
    dates = event_dates(event, data["title"], data["key"])
    picked = next((d for d in dates if d["start"] == start), dates[0])
    here = zone(cfg)
    all_day = bool(event.get("all_day"))
    try:
        if all_day:
            first = moment(picked["start"], all_day=True)
            last = moment(picked["end"], all_day=True) - timedelta(days=1) if picked["end"] else None
            begins = first.isoformat()
            ends = last.isoformat() if last is not None and last > first else None
        else:
            found = _local(picked["start"], here)
            finish = _local(picked["end"], here) if picked["end"] else None
            if found is None:
                return None
            begins = found.isoformat()
            ends = finish.isoformat() if finish is not None and finish > found else None
    except (TypeError, ValueError):
        return None
    return ConnectedEvent(
        snapshot=snap.id,
        source=data["source"],
        title=picked["title"],
        start=begins,
        end=ends,
        all_day=all_day,
        where=picked["where"],
        cancelled=picked["cancelled"],
        link=data.get("link"),
        repeats=event.get("repeats"),
        organizer=_someone(event.get("organizer")),
        attendees=[p for p in (_someone(a) for a in event.get("attendees") or []) if p is not None],
    )
