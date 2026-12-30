"""The clock a person writes times on, and a time of day as they type it (design 7.12). The same rule as the web's
time box (`web/src/lib/date-input.ts`): on a 12-hour clock a bare hour from 1 to 6 is the afternoon, since nobody's
day is planned for the small hours without saying so. A typed am or pm, a leading zero ("02:30") and every 24-hour
clock are read as written. Plain functions; nothing here reads a clock."""

from __future__ import annotations

import re
from datetime import datetime, time
from typing import Any

from engine.local_day import zone_of

#: The places whose English is written on a 24-hour clock; elsewhere it is a 12-hour one.
_ENGLISH_ON_24 = frozenset({"gb", "ie", "za"})
_TYPED = re.compile(r"(\d{1,2})(?:[:.]?(\d{2}))?\s*(?:([ap])\.?m?\.?)?", re.IGNORECASE)


def is_clock_12(cfg: Any) -> bool:
    """Whether the person's times are on a 12-hour clock: the setting's when it names one, else their language's."""
    chosen = cfg.ui.time_format
    if chosen in ("12h", "24h"):
        return chosen == "12h"
    language = (cfg.workspace.language or "en-US").replace("_", "-").lower().split("-")
    return language[0] == "en" and language[-1] not in _ENGLISH_ON_24


def moment_words(moment: datetime, cfg: Any) -> str:
    """A moment in the person's time zone as a sentence says it: "Dec 30, 8:56 AM", or "Dec 30, 08:56"."""
    local = moment.astimezone(zone_of(cfg))
    hour = f"{local.hour % 12 or 12}:{local:%M} {local:%p}" if is_clock_12(cfg) else f"{local:%H:%M}"
    return f"{local:%b} {local.day}, {hour}"


def clock_time(text: str, clock_12: bool) -> time | None:
    """The time of day the words mean ("3", "2:30", "9 pm", "0930"), or None when they are no time."""
    found = _TYPED.fullmatch(text.strip())
    if found is None:
        return None
    hour, minute, mark = int(found[1]), int(found[2] or 0), (found[3] or "").lower()
    if minute > 59:
        return None
    if mark:
        return time(hour % 12 + (12 if mark == "p" else 0), minute) if 1 <= hour <= 12 else None
    if hour > 23:
        return None
    if clock_12 and 1 <= hour <= 6 and not found[1].startswith("0"):
        hour += 12
    return time(hour, minute)
