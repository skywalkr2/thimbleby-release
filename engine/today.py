"""Today's agenda and what came in, from what the watched sources hold now (design 7.1).

Calendar and mail connectors say what each item is (`EventDetails`, `MessageDetails`); the watcher keeps that on the
item's snapshot. These read the snapshots only: nothing here reaches a service or calls AI. Days are the person's days,
in `workspace.user.timezone`.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from functools import cache
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from engine import action_reads, called_off, came_in_quiet, deliveries, entry_rules, own_repeats, repeats, sides
from engine import agenda as agenda_module
from engine.blocked import Blocker, blocker_of, own_wait
from engine.connectors import moment
from engine.contacts import known_addresses
from engine.entry_state import on_connected_calendar, stands
from engine.firm_due import firm_due
from engine.local_day import days_covered
from engine.mail_addresses import name_and_address
from engine.names import People
from engine.records import entry_time


@dataclass
class AgendaItem:
    snapshot: str
    source: str
    title: str
    start: str
    end: str | None
    all_day: bool
    where: str | None
    link: str | None
    cancelled: bool
    days: list[date] = field(default_factory=list)
    #: Called off and waiting for a new date (design 6.33): an entry the app keeps that is called off and not dropped.
    held: bool = False
    own: bool = False  # an entry in the app's own calendar, not an event read from a connected calendar
    entry: str | None = None  # the calendar entry kept for this date of an event read from a connected calendar
    series: str | None = None  # the series an own entry is one meeting of
    open_items: int = 0  # for such a meeting: how many open actions and questions sit on it
    todo_offer: str | None = None  # a plain entry whose title reads as a task: the to-do it is offered as, in its words
    agenda: list[dict[str, Any]] = field(default_factory=list)  # what is to be taken up at it (engine/agenda.py)
    delivery: dict[str, Any] | None = (
        None  # an own entry for a parcel or order: order, tracking, carrier, status, dated
    )
    repeats: str | None = None  # an own entry that happens again: how often (day, week, two_weeks or month)
    occurrence: str | None = None  # for one date of such an entry: when its rule had it, to move or cancel that date
    #: The other sources that hold the same invitation (its `uid` and its start are the same in an account's own
    #: calendar and another's): it is listed once, under the first, and these are the others.
    also_in: list[str] = field(default_factory=list)
    #: For an own entry: who made it, "assistant" when the change that added it was an AI run's (found in something
    #: that came in) and "person" otherwise (typed, or made from a screen). None for an event read from a calendar.
    made_by: str | None = None
    #: For an own entry the assistant called off because a later mail cancelled it: that mail's words.
    called_off_why: str | None = None
    #: For an own entry: a stretch of time the person doesn't attend at a moment (a reservation, a stay, a delivery
    #: window). It shows on the schedule and never makes a clash.
    window: bool = False
    #: For an own entry the person said is the same appointment as a calendar event: that event's saved item.
    same_as: str | None = None
    #: The calendar shows the person as free during it: it shows on the schedule and takes none of their time.
    free: bool = False


@dataclass
class Arrived:
    snapshot: str
    source: str
    title: str
    sender: str | None
    received: str
    unread: bool | None
    link: str | None
    #: The bare address when `sender` is shown as a name (the name the message gives, or that of the person on file with
    #: that address); none when the sender is all there is to show.
    sender_address: str | None = None
    #: A person on file has the address the message came from.
    sender_known: bool = False
    #: The version of the saved message that was read, for a correction made from the list.
    version: int = 0
    #: The saved copy of the message the assistant was handed, when it was handed in: the page the row opens.
    saved: str | None = None
    #: The other sources that hold a copy of the same message or thread (they share a message id): it is listed once,
    #: under the first, and these are the others.
    also_in: list[str] = field(default_factory=list)


@dataclass
class Inbox:
    items: list[Arrived]
    total: int  # every message of the window, also those past the most that are listed
    mailboxes: dict[str, int]  # the same, for each source they came to
    left_out: int  # closed by a triage rule in the same window: newsletters, automatic replies
    set_aside: int = 0  # put in the Set aside folder in the same window: sales and promotions, automated notices
    quiet: int = 0  # automatic mail of the same window that gave the person nothing (`engine.came_in_quiet`)


def zone(cfg: Any) -> ZoneInfo:
    try:
        return ZoneInfo(cfg.workspace.user.timezone)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def agenda_span(cfg: Any, now: datetime) -> tuple[date, date]:
    """The first and last day the agenda covers: today and the configured days after it."""
    first = now.astimezone(zone(cfg)).date()
    return first, first + timedelta(days=cfg.ui.today.agenda_days_ahead)


def agenda(
    store: Any,
    cfg: Any,
    now: datetime,
    through: date | None = None,
    start: date | None = None,
    *,
    undated: bool = False,
    every_date: bool = False,
) -> list[AgendaItem]:
    """Events on today and the configured days after it (or every day from `start` through `through`), earliest first;
    all-day ones first on their day. The app's own calendar entries follow the connected calendars' events, in start
    order, each on every day it covers. Counts that look ahead (open items on a series) count from today, not
    `start`. A delivery with no date yet is on no day: it is left out, or, with `undated`, listed last with no days
    (the Today card shows those under "On its way"). A repeating entry kept only for the brief shows a few days ahead;
    `every_date` lists all its dates, for what works out when the person is busy."""
    here = zone(cfg)
    today = now.astimezone(here).date()
    first = start or today
    ahead = cfg.ui.today.agenda_days_ahead if through is None else max(0, (through - first).days)
    days = [first + timedelta(days=n) for n in range(ahead + 1)]
    found = []
    view = store.read()
    kept = {
        (e.data["source"], e.data["key"]): e for e in view.list("event") if e.data.get("key") and e.data.get("source")
    }
    with_todo = view.derived(
        "entries with a to-do",
        lambda: frozenset(a.data["event"] for a in view.shared_having("action", ("event",)) if a.data.get("event")),
    )
    deleted_sources = {s.id for s in cfg.watch.sources if getattr(s, "role", None) == "deleted"}
    mine, names = entry_rules.identity(view, cfg) if deleted_sources else (set(), set())
    uids: dict[int, str] = {}
    for snap in view.marked("snapshot", "event"):
        data = snap.data
        event = data.get("event")
        if data.get("gone") or not event:
            continue
        if data["source"] in deleted_sources and entry_rules.carries_invitation(event, mine, names):
            continue  # an invitation in deleted mail never puts a meeting on the schedule
        for date_ in _dates(event, data["title"], data["key"]):
            on = [d for d in days if _falls_on(date_, d, here)]
            if not on:
                continue
            entry = kept.get((data["source"], date_["key"]))
            item = AgendaItem(
                snapshot=snap.id,
                source=data["source"],
                title=date_["title"],
                start=date_["start"],
                end=date_["end"],
                all_day=bool(event.get("all_day")),
                where=date_["where"],
                link=data.get("link"),
                cancelled=date_["cancelled"],
                days=on,
                held=entry is not None and called_off.is_held(entry.data),
                entry=entry.id if entry is not None else None,
                series=entry.data.get("series") if entry is not None else None,
                open_items=_open_on(view, entry, today, here) if entry is not None and entry.data.get("series") else 0,
                todo_offer=entry_rules.task_offer(entry.data, cfg)
                if entry is not None and entry.id not in with_todo
                else None,
                agenda=agenda_module.for_entry(view, entry, today, here) if entry is not None else [],
                free=date_["free"],
            )
            if event.get("uid"):
                uids[id(item)] = str(event["uid"])
            found.append(item)
    found.sort(key=lambda a: (a.days[0], a.held, not a.all_day, _sort_key(a, here), a.title))
    return _one_entry_when_same(
        view,
        [*_one_invitation_each(found, uids), *_own_entries(store, days, here, today, undated, cfg, every_date)],
        cfg,
    )


def _one_entry_when_same(view: Any, items: list[AgendaItem], cfg: Any) -> list[AgendaItem]:
    """An own entry the person said is the same appointment as a calendar event is listed once, as that event, which
    keeps the entry's source in `also_in`. An entry whose event isn't in the list stays. An own entry that was read from
    a calendar event's own text and stands at that event's own moment, or where the event stood before it moved, is that
    event, with nothing to ask; a place only the entry has is the event's then."""
    from engine import entry_same

    percent = cfg.steward.clashes.same_words_percent
    events = {f"{i.snapshot}#{i.start}": i for i in items if not i.own}
    at: dict[str, list[AgendaItem]] = {}
    for item in events.values():
        at.setdefault(_instant(item), []).append(item)
    out = []
    for item in items:
        twin = events.get(item.same_as) if item.own and item.same_as else None
        if twin is None and item.own and item.source and not item.delivery:
            beside = at.get(_instant(item), ())
            twin = next((e for e in beside if entry_same.is_copy(view, item.title, item.source, e, percent)), None)
            moved = None
            if twin is None:
                moved = entry_same.copied_before(view, item.title, item.source, item.start, cfg)
                twin = next((e for e in events.values() if moved and e.snapshot == moved), None)
            if twin is not None and item.where and not twin.where:
                twin.where = item.where
            if twin is not None or moved:
                continue
        if twin is None:
            out.append(item)
        elif item.source and item.source != twin.source and item.source not in twin.also_in:
            twin.also_in.append(item.source)
    return out


