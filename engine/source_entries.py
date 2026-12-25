"""Calendar entries kept from a calendar source (design 6.2, 6.32).

A calendar connector can ask for each date of its events to be kept as a calendar entry (`EventDetails.entries`): an
entry of its own that names the source and which date of which event it is, so a later read updates that entry and no
other. A repeating event's entries are one series. An entry carries where, who organizes it and who is asked (each
resolved to a person the workspace knows by their address), whether it came as an invitation, and the person's own
answer. A date of a series is its place in the series: its original date. A moved date, or a series re-timed for every
date, updates the entry of that place, and a promise due at it follows (`follow_event`). An event made repeating keeps
its entry too, as the series' date on the same day. A date called off, skipped by its series, no longer listed by a
series that ended or stopped repeating, or of an event the source says is gone (`gone`), marks only that entry and tells
a promise due at it, once; one that has started is never called off for no longer being listed. A series changed from a
date on comes as two, the old one ended and a new one under another id: the later dates the new one has are the same
entries, moved to it (`carry`). The rules do all of this; nothing here calls AI, and nothing reaches the calendar
service."""

from __future__ import annotations

import logging
from collections.abc import Collection, Iterable, Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any

from engine import called_off, entry_rules, meeting_dates
from engine.connectors import EventDetails, SourceItem, ids_of_date, moment
from engine.local_day import day_text, zone_of
from engine.records import canonical_time, entry_problem, entry_time
from engine.storage import StoreError, WriteContext

log = logging.getLogger(__name__)

_KEEP = WriteContext(actor="engine", trust="untrusted", op="calendar.keep")


def keep(
    store: Any,
    cfg: Any,
    source: Any,
    items: list[SourceItem],
    now: datetime,
    dates_to: datetime | None = None,
    in_part: Collection[str] = (),
) -> list[str]:
    """Bring the entries of one source in line with what it lists now. `dates_to`: how far ahead the source lists the
    dates of repeating events, when it says; a kept date past it says nothing by not being listed. `in_part`: the keys
    of the items it couldn't read whole; a date one of those doesn't list is never called off for it. Returns the ids of
    the entries made or changed. A failure to write leaves the read itself as it was."""
    wanted = [i for i in items if i.event is not None and i.event.entries]
    if not wanted:
        return []
    from engine.names import People

    view = store.read()
    people = People(store, cfg)
    mine, names = entry_rules.identity(view, cfg)
    if getattr(source, "role", None) == "deleted":
        # Deleted mail is read for the schedule and for learning only: an invitation in it, whatever it asks, is no
        # entry (the person declined it, it was called off, or they dropped it), decided by its own calendar data.
        wanted = [i for i in wanted if not entry_rules.carries_invitation(i.event, mine, names)]
        if not wanted:
            return []
    made: list[str] = []
    try:
        with store.transaction() as tx:
            have = {e.data["key"]: e for e in tx.find("event", {"source": source.id}) if e.data.get("key")}
            listed = {i.key for i in wanted}
            dated: dict[str, list[Any]] = {}  # the kept dates of each listed event
            for key, entry in have.items():
                if key not in listed and (own := _item_key(key, listed)) is not None:
                    dated.setdefault(own, []).append(entry)
            for item in wanted:
                made += _keep_item(
                    tx,
                    source,
                    item,
                    have,
                    dated.get(item.key, []),
                    people,
                    mine,
                    names,
                    now,
                    cfg,
                    dates_to,
                    whole=item.key not in in_part,
                )
            for entry_id in dict.fromkeys(made):
                entry_rules.link(tx, entry_id, _KEEP, cfg.workspace.user.person, zone_of(cfg))
    except StoreError as err:
        log.warning("The calendar entries of %s couldn't be kept: %s", source.id, err)
        return []
    return made


