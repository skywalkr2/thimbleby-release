"""The steps of the background work that keep failing while the rest goes on, kept so Today and the notices can say so.
They are kept in memory, for each workspace the app runs on: a full disk is a likely cause, and must not hide them.

A step that has failed the set number of times in a row (`steward.background_failing_after`) is noted here once, with
when it began to; the note ends when the step works again, or when the app starts (the steps of a new run haven't failed
yet). It is never told as work that stopped: nothing is stalled, and a restart mends nothing. The person can set the
line aside, or report it: it comes back only for a step that isn't set aside."""

from __future__ import annotations

import threading
from datetime import UTC, datetime
from typing import Any

_lock = threading.Lock()
#: By the workspace's private folder: each step that keeps failing, since when, and whether the person set it aside.
_failing: dict[str, dict[str, dict[str, Any]]] = {}

#: The part of the app each step is, for the words of the line; a step that isn't here is one the person has no name
#: for.
_PARTS = {
    "scheduled backup": "backup",
    "scheduled backup failed": "backup",
    "reading a signed-in account's sources failed": "reading",
    "reading watched sources failed": "reading",
    "writing the synced folder": "synced_folder",
    "the scheduled export failed": "export",
    "sending a notice failed": "notices",
    "processing requests": "requests",
}
OTHER = "other"


def _steps(ws: Any) -> dict[str, dict[str, Any]]:
    return _failing.setdefault(str(ws.private_dir), {})


def note(ws: Any, step: str, since: datetime) -> bool:
    """This step keeps failing, since then. Returns whether that is new."""
    with _lock:
        if step in _steps(ws):
            return False
        _steps(ws)[step] = {"since": since.astimezone(UTC).isoformat(), "aside": False}
        return True


def works(ws: Any, step: str) -> bool:
    """This step worked. Returns whether it was noted as failing."""
    with _lock:
        return _steps(ws).pop(step, None) is not None


def clear(ws: Any) -> None:
    """A new start: no step has failed in it yet."""
    with _lock:
        _steps(ws).clear()


def set_aside(ws: Any) -> None:
    """The person reported the steps that keep failing now, or set their line aside: they aren't told again until they
    have worked and fail again."""
    with _lock:
        for found in _steps(ws).values():
            found["aside"] = True


def failing(ws: Any) -> tuple[list[str], str] | None:
    """The parts of the app whose steps keep failing, and since when the first of them does; None when none does, or
    the person set them all aside."""
    with _lock:
        told = {step: found["since"] for step, found in _steps(ws).items() if not found["aside"]}
    if not told:
        return None
    return sorted({_PARTS.get(step, OTHER) for step in told}), min(told.values())
