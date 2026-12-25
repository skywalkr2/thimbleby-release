"""Days people don't work (design 5.1, 6.7), read from the records by plain rules; no AI.

A team's days off are the holidays of its calendar (the workspace's calendar when the team names none; a language with
no calendar has none), the weekdays of the workspace's working week that the team doesn't work (`Team.working_days`),
and the team's own closures (`Team.days_off`). A person's are their teams' (the team on their record, and any team that
lists them as a member) and their own `away` periods. The weekly rest days of the workspace's own week are never
listed: every screen and the date reader already know them, and listing them would bury the days really off.

The functions only report; they never decide what a due date should be. Each answer is a list of (day, reason) in day
order, a day once with the reasons joined, and the reason is words for a reader ("Thanksgiving", "closed for the move").
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Any

from engine import written_dates
from engine.config.schema import WEEKDAYS
from engine.due_phrases import Holiday, holiday_date, load_holidays

#: What a day is called when its record gives no label.
CLOSED = "closed"
AWAY = "away"
NOT_WORKED = "not a working day for the team"

#: How far ahead `back_on` looks for the day a person is back.
_SEARCH_DAYS = 400

#: Small words a holiday's name keeps in lower case when it is written for a reader.
_SMALL = frozenset({"of", "the", "and", "a", "in", "on"})


def holiday_label(names: tuple[str, ...]) -> str:
    """A holiday's first name written for a reader ("martin luther king jr. day" is "Martin Luther King Jr. Day")."""
    words = (names[0] if names else "").split()
    return " ".join(w if (i and w in _SMALL) else w[:1].upper() + w[1:] for i, w in enumerate(words))


def _days(first: date, last: date) -> Iterable[date]:
    for n in range((last - first).days + 1):
        yield first + timedelta(days=n)


def _workspace_week(cfg: Any) -> list[int]:
    from engine.schedule import work_days

    return work_days(cfg)


def workspace_calendar(cfg: Any) -> str:
    """The workspace's holiday calendar (a language tag; empty when the language has none)."""
    return _calendar_of(cfg, None)


def _calendar_of(cfg: Any, team: Any) -> str:
    tag = (team.data.get("holiday_calendar") if team is not None else None) or cfg.language.holiday_calendar
    return str(tag or cfg.workspace.language or "")


@dataclass(frozen=True)
class SideHoliday:
    """One holiday of the workspace's calendar as a side sees it: `name` is what the side's choice is kept under,
    `label` its name for a reader, `observed` whether the side takes it off, and `chosen` whether that is the person's
    own choice for the side (otherwise it follows the calendar)."""

    name: str
    label: str
    observed: bool
    chosen: bool


def side_calendar(cfg: Any, side: Mapping[str, Any] | None) -> tuple[Holiday, ...]:
    """The workspace calendar's holidays as a side keeps them: each one the person chose for the side (`Project.
    holidays`) is taken off or worked as they chose, the rest as the calendar has them. A side's choices change only
    whether a day is off, never which days the date reader knows by name."""
    return as_side_keeps(load_holidays(_calendar_of(cfg, None)), side)


def as_side_keeps(holidays: Iterable[Holiday], side: Mapping[str, Any] | None) -> tuple[Holiday, ...]:
    """`holidays` with each one the person chose for `side` taken off or worked as they chose."""
    chosen = (side or {}).get("holidays") or {}
    return tuple(replace(h, off=bool(chosen[h.names[0]])) if h.names and h.names[0] in chosen else h for h in holidays)


def side_holidays(cfg: Any, side: Mapping[str, Any] | None) -> list[SideHoliday]:
    """Every holiday of the workspace's calendar with whether the side takes it off and whether the person chose that
    for it, in the calendar's order. Named days nobody takes off (Halloween) are listed only when the person chose to
    take one off."""
    chosen = (side or {}).get("holidays") or {}
    found: list[SideHoliday] = []
    for base, kept in zip(load_holidays(_calendar_of(cfg, None)), side_calendar(cfg, side), strict=True):
        name = base.names[0] if base.names else ""
        if not name or (not base.off and name not in chosen):
            continue
        found.append(SideHoliday(name, holiday_label(base.names), kept.off, name in chosen))
    return found


def holidays_off(
    cfg: Any, team: Any | None, start: date, end: date, side: Mapping[str, Any] | None = None
) -> list[tuple[date, str]]:
    """The holidays from `start` to `end` (both included) that a team takes off, in day order, each with its name for a
    reader; the workspace's own holidays when `team` is None, as `side` (a work side's record data) keeps them when one
    is given."""
    found: list[tuple[date, str]] = []
    calendar = side_calendar(cfg, side) if team is None and side is not None else load_holidays(_calendar_of(cfg, team))
    for year in range(start.year, end.year + 1):
        for holiday in calendar:
            if not holiday.off:
                continue
            try:
                day = holiday_date(holiday, year)
            except ValueError:
                continue
            if start <= day <= end:
                found.append((day, holiday_label(holiday.names)))
    return sorted(found)


