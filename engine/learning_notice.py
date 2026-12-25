"""Whether the assistant is still learning from older mail: the notice above Today's lines while the reading of older
mail is not finished (design 6.32). It is a notice, never a line, because Today's lines are things the person does.
It reads the one acquisition snapshot (`engine.acquisition`), so it says what the header and Came in say."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from engine.acquisition import Acquisition, snapshot
from engine.today import zone


@dataclass(frozen=True)
class Learning:
    active: bool
    #: finding (older mail is still being found, the total isn't known), reading (N of M), held (stopped, with its
    #: reason) or done (history is read for its scope, shown on the day it finished); none while not active.
    state: str | None = None
    #: Messages of older mail read, and all that were found (0 while the total isn't known).
    read: int = 0
    of: int = 0
    reason: str | None = None
    until: str | None = None
    #: For a hold that waits on the service, its kind (throttled, outage or offline): the same word the card tells.
    why: str | None = None
    #: Messages still to read (waiting, running or held), of the days now and of older mail; 0 when none is left.
    left: int = 0


def from_snapshot(found: Acquisition, cfg: Any, now: datetime) -> Learning:
    """The notice for a snapshot. Active while older mail has work in any state that isn't finished (held, waiting to
    carry on, between slices), never only while a request happens to be queued."""
    h = found.history
    if h.active:
        c = h.counts
        if h.stopped_reason:
            return Learning(
                True,
                "held",
                c.done,
                0 if h.finding else c.found,
                h.stopped_reason,
                h.stopped_until,
                h.stopped_why,
                h.left,
            )
        if h.finding:
            return Learning(True, "finding", c.done, left=h.left)
        return Learning(True, "reading", c.done, c.found, left=h.left)
    if h.complete and h.finished_at:
        here = zone(cfg)
        if datetime.fromisoformat(h.finished_at).astimezone(here).date() == now.astimezone(here).date():
            return Learning(True, "done", h.counts.done, h.counts.found)
    return Learning(False)


def standing(store: Any, cfg: Any, now: datetime) -> Learning:
    return from_snapshot(snapshot(store, cfg, now), cfg, now)