def _instant(item: AgendaItem) -> str:
    """When an item starts as one comparable text: the same moment written with another offset is the same."""
    try:
        began = moment(item.start, all_day=item.all_day)
    except (TypeError, ValueError):
        return item.start
    return began.astimezone(UTC).isoformat() if isinstance(began, datetime) else began.isoformat()


def _one_invitation_each(found: list[AgendaItem], uids: dict[int, str]) -> list[AgendaItem]:
    """The same invitation held by two sources (two accounts that were both invited) is one item: items of different
    sources with the same invitation identity (`EventDetails.uid`) and the same start are one, listed under the first
    with the others named in `also_in`. An item with no identity, and two items of one source, are never joined."""
    first: dict[tuple[str, str], AgendaItem] = {}
    out: list[AgendaItem] = []
    for item in found:
        uid = uids.get(id(item))
        if uid:
            held = first.setdefault((uid, _instant(item)), item)
            if held is not item and held.source != item.source:
                if item.source not in held.also_in:
                    held.also_in.append(item.source)
                held.free = held.free and item.free  # one calendar that shows it as busy is enough
                continue
        out.append(item)
    return out


def event_dates(event: dict[str, Any], title: str, key: str) -> list[dict[str, Any]]:
    """The dates a calendar item's details stand for (see `_dates`), for a screen that shows one of them."""
    return _dates(event, title, key)