def carry(
    store: Any, source: Any, items: Iterable[SourceItem], goes_on: Mapping[str, Collection[str]]
) -> dict[str, list[str]]:
    """Move the kept dates of series that ended to the new series that go on with them, before anything is called off
    for no longer being listed. `goes_on`: for each new item's key, the keys of the series whose dates it may have. A
    date goes on when the old series no longer lists it and the new one has a date of the same title and start; each
    is moved once, keeping its series, its promise and its notes, and `keep` then brings it in line with the new one.
    An item that has entries already is known, and takes nobody's. Returns the ids moved to each new item."""
    if not goes_on:
        return {}
    by_key = {i.key: i for i in items if i.event is not None and i.event.entries}
    moved: dict[str, list[str]] = {}
    try:
        with store.transaction() as tx:
            olds = dict.fromkeys(old for each in goes_on.values() for old in each)
            kept = of_items(tx, source, [*goes_on, *olds])
            left: dict[str, dict[tuple[str, Any], list[Any]]] = {}
            for old in olds:
                left[old] = {}
                for entry in _unlisted(by_key.get(old), kept[old]):
                    left[old].setdefault((entry.data["title"], _at(entry.data["start"])), []).append(entry)
            for new, sources in goes_on.items():
                item = by_key.get(new)
                if item is None or kept[new]:
                    continue
                for date_ in item.event.occurrences:
                    times = _times(item.event, date_.start, date_.end)
                    if times is None:
                        continue
                    same = ((date_.title or item.title)[:200], _at(times[0]))
                    entry = next((left[old][same].pop(0) for old in sources if left[old].get(same)), None)
                    if entry is None:
                        continue
                    key = f"{new}#{date_.was or date_.start}"
                    tx.update("event", entry.id, {"key": key}, _KEEP, read_version=entry.version)
                    moved.setdefault(new, []).append(entry.id)
    except StoreError as err:
        log.warning("The later dates of a series of %s couldn't be moved to the new one: %s", source.id, err)
        return {}
    return moved


def _unlisted(item: SourceItem | None, entries: list[Any]) -> list[Any]:
    """The entries of an item, not called off, that it no longer lists a date for; all of them when it isn't listed."""
    stay: set[str] = set()
    if item is not None:
        dates = [d.was or d.start for d in item.event.occurrences] or [item.event.start]
        stay = {e.id for e in _placed([(None, f"{item.key}#{d}") for d in dates], entries).values()}
        stay |= {e.id for e in entries if e.data["key"] == item.key}
    return [e for e in entries if e.id not in stay and not e.data.get("cancelled")]


def _at(start: str) -> date | datetime:
    """A kept start in the one form two spellings of the same moment share."""
    value = entry_time(start)
    return value.astimezone(UTC) if isinstance(value, datetime) and value.tzinfo is not None else value


def _item_key(key: str, keys: Any) -> str | None:
    """Which of these items an entry kept under `key` belongs to: the one with that key, or the one it is a date of (its
    key is the item's, `#` and the date). An item's own key may hold `#` too, so the longest one wins."""
    return next((own for own in ids_of_date(key) if own in keys), None)


def _known(people: Any, person: dict[str, Any]) -> str | None:
    label = f"{person['name']} <{person['address']}>" if person["name"] and person["address"] else None
    found = people.match_entries([label or person["address"] or person["name"] or ""])
    return next(iter(found)) if len(found) == 1 else None


def _who(people: Any, given: Any) -> dict[str, Any]:
    person = {"address": given.address, "name": given.name, "response": given.response, "person": None}
    person["person"] = _known(people, person)
    return person


def _times(details: EventDetails, start: str, end: str | None) -> tuple[str, str | None] | None:
    """An entry's start and end for a date: a day, or a moment; an all-day end is the day after the last, so the entry's
    last day is the day before it. None when the times can't make an entry."""
    try:
        if details.all_day:
            first = moment(start, all_day=True)
            last = moment(end, all_day=True) - timedelta(days=1) if end else None
            last_text = last.isoformat() if isinstance(last, date) and last > first else None
            pair = (first.isoformat(), last_text)
        else:
            pair = (canonical_time(start), canonical_time(end) if end and end != start else None)
        return pair if entry_problem(*pair) is None else None
    except (TypeError, ValueError):
        return None


