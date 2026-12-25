"""Invitations waiting for the person's answer (design 6.32, 7.7): one line on Today for a calendar entry that came as
an invitation, has not been called off, starts within `steward.meetings.invitation_days_ahead` days, and that the person
has not answered. It opens the entry's page, where Accept, Maybe, Decline and Propose a time draft the answer for the
person's yes (design 6.12). Rules only: no AI run, and nothing is sent from here.

An invitation counts as unanswered when the calendar's answer for the person is "needs action". An answer already
drafted for it (waiting or sent) also ends the line, since the person has acted, and only for the meeting they
answered: one that has since moved, or that its organizer sent again, asks again. An answer that failed, or that was
taken back, reached nobody, so it ends nothing."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from engine.meeting_guests import window

#: The states of an answer that reached nobody: it ends no line.
_NOT_ANSWERED = ("withdrawn", "undone", "failed")


@dataclass(frozen=True)
class Waiting:
    """One invitation to answer: the calendar entry's id and title, when it starts, who invited (as the entry names
    them) and whether its text came from outside."""

    event: str
    title: str
    start: datetime
    organizer: str
    untrusted: bool


def _needs_answer(data: dict[str, Any]) -> bool:
    return str(data.get("response") or "").strip().casefold().replace("_", "-") in ("needs-action", "needsaction")


def _answers(view: Any) -> dict[str, list[Any]]:
    """The answers that ended an invitation's line, by the calendar entry each is for."""
    found: dict[str, list[Any]] = {}
    for act in view.list("act"):
        target = act.data.get("target") or {}
        if target.get("kind") != "calendar" or target.get("action") != "answer":
            continue
        if act.data.get("status") not in _NOT_ANSWERED:
            for entry in target.get("about") or []:
                found.setdefault(entry, []).append(act)
    return found


def _still_answers(act: Any, data: dict[str, Any], here: ZoneInfo) -> bool:
    """Whether an answer is for the meeting as it is now: the same start and the same revision as when it was made. A
    source that gives no revision number is on its first one. An answer made before these were kept stands."""
    answered = act.data.get("answered")
    if answered is None:
        return True
    was, now = window({"start": answered["start"]}, here), window({"start": data["start"]}, here)
    same_start = was[0] == now[0] if was and now else answered["start"] == data["start"]
    return same_start and (answered.get("sequence") or 0) == (data.get("sequence") or 0)


def waiting(store: Any, cfg: Any, now: datetime) -> list[Waiting]:
    """The invitations to answer, soonest first. A zero `invitation_days_ahead` turns the line off."""
    days = cfg.steward.meetings.invitation_days_ahead
    if days <= 0:
        return []
    view = store.read()
    from engine.today import zone

    here = zone(cfg)
    answers: dict[str, list[Any]] | None = None  # read only once an invitation needs it
    found: list[Waiting] = []
    for entry in view.list("event"):
        data = entry.data
        if not data.get("invitation") or data.get("cancelled") or not _needs_answer(data):
            continue
        spans = window(data, here)
        if spans is None or not now <= spans[0] <= now + timedelta(days=days):
            continue
        answers = _answers(view) if answers is None else answers
        if any(_still_answers(act, data, here) for act in answers.get(entry.id, ())):
            continue
        organizer = data.get("organizer") or {}
        found.append(
            Waiting(
                entry.id,
                data["title"],
                spans[0],
                str(organizer.get("name") or organizer.get("address") or ""),
                data.get("trust") == "untrusted",
            )
        )
    return sorted(found, key=lambda x: (x.start, x.event))