def team_non_working(view: Any, cfg: Any, team_id: str, start: date, end: date) -> list[tuple[date, str]]:
    """The days from `start` to `end` (both included) a team doesn't work, each with why. Empty for a team that isn't
    there."""
    team = view.get("team", team_id)
    if team is None or end < start:
        return []
    found: dict[date, list[str]] = {}

    def add(day: date, reason: str) -> None:
        if start <= day <= end and reason not in found.setdefault(day, []):
            found[day].append(reason)

    for day, reason in holidays_off(cfg, team, start, end):
        add(day, reason)
    own = team.data.get("working_days")
    if own:
        worked = {WEEKDAYS.index(d) for d in own}
        week = _workspace_week(cfg)
        for day in _days(start, end):
            if day.weekday() in week and day.weekday() not in worked:
                add(day, NOT_WORKED)
    for closure in team.data.get("days_off") or []:
        first = date.fromisoformat(str(closure["start"]))
        last = date.fromisoformat(str(closure.get("end") or closure["start"]))
        for day in _days(max(first, start), min(last, end)):
            add(day, (closure.get("label") or "").strip() or CLOSED)
    return [(day, ", ".join(found[day])) for day in sorted(found)]


#: Read a person's teams for no one side's work (their own oversight): the team on their record counts whatever it was
#: said to hold for.
EVERY_SIDE: Any = object()


def teams_of(view: Any, person_id: str, side: Any = EVERY_SIDE) -> list[str]:
    """The teams a person is in: the one on their own record, and any team that lists them as a member. For work on a
    `side`, the team on the record of a person on two sides counts only when it was said to hold for that side
    (`person_facts.holds_for`); a team that lists them as a member is the team's own word and always counts."""
    from engine import person_facts

    person = view.get("person", person_id)
    if person is None:
        return []
    holds = side is EVERY_SIDE or person_facts.holds_for(person.data, side)
    found = [person.data["team"]] if person.data.get("team") and holds else []
    found += [t.id for t in view.list("team") if person_id in (t.data.get("members") or []) and t.id not in found]
    return [t for t in found if view.get("team", t) is not None]


def kinds(
    view: Any, cfg: Any, person_id: str, start: date, end: date, side: Any = EVERY_SIDE
) -> list[tuple[date, str, str]]:
    """(day, whose, reason) for each reason a person is off from `start` to `end`: `whose` is "team" for a team's day
    off and "own" for the person's own away period."""
    person = view.get("person", person_id)
    if person is None or end < start:
        return []
    found: list[tuple[date, str, str]] = []
    for team_id in teams_of(view, person_id, side):
        found += [(day, "team", reason) for day, reason in team_non_working(view, cfg, team_id, start, end)]
    for period in person.data.get("away") or []:
        first = date.fromisoformat(str(period["start"]))
        # A period with no return date runs on until one comes, so it covers every day asked about from its first.
        last = end if period.get("open") else date.fromisoformat(str(period.get("end") or period["start"]))
        label = (period.get("label") or "").strip() or AWAY
        if period.get("open"):
            label = f"{label} since {first.month}/{first.day}, no return date given"
        found += [(day, "own", label) for day in _days(max(first, start), min(last, end))]
    return found


def non_working(view: Any, cfg: Any, person_id: str, start: date, end: date) -> list[tuple[date, str]]:
    """The days from `start` to `end` (both included) a person doesn't work: their teams' days off and their own away
    periods, each day once with its reasons. Empty for someone who isn't there."""
    found: dict[date, list[str]] = {}
    for day, _, reason in kinds(view, cfg, person_id, start, end):
        if reason not in found.setdefault(day, []):
            found[day].append(reason)
    return [(day, ", ".join(found[day])) for day in sorted(found)]


def not_worked(view: Any, cfg: Any, person_id: str | None, start: date, end: date) -> set[date]:
    """The days from `start` to `end` (both included) the person using the app doesn't work: the workspace's holidays,
    their teams' days off and their own away periods. Weekly rest days are the working week's to say."""
    if end < start:
        return set()
    off = {day for day, _ in holidays_off(cfg, None, start, end)}
    return off | ({day for day, _ in non_working(view, cfg, person_id, start, end)} if person_id else set())


def off_on(view: Any, cfg: Any, person_id: str, day: date, name: str, side: Any = EVERY_SIDE) -> str | None:
    """Words saying why a person is off on a day ("Sam's team is off on Thu 11/26 (Thanksgiving)", "Sam is away on Thu
    11/26 (vacation)"), or None when they work that day. `name` is how the person is named in the words."""
    found = kinds(view, cfg, person_id, day, day, side)
    if not found:
        return None
    when = f"{day.strftime('%a')} {day.month}/{day.day}" + (
        "" if day.year == written_dates.present_day().year else f"/{day.year}"
    )
    team = [r for _, whose, r in found if whose == "team"]
    own = [r for _, whose, r in found if whose == "own"]
    parts = []
    if team:
        parts.append(f"{name}'s team is off on {when} ({', '.join(dict.fromkeys(team))})")
    if own:
        parts.append(f"{name} is away on {when} ({', '.join(dict.fromkeys(own))})")
    return "; ".join(parts)