def _keep_item(
    tx: Any,
    source: Any,
    item: SourceItem,
    have: dict[str, Any],
    existing: list[Any],
    people: Any,
    mine: set[str],
    names: set[str],
    now: datetime,
    cfg: Any = None,
    dates_to: datetime | None = None,
    whole: bool = True,
) -> list[str]:
    details = item.event
    series_item = bool(details.repeats and details.occurrences)
    dates = list(details.occurrences)
    organizer = _who(people, details.organizer) if details.organizer is not None else None
    attendees = [_who(people, a) for a in details.attendees]
    invited = entry_rules.is_invitation(details, mine, names)
    plain = entry_rules.is_plain(details, mine, names)
    own = next((a for a in attendees if entry_rules.is_mine(a, mine, names)), None)

    def wanted_of(date_: Any, times: tuple[str, str | None], series: str | None) -> dict[str, Any]:
        return {
            "title": ((date_.title if date_ is not None else None) or item.title)[:200],
            "start": times[0],
            "end": times[1],
            "series": series,
            "where": (date_.where if date_ is not None else None) or details.where,
            "cancelled": bool(date_.cancelled if date_ is not None else details.cancelled),
            "invitation": bool(invited),
            "plain": plain,
            "organizer": organizer,
            "attendees": attendees,
            "response": own["response"] if own is not None else None,
            "notes": list(details.notes),
            # A changed date's own revision number, else the event's.
            "sequence": date_.sequence if date_ is not None and date_.sequence is not None else details.sequence,
            "free": (date_.free if date_ is not None and date_.free is not None else details.free) or None,
        }

    if not series_item:
        made, kept = _one(tx, source, item, details, wanted_of, have, existing, now, cfg)
        # An event that stopped repeating keeps the entry of its own date; the other dates of its series are gone.
        return made + (_skipped(tx, existing, kept, source, now, cfg, dates_to) if whole else [])
    series = next((e.data["series"] for e in existing if e.data.get("series")), None)
    if series is None and len(dates) > 1:
        series = tx.create(
            "series", {"title": item.title, "project": source.project, "source": source.id, "trust": "untrusted"}, _KEEP
        ).id
    keyed = [(d, f"{item.key}#{d.was or d.start}") for d in dates]
    matched = _placed(keyed, existing)
    if not whole and not matched and len(keyed) == len(existing) == 1:
        matched[keyed[0][1]] = existing[0]  # known only by its first date, which moved
    once = have.get(item.key)
    if once is not None:  # it was one event before it repeated
        _place_once(tx, once, keyed, matched)
        existing = [*existing, once]
    made: list[str] = []
    seen: set[str] = set()
    listed = False
    for date_, key in keyed:
        times = _times(details, date_.start, date_.end)
        if times is None:
            continue
        listed = True
        current = matched.get(key)
        if current is not None:
            seen.add(current.id)
        wanted = wanted_of(date_, times, series)
        if current is None:
            if date_.cancelled:
                continue  # called off before it was ever kept: nothing to take back
            made.append(tx.create("event", {**wanted, "source": source.id, "key": key, "trust": "untrusted"}, _KEEP).id)
            continue
        made += _update(tx, current, {**wanted, "key": key}, source, now, cfg, have)
    if listed and whole:  # a listing whose dates can't be read, or not all of them, calls nothing off
        made += _skipped(tx, existing, seen, source, now, cfg, dates_to)
    return made


def _one(
    tx: Any,
    source: Any,
    item: SourceItem,
    details: EventDetails,
    wanted_of: Any,
    have: dict[str, Any],
    existing: list[Any],
    now: datetime,
    cfg: Any,
) -> tuple[list[str], set[str]]:
    """The entry of an event that doesn't repeat, kept under the event's own key; for an event that stopped repeating,
    the entry its series kept for the same date, moved to that key. Returns the entries made or changed, and the id of
    the one kept."""
    times = _times(details, details.start, details.end)
    if times is None:
        return [], set()
    wanted = wanted_of(None, times, None)
    current = have.get(item.key)
    if current is None or current.data.get("cancelled"):
        dated = _placed([(None, f"{item.key}#{details.start}")], existing).get(f"{item.key}#{details.start}")
        if dated is not None and (current is None or not dated.data.get("cancelled")):
            current = dated
    if current is None:
        if wanted["cancelled"]:
            return [], set()  # called off before it was ever kept: nothing to take back
        made = tx.create("event", {**wanted, "source": source.id, "key": item.key, "trust": "untrusted"}, _KEEP).id
        return [made], {made}
    return _update(tx, current, {**wanted, "key": item.key}, source, now, cfg, have), {current.id}


def _place(key: str) -> str:
    """A date's place in its series: the date of its original start, as the series' own zone has it."""
    return key.rpartition("#")[2].partition("T")[0]


