"""The meetings that clash from today onward, for Today's at-risk lines and the brief (design 6.32), by rules.

`engine.clashes` compares the timed entries of every calendar (`engine.day_calendar`) through the configured days ahead
(`steward.clashes.days_ahead`): two that overlap, and two in different places with less than
`steward.clashes.travel_minutes`
between them (an online meeting needs none). A meeting the person hasn't accepted never makes one, and a clash that has
already ended today is left out. Only what the person attends can clash: an entry marked a window (a reservation, a
stay, a delivery window) never does, and a pair that looks like one appointment held twice is asked about
(`engine.entry_same`) and never counts until the person answers. Reads only.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from engine import clashes as clash_rules
from engine import entry_same, same_payment
from engine.day_calendar import Timed, takes_time, timed
from engine.same_entry import Held, code_of, same_entry
from engine.today import zone


@dataclass(frozen=True)
class Found:
    """A clash: the two entries (`first` starts first), `state` (overlap or travel), `minutes` (how long they overlap,
    or how many minutes short the travel time is), and the day and moment the later one starts, on the person's
    clock. `travel` is the travel time the rules asked for between two places (the configured amount)."""

    first: Timed
    second: Timed
    state: str
    minutes: int
    day: date
    at: datetime
    travel: int = 0

    @property
    def key(self) -> str:
        return f"clash:{self.first.item.snapshot}:{self.second.item.snapshot}:{self.day.isoformat()}"

    @property
    def link(self) -> tuple[str, str] | None:
        return entry_link(self.first)

    @property
    def other_link(self) -> tuple[str, str] | None:
        return entry_link(self.second)


@dataclass(frozen=True)
class Group:
    """Clashes that share a meeting, counted as one: the meetings that overlap one another through a run of pairs on a
    day (A with B, B with C, and C with D make one group of four). `pairs` are earliest first; the first (`lead`) names
    the group, so `key` stays the same while its meetings do. This is the one count of clashes: Today's lines, the
    schedule, the timeline and the menu's count all read groups, never pairs."""

    pairs: tuple[Found, ...]
    members: int

    @property
    def lead(self) -> Found:
        return self.pairs[0]

    @property
    def key(self) -> str:
        return self.lead.key

    @property
    def pair_keys(self) -> list[str]:
        return [f.key for f in self.pairs]

    @property
    def day(self) -> date:
        return self.lead.day

    @property
    def at(self) -> datetime:
        return self.lead.at


@dataclass(frozen=True)
class LeftOut:
    """Two entries on at the same time that make no clash, and why (`reason`): one is called off (`called_off`),
    declined (`declined`), not accepted yet (`not_accepted`), a time window such as a booking or a delivery (`window`)
    or shown as free in its calendar (`free`); they look like one appointment held twice and the person was asked
    (`same_asked`) or it is known (`same`); or the person said the clash is fine (`fine`, named by the caller that
    leaves those out). `day` is the day the later one starts, on the person's clock."""

    first: Timed
    second: Timed
    day: date
    reason: str


def entry_id(entry: Timed) -> str:
    """The id of a meeting among the others on a day: its entry and when it starts."""
    return f"{entry.item.snapshot}#{entry.item.start}"


def groups(found: list[Found], fine: set[str] | frozenset[str] = frozenset()) -> list[Group]:
    """The clashes grouped (a pair the person said is fine is left out first), earliest group first. Pairs are linked
    when they share a meeting on the same day."""
    live = [f for f in found if f.key not in fine]
    parent: dict[tuple[date, str], tuple[date, str]] = {}

    def root(node: tuple[date, str]) -> tuple[date, str]:
        parent.setdefault(node, node)
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    for f in live:
        parent[root((f.day, entry_id(f.second)))] = root((f.day, entry_id(f.first)))
    pairs: dict[tuple[date, str], list[Found]] = {}
    for f in sorted(live, key=lambda f: (f.at, f.key)):
        pairs.setdefault(root((f.day, entry_id(f.first))), []).append(f)
    out = []
    for run in pairs.values():
        members = {entry_id(e) for f in run for e in (f.first, f.second)}
        out.append(Group(tuple(run), len(members)))
    return sorted(out, key=lambda g: (g.at, g.key))


