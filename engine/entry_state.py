"""What a calendar entry's own data says about it, each question asked in one place (design 5.1, 6.33): whether a
connected calendar holds it, whether it still stands, and whether it takes the person's time. Reads the entry's
data only and imports nothing, so any module can ask."""

from __future__ import annotations

from typing import Any


def on_connected_calendar(data: dict[str, Any]) -> bool:
    """Whether a connected calendar holds the entry: its `key` names which date of which event there it is. Such an
    entry changes only through an act the person approves. An entry with a `source` and no key was read from a message
    and is kept here alone, so the person changes it as any of their own."""
    return bool(data.get("key"))


def stands(data: dict[str, Any]) -> bool:
    """Whether the entry is still going ahead for the person: not called off, not dropped, not declined."""
    declined = str(data.get("response") or "").strip().casefold() == "declined"
    return not data.get("cancelled") and not data.get("dropped") and not declined


def takes_time(data: dict[str, Any]) -> bool:
    """Whether the person is taken up by the entry while it is on: it stands, it isn't a stretch of time they don't
    attend at a moment (a reservation, a stay, a delivery) and their calendar doesn't show them as free during it."""
    return stands(data) and not (data.get("window") or data.get("delivery") or data.get("free"))