def _placed(keyed: list[tuple[Any, str]], existing: list[Any]) -> dict[str, Any]:
    """The kept entry each listed date updates, by its key: the entry under the same key, else one of the same place in
    the series that no listed date has by key (the series was re-timed, so a date's original start changed while its
    date stayed). Several of one place pair in order of time; each entry is matched once."""
    by_key = {e.data["key"]: e for e in existing}
    keys = {key for _, key in keyed}
    matched = {key: by_key[key] for key in keys if key in by_key}
    loose: dict[str, list[Any]] = {}
    for entry in sorted(existing, key=lambda e: (bool(e.data.get("cancelled")), e.data["key"])):
        if entry.data["key"] not in keys:
            loose.setdefault(_place(entry.data["key"]), []).append(entry)
    waiting: dict[str, list[str]] = {}
    for key in sorted(k for k in keys if k not in matched):
        waiting.setdefault(_place(key), []).append(key)
    for place, unmatched in waiting.items():
        for key, entry in zip(unmatched, loose.get(place, []), strict=False):
            matched[key] = entry
    return matched


def _place_once(tx: Any, once: Any, keyed: list[tuple[Any, str]], matched: dict[str, Any]) -> None:
    """Match the entry kept for an event before it repeated with the series' date on the same day, so what hangs on it
    stays with that date. Where that date has an entry of its own already, the one something hangs on is kept, and one
    that wasn't called off before one that was."""
    key = next((key for date_, key in keyed if _same_day(once.data["start"], date_.was or date_.start)), None)
    if key is None:
        return
    other = matched.get(key)
    if other is None:
        matched[key] = once
    elif not once.data.get("cancelled"):
        hung = hung_on(tx, None, {e.id: [e] for e in (once, other)})
        if other.data.get("cancelled") or (once.id in hung and other.id not in hung):
            matched[key] = once


def _same_day(kept: str, listed: str) -> bool:
    """Whether a kept start is on the day a listed one has where it is written (its own offset)."""
    try:
        have, want = entry_time(kept), entry_time(listed)
    except ValueError:
        return False
    if isinstance(have, datetime) and isinstance(want, datetime) and have.tzinfo and want.tzinfo:
        have = have.astimezone(want.tzinfo)
    have, want = (value.date() if isinstance(value, datetime) else value for value in (have, want))
    return have == want


def _update(
    tx: Any,
    current: Any,
    wanted: dict[str, Any],
    source: Any,
    now: datetime,
    cfg: Any,
    have: dict[str, Any],
) -> list[str]:
    """Bring one kept entry in line with its date. `have`: the source's entries by key, kept in step."""
    if all(current.data.get(k) == v for k, v in wanted.items()):
        return []
    current = tx.get("event", current.id)
    changes = {k: v for k, v in wanted.items() if current.data.get(k) != v}
    if not changes:
        return []
    if "key" in changes:
        # A key names one entry: another that has it takes this one's.
        old, other = current.data["key"], have.get(changes["key"])
        have[changes["key"]] = current
        if other is not None and other.id != current.id:
            other = tx.get("event", other.id)
            tx.update("event", other.id, {"key": old}, _KEEP, read_version=other.version)
            have[old] = other
    from engine.applier import follow_event

    tx.update("event", current.id, changes, _KEEP, read_version=current.version)
    if "start" in changes:
        follow_event(tx, current.id, _KEEP, cfg)
    if changes.get("cancelled") is True:
        _hand_over(tx, tx.get("event", current.id))
    if changes.keys() & {"cancelled", "start"}:
        called_off.sync(tx, current.id, _KEEP, cfg)
    if changes.get("cancelled") is True:
        _tell(tx, current.id, {**current.data, **changes}, source, now, cfg)
    return [current.id]


def _skipped(
    tx: Any,
    existing: list[Any],
    seen: set[str],
    source: Any,
    now: datetime,
    cfg: Any = None,
    dates_to: datetime | None = None,
) -> list[str]:
    """The kept dates of a series that its listing no longer holds: between its first and last date now listed (a
    skipped date), or still ahead (the series ended early, was re-timed or stopped repeating): called off. A date past
    how far the listing goes (`dates_to`) isn't one it left out. `seen`: the ids of the entries the listing holds."""
    listed = [e for e in existing if e.id in seen]
    low = min((e.data["start"] for e in listed), default=None)
    high = max((e.data["start"] for e in listed), default=None)
    made = []
    for entry in existing:
        if entry.id in seen or entry.data.get("cancelled") or _past(entry.data, dates_to):
            continue
        between = low is not None and high is not None and low <= entry.data["start"] <= high
        if not between and _started(entry.data, now, cfg):
            continue
        made += _call_off(tx, entry, source, now, cfg)
    return made


