"""Which suggestion lines show on Today and which wait for the brief (design 6.32, the attention budget).

A suggestion is a line the assistant offers rather than something that is due: a follow-up that has gone unanswered,
to-dos nobody has touched, items filed under no project. `engine.attention` decides,
from explicit inputs, which of them interrupt: held back when put off ("Not now") and unchanged, or below the
importance threshold; saved for the brief in quiet hours or past the day's cap; the most important first. This module
gathers those inputs from the settings (`steward.attention`, the quiet hours under `steward.reminders`) and the
records, and records a "Not now". Everything else on Today is never held back here.

"Not now" is a `suggestion_dismissed` signal whose note names the line and what it was when put off. It stays off until
something about the suggestion changes (its change key), and taking it back makes it show again. The day's cap counts
what shows and what the person put off or chose something about today. A pattern line and a stale line carry choices
(`engine.patterns`); "Leave it" keeps a line off the way "Not now" does.

A snooze is the same signal with a day in its note (`until`): the line it names stays off until that day, whatever
changes, and taking it back makes it show again. A snooze is not a "Not now" on a suggestion: it does not count toward
the day's cap. "Not now" on a question (`QUESTIONS`) and on any other line that waits (`line_ways.LATER`) is a snooze,
so the line comes back by itself; one that stands for several things comes back at once when it holds something new.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from typing import Any

from engine import attention, attention_learning, learn, line_ways, patterns
from engine.storage import WriteContext
from engine.today import zone

#: The kinds of Today line that are suggestions, in the settings' own names (`steward.attention.importance`).
KINDS = ("escalate", "stale", "unfiled", "area", "pattern")
#: The kinds of line that ask the person something and that Not now takes off Today for `question_again_days`: a step
#: that waits for their yes, who something is from, and whether two are one person. They
#: come back by themselves, and nothing changes meanwhile.
QUESTIONS = ("held", "endings", "whose", "same_person")
TAKEN_BACK = "taken back"


@dataclass(frozen=True)
class Split:
    """The queue's lines split by the attention rules: what shows now, and the suggestions saved for the brief."""

    shown: list[Any]
    digest: list[Any]


def change_key(line: Any) -> str:
    """What about a suggestion line counts as a change: when it differs from what was put off, the line comes back."""
    if line.kind == "escalate":
        return f"{','.join(sorted([*line.questions, *line.actions]))}:{line.count}"
    if line.kind == "stale":
        return ",".join(sorted(line.actions))
    if line.kind == "backup":
        return line.state  # the nudge to pick a folder, put off only while nothing but the folder is missing
    return str(line.count)  # a pattern: how many times it has happened


def importance(cfg: Any, kind: str) -> float:
    return float(getattr(cfg.steward.attention.importance, kind))


def _note(line: Any) -> str:
    return json.dumps({"kind": line.kind, "subject": line.key, "change": change_key(line)})


def dismissed(view: Any) -> dict[tuple[str, str], str]:
    """What the person put off and hasn't taken back: (kind, line key) to the change key it had."""
    found: dict[tuple[str, str], str] = {}
    for signal in sorted(view.list("signal"), key=lambda s: int(s.id.rpartition("-")[2])):
        if signal.data["kind"] != "suggestion_dismissed" or signal.data.get("note") in (None, TAKEN_BACK):
            continue
        try:
            said = json.loads(signal.data["note"])
            if said.get("until"):
                continue  # a snooze, read by `snoozed`
            found[(said["kind"], said["subject"])] = said["change"]
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    # A choice to leave a suggestion keeps it away the same way.
    return {**found, **patterns.stays_off(view)}


def put_off_at(view: Any, kind: str, subject: str) -> datetime | None:
    """When the person last put this line off and hasn't taken it back, or None."""
    when = None
    for signal in sorted(view.list("signal"), key=lambda s: int(s.id.rpartition("-")[2])):
        if signal.data["kind"] != "suggestion_dismissed" or signal.data.get("note") in (None, TAKEN_BACK):
            continue
        try:
            said = json.loads(signal.data["note"])
        except (ValueError, TypeError):
            continue
        if (
            isinstance(said, dict)
            and not said.get("until")
            and (said.get("kind"), said.get("subject")) == (kind, subject)
        ):
            when = datetime.fromisoformat(signal.data["at"])
    return when


