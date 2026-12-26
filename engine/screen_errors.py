"""Errors in the screens, in the app's own log (design 6.13): the installed window has no console a person can open, so
a part or a screen that couldn't be drawn, and an error nothing on the page caught, leaves one line a problem report
carries.

A line holds the error's kind and its place in the app's own built files, and nothing else: an error's message can quote
a record, a draft or what was typed, so it is never sent here. A screen that fails in a loop writes few lines: the same
error in the same place is written once in `WINDOW`, and no more than `MOST` lines in all."""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence

from engine import app_log

log = logging.getLogger(__name__)

#: How long, in seconds, a line that was written holds back the same one and counts toward the most.
WINDOW = 3600.0
#: The most lines written in one window.
MOST = 10

#: The words of each way an error reaches the page.
WAYS = {
    "part": "A part of a screen couldn't be drawn",
    "screen": "A screen couldn't be drawn",
    "page": "An error on a screen was caught by nothing",
    "promise": "Something a screen started failed and was caught by nothing",
}


class ScreenErrors:
    """What was written lately; nothing older than `WINDOW` is kept."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self._lock = threading.Lock()
        self._written: deque[tuple[float, str]] = deque()

    def note(self, way: str, kind: str, code: int | None, places: Sequence[tuple[str, int, int]]) -> bool:
        """Write one error, outermost place last; False when it was held back."""
        name = f"{kind} (React {code})" if code is not None else kind
        where = " < ".join(f"{file}:{line}:{column}" for file, line, column in places) or "an unknown place"
        found = f"{name} at {where}"
        with self._lock:
            now = self.clock()
            while self._written and now - self._written[0][0] >= WINDOW:
                self._written.popleft()
            if len(self._written) >= MOST or any(was == found for _, was in self._written):
                return False
            self._written.append((now, found))
        app_log.log_place(log, WAYS[way], place=found)
        return True
