"""How much of one text the scans for words, names and addresses read, and how long the term scan may take (design
6.22).

A message can be very long (mail up to tens of megabytes is read). The scans that look through an input's whole text
read at most `dispatch.scan_max_chars` characters of it: its first part and its last part, cut at line ends, so the
header lines at the top and a note or a signature at the bottom are still read. The input itself is kept and sent
whole; only the middle of a very long one isn't searched. The search for words the workspace doesn't know also stops
after `dispatch.term_scan_seconds`, keeping what it found by then. Both hold whatever a message holds, beside each
pattern's own bounds, so a pattern nobody has timed yet can slow one input, never freeze the app.
"""

from __future__ import annotations

import time
from collections.abc import Callable

#: The defaults of `dispatch.scan_max_chars` and `dispatch.term_scan_seconds`, for work that has no settings at hand.
SCAN_MAX_CHARS = 400_000
TERM_SCAN_SECONDS = 2.0
#: The share of the characters read that is taken from the end of a longer text (one in this many).
_TAIL_SHARE = 10


def scanned(text: str, most: int = SCAN_MAX_CHARS) -> str:
    """The part of a text the scans read: the whole text when it has at most `most` characters; otherwise its first
    lines and its last lines, joined by a line break, together at most `most` characters."""
    if len(text) <= most:
        return text
    tail_room = most // _TAIL_SHARE
    head = text[: most - tail_room - 1]
    cut = head.rfind("\n")
    if cut > 0:
        head = head[:cut]
    tail = text[len(text) - tail_room :] if tail_room else ""
    cut = tail.find("\n")
    if 0 <= cut < len(tail) - 1:
        tail = tail[cut + 1 :]
    return f"{head}\n{tail}"


class Budget:
    """A time limit on one scan: `spent()` is true once `seconds` have gone by since it was made. No seconds: never."""

    def __init__(self, seconds: float | None = None, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._ends = None if seconds is None else clock() + seconds

    def spent(self) -> bool:
        return self._ends is not None and self._clock() >= self._ends