def _dates(event: dict[str, Any], title: str, key: str) -> list[dict[str, Any]]:
    """The dates an event item stands for: each date of a series the connector expanded, or the one date it has. Each is
    a start, an end, a title, a place, whether it is called off, and the key of the entry kept for it."""
    listed = event.get("occurrences") or []
    if not listed:
        return [
            {
                "start": event["start"],
                "end": event.get("end"),
                "all_day": bool(event.get("all_day")),
                "title": title,
                "where": event.get("where"),
                "cancelled": bool(event.get("cancelled")),
                "free": bool(event.get("free")),
                "key": key,
            }
        ]
    return [
        {
            "start": o["start"],
            "end": o.get("end"),
            "all_day": bool(event.get("all_day")),
            "title": o.get("title") or title,
            "where": o.get("where") or event.get("where"),
            "cancelled": bool(o.get("cancelled")),
            "free": bool(event.get("free") if o.get("free") is None else o["free"]),
            "key": f"{key}#{o.get('was') or o['start']}",
        }
        for o in listed
    ]


def _on_its_way(data: dict[str, Any]) -> bool:
    """Whether an own entry is a delivery with no date yet and not arrived: it is on no day."""
    delivery = data.get("delivery")
    return bool(delivery) and not delivery.get("dated", True) and delivery.get("status") != "arrived"


