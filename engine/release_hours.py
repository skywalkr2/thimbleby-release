"""Work the assistant releases on its own keeps the person's hours (design 6.35).

A line the assistant or a rule adds to Today by itself, whose cause came in outside working hours or inside quiet
hours, is held back until the next moment that is inside the one and outside the other. What waited arrives together:
the lines keep their place, and one row says how many of them waited. Reads only; nothing here changes a record.

Never held: a reminder the person set (it fires at the time chosen, held only by quiet hours, `engine.reminder_lines`),
anything made from the person's own note (they are present), the person's own setup in progress, lines that report a
stop (a restart waiting, a paused account, a failed run), and lines with no moment of arrival (a date passing, a count
that builds over days). A line is held only when its kind is in `HELD_KINDS`."""

from __future__ import annotations

import json
from collections.abc import Callable, Collection
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from engine import reminder_lines, sides
from engine.legacy_names import private_dir
from engine.plugin_api import TODAY_GROUPS
from engine.reminders import release_at
from engine.state_file import changing, write_whole

#: The lines the assistant or a rule adds on its own, each with an arrival time (see `cause`).
HELD_KINDS = frozenset(
    {
        "decision",
        "question",
        "who_is",
        "owner",
        "moved",
        "held",
        "go",
        "refused",
        "review",
        "reply",
        "learned",
        "unfiled",
        "since_yesterday",
    }
)

#: The line that says how many lines waited for the person's hours.
AWAY = "away"

#: Where the moment the person last asked to see what was held is kept, on this computer alone.
_ASKED_FILE = "held-shown.json"


def show_now(store: Any, now: datetime) -> None:
    """Show what came in up to now without waiting for the person's hours. What comes in later still waits."""
    path = private_dir(store.path.parent) / _ASKED_FILE
    with changing(path):
        write_whole(path, json.dumps({"at": now.isoformat()}))


def asked_to_show(store: Any) -> datetime | None:
    """The moment the person last asked to see what was held, or None when they never did."""
    try:
        raw = (private_dir(store.path.parent) / _ASKED_FILE).read_text(encoding="utf-8")
        return _moment(json.loads(raw).get("at"))
    except (OSError, ValueError, AttributeError):
        return None


def _moment(stamp: Any) -> datetime | None:
    """A stored time with a time of day as a moment with a zone; a day alone, or anything else, is none."""
    if not isinstance(stamp, str) or "T" not in stamp:
        return None
    try:
        at = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def _from_request(req: Any, sources: dict[str, Any]) -> datetime | None:
    """When the cause of a line made for a request came in: the input's own received time, else when the request was
    made. None for the person's own note, whose line is never held."""
    d = req.data
    if d.get("origin") == "pm":
        return None
    source = sources.get(d.get("source") or "") or {}
    if d.get("origin") == "input":
        received = _moment(source.get("received_at"))
        if received is not None:
            return received
    return _moment(d.get("created_at"))


def _of_own_request(reader: Any, requests: Any, by_changeset: Any, kind: str, record_id: str) -> bool:
    """Whether a record was made by work the person started themselves, as its first entry says."""
    entries = reader.ledger(kind=kind, record_id=record_id)
    if not entries:
        return False
    request = requests.get(entries[0]["request"] or "") or by_changeset.get(entries[0]["changeset"] or "")
    return request is not None and request.data.get("origin") == "pm"


def _records_of(line: Any) -> list[tuple[str, str]]:
    """The records a line without a run of its own stands for: its question or questions, then its to-dos."""
    asked = [line.question] if line.question else list(getattr(line, "questions", None) or [])
    return [("question", i) for i in asked] + [("action", i) for i in getattr(line, "actions", None) or []]


def _source_of(reader: Any, kind: str, record_id: str) -> str | None:
    """The input a question or a to-do came from; a question about a to-do with none of its own has the to-do's."""
    record = reader.get(kind, record_id)
    data = record.data if record is not None else {}
    if data.get("source") or kind != "question":
        return data.get("source")
    about = (data.get("resolves") or {}).get("action")
    action = reader.get("action", about) if about else None
    return action.data.get("source") if action is not None else None


