"""Whether the app has given up on its helper processes, kept in the workspace's private folder so Today can say so.

The packet helpers (`engine.packet_helpers`) are given up on after several failures in a row. The app notes that
here, once, with when it began and the plain reason. The note ends when helpers are used again (changed settings) or
when the app starts (the pool of a new run has not failed yet). Today reads it, so a stop of background work is a line
and never only a log entry."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from engine.state_file import write_whole

STATE_FILE = "helpers.json"


def note_stopped(ws: Any, reason: str, now: datetime | None = None) -> None:
    """Helpers were given up on, for this reason (a short plain phrase), from now."""
    stamp = (now or datetime.now(UTC)).isoformat()
    write_whole(ws.private_dir / STATE_FILE, json.dumps({"reason": reason, "since": stamp}) + "\n")


def clear(ws: Any) -> bool:
    """Helpers are used again, or this is a new start. Returns whether a note was there."""
    path = ws.private_dir / STATE_FILE
    if not path.exists():
        return False
    path.unlink(missing_ok=True)
    return True


def stopped(ws: Any) -> tuple[str, str] | None:
    """(reason, since) while helpers are given up on, else None."""
    try:
        data = json.loads((ws.private_dir / STATE_FILE).read_text(encoding="utf-8"))
        return str(data["reason"]), str(data["since"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