def _past(entry: dict[str, Any], dates_to: datetime | None) -> bool:
    """Whether the date an entry was kept for (its original one, when it moved) is past how far a listing goes. A day is
    counted from the day before, since where it starts depends on the calendar's zone."""
    if dates_to is None:
        return False
    for text in (str(entry.get("key") or "").rpartition("#")[2], str(entry["start"])):
        try:
            value = entry_time(text)
        except ValueError:
            continue
        if isinstance(value, datetime):
            return (value if value.tzinfo is not None else value.replace(tzinfo=dates_to.tzinfo)) >= dates_to
        return value >= (dates_to - timedelta(days=1)).date()
    return False


def of_items(view: Any, source: Any, keys: Iterable[str]) -> dict[str, list[Any]]:
    """The entries kept from each of these items of a source, by the item's key, the source's entries read once."""
    found: dict[str, list[Any]] = {key: [] for key in keys}
    for entry in view.find("event", {"source": source.id}):
        own = _item_key(str(entry.data["key"]), found) if entry.data.get("key") else None
        if own is not None:
            found[own].append(entry)
    return found


def dates_listed(items: Iterable[SourceItem]) -> set[str]:
    """The keys of the entries kept for the dates of the series a read lists."""
    return {f"{i.key}#{d.was or d.start}" for i in items if i.event is not None for d in i.event.occurrences}


def coming_off(key: str, entries: list[Any], now: datetime, cfg: Any = None, listed: Collection[str] = ()) -> list[Any]:
    """The entries of an item (`of_items`) that are called off when the source says it is gone (deleted at the service,
    or moved past the window it reads): its own entry, and for a series each date still ahead. An entry whose key is in
    `listed` (`dates_listed`) stays: it is a date of a series that is there."""
    return [
        e
        for e in entries
        if not e.data.get("cancelled")
        and e.data["key"] not in listed
        and (e.data["key"] == key or not _started(e.data, now, cfg))
    ]


def promised_at(view: Any) -> set[str]:
    """The ids of the calendar entries a promise is due at."""
    return {a.data["due_event"] for a in view.list("action") if a.data.get("due_event")}


def hung_on(view: Any, source: Any, entries: Mapping[str, list[Any]]) -> set[str]:
    """Which of these items something of the person's hangs on, given the entries of each by the item's key: an open
    promise due at one of its entries, an open to-do or question on one, on its series or taken from the item itself
    (when `source` is given), something on its agenda, or prep notes. Everything is read once, however many items there
    are."""
    of_entry = {e.id: key for key, kept in entries.items() for e in kept}
    of_series: dict[str, set[str]] = {}
    found: set[str] = set()
    for key, kept in entries.items():
        for entry in kept:
            if entry.data.get("series"):
                of_series.setdefault(entry.data["series"], set()).add(key)
            if entry.data.get("agenda"):
                found.add(key)
    taken_from: dict[str, str | None] = {}

    def item_of(source_id: str) -> str | None:
        if source_id not in taken_from:
            record = view.get("source", source_id)
            watched = (record.data.get("watched") if record is not None else None) or {}
            key = watched.get("key") if watched.get("source") == source.id else None
            taken_from[source_id] = key if key in entries else None
        return taken_from[source_id]

    for kind, statuses in (("action", ("open", "held")), ("question", ("open", "sent"))):
        for record in view.list(kind):
            data = record.data
            if data["status"] not in statuses:
                continue
            due = data.get("due_event")
            waits = data.get("held_for") if isinstance(data.get("held_for"), dict) else {}
            found |= {of_entry[e] for e in (due, data.get("event"), waits.get("event")) if e in of_entry}
            for series in (data.get("series"), waits.get("series")):
                found |= of_series.get(series, set()) if series else set()
            if source is not None and data.get("source") and (key := item_of(data["source"])) is not None:
                found.add(key)
    for series, keys in of_series.items():
        record = None if keys <= found else view.get("series", series)
        if record is not None and record.data.get("agenda"):
            found |= keys
    for version in view.list("text_version"):
        data = version.data
        if data["owner_kind"] == "event" and data["field"] == "prep" and data["status"] in ("pending", "accepted"):
            found |= {of_entry[data["owner_id"]]} if data["owner_id"] in of_entry else set()
    return found


