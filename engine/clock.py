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


#: A time of day written with its minutes, and the am or pm after it when it has one.
_IN_WORDS = re.compile(r"(?<![\d:.])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])(\s*[ap]\.?m\b\.?)?", re.IGNORECASE)


def on_their_clock(text: str, clock_12: bool) -> str:
    """A line with the times in it written on the person's clock: "14:00" is "2:00 PM" on a 12-hour one, and "2:00 PM"
    is "14:00" on a 24-hour one. A time that could be either ("9:30" with no mark) is left as it is written."""

    def written(found: re.Match[str]) -> str:
        hour, minute, mark = int(found[1]), found[2], (found[3] or "").strip().lower()
        if clock_12 and not mark and (hour > 12 or hour == 0 or found[1].startswith("0")):
            return f"{hour % 12 or 12}:{minute} {'PM' if hour >= 12 else 'AM'}"
        if not clock_12 and mark and 1 <= hour <= 12:
            return f"{hour % 12 + (12 if mark.startswith('p') else 0):02d}:{minute}"
        return found[0]

    return _IN_WORDS.sub(written, text)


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