def fine_clashes(view: Any) -> set[str]:
    """The clash lines the person said are fine and hasn't taken back: their line keys. A clash key names both entries
    and the day, so a clash between other entries, or on another day, still shows."""
    found: set[str] = set()
    for signal in view.list("signal"):
        note = signal.data.get("note")
        if signal.data["kind"] != "suggestion_dismissed" or note in (None, TAKEN_BACK):
            continue
        try:
            said = json.loads(note)
        except ValueError:
            continue
        if isinstance(said, dict) and said.get("kind") == "clash":
            found.add(str(said["subject"]))
            # A group of clashes said to be fine: every pair that made it, so none comes back as a group of its own.
            found.update(str(k) for k in said.get("covers", []))
    return found


def snoozed_by(view: Any, today: date) -> dict[str, tuple[date, str]]:
    """The lines the person snoozed that are still off today and not taken back: line key to the day it comes back and
    the signal that holds it (which `take_back` undoes)."""
    found: dict[str, tuple[date, str]] = {}
    for signal in sorted(view.list("signal"), key=lambda s: int(s.id.rpartition("-")[2])):
        if signal.data["kind"] != "suggestion_dismissed" or signal.data.get("note") in (None, TAKEN_BACK):
            continue
        try:
            said = json.loads(signal.data["note"])
            until = date.fromisoformat(str(said["until"]))
            found[said["subject"]] = (until, signal.id)
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return {key: held for key, held in found.items() if held[0] > today}


def off_now(view: Any, today: date) -> Callable[[Any], bool]:
    """Whether a line is off Today because the person put it off, and it is still only what it was then."""
    held = snoozed_by(view, today)

    def off(line: Any) -> bool:
        if line.kind not in (*QUESTIONS, *line_ways.LATER, line_ways.DATED) or line.key not in held:
            return False
        said = json.loads(view.get("signal", held[line.key][1]).data["note"])
        return line_ways.put_off_still(line, said.get("holds") or [])

    return off


def snoozed(view: Any, today: date) -> dict[str, date]:
    """The lines the person snoozed that are still off today and not taken back: line key to the day it comes back."""
    return {key: until for key, (until, _) in snoozed_by(view, today).items()}


def _put_off_today(view: Any, cfg: Any, now: datetime) -> tuple[datetime, ...]:
    here = zone(cfg)
    today = now.astimezone(here).date()
    moments = []
    for signal in view.list("signal"):
        if (
            signal.data["kind"] not in ("suggestion_dismissed", "suggestion_chosen")
            or signal.data.get("note") == TAKEN_BACK
        ):
            continue
        if '"until"' in str(signal.data.get("note")):
            continue  # a snooze doesn't use up the day's cap
        at = datetime.fromisoformat(str(signal.data["at"]))
        at = at if at.tzinfo else at.replace(tzinfo=UTC)
        if at.astimezone(here).date() == today and at <= now:
            moments.append(at)
    return tuple(moments)


