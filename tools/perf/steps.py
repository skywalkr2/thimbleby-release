"""A record of the worker's steps, kept by the measuring tools and never by the engine (S-1199).

A step is the time between the worker getting its turn (`Worker._screens_first` returning) and the end of that pass's
work: the next time it asks for a turn, the end of a request's step (`_step_ended`) or the end of the pass
(`run_pending`, `run_due_jobs`, `run_due_watches`). With a helper building the packets the turn is asked for after the
assistant's answer, so a request's step is the work in the app that follows it. A request's step carries the worker's
`last_timings` (task kind, seconds building, waiting for the answer, waiting for the screens and working in the app) in
its end line. The tool wraps those methods on one worker instance, so nothing in `engine/` changes. Times are
wall-clock seconds
(`time.time`), so a record written to a file by a served app can be compared with a browser launch's window.

    record = StepRecord(path=Path("steps.jsonl"))     # a served app appends each finished step to the file
    record.attach(worker)
    record.overlapping(t0, t1)                         # how many steps were running at some moment of [t0, t1]
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

#: The worker's passes: the record closes the step still open when one of them returns.
PASSES = ("run_pending", "run_due_jobs", "run_due_watches")


class StepRecord:
    """The worker's steps, one open step per thread: a thread begins and ends only its own, so a pass on another thread
    (jobs, watches) never closes a request's step. Every row carries the thread's name."""

    def __init__(self, clock: Callable[[], float] = time.time, path: Path | None = None) -> None:
        self.clock, self.path = clock, path
        self.steps: list[tuple[float, float]] = []
        #: For each finished step, what the worker said of it (None for a pass that is not a request's step).
        self.timings: list[dict[str, Any] | None] = []
        #: The time each thread's open step began, by thread name.
        self._open: dict[str, float] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _thread() -> str:
        return threading.current_thread().name

    def open_for(self, thread: str) -> float | None:
        """When the step open on `thread` began, or None."""
        with self._lock:
            return self._open.get(thread)

    def begin(self) -> None:
        name = self._thread()
        with self._lock:
            self._close_locked(name)
            began = self._open[name] = self.clock()
            if self.path is not None:  # a step still running when it is counted has a line already
                with self.path.open("a") as out:
                    out.write(json.dumps({"begin": began, "thread": name}) + "\n")

    def end(self, timings: dict[str, Any] | None = None) -> None:
        with self._lock:
            self._close_locked(self._thread(), timings)

    def _close_locked(self, name: str, timings: dict[str, Any] | None = None) -> None:
        began = self._open.pop(name, None)
        if began is None:
            return
        step = (began, self.clock())
        self.steps.append(step)
        self.timings.append(dict(timings) if timings else None)
        if self.path is not None:
            row: dict[str, Any] = {"start": step[0], "end": step[1], "thread": name}
            if timings:
                row["timings"] = dict(timings)
            with self.path.open("a") as out:
                out.write(json.dumps(row) + "\n")

    def overlapping(self, start: float, end: float) -> int:
        """How many steps were running at some moment of [start, end]; a step still open counts as running now."""
        with self._lock:
            steps = list(self.steps)
            now = self.clock()
            steps.extend((began, max(now, began)) for began in self._open.values())
        return sum(1 for s, e in steps if s <= end and e >= start)

    def attach(self, worker: Any) -> None:
        """Wrap `worker`'s own turn-taking and passes (on this instance only)."""
        real_turn = worker._screens_first

        def turn(*how: Any) -> None:
            self.end()  # the step before has finished: this one asks for its turn
            real_turn(*how)
            self.begin()

        worker._screens_first = turn
        if hasattr(worker, "_step_ended"):
            real_ended = worker._step_ended

            def ended() -> None:
                real_ended()
                self.end(dict(getattr(worker, "last_timings", None) or {}))

            worker._step_ended = ended
        for name in PASSES:
            real = getattr(worker, name)

            def wrapped(*args: Any, __real: Callable[..., Any] = real, **kwargs: Any) -> Any:
                try:
                    return __real(*args, **kwargs)
                finally:
                    self.end()

            setattr(worker, name, wrapped)


def read_steps(path: Path, now: float | None = None) -> list[tuple[float, float]]:
    """The steps a served app wrote to its file: the finished ones, and a begun step with no end line as running up to
    `now` (the time of the count; the present when not given)."""
    if not path.exists():
        return []
    finished: list[tuple[float, float]] = []
    begun: list[float] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if "begin" in row:
            begun.append(float(row["begin"]))
        else:
            finished.append((float(row["start"]), float(row["end"])))
    ended = {s for s, _ in finished}
    stamp = time.time() if now is None else now
    return finished + [(b, max(stamp, b)) for b in begun if b not in ended]


def count_overlapping(steps: list[tuple[float, float]], start: float, end: float) -> int:
    return sum(1 for s, e in steps if s <= end and e >= start)


if __name__ == "__main__":
    # python -m tools.perf.steps <steps file> <browser_today.mjs output as JSON>: the steps overlapping each window.
    import sys

    found = read_steps(Path(sys.argv[1]))
    runs = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    for run in runs:
        print(
            json.dumps(
                {
                    "launch": count_overlapping(found, run["launchStartMs"] / 1000, run["launchEndMs"] / 1000),
                    "back": count_overlapping(found, run["backStartMs"] / 1000, run["backEndMs"] / 1000),
                }
            )
        )
