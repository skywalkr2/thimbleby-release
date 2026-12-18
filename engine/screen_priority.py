"""Letting a screen's answer go first: the worker's steps wait while a screen request is being answered.

The app's screens and its background worker share one Python interpreter, so a worker step that runs while a screen is
being answered makes the screen wait for its turn at each of its own steps. The routes that answer a screen note
themselves here (`answering()`), and the worker asks `wait_for_screens()` before each step. The wait is capped, so a
request that stays open never holds the worker for good: after the cap the step starts anyway. A step also waits for a
short quiet window after the last screen request ended, so the reads a screen makes one after another are not cut up
by background work in the gaps between them."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

_changed = threading.Condition()
_in_flight = 0
_last_end: float | None = None  # monotonic time at which the last screen request ended


def in_flight() -> int:
    """How many screen requests are being answered now."""
    with _changed:
        return _in_flight


@contextmanager
def answering(monotonic: Callable[[], float] = time.monotonic) -> Iterator[None]:
    """Around one screen request's whole answer."""
    global _in_flight, _last_end
    with _changed:
        _in_flight += 1
    try:
        yield
    finally:
        with _changed:
            _in_flight -= 1
            if _in_flight <= 0:
                _in_flight = 0
                _last_end = monotonic()
                _changed.notify_all()


def wait_for_screens(
    cap_seconds: float,
    stopped: Callable[[], bool] = lambda: False,
    monotonic: Callable[[], float] = time.monotonic,
    quiet_seconds: float = 0.0,
) -> float:
    """Wait while a screen request is being answered or one ended less than `quiet_seconds` ago, for at most
    `cap_seconds` in all, then return how long it waited. Returns at once when neither holds, when the cap is 0 or when
    `stopped()` is true; never waits twice for one call. A quiet window of 0 waits only while a request is in flight."""
    if cap_seconds <= 0:
        return 0.0
    began = monotonic()
    with _changed:
        while not stopped():
            now = monotonic()
            quiet_left = 0.0
            if _in_flight <= 0:
                if _last_end is None or quiet_seconds <= 0:
                    break
                quiet_left = quiet_seconds - (now - _last_end)
                if quiet_left <= 0:
                    break
            left = cap_seconds - (now - began)
            if left <= 0:
                break
            step = min(left, 0.25)
            if quiet_left > 0:
                step = min(step, quiet_left)
            _changed.wait(timeout=step)
    return monotonic() - began
