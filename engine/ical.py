"""Parsing calendar text (iCalendar) the same way everywhere. The calendar library keeps every time zone a file
defines for the whole process, under the zone's name, and reads a later file's times with the first definition of that
name; each parse here starts with none kept, one parse at a time, so a file is read only with the zones it defines
itself and the real zone names the system knows."""

from __future__ import annotations

import threading

from icalendar import Calendar
from icalendar.timezone import tzp

_PARSING = threading.Lock()


def parse(text: str) -> Calendar:
    """The calendar the text holds. Raises what the library raises for text it can't read."""
    with _PARSING:
        tzp.use_default()  # forgets the zones earlier files defined
        return Calendar.from_ical(text)