def _delivery_view(delivery: dict[str, Any] | None, cfg: Any, added: Any = ()) -> dict[str, Any] | None:
    """A delivery as the schedule shows it: what the entry holds without the tracking number (which is never shown as
    text), and the carrier's tracking page for it when the carrier is known (`track`)."""
    if not delivery:
        return None
    from engine import delivery_tracking

    page = None
    if cfg:
        page = delivery_tracking.page_for(cfg, delivery.get("carrier"), delivery.get("tracking"), added)
    return {**{k: v for k, v in delivery.items() if k != "tracking"}, "track": page}


def _own_entries(
    store: Any,
    days: list[date],
    here: ZoneInfo,
    today: date,
    undated: bool = False,
    cfg: Any = None,
    every_date: bool = False,
) -> list[AgendaItem]:
    """The app's own calendar entries that overlap the listed days, earliest first. A range counts every day from its
    start to its end, both included (an end at midnight belongs to the day before); an entry with no time of day is
    all-day. A delivery with no date yet is on no day:
    left out, or, with `undated`, listed after the others with no days."""
    found = []
    view = store.read()
    made = _made_by_assistant(view)
    carriers = store.plugins.delivery_carriers() if cfg is not None and getattr(store, "plugins", None) else ()
    for entry in view.list("event"):
        data = entry.data
        if on_connected_calendar(data):
            continue  # kept from a connected calendar: shown as that calendar's event, not a second time
        if data.get("dropped"):
            continue  # called off and dropped: closed, no longer on the calendar
        try:
            start = entry_time(data["start"])
            end = entry_time(data["end"]) if data.get("end") else start
        except (TypeError, ValueError):
            continue
        # One entry, or each date of a repeating one that falls in the days listed.
        starts: list[tuple[Any, Any, Any]] = [(start, end if data.get("end") else None, None)]
        if data.get("repeat") and days:
            try:
                starts = [(s, e, was) for s, e, was in own_repeats.dates(data, here, days[0], days[-1])]
            except (TypeError, ValueError):
                starts = [(start, end if data.get("end") else None, None)]
        if data.get("role") == "brief_only" and cfg is not None and not every_date:
            # A repeating meeting kept for the brief shows only a little way ahead, so it doesn't crowd the calendar.
            limit = today + timedelta(days=cfg.steward.meetings.standup_days_ahead)
            starts = [(b, e, w) for b, e, w in starts if local_day(b, here) <= limit]
        for began, ended, was in starts:
            span_end = ended if ended is not None else began
            all_day = not isinstance(began, datetime)
            first, last = days_covered(began, span_end, here)
            waiting = _on_its_way(data)
            if waiting and not undated:
                continue
            on = [] if waiting else [d for d in days if first <= d <= last]
            if not on and not waiting:
                continue
            found.append(
                AgendaItem(
                    snapshot=entry.id,
                    source=data.get("source") or "",
                    title=deliveries.entry_title(data),
                    start=_local_text(began, here),
                    end=_local_text(ended, here) if ended is not None else None,
                    all_day=all_day,
                    where=data.get("where"),
                    link=None,
                    cancelled=bool(data.get("cancelled")),
                    days=on,
                    held=called_off.is_held(data),
                    own=True,
                    series=data.get("series"),
                    open_items=_open_on(view, entry, today, here) if data.get("series") else 0,
                    agenda=agenda_module.for_entry(view, entry, today, here),
                    delivery=_delivery_view(data.get("delivery"), cfg, carriers),
                    repeats=(data["repeat"]["every"] if data.get("repeat") else None),
                    occurrence=_local_text(was, here) if was is not None else None,
                    made_by="assistant" if entry.id in made else "person",
                    called_off_why=data.get("called_off_why") if data.get("cancelled") else None,
                    window=bool(data.get("window")) or bool(data.get("delivery")),
                    same_as=data.get("same_as"),
                    free=bool(data.get("free")),
                )
            )
    return sorted(
        found, key=lambda a: (a.days[0] if a.days else date.max, a.held, not a.all_day, _sort_key(a, here), a.title)
    )


