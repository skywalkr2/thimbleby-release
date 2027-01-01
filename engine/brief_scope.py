"""The brief for one side (design 6.32): what a brief built for every side keeps when a side is chosen.

A side's brief comes from that side's scope alone, and every part of it follows the same scope:
- **A line:** kept when the record it opens is on the side (its projects, else the sides its source serves). A line
  that opens no record is kept only when it counts the side's own Today lines (`queue`, which the side's own queue
  holds, as a line's key or a clash its line `holds`). Any other line, whose scope can't be told, is left out.
- **Related lines:** kept by the same rule. A consequence that names another side's record is left out, and the change
  it hangs on stays.
- **Clashes:** a clash is the side's when both its meetings are on it (an entry is on a side by the event the app
  keeps for it, else by the sources its calendar serves). The others are left out before the clashes are grouped, so
  the side's clash lines, its count of clashes on Today, a moved meeting's clash consequences and the revision never
  follow a meeting on another side. A counted clash links by its own key, which Today's line for its run holds, never
  by a key that names another side's meeting. Today itself still shows a clash between two sides under each of them.
- **Coverage:** the sources assigned to the side or shared with it (the side is among `sides.watch_source_sides`). A
  source whose scope is unknown is left out, even when the person has only one side, and so is mail that came in for no
  one source. Readiness, the gaps, the earliest check and what waits are worked out again from what is kept.

- **The week's goals:** a goal is kept when its existing side assignment places it on the side (a confirmed goal by
  the record its offer was built from, a proposed one by its to-do). A goal nothing places is left out. Asking for
  goals, and the message to whoever the person reports to, are for every side, so a side's brief carries neither. Its
  goals are read-only: confirming or changing them replaces the whole week's list, which only the brief for every side
  shows.

Lines are kept before each section is counted, so a section's "more" counts the side's lines alone. The quiet claim and
the revision follow what the side's brief holds, so a change on another side never offers an update here. The
unassigned choice keeps the records on no side and the sources that serve none. Reads only."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

from engine import brief_coverage, provenance, sides, week_plan


def record_on(view: Any, cfg: Any, link: tuple[str, str] | None, side: str) -> bool:
    """Whether the record a link opens is on the side (for the unassigned choice, on no side)."""
    if not link:
        return False
    record = view.get(*link)
    if record is None:
        return False
    found = provenance.sides_of_data(view, cfg, record.data)
    if side == sides.UNASSIGNED:
        return not found
    return bool(found) and side in found


def line_scope(view: Any, cfg: Any, side: str, on_today: set[str]) -> Callable[[Any], Any]:
    """What keeps a line on the side: the line with only its related lines that are on it too, or None to leave it out.
    `on_today` is the keys of the side's own Today lines and of the clashes they hold."""

    def kept(line: Any) -> bool:
        if line.link:
            return record_on(view, cfg, line.link, side)
        return bool(line.queue) and line.queue in on_today

    def scope(line: Any) -> Any:
        if not kept(line):
            return None
        return replace(line, related=[r for r in line.related if kept(r)])

    return scope


def _serves(view: Any, cfg: Any, source: str, side: str) -> bool:
    served = sides.watch_source_sides(view, cfg, source)
    return not served if side == sides.UNASSIGNED else side in served


def entry_on(view: Any, cfg: Any, item: Any, side: str) -> bool:
    """Whether a calendar entry is on the side: by the event record the app keeps for it, else by the sides its
    calendar serves. An entry with neither is on no side."""
    kept = item.snapshot if item.own else item.entry
    if kept and view.get("event", kept) is not None:
        return record_on(view, cfg, ("event", kept), side)
    if item.source:
        return _serves(view, cfg, item.source, side)
    return side == sides.UNASSIGNED


def clashes(view: Any, cfg: Any, found: list[Any], side: str) -> list[Any]:
    """The clashes whose two meetings are both on the side. A clash with another side's meeting is left out before
    the clashes are grouped, so nothing the side's brief counts, names or links follows a meeting on another side."""
    return [f for f in found if entry_on(view, cfg, f.first.item, side) and entry_on(view, cfg, f.second.item, side)]


def coverage(view: Any, cfg: Any, found: brief_coverage.Coverage, side: str) -> brief_coverage.Coverage:
    """The coverage of the side's sources only, with its readiness, gaps, earliest check and what waits worked out
    again."""
    rows = [r for r in found.sources if _serves(view, cfg, r.source, side)]
    if not rows:
        return brief_coverage.Coverage()
    gaps = [r.source for r in rows if r.status != "current"]
    checks = [r.last_checked_at for r in rows if r.last_checked_at]
    return brief_coverage.Coverage(
        state="preparing" if gaps else "ready",
        sources=rows,
        gaps=gaps,
        checked_by=min(checks, key=brief_coverage.moment) if checks else None,  # type: ignore[arg-type]
        unprocessed=sum(r.unprocessed for r in rows),
        new_unprocessed=0,
    )


def goals(view: Any, cfg: Any, person: str | None, found: Any, side: str) -> Any:
    """The week's goals that are on the side, or None when none is. Asking for goals is left to the brief for every
    side."""
    if found is None:
        return None
    confirmed: list[str] = []
    if found.confirmed and side != sides.UNASSIGNED:
        confirmed = week_plan.goals_on_sides(view, cfg, person, found.first, {side}, strict=True)
    pairs = [(g, s) for g, s in zip(found.proposed, found.proposed_sides, strict=False) if s is not None and s == side]
    if not confirmed and not pairs:
        return None
    return replace(
        found,
        goals=confirmed,
        proposed=[g for g, _ in pairs],
        proposed_sides=[s for _, s in pairs],
        changed={w: change for w, change in found.changed.items() if w in {*confirmed, *(g for g, _ in pairs)}},
        offer=found.offer if pairs else "none",
        offer_estimate_usd=found.offer_estimate_usd if pairs else None,
        can_offer=False,
        editable=False,
    )