def gone(
    tx: Any,
    cfg: Any,
    source: Any,
    entries: list[Any],
    now: datetime,
    promised: set[str],
    elsewhere: Elsewhere | None = None,
) -> list[str]:
    """Call off these entries of an item that is gone (`coming_off`), and tell a promise due at one, once. `promised`:
    the ids of the entries a promise is due at (`promised_at`); `elsewhere`: what other calendars still have on.
    Returns the entries changed."""
    made: list[str] = []
    for entry in entries:
        made += _call_off(tx, entry, source, now, cfg, tell=entry.id in promised, elsewhere=elsewhere)
    return made


def _call_off(
    tx: Any,
    entry: Any,
    source: Any,
    now: datetime,
    cfg: Any = None,
    tell: bool = True,
    elsewhere: Elsewhere | None = None,
) -> list[str]:
    entry = tx.get("event", entry.id)
    if entry is None or entry.data.get("cancelled"):
        return []
    tx.update("event", entry.id, {"cancelled": True}, _KEEP, read_version=entry.version)
    if tell:
        _hand_over(tx, entry, elsewhere)
        called_off.sync(tx, entry.id, _KEEP, cfg)
        _tell(tx, entry.id, {**entry.data, "cancelled": True}, source, now, cfg)
    return [entry.id]


class Elsewhere:
    """The entries other calendars keep for the same date of the same meeting: a meeting on two calendars that leaves
    one of them isn't called off. What it needs is read once, the first time it is asked, so ask one for a whole read
    of a calendar."""

    def __init__(self, view: Any) -> None:
        self._view = view
        self._known: dict[tuple[str, str], str] | None = None
        self._standing: dict[tuple[str, datetime], list[Any]] = {}

    def _date(self, entry: Any) -> tuple[str, datetime] | None:
        uid = meeting_dates.identity(self._view, entry, self._known)
        try:
            return (uid, _at(entry.data["start"])) if uid is not None else None
        except ValueError:
            return None

    def of(self, entry: Any) -> Any:
        """The entry of this date that another calendar still has on, or none."""
        if self._known is None:
            self._known = meeting_dates.identities(self._view)
            for other in self._view.list("event"):
                if not other.data.get("cancelled") and not other.data.get("dropped") and (date := self._date(other)):
                    self._standing.setdefault(date, []).append(other)
        found = self._standing.get(date, []) if (date := self._date(entry)) else []
        return next((other for other in found if other.data.get("source") != entry.data.get("source")), None)


def _hand_over(tx: Any, entry: Any, elsewhere: Elsewhere | None = None) -> None:
    """The open promises due at a date one calendar called off go to the same date on the calendar that still has it, so
    they are neither held nor told it was called off, and follow it when it moves."""
    tied = [a for a in tx.find("action", {"due_event": entry.id}) if a.data["status"] in ("open", "held")]
    other = (elsewhere or Elsewhere(tx)).of(entry) if tied else None
    if other is None:
        return
    for action in tied:
        tx.update("action", action.id, {"due_event": other.id}, _KEEP, read_version=action.version)


def _started(entry: dict[str, Any], now: datetime, cfg: Any = None) -> bool:
    """Whether an entry's start has come: its moment is now or earlier, or its day is today or earlier on the person's
    clock. One whose start can't be read counts as started."""
    here = zone_of(cfg)
    try:
        value = entry_time(str(entry["start"]))
    except (KeyError, ValueError):
        return True
    if isinstance(value, datetime):
        return (value if value.tzinfo is not None else value.replace(tzinfo=here)) <= now
    return value <= now.astimezone(here).date()


def _tell(tx: Any, entry_id: str, entry: dict[str, Any], source: Any, now: datetime, cfg: Any = None) -> None:
    """Say, once, on each open promise due at an entry that it was called off. Its date stays: the person decides."""
    here = zone_of(cfg)
    day = day_text(entry["start"], here)
    text = f"{entry['title']} on {day} was called off"
    for action in tx.find("action", {"due_event": entry_id}):
        if action.data["status"] not in ("open", "held"):
            continue
        heard = {
            "on": now.astimezone(here).date().isoformat(),
            "text": text,
            "quote": None,
            "source": source.id,
            "delivered": False,
        }
        tx.update(
            "action", action.id, {"news": [*action.data.get("news", []), heard]}, _KEEP, read_version=action.version
        )