def split(cfg: Any, view: Any, lines: list[Any], now: datetime) -> Split:
    """The lines with the suggestions among them sorted by the attention rules. A line that isn't a suggestion is shown;
    a suggestion put off, or below the threshold, is dropped; one saved for the brief goes to the digest."""
    settings = cfg.steward.attention
    put_away = off_now(view, now.astimezone(zone(cfg)).date())
    lines = [line for line in lines if not put_away(line)]
    taught = attention_learning.verdicts(cfg)
    # What the person chose after being asked: a kind is kept for the brief, or not offered at all.
    stopped = [line for line in lines if line.kind in KINDS and taught.get(line.kind) == attention_learning.STOPPED]
    quieted = [line for line in lines if line.kind in KINDS and taught.get(line.kind) == attention_learning.QUIET]
    gone = {id(line) for line in stopped + quieted}
    suggested = [line for line in lines if line.kind in KINDS and id(line) not in gone]
    if not suggested and not quieted:
        return Split([line for line in lines if id(line) not in gone], [])
    reminders = cfg.steward.reminders
    quiet = (
        attention.QuietHours(time.fromisoformat(reminders.quiet_start), time.fromisoformat(reminders.quiet_end))
        if settings.quiet
        else None
    )
    here = zone(cfg)
    decisions = attention.admit(
        [attention.Suggestion(line.kind, importance(cfg, line.kind), change_key(line), line.key) for line in suggested],
        now,
        here,
        attention.DailyCap(settings.daily_cap, now.astimezone(here).date(), _put_off_today(view, cfg, now)),
        quiet,
        settings.threshold,
        dismissed(view),
    )
    verdict = {id(line): d.disposition for line, d in zip(suggested, decisions, strict=True)}
    shown = [line for line in lines if line.kind not in KINDS or verdict.get(id(line)) == "shown_now"]
    waiting = [line for line in suggested if verdict[id(line)] == "saved_for_digest"]
    off = dismissed(view)
    waiting += [
        line
        for line in quieted
        if off.get((line.kind, line.key)) != change_key(line) and importance(cfg, line.kind) >= settings.threshold
    ]
    # What waits for the brief is in the order of what matters.
    waiting.sort(key=lambda line: -importance(cfg, line.kind))
    return Split(shown, waiting)


def _clash_covers(store: Any, cfg: Any, line: Any, now: datetime) -> list[str]:
    """The pairs of clashes that make the group a clash line stands for."""
    from engine import day_clashes

    for group in day_clashes.groups(day_clashes.upcoming(store, cfg, now), fine_clashes(store.read())):
        if group.key == line.key:
            return group.pair_keys
    return []


def _with_covers(note: str, covers: list[str]) -> str:
    said = json.loads(note)
    said["covers"] = covers
    return json.dumps(said)


def put_off(store: Any, cfg: Any, line: Any, now: datetime) -> str:
    """Record "Not now" for a suggestion line as of its change key; returns the signal's id."""
    from engine.learn import record

    note = _note(line)
    if line.kind == "clash":
        note = _with_covers(note, _clash_covers(store, cfg, line, now))
    data = {
        "kind": "suggestion_dismissed",
        "refs": [*line.questions, *line.actions][:20],
        "note": note,
        "at": now.astimezone(UTC).isoformat(),
    }
    with store.transaction() as tx:
        return record(tx, cfg, data, WriteContext(actor="pm", trust="trusted", op="suggestion.not_now"), now)


def snooze(
    store: Any, cfg: Any, line_key: str, actions: list[str], until: date, now: datetime, holds: list[str] | None = None
) -> str:
    """Record that the person snoozed a line until a day; returns the signal's id, which `take_back` undoes. `holds` is
    what a line that stands for several things held then."""
    from engine.learn import record

    data = {
        "kind": "suggestion_dismissed",
        "refs": actions[:20],
        "note": json.dumps(
            {"kind": "snooze", "subject": line_key, "change": "", "until": until.isoformat()}
            | ({"holds": holds} if holds else {})
        ),
        "at": now.astimezone(UTC).isoformat(),
    }
    with store.transaction() as tx:
        return record(tx, cfg, data, WriteContext(actor="pm", trust="trusted", op="line.snooze"), now)


def take_back(store: Any, signal_id: str) -> bool:
    """Undo a "Not now": the signal stays, marked as taken back, and the suggestion shows again. Returns whether
    there was one to take back."""
    found = store.read().get("signal", signal_id)
    if (
        found is None
        or found.data["kind"] not in ("suggestion_dismissed", "not_needed")
        or found.data.get("note") == TAKEN_BACK
    ):
        return False  # a choice is taken back with `patterns.undo`
    after: Callable[[], None] | None = None
    with store.transaction() as tx:
        if found.data["kind"] == "not_needed":
            _, after = learn.net_signal_in(store, tx, signal_id)
        tx.update(
            "signal",
            signal_id,
            {"note": TAKEN_BACK},
            WriteContext(actor="pm", trust="trusted", op="suggestion.take_back"),
            read_version=found.version,
        )
    if after is not None:
        after()
    return True