def causes(
    lines: list[Any],
    reader: Any,
    requests: Any,
    by_changeset: Any,
    sources: dict[str, Any],
    mine: Callable[[], set[str]] | None = None,
    at_once: Collection[str] = (),
) -> dict[str, datetime]:
    """The moment each line's cause came in, by the line's key, for the lines the assistant added on its own. A line
    made from something the person handed in has none: a question, a reply owed or a run whose source is theirs, or
    whose record their own request made. `mine` gives the sources the person's own hand-ins made, when the caller can
    say them without reading every request; `at_once` the keys of lines that count several things, one of them the
    person's."""

    def own_notes() -> set[str]:
        if mine is not None:
            return mine()
        return {r.data["source"] for r in requests.values() if r.data.get("origin") == "pm" and r.data.get("source")}

    found_mine: set[str] | None = None

    def is_mine(source: str | None) -> bool:
        nonlocal found_mine
        if not source:
            return False
        if found_mine is None:
            found_mine = own_notes()
        return source in found_mine

    found: dict[str, datetime] = {}
    for line in (one for each in lines for one in (each, *sides.asked_with(each))):
        if line.kind not in HELD_KINDS or line.key in at_once:
            continue
        request = requests.get(line.request or "") or by_changeset.get(line.changeset or "")
        if request is not None and request.data.get("approval") == "granted":
            continue  # work the person gave their go to is what they asked for, so it shows when it is done
        if request is not None:
            if is_mine(request.data.get("source")):
                continue
            at = _from_request(request, sources)
        else:
            about = _records_of(line)
            of = [(kind, i, _source_of(reader, kind, i)) for kind, i in about]
            if any(
                is_mine(source) or (not source and _of_own_request(reader, requests, by_changeset, kind, i))
                for kind, i, source in of
            ):
                continue
            source = of[0][2] if of else None
            received = _moment((sources.get(source or "") or {}).get("received_at")) if source else None
            at = received or _moment(line.since)
        if at is not None:
            found[line.key] = at
    return found


def hours_of(view: Any, cfg: Any, side: str | None) -> str:
    """Which hours a side keeps: `working` (the person's working hours, outside quiet hours) or `any` (any time outside
    quiet hours). A line on no side keeps the working hours, unless the workspace has no side but Personal, when
    it is the person's own life."""
    project = cfg.workspace.project
    personal = sides.personal_project(view, cfg)
    if side is None:
        return project.personal_hours if personal and len(sides.side_ids(view, cfg)) == 1 else "working"
    if side == personal:
        return project.personal_hours
    entry = next((e for e in project.sides if e.project == side), None)
    return entry.hours if entry is not None else "working"


def _wait(
    cause: datetime | None, line: Any, reader: Any | None, cfg: Any, working: Any, any_time: Any
) -> tuple[datetime, datetime, str | None] | None:
    """When a line that came in at `cause` is let through by the hours of its side, with that cause and side; None for
    a line that never waits."""
    if cause is None:
        return None
    side = sides.side_alone(reader, cfg, line) if reader is not None else None
    rules = any_time if reader is not None and hours_of(reader, cfg, side) == "any" else working
    return release_at(cause, rules.tz, rules.quiet, rules.working), cause, side


def keep_hours(
    lines: list[Any],
    caused: dict[str, datetime],
    cfg: Any,
    now: datetime,
    make_row: Callable[..., Any],
    held: list[datetime] | None = None,
    reader: Any | None = None,
    held_sides: list[str | None] | None = None,
    asked_for: datetime | None = None,
) -> list[Any]:
    """The lines whose hours have come, and one `away` row counting those that waited and were released today (the
    person's day, so the row goes with it). A line is held while its cause's release moment is still ahead; when `held`
    is given, the release moment of each line still held is added to it. The row's `at` is when the first of them came
    in, so the screen can show what came in from then until the hours began. Each line keeps the hours of its side
    (`reader` finds it; `held_sides` gets the side of each line added to `held`, in the same order): Personal's by
    default any time outside quiet hours, a work side's the working hours. A line that asks for several messages at once
    (`sides.asked_with`) shows as soon as the first of them would alone, each by its own side's hours. What came in up
    to `asked_for`, when the person asked to see what was held, is shown and never counted as having waited."""
    r = reminder_lines.rules(cfg)
    own = replace(r, working=None)
    today = now.astimezone(r.tz).date()
    shown: list[Any] = []
    arrived: list[datetime] = []
    causes_in: list[datetime] = []
    groups: list[str] = []
    for line in lines:
        waits = [_wait(caused.get(one.key), one, reader, cfg, r, own) for one in (line, *sides.asked_with(line))]
        if None in waits:
            shown.append(line)
            continue
        released, cause, side = min((w for w in waits if w is not None), key=lambda w: w[:2])
        if asked_for is not None and cause <= asked_for:
            shown.append(line)
            continue
        if released > now:
            if held is not None:
                held.append(released)
                if held_sides is not None:
                    held_sides.append(side)
            continue
        shown.append(line)
        if released > cause and released.astimezone(r.tz).date() == today:
            arrived.append(released)
            causes_in.append(cause)
            groups.append(line.group)
    if arrived:
        # The row sits at the top of the first group any of them is in, below only what reports a stop.
        first = min(groups, key=TODAY_GROUPS.index)
        shown.append(
            make_row(
                key=AWAY,
                group=first,
                kind=AWAY,
                count=len(arrived),
                since=min(arrived).isoformat(),
                at=min(causes_in).isoformat(),
            )
        )
    return shown
