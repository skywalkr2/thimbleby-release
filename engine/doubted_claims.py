"""A current claim that linked evidence calls into question (design 6.32), found by rules.

A project's summary can state a plan: a day it names that is on or after the day the summary was last written
("available for onboarding on Nov 4"). That day is the claim. The claim is flagged only when existing evidence connects
it to the exact meeting, commitment or fact that changed, newer than the summary:

- **The connection:** the summary's own write (its ledger entry) and the changed record (its evidence, or the evidence
  it was made from) cite the same source, their quotes are the same words (one holds the other), and those shared words
  name exactly one plan, the claimed day, and the changed record by itself (a meeting's title, a to-do's or a fact's
  text). Words naming two plans connect neither, even when both are on the same day or
  joined under one date: an ambiguity filter of words that join plans rules such a connection out (the shipped words,
  with the workspace's own `language.plan_joiner_words` added). The filter only rules out; the evidence still has to
  identify the plan. A shared project or a
  shared date is never a connection, and neither is a record with no evidence.
- **What it says, for a connected record on the same project:** `moved`, an entry's start or a to-do's day moved off the
  claimed day, or the entry called off; `closed_differently`, a to-do due on the claimed day dropped, not done;
  `newer_fact`, a deadline, renewal or expiry fact that said the claimed day now says another.

The line quotes the sentence of the claim and names the evidence with its link and day. Anything short of a connection
leaves the claim unverified (not flagged and not confirmed), and the change itself is still reported on its own wherever
the brief reports changes. A day the summary names that was already past when it was written is a settled fact and is
never flagged; nothing is flagged because time passed. A project's own `target` is never evidence. The day a summary was
written is the summary field's own last change in the ledger, never the project's newest log entry; with none, the
claim is left unverified. Reads only."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from engine import dated_scan, lists, sides
from engine.dated_facts import locale_of
from engine.document_dates import explicit_dates, yearless_days
from engine.language_words import shipped
from engine.local_day import day_of
from engine.storage.store import FORGOTTEN_QUOTE
from engine.today import zone

#: The kinds of dated fact that can say a planned day is no longer the day.
_PLAN_FACTS = ("deadline", "renewal", "expiry")


@dataclass(frozen=True)
class Doubt:
    """A claim and the evidence against it: the project, the claim's sentence (`quote`) and day, and the evidence's
    `reason`, the record it is (`evidence` as kind and id), what it says (`text`), the day it now gives (`day`, none
    when it gives none) and when it changed (`when`)."""

    project: str
    name: str
    quote: str
    claimed: date
    reason: str
    evidence: tuple[str, str]
    text: str
    day: date | None
    when: datetime


def _moment(value: Any) -> datetime | None:
    try:
        found = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return found if found.tzinfo else found.replace(tzinfo=UTC)


def _day(value: Any, here: Any) -> date | None:
    try:
        return day_of(value, here)
    except (TypeError, ValueError):
        return None


def _plans(cfg: Any, sentence: str, written: date) -> list[date]:
    """Each plan a sentence names: one entry per dated mention on or after the day it was written, so two plans on the
    same day are two entries."""
    locale = locale_of(cfg)
    named = list(explicit_dates(sentence, locale)) if locale else []
    for month, day in yearless_days(sentence):
        for year in (written.year, written.year + 1):
            try:
                candidate = date(year, month, day)
            except ValueError:
                continue
            if candidate >= written:
                named.append(candidate)
                break
    return [d for d in named if d >= written]


def _claims(cfg: Any, summary: str, written: date) -> dict[date, str]:
    """The days the summary plans (named on or after the day it was written), each with the sentence that names it."""
    found: dict[date, str] = {}
    for sentence in dated_scan.sentences(summary):
        for d in _plans(cfg, sentence, written):
            found.setdefault(d, sentence)
    return found


def _words(text: Any) -> str:
    return " ".join(str(text or "").split()).casefold()


def _grounds(view: Any, kind: str, record_id: str, data: dict[str, Any]) -> dict[str, Any] | None:
    """The evidence a record rests on: its own `evidence`, else the evidence its first write was made from."""
    own = data.get("evidence")
    if isinstance(own, dict) and own.get("source") and own.get("quote"):
        return own
    for row in view.ledger(kind=kind, record_id=record_id):
        found = row.get("evidence")
        if isinstance(found, dict) and found.get("source") and found.get("quote"):
            return found
    return None


def _connects(
    cfg: Any, summary: dict[str, Any] | None, record: dict[str, Any] | None, name: str, claimed: date, written: date
) -> bool:
    """Whether the summary's evidence and a record's evidence are the same words of the same source, naming exactly the
    one claimed plan and the changed record by its own name (`name`: a meeting's title, a to-do's or a fact's text)."""
    if not summary or not record or summary.get("source") != record.get("source"):
        return False
    first, second = _words(summary.get("quote")), _words(record.get("quote"))
    if not first or not second or FORGOTTEN_QUOTE in (first, second):
        return False
    if first in second:
        shared = str(summary.get("quote"))
    elif second in first:
        shared = str(record.get("quote"))
    else:
        return False
    # The shared words must identify one plan: two plans in them, even on the same day or under one shared date, leave
    # which one changed unknown.
    if _joins_plans(cfg, shared):
        return False
    # Positive identification: the shared words name the changed record by itself.
    own = _words(name)
    if not own or not re.search(rf"(?<!\w){re.escape(own)}(?!\w)", _words(shared)):
        return False
    return [d for s in dated_scan.sentences(shared) for d in _plans(cfg, s, written)] == [claimed]


def _joins_plans(cfg: Any, words: str) -> bool:
    """The ambiguity filter: whether the words join more than one plan. The shipped words always apply, and the
    workspace's own `language.plan_joiner_words` add to them (whole words, ignoring case). It only rules a connection
    out; the evidence still has to identify the plan."""
    text = f" {_words(words)} "
    joiners = [*shipped("plan_joiner_words"), *(cfg.language.plan_joiner_words or [])]
    for joiner in joiners:
        found = _words(joiner)
        if found and re.search(rf"(?<!\w){re.escape(found)}(?!\w)", text):
            return True
    return False


def _later(view: Any, kind: str, record_id: str, fields: tuple[str, ...], since: datetime) -> list[dict[str, Any]]:
    rows = view.ledger(kind=kind, record_id=record_id, fields=fields)
    return [r for r in rows if r["version"] != 1 and (_moment(r["at"]) or since) > since]


def _evidence(
    view: Any, cfg: Any, project: Any, claimed: date, written: datetime, grounds: dict[str, Any] | None, here: Any
) -> Any:
    """The first connected evidence that decides against the claimed day, as (reason, record, text, day, when); none
    when no record the evidence connects to the claim does."""
    pid = project.id
    on_day = written.astimezone(here).date()

    def connected(kind: str, record: Any) -> bool:
        name = record.data.get("title") if kind == "event" else record.data.get("text")
        return _connects(cfg, grounds, _grounds(view, kind, record.id, record.data), str(name or ""), claimed, on_day)

    for entry in view.list("event"):
        if entry.data.get("project") != pid or not connected("event", entry):
            continue
        for row in _later(view, "event", entry.id, ("start", "cancelled"), written):
            if row["field"] == "start" and _day(row["before"], here) == claimed and _day(row["after"], here) != claimed:
                return "moved", ("event", entry.id), entry.data["title"], _day(row["after"], here), _moment(row["at"])
            if row["field"] == "cancelled" and row["after"] and _day(entry.data["start"], here) == claimed:
                return "moved", ("event", entry.id), entry.data["title"], None, _moment(row["at"])
    for action in view.list("action"):
        if action.data.get("project") != pid or not connected("action", action):
            continue
        for row in _later(view, "action", action.id, ("due",), written):
            if _day(row["before"], here) == claimed and _day(row["after"], here) != claimed:
                return "moved", ("action", action.id), action.data["text"], _day(row["after"], here), _moment(row["at"])
        if action.data.get("status") == "dropped" and _day(action.data.get("due"), here) == claimed:
            for row in _later(view, "action", action.id, ("status",), written):
                if row["after"] == "dropped":
                    return "closed_differently", ("action", action.id), action.data["text"], None, _moment(row["at"])
    for fact in view.list("fact"):
        d = fact.data
        if d.get("project") != pid or d.get("on_kind") not in _PLAN_FACTS or not connected("fact", fact):
            continue
        for row in _later(view, "fact", fact.id, ("on",), written):
            after = _day(row["after"], here)
            if _day(row["before"], here) == claimed and after is not None and after != claimed:
                return "newer_fact", ("fact", fact.id), d["text"], after, _moment(row["at"])
    return None


def find(view: Any, cfg: Any, today: date) -> list[Doubt]:
    """The claims of open projects' summaries that linked evidence calls into question, the newest evidence first."""
    here = zone(cfg)
    skipped = set(sides.side_ids(view, cfg))
    found: list[Doubt] = []
    for project in view.list("project"):
        data = project.data
        summary = " ".join(str(data.get("summary") or "").split())
        if not summary or project.id in skipped:
            continue
        if lists.describe(view, "project-status", data.get("status")).meaning == "done":
            continue
        rows = view.ledger(kind="project", record_id=project.id, fields=("summary",))
        written = _moment(rows[-1]["at"]) if rows else None
        grounds = rows[-1].get("evidence") if rows else None
        grounds = grounds if isinstance(grounds, dict) else None
        if written is None:
            continue  # no known day the summary was written: nothing says which days it plans
        for claimed, quote in sorted(_claims(cfg, summary, written.astimezone(here).date()).items()):
            decided = _evidence(view, cfg, project, claimed, written, grounds, here)
            if decided is None:
                continue  # unverified: no linked evidence decides it
            reason, record, text, day, when = decided
            found.append(
                Doubt(project.id, str(data.get("name") or project.id), quote, claimed, reason, record, text, day, when)
            )
            break
    return sorted(found, key=lambda d: (d.when, d.project), reverse=True)