def held_of(view: Any, cfg: Any, entry: Timed) -> Held:
    """What an entry carries of its own, so two are one appointment only by what they share and never by their words:
    the id its source gave the event (or the entry's own key), a booking's confirmation, the input it was made from and
    the sides it is on."""
    from engine import provenance, sides

    item = entry.item
    ids: set[str] = set()
    if item.own:
        record = view.get("event", item.snapshot)
        data = record.data if record is not None else {}
        quoted = code_of((data.get("evidence") or {}).get("quote"))
        ids |= {i for i in (data.get("key"), quoted) if i}
        found = provenance.sides_of_item(view, cfg, "event", item.snapshot) if record is not None else None
        return Held(frozenset(ids), data.get("source") or None, found, f"{item.title} {item.where or ''}")
    snapshot = view.get("snapshot", item.snapshot)
    uid = ((snapshot.data.get("event") or {}).get("uid") if snapshot is not None else None) or None
    kept = view.get("event", item.entry) if item.entry else None
    ids |= {i for i in (uid, kept.data.get("key") if kept is not None else None) if i}
    found = provenance.sides_of_item(view, cfg, "event", item.entry) if kept is not None else None
    if not found:
        served = sides.watch_source_sides(view, cfg, item.source)
        found = frozenset(served) if served else None
    return Held(frozenset(ids), None, found, f"{item.title} {item.where or ''}")


def entry_link(entry: Timed) -> tuple[str, str] | None:
    """The calendar entry record to open for an entry, or none when nothing is kept for it."""
    item = entry.item
    found = item.entry or (item.snapshot if item.own else None)
    return ("event", found) if found else None


def upcoming(store: Any, cfg: Any, now: datetime) -> list[Found]:
    """Every clash from today through the configured days ahead whose later entry hasn't ended, earliest first."""
    today = now.astimezone(zone(cfg)).date()
    found = in_range(store, cfg, now, today, today + timedelta(days=cfg.steward.clashes.days_ahead))
    return [f for f in found if max(f.first.end, f.second.end) > now]


def in_range(store: Any, cfg: Any, now: datetime, first_day: date, last_day: date) -> list[Found]:
    """Every clash among the entries on the days from `first_day` through `last_day`, earliest first, by the same rules
    whatever the range: ended ones are included, and the ones the person said are fine are not left out here (the
    callers choose, through `engine.suggestions.fine_clashes`)."""
    return _scan(store, cfg, now, first_day, last_day, everything=False)[0]


def in_range_with_left_out(
    store: Any, cfg: Any, now: datetime, first_day: date, last_day: date
) -> tuple[list[Found], list[LeftOut]]:
    """The clashes `in_range` gives, and in the same pass the pairs of entries on those days that are on at the same
    time but make no clash, each with its reason (`LeftOut`). A pair the person said is fine is still a clash here; the
    callers that leave those out name them `fine`."""
    return _scan(store, cfg, now, first_day, last_day, everything=True)


def _left_reason(first: Timed, second: Timed, same: dict[frozenset[str], str]) -> str | None:
    """Why two entries on at the same time make no clash, the first rule that holds; none when no rule left them out."""
    pair = (first, second)
    if any(t.item.cancelled for t in pair):
        return "called_off"
    if any(t.declined for t in pair):
        return "declined"
    if any(t.tentative for t in pair):
        return "not_accepted"
    if any(t.item.window for t in pair):
        return "window"
    if any(t.item.free for t in pair):
        return "free"
    return same.get(frozenset({entry_id(first), entry_id(second)}))


