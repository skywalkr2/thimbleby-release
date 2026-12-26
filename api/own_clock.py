"""Moments as the person's clock tells them. A moment kept in universal time is written with their zone's own offset
before it is sent, so a screen that shows a time as it was written shows theirs."""

from __future__ import annotations

import re
from datetime import datetime, tzinfo
from typing import Any

_MOMENT = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})")


def on_their_clock(value: Any, here: tzinfo) -> Any:
    """`value` with every moment in it moved to the zone `here`: a date-time with an offset, or a text that is wholly
    one, at any depth of its dicts and lists. The same instants; a time with no offset and anything else stays."""
    if isinstance(value, dict):
        return {key: on_their_clock(each, here) for key, each in value.items()}
    if isinstance(value, list | tuple):
        return [on_their_clock(each, here) for each in value]
    if isinstance(value, datetime):
        return value.astimezone(here) if value.tzinfo is not None else value
    if isinstance(value, str) and _MOMENT.fullmatch(value):
        try:
            return datetime.fromisoformat(value).astimezone(here).isoformat()
        except (ValueError, OverflowError):  # not a day there is, or one at the very end of the calendar
            return value
    return value