def back_on(view: Any, cfg: Any, person_id: str, day: date) -> date | None:
    """The first working day after a day a person is off (away, or on a holiday or closure of their team's), or None
    when they work that day. A weekly rest day of the workspace's week is no working day. A person away with no end in
    sight is back the day after the last day searched."""
    if not kinds(view, cfg, person_id, day, day):
        return None
    week = _workspace_week(cfg)
    end = day + timedelta(days=_SEARCH_DAYS)
    off = {d for d, _ in non_working(view, cfg, person_id, day, end)}
    for n in range(1, _SEARCH_DAYS + 1):
        later = day + timedelta(days=n)
        if later not in off and later.weekday() in week:
            return later
    return end + timedelta(days=1)


def open_since(view: Any, person_id: str, day: date) -> date | None:
    """The first day of the person's away period with no return date that covers `day`, or None. While one does, no
    return day is known: `back_on` still gives a day to plan from, which is never a day to say they are back."""
    person = view.get("person", person_id)
    if person is None:
        return None
    firsts = [
        date.fromisoformat(str(p["start"]))
        for p in person.data.get("away") or []
        if p.get("open") and date.fromisoformat(str(p["start"])) <= day
    ]
    return min(firsts, default=None)


def week_days_off(view: Any, cfg: Any, person_id: str | None, start: date, end: date) -> list[tuple[date, str]]:
    """The days from `start` to `end` that are days off on the workspace's working week: the workspace's holidays and
    the holidays and closures of the person's teams (their own away periods are not listed: the week ahead says them
    as routines paused). Weekly rest days are left out. Each day once, in day order, with its reasons."""
    if end < start:
        return []
    week = _workspace_week(cfg)
    found: dict[date, list[str]] = {}
    pairs = list(holidays_off(cfg, None, start, end))
    if person_id is not None:
        pairs += [(d, reason) for d, whose, reason in kinds(view, cfg, person_id, start, end) if whose == "team"]
    for day, reason in sorted(pairs):
        if day.weekday() in week and reason not in found.setdefault(day, []):
            found[day].append(reason)
    return [(day, ", ".join(found[day])) for day in sorted(found)]


def working_days_between(cfg: Any, start: date, end: date, off: Iterable[date]) -> int:
    """How many days from `start` to `end` (both included) fall on the workspace's working week and are not in `off`."""
    week = _workspace_week(cfg)
    skip = set(off)
    return sum(1 for d in _days(start, end) if d.weekday() in week and d not in skip)


def _runs(days: list[tuple[date, str]]) -> list[tuple[date, date, str]]:
    """Consecutive days with the same reason as one run."""
    runs: list[tuple[date, date, str]] = []
    for day, reason in days:
        if runs and runs[-1][2] == reason and runs[-1][1] + timedelta(days=1) == day:
            runs[-1] = (runs[-1][0], day, reason)
        else:
            runs.append((day, day, reason))
    return runs


def said(runs: list[tuple[date, date, str]]) -> str:
    """Runs of days off as words for a reader: "2026-11-26 (Thursday): Thanksgiving; 2026-12-21 to 2026-12-24: away"."""
    parts = []
    for first, last, reason in runs:
        when = (
            f"{first.isoformat()} ({first.strftime('%A')})"
            if first == last
            else f"{first.isoformat()} to {last.isoformat()}"
        )
        parts.append(f"{when}: {' '.join(reason.split())}")
    return "; ".join(parts)


def packet_section(view: Any, cfg: Any, today: date, people: Iterable[str], names: dict[str, str]) -> str:
    """The days off ahead of the people an input names, for the request part of a packet; empty when the setting is
    zero or none of them has a day off in the next `steward.dates.days_off_weeks` weeks. The assistant reads it to give
    each to-do the working day that fits its owner; nothing here chooses a date."""
    from engine.origin import marked_words, written_from_outside

    weeks = cfg.steward.dates.days_off_weeks
    if weeks <= 0:
        return ""
    last = today + timedelta(weeks=weeks)
    lines = []
    for pid in sorted(people):
        days = non_working(view, cfg, pid, today, last)
        if days:
            words = said(_runs(days))
            person = view.get("person", pid)
            if person is not None and written_from_outside(view, person, "away"):
                words = marked_words(pid, words)  # an away period read from someone's mail: its words are outside
            lines.append(f"- {pid} {names.get(pid, pid)}: {words}")
    if not lines:
        return ""
    head = (
        f"Days off ahead (until {last.isoformat()}) for the people this input names; "
        "give a to-do the working day that fits its owner:"
    )
    return "\n".join([head, *lines])