def _one_payment_each(view: Any, cfg: Any, entries: list[Timed]) -> list[Timed]:
    """The entries with a payment two calendars hold once, as the schedule draws it (`engine.same_payment`)."""
    from engine.sides import side_of_agenda_item, sides_of_entries

    def sides(entry: Timed) -> frozenset[str]:
        side, kept = side_of_agenda_item(view, cfg, entry.item), entry_link(entry)
        shown = [side] if side else sides_of_entries(view, cfg, [entry.item])
        return same_payment.on_sides(view, cfg, "event", kept[1] if kept else None, shown)

    by_day = defaultdict(list)
    for entry in entries:
        if same_payment.may_be_one(entry.item):
            by_day[entry.item.days[0]].append(entry)
    gone = {
        id(entry)
        for of_day in by_day.values()
        for _, *others in same_payment.one_each(
            cfg,
            sorted(of_day, key=lambda t: same_payment.first_told(t.item)),
            lambda t: (same_payment.where(t.item), t.item.title),
            sides,
        )
        for entry in others
    }
    return [entry for entry in entries if id(entry) not in gone]


def _scan(
    store: Any, cfg: Any, now: datetime, first_day: date, last_day: date, everything: bool
) -> tuple[list[Found], list[LeftOut]]:
    here = zone(cfg)
    view = store.read()
    settings = cfg.steward.clashes
    every = _one_payment_each(
        view, cfg, timed(store, cfg, now, through=last_day, start=first_day, everything=everything)
    )
    # Only what takes the person's time can clash: a reservation, a stay or an event their calendar shows as free is on
    # the schedule and left out here, as is what is called off, declined or not accepted.
    entries = [t for t in every if takes_time(t) and not t.tentative]
    unanswered = entry_same.asked(entry_same.candidates(view, cfg, entries))
    by_id: dict[str, Timed] = {}
    events = []
    for entry in entries:
        key = f"{entry.item.snapshot}#{entry.item.start}"
        by_id[key] = entry
        events.append(
            clash_rules.Event(key, entry.item.source or "own", entry.start, entry.end, "busy", entry.item.where)
        )
    report = clash_rules.clashes(events, float(settings.travel_minutes))
    found = []
    same: dict[frozenset[str], str] = {}
    for clash in report.blocking:
        first, second = by_id[clash.first.id], by_id[clash.second.id]
        if first.start > second.start:
            first, second = second, first
        pair = frozenset({entry_id(first), entry_id(second)})
        if frozenset({entry_same.entry_id(first), entry_same.entry_id(second)}) in unanswered:
            same[pair] = "same_asked"
            continue  # looks like one appointment held twice: asked about, and no clash until the person answers
        if entry_same.linked(view, first, second):
            same[pair] = "same"
            continue  # the person said these are one appointment
        if same_entry(
            first.item.title,
            first.start,
            second.item.title,
            second.start,
            a=held_of(view, cfg, first),
            b=held_of(view, cfg, second),
        ):
            same[pair] = "same"
            continue  # one appointment held twice (it shares an id or its input), not a clash
        later = second.start.astimezone(here)
        overlap = clash.overlap_minutes > 0
        minutes = clash.overlap_minutes if overlap else clash.travel_shortfall_minutes or 0
        found.append(
            Found(
                first,
                second,
                "overlap" if overlap else "travel",
                round(minutes),
                later.date(),
                later,
                round(settings.travel_minutes),
            )
        )
    found.sort(key=lambda f: (f.at, f.key))
    if not everything:
        return found, []
    # The pairs on at the same time that make no clash: every pair of the day's entries whose times overlap and that is
    # not one of the clashes found, with the first rule that leaves it out.
    clashing = {frozenset({entry_id(f.first), entry_id(f.second)}) for f in found}
    left: list[LeftOut] = []
    ordered = sorted(every, key=lambda t: (t.start, t.item.title))
    for n, first in enumerate(ordered):
        for second in ordered[n + 1 :]:
            if second.start >= first.end:
                break
            if entry_id(first) == entry_id(second) or frozenset({entry_id(first), entry_id(second)}) in clashing:
                continue
            reason = _left_reason(first, second, same)
            if reason is not None:
                left.append(LeftOut(first, second, second.start.astimezone(here).date(), reason))
    return found, left