def _made_by_assistant(view: Any) -> set[str]:
    """The ids of the calendar entries whose first change was an AI run's (one read for all of them, of the entry that
    made each and none of what was written to it since)."""
    runs = set(view.ids_with_run())
    return {record for record, changeset in view.made_in("event").items() if changeset in runs}


def _open_on(view: Any, entry: Any, today: date, here: ZoneInfo) -> int:
    """How many open actions and questions sit on a meeting of a series: those that name it, and, when it is the series'
    next meeting, those on the series that name no meeting, or one that has passed or no longer stands (they roll to the
    next)."""
    from engine.series import SETTLED, next_instance, span

    series = entry.data["series"]
    upcoming = next_instance(view, series, today, here)
    counted = 0
    for kind, settled in SETTLED.items():
        for item in view.list(kind):
            if item.data.get("series") != series or item.data.get("status") in settled:
                continue
            named = view.get("event", item.data["event"]) if item.data.get("event") else None
            days = span(named.data, here) if named is not None else None
            sits = named.id if days is not None and days[1] >= today and stands(named.data) else None
            if (sits or (upcoming.id if upcoming is not None else None)) == entry.id:
                counted += 1
    return counted


def local_day(value: date | datetime, here: ZoneInfo) -> date:
    """The person's own day for a moment (a stored time is UTC): the day it falls on where they are."""
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=here)).astimezone(here).date()
    return value


def _local_text(value: date | datetime, here: ZoneInfo) -> str:
    """A day as its ISO text; a time with its offset, in the person's time zone when it was written without one."""
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=here)).isoformat()
    return value.isoformat()


def _falls_on(event: dict[str, Any], day: date, here: ZoneInfo) -> bool:
    try:
        start = moment(event["start"], all_day=bool(event.get("all_day")))
        end = moment(event["end"], all_day=bool(event.get("all_day"))) if event.get("end") else None
    except (TypeError, ValueError):
        return False
    if event.get("all_day"):
        last = (end - timedelta(days=1)) if end is not None and end > start else start
        return start <= day <= last
    begins = datetime.combine(day, time.min, here)
    ends = begins + timedelta(days=1)
    finish = end if end is not None and end > start else start
    return start < ends and (finish > begins or start >= begins)


def _sort_key(item: AgendaItem, here: ZoneInfo) -> str:
    if item.all_day:
        return ""
    try:
        return moment(item.start).astimezone(here).isoformat()
    except (TypeError, ValueError):
        return item.start


def _sender_shown(sender: str | None, known: dict[str, str]) -> tuple[str | None, str | None]:
    """A sender as the screen shows it, and the address kept for a tooltip. A name the message gives, or the name of the
    person on file with the address, is shown alone; a bare address no one is on file for is shown as it is."""
    if not sender:
        return sender, None
    display, address = name_and_address(sender)
    address = address.strip()
    if "@" not in address:
        return sender, None
    name = " ".join(display.replace('"', "").split())
    if name and "@" not in name:
        return name, address
    person = known.get(address.lower())
    return (person, address) if person else (address, None)


