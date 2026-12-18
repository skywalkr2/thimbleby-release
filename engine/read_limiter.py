"""One heavy read at a time: reads made together cost no more than the same reads one after another.

The app's reads share one Python interpreter. Several reads that each step through many rows stand in line for the
interpreter's lock at every step, so the set made together costs several times what it costs one after another
(six at a time cost several times what the same reads cost one after another). A read that is heavy therefore waits for
the heavy read before it to finish, and a light read never waits. A heavy read that draws a screen's first view
(`api/first_screen.py`) takes the same slot, so the first view's reads never crowd each other out, but it goes ahead of
every other read in line, so it is never held behind a count or a longer read made for the same page that has not
started.

What is heavy is measured, here and nowhere else: the limiter keeps a running average of how long each kind of read
took to answer, and a kind is heavy while that average is at or over `HEAVY_SECONDS`. A kind not measured yet counts as
heavy, so the first call of any read is made alone. The waiting is first come, first served, first-screen reads first.

Only reads wait. A write is never limited."""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

#: A kind of read whose average answer takes this long or longer is heavy (seconds). Measured on the year-of-use
#: workspace: the reads under it answer in under 110 ms and together cost nothing worth queueing; the heavy ones take
#: 250 ms to 4 s one at a time, and are the ones that crowd each other out when made together.
HEAVY_SECONDS = 0.1
#: How much of each new measurement the average takes (the rest is the earlier average).
_WEIGHT = 0.3
#: The most kinds measured; a kind past it is treated as heavy.
_MOST_KINDS = 2000


class ReadLimiter:
    """The one slot for a heavy read. Everything here runs on the event loop's thread, so the state needs no lock."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._average: dict[str, float] = {}
        self._busy = False
        self._waiting: deque[asyncio.Future[None]] = deque()
        self._first: deque[asyncio.Future[None]] = deque()  # first-screen reads in line, served before `_waiting`

    def heavy(self, kind: str) -> bool:
        """Whether a kind of read is heavy now: not measured yet, or its average answer is `HEAVY_SECONDS` or more."""
        average = self._average.get(kind)
        return average is None or average >= HEAVY_SECONDS

    def average(self, kind: str) -> float | None:
        return self._average.get(kind)

    def waiting(self) -> int:
        """How many reads are standing in line."""
        return sum(1 for f in (*self._first, *self._waiting) if not f.done())

    def _note(self, kind: str, seconds: float) -> None:
        before = self._average.get(kind)
        if before is None and len(self._average) >= _MOST_KINDS:
            return
        self._average[kind] = seconds if before is None else before + _WEIGHT * (seconds - before)

    def _hand_on(self) -> None:
        """The slot is free: give it to the first read in line that is still waiting, a first-screen read first."""
        self._busy = False
        while self._first or self._waiting:
            future = (self._first or self._waiting).popleft()
            if future.done():
                continue
            self._busy = True
            loop = future.get_loop()
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if loop is running:
                future.set_result(None)
                return
            try:
                loop.call_soon_threadsafe(self._grant, future)
            except RuntimeError:  # its loop is gone: nobody is waiting on it
                self._busy = False
                continue
            return

    def _grant(self, future: asyncio.Future[None]) -> None:
        if future.done():  # called off before the slot reached it
            self._hand_on()
        else:
            future.set_result(None)

    async def _take(self, first_screen: bool) -> None:
        if not self._busy:
            self._busy = True
            return
        future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        (self._first if first_screen else self._waiting).append(future)
        try:
            await future
        except BaseException:
            if future.done() and not future.cancelled():
                self._hand_on()  # the slot was given to this read just as it was called off
            else:
                future.cancel()
            raise

    @asynccontextmanager
    async def read(self, kind: str, first_screen: bool = False) -> AsyncIterator[None]:
        """Around one read's whole answer. A light read goes straight in; a heavy one waits for the slot, a first-screen
        read ahead of the others in line."""
        queued = self.heavy(kind)
        if queued:
            await self._take(first_screen)
        began = self._clock()
        try:
            yield
        finally:
            self._note(kind, self._clock() - began)
            if queued:
                self._hand_on()


#: The app's one limiter (one interpreter, one slot).
limiter = ReadLimiter()
