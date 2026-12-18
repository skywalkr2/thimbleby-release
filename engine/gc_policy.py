"""Keeping Python's cycle collector out of the way of a read.

A read of a real-size workspace makes hundreds of thousands of short-lived objects. The collector walks every young
object it finds each time a few thousand are made, which measured a third of a read's time. Two parts:

- `settle()`: once the app is built, collect what start-up left and freeze what is still alive, so the collector never
  walks the app's own long-lived objects again. Called by the real starts, never by a test's app.
- `reading()`: around one request's read, the collector is paused; when the last read in flight ends, one background
  thread collects, a moment after the answer has gone. Reads that overlap share one pause. The collector is never held
  off for longer than `MAX_PAUSE_SECONDS` (reads that overlap, or follow each other with no gap, let it run), so memory
  stays bounded."""

from __future__ import annotations

import gc
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

#: The longest the collector stays paused while reads keep overlapping.
MAX_PAUSE_SECONDS = 2.0
#: How long after the last read ends the collection waits, so the answer is on its way before the collector holds the
#: interpreter.
COLLECT_DELAY_SECONDS = 0.1


def settle() -> None:
    """Collect what start-up left behind and freeze what is alive, so later collections skip it. What an earlier
    start froze is let go first, so a restart's old app is not kept for ever."""
    gc.unfreeze()
    gc.collect()
    gc.freeze()


class _Pause:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.active = 0
        self.paused_at = 0.0
        self.owed = False  # this module turned the collector off and has to turn it on
        self.suspended = False  # the pause ran too long: the collector runs until the reads have a gap
        self.wake = threading.Event()
        self.thread: threading.Thread | None = None
        self.collections = 0
        self.last_collected = time.monotonic()
        self.disabled_since = 0.0  # when this module last turned the collector off

    def enter(self) -> None:
        with self.lock:
            now = time.monotonic()
            # Reads that follow each other with no gap never leave the collector a moment to run: once this module has
            # held it off for `MAX_PAUSE_SECONDS`, reads run with it on until the reads have a gap. Only the time it
            # was really held off counts, so the first reads after a quiet spell (in which it collected and ran) are
            # paused like any other.
            held = self.owed and now - self.disabled_since > MAX_PAUSE_SECONDS
            if self.active == 0:
                self.paused_at = now
                self.suspended = held
            elif not self.suspended and (held or now - self.paused_at > MAX_PAUSE_SECONDS):
                self.suspended = True
            if self.suspended:
                self.last_collected = now
                if self.owed:
                    gc.enable()
                    self.owed = False
            elif gc.isenabled():
                gc.disable()
                self.owed = True
                self.disabled_since = now
            self.active += 1

    def leave(self) -> None:
        with self.lock:
            self.active -= 1
            if self.active:
                return
            self.wake.set()
            if self.thread is None:
                self.thread = threading.Thread(target=self._collect_after, name="collect-after-read", daemon=True)
                self.thread.start()

    def _collect_after(self) -> None:
        while True:
            self.wake.wait()
            self.wake.clear()
            time.sleep(COLLECT_DELAY_SECONDS)
            self.collect_if_idle()

    def collect_if_idle(self) -> None:
        """Collect once the reads have a gap, with the collector still paused so it cannot start inside a read's
        answer, then turn it back on."""
        with self.lock:
            if self.active:
                return
        gc.collect()
        self.collections += 1
        self.last_collected = time.monotonic()
        with self.lock:
            if self.active == 0 and self.owed:
                gc.enable()
                self.owed = False


_pause = _Pause()


@contextmanager
def reading() -> Iterator[None]:
    """The collector paused for the block (and for any read that overlaps it), collected once after the last one."""
    _pause.enter()
    try:
        yield
    finally:
        _pause.leave()