def arrived(
    store: Any,
    cfg: Any,
    now: datetime,
    *,
    since: datetime | None = None,
    until: datetime | None = None,
    side: str | None = None,
    quiet: bool = False,
) -> Inbox:
    """Messages received within the configured hours, newest first, leaving out what a triage rule closed or set
    aside; each is counted. Set-aside mail counts only while it is in the Set aside folder, not once confirmed. With
    `since` and `until`, those of that stretch instead, however long ago it was. With `side`, those of the mailboxes
    that serve it, or that serve no side. At most `ui.today.mail_max` are listed; `total` and `mailboxes` count all.
    A message the person sent themselves is neither listed nor counted, so a conversation they wrote in last stands by
    the newest message somebody else sent (`_person_sent`). Automatic mail that gave the person nothing is left out and
    counted in `quiet` (`engine.came_in_quiet`); with `quiet`, exactly those messages are what is listed instead."""
    since = since or now - timedelta(hours=cfg.ui.today.mail_hours)
    until = until or now + timedelta(minutes=5)
    found: list[tuple[datetime, Arrived]] = []
    left_out, set_aside = 0, 0
    view = store.read()

    @cache
    def on_side(source: str) -> bool:
        serves = sides.watch_source_sides(view, cfg, source)
        return side is None or not serves or side in serves

    sending = {s.id for s in cfg.watch.sources if getattr(s, "role", None) == "sent"}
    ids: dict[int, set[str]] = {}
    read: dict[int, Any] = {}
    # The messages that arrived in the window are read through the index on the day they arrived (from a day early, for
    # a time written with an offset); the exact moment is checked here.
    wanted = (since - timedelta(days=1)).astimezone(UTC).date().isoformat()
    for snap in view.snapshots_received_since(wanted):
        data = snap.data
        message = data.get("message")
        if data.get("gone") or not message or not message.get("received") or not on_side(data["source"]):
            continue
        try:
            received = moment(message["received"])
        except (TypeError, ValueError):
            continue
        if not since <= received <= until or _person_sent(view, cfg, data, sending):
            continue
        mark = data.get("set_aside")
        if mark:
            # The count is what the Set aside folder lists: an item the person confirmed has left it.
            if not mark.get("confirmed_at") and not data.get("deleted"):
                set_aside += 1
            continue
        if data.get("closed_by"):
            left_out += 1
            continue
        row = Arrived(
            snapshot=snap.id,
            source=data["source"],
            title=data["title"],
            sender=None,
            received=message["received"],
            unread=message.get("unread"),
            link=data.get("link"),
            version=snap.version,
        )
        if message_ids := _message_ids(message):
            ids[id(row)] = message_ids
        read[id(row)] = data
        found.append((received, row))
    found.sort(key=lambda pair: pair[0], reverse=True)
    rows = _one_thread_each([row for _, row in found], ids)
    held = {id(row): (row.source, read[id(row)]["key"]) for row in rows}
    unlisted = came_in_quiet.quiet(view, cfg, [read[id(row)] for row in rows], sending)
    counted = sum(held[id(row)] in unlisted for row in rows)
    rows = [row for row in rows if (held[id(row)] in unlisted) is quiet]
    listed = rows if quiet else rows[: cfg.ui.today.mail_max]
    _say_who(view, listed, read)
    mailboxes = Counter(row.source for row in rows)
    return Inbox(listed, len(rows), mailboxes, left_out=left_out, set_aside=set_aside, quiet=counted)


def _person_sent(view: Any, cfg: Any, data: dict[str, Any], sending: set[str]) -> bool:
    """Whether a saved message is one the person sent: read from their sent mail, or held by the same account's sent
    mail too and from one of their addresses. A message from one of their mailboxes to another did come in where it was
    received; one that only repeats the id of a message they sent, from somebody else, did too."""
    from engine.reply_lines import sent_by_me

    if data["source"] in sending:
        return True
    message = data["message"]
    sender = message.get("sender") or data.get("author")
    return (
        message.get("in_sent") is True
        and message.get("sender_verified") is not False
        and bool(sender)
        and sent_by_me(view, cfg, str(sender))
    )


def _say_who(view: Any, rows: list[Arrived], read: dict[int, Any]) -> None:
    """Fill in what only a listed message needs: who sent it, and the saved copy of it the assistant was handed."""
    from engine.handled import _mail_requests

    known = known_addresses(view)
    keys = {id(row): (row.source, read[id(row)]["key"]) for row in rows}
    handed = _mail_requests(view, list(keys.values()))
    for row in rows:
        row.sender, address = _sender_shown(read[id(row)]["message"].get("sender"), known)
        row.sender_address = address
        row.sender_known = (address or name_and_address(row.sender or "")[1]).casefold() in known
        held = [r for r in handed.get(keys[id(row)], []) if r.data.get("source")]
        row.saved = held[-1].data["source"] if held else None


def _message_ids(message: dict[str, Any]) -> set[str]:
    """The message ids a message names: its own and those of the messages it follows (`MessageDetails`), case set aside
    and angle brackets removed."""
    named = [message.get("message_id"), *(message.get("references") or [])]
    return {str(n).strip().strip("<>").strip().casefold() for n in named if n and str(n).strip().strip("<>").strip()}


def _one_thread_each(found: list[Arrived], ids: dict[int, set[str]]) -> list[Arrived]:
    """A thread held by two sources (a message copied to two mailboxes, or two replies of one thread in two of them) is
    one row: a message of another source that names a message id the row already names is joined to it, newest first,
    and the source is named in `also_in`. A message with no ids, and two messages of one source, are never joined."""
    out: list[Arrived] = []
    naming: dict[str, list[int]] = {}  # the rows that name each message id, by their place in `out`
    for row in found:
        mine = ids.get(id(row)) or set()
        joins = [place for m in mine for place in naming.get(m, []) if out[place].source != row.source]
        place = min(joins, default=len(out))
        if not joins:
            out.append(row)
        elif row.source not in out[place].also_in:
            out[place].also_in.append(row.source)
        for m in mine:
            naming.setdefault(m, []).append(place)
    return out


@dataclass
class Todo:
    action: str
    text: str
    project: str | None
    due: date | None
    overdue: bool
    on_hold: str | None = None
    remind_at: datetime | None = None
    #: What its hold is blocked on, when the hold names a blocker (a person, an action or a question). A blocker that is
    #: over (an answered question, a finished action) leaves the to-do unblocked: `on_hold` is None and it is due again.
    blocker: Blocker | None = None
    #: Its date is one the rules couldn't read for certain: shown to be checked, never a deadline.
    due_check: bool = False
    #: How it repeats, when it does: the words, the rule, the first day and the shape the screen says back.
    repeat: dict[str, Any] | None = None
    #: About how long it takes, in minutes, when it says.
    effort_minutes: int | None = None


def todo(store: Any, cfg: Any, now: datetime) -> list[Todo]:
    """The person's own open actions: overdue first, then due today, then the rest with no date or a later one,
    earliest first. An action on hold is never overdue; it says what it waits for and keeps its due date.
    Empty when the workspace doesn't say which person record is theirs."""
    me = cfg.workspace.user.person
    if not me:
        return []
    here = zone(cfg)
    today_here = now.astimezone(here).date()
    view = store.read()
    people = People(store, cfg)
    found = []
    for action in action_reads.open_only(view):
        data = action.data
        if not any(o.get("person") == me for o in data.get("owners") or []):
            continue
        due = date.fromisoformat(str(data["due"])) if data.get("due") else None
        firm = firm_due(data)
        hold = data.get("on_hold")
        if hold and hold.get("until") and datetime.fromisoformat(str(hold["until"])).date() <= today_here:
            hold = None  # its day has come: it is due again by its own date
        blocker = blocker_of(view, hold, people, here)
        if blocker is not None and blocker.resolved:
            hold = None  # what it waited on is over: it is due again by its own date, and goes first
        elif own_wait(view, data, people.pm):
            hold, blocker = None, None  # it waits on the person themselves: their own to-do, not blocked
        found.append(
            Todo(
                action=action.id,
                text=data["text"],
                project=data.get("project"),
                due=due,
                overdue=firm is not None and firm < today_here and not hold,
                on_hold=hold["waiting_for"] if hold else None,
                remind_at=datetime.fromisoformat(str(data["remind_at"])).astimezone(here)
                if data.get("remind_at")
                else None,
                blocker=blocker,
                due_check=bool(data.get("due_check")) and due is not None,
                repeat=repeats.view_of(data.get("repeat")),
                effort_minutes=data.get("effort_minutes"),
            )
        )
    unblocked = lambda t: not (t.blocker is not None and t.blocker.resolved)  # noqa: E731
    # A date to be checked sorts as no date: it isn't a deadline.
    dated = lambda t: None if t.due_check else t.due  # noqa: E731
    return sorted(found, key=lambda t: (unblocked(t), dated(t) is None, dated(t) or today_here, t.text))
