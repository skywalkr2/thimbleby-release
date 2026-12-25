"""Serves a seeded workspace and the built page on a port, with no worker unless asked (S-1188, `browser_today.mjs`).

    uv run python -m tools.perf.serve_seeded /path/to/copy-of-a-seeded-workspace 8831 [worker]

With `worker` the app's own worker runs, draining the queued backlog while the page is timed. A fourth word,
`steps=/path/to/steps.jsonl`, appends each worker step's start and end (wall-clock seconds) to that file, so a browser
launch's overlapping steps can be counted (`tools/perf/steps.py`). A word `requests=/path/to/requests.jsonl` appends one
line per request the app answers (`RequestLog`). With `steps=`, a word `stacks=/path/to/stacks.jsonl` writes every
thread's stack while a step runs long, and the helper pool's own counts (`sample_stacks`). `gc=/path/to/gc.jsonl` times
every collection by generation (`time_collections`), and the word `cpu` adds each read's own CPU time to the request
log (`count_read_cpu`).

The page signs in with `?token=e2e-token`. Work on a copy: serving writes to the workspace."""

from __future__ import annotations

import sys
from pathlib import Path

import uvicorn
import yaml

from api.app import create_app
from engine import gc_policy
from engine.config import current as config_current
from engine.storage.store import read_fallbacks
from engine.workspace import Workspace
from tests.free_space import refuse_when_low

TOKEN = "e2e-token"


def use_stand_in(root: Path) -> None:
    """Configure the stand-in AI account and point both tiers at it, so the worker can drain the queued backlog."""
    path = root / "config" / "ai.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    data["providers"] = {
        "stub": {
            "adapter": "stub",
            "label": "Stand-in account",
            "models": {"default": "scripted"},
            "flat_rate": True,
            "allowed_data": ["open", "internal", "restricted"],
            "image_models": ["default"],
        }
    }
    data["tiers"] = {
        "routine": {"use": "stub/default", "fallback": [], "escalate_to": "deep"},
        "deep": {"use": "stub/default"},
    }
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


import contextvars  # noqa: E402

#: For measuring only: the CPU seconds the current request's reads spent in their own thread (see `count_read_cpu`).
_READ_CPU: contextvars.ContextVar[dict | None] = contextvars.ContextVar("read_cpu", default=None)


class RequestLog:
    """ASGI middleware for measuring only: appends one JSON line per request (method, path, whether the page marked
    it as its own background read, start in wall-clock seconds, duration, status) to a file."""

    def __init__(self, app, path: Path) -> None:
        self.app, self.path = app, path

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        import json
        import time

        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        began, status = time.time(), {"code": None}

        async def sending(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
            await send(message)

        box = {"cpu": 0.0}
        token = _READ_CPU.set(box)
        try:
            await self.app(scope, receive, sending)
        finally:
            _READ_CPU.reset(token)
            row = {
                "method": scope["method"],
                "path": scope["path"],
                "background": headers.get("x-thimbleby-read") == "background",
                "start": began,
                "seconds": round(time.time() - began, 4),
                "status": status["code"],
                "cpu_seconds": round(box["cpu"], 4),
                "gc_seconds": round(box.get("gc", 0.0), 4),
            }
            with self.path.open("a") as out:
                out.write(json.dumps(row) + "\n")


def sample_stacks(
    worker, record, path: Path, after: float = 5.0, every: float = 0.5, profile_every: float = 2.0
) -> None:
    """For measuring only. Every `profile_every` seconds, for the whole run, append the request loop's stack and whether
    a step was open (a profile of where its time goes); while a step has run longer than `after` seconds, append every
    thread's stack each `every` seconds; every 30 s append the helper pool's own fallback count and stopped state."""
    import json
    import sys
    import threading
    import time
    import traceback

    depth = 25

    def stack_of(frame) -> list[str]:
        return [line.rstrip() for line in traceback.format_stack(frame)[-depth:]]

    def run() -> None:
        last_pool = last_profile = 0.0
        while True:
            time.sleep(every)
            now = time.time()
            rows = []
            opened = record.open_for("cockpit-requests")  # the request loop's own step, not another thread's
            frames = sys._current_frames()
            names = {t.ident: t.name for t in threading.enumerate()}
            if now - last_profile >= profile_every:
                last_profile = now
                loop = next((i for i, name in names.items() if name == "cockpit-requests"), None)
                if loop is not None and loop in frames:
                    rows.append({"t": now, "profile": stack_of(frames[loop]), "step_open": opened is not None})
            if opened is not None and now - opened > after:
                stacks = {names.get(i, str(i)): stack_of(f) for i, f in frames.items()}
                rows.append({"t": now, "step_age": round(now - opened, 2), "stacks": stacks})
            if now - last_pool > 30:
                last_pool = now
                pool = worker.packet_pool()
                rows.append(
                    {
                        "t": now,
                        "pool": None
                        if pool is None
                        else {
                            "size": pool.size,
                            "fallbacks": pool.fallbacks,
                            "stopped": pool.stopped,
                            "in_use": pool.in_use,
                        },
                        "read_fallbacks": read_fallbacks(),
                    }
                )
            if rows:
                with path.open("a") as out:
                    for row in rows:
                        out.write(json.dumps(row) + "\n")

    threading.Thread(target=run, name="perf-stack-sampler", daemon=True).start()


#: For measuring only: per thread, the request row a read scope is counting into, and how deep the scopes are.
_IN_READ = __import__("threading").local()


def count_read_cpu(store) -> None:
    """For measuring only: time each request's outermost read scope's own CPU (`time.thread_time()` in the thread that
    makes it) and add it to the request's row in the request log; a scope opened inside another is not counted again.
    Collections that run in that thread meanwhile are also added up apart (`gc_seconds`, see `time_collections`).
    Building the response's JSON after the scope is not counted."""
    import time
    from contextlib import contextmanager

    real = store.read_scope

    @contextmanager
    def timed():
        depth = getattr(_IN_READ, "depth", 0)
        if depth:
            _IN_READ.depth = depth + 1
            try:
                with real():
                    yield
            finally:
                _IN_READ.depth -= 1
            return
        box = _READ_CPU.get()
        _IN_READ.depth, _IN_READ.box = 1, box
        began = time.thread_time()
        try:
            with real():
                yield
        finally:
            if box is not None:
                box["cpu"] += time.thread_time() - began
            _IN_READ.depth, _IN_READ.box = 0, None

    store.read_scope = timed


def time_collections(path: Path, every: float = 10.0, long_ms: float = 50.0):
    """For measuring only: time every collection by generation (`gc.callbacks`); every `every` seconds append the count
    and total seconds per generation since the last line, and each collection longer than `long_ms`, with its thread.
    The callback takes no lock (a collection can start in a thread that holds one): it appends to a deque that the
    flushing thread empties. A collection inside a counted read scope is added to that request's `gc_seconds`."""
    import collections as kinds
    import gc
    import json
    import threading
    import time

    done: kinds.deque = kinds.deque()
    began: dict[int, float] = {}

    def on(phase: str, info: dict) -> None:
        ident = threading.get_ident()
        if phase == "start":
            began[ident] = time.perf_counter()
            return
        took = time.perf_counter() - began.pop(ident, time.perf_counter())
        box = getattr(_IN_READ, "box", None)
        if box is not None:
            box["gc"] = box.get("gc", 0.0) + took
        done.append((info.get("generation", 0), took, info.get("collected"), ident, time.time()))

    gc.callbacks.append(on)
    names = {}
    stopped = threading.Event()

    def flush() -> None:
        while not stopped.wait(every):
            totals = {0: [0, 0.0], 1: [0, 0.0], 2: [0, 0.0]}
            longs = []
            while done:
                gen, took, collected, ident, at = done.popleft()
                totals[gen][0] += 1
                totals[gen][1] += took
                if took * 1000 >= long_ms:
                    if ident not in names:
                        names.update({t.ident: t.name for t in threading.enumerate()})
                    longs.append(
                        {
                            "gen": gen,
                            "ms": round(took * 1000, 1),
                            "collected": collected,
                            "thread": names.get(ident, str(ident)),
                            "t": at,
                        }
                    )
            row = {"t": time.time(), "by_gen": {g: [k, round(s, 4)] for g, (k, s) in totals.items()}, "long": longs}
            with path.open("a") as out:
                out.write(json.dumps(row) + "\n")

    flusher = threading.Thread(target=flush, name="perf-gc-timer", daemon=True)
    flusher.start()

    def stop() -> None:
        """Remove the callback and end the flushing thread (for tests)."""
        gc.callbacks.remove(on)
        stopped.set()
        flusher.join()

    return stop


def main(
    root: Path,
    port: int,
    worker: bool = False,
    steps: Path | None = None,
    requests: Path | None = None,
    stacks: Path | None = None,
    collections: Path | None = None,
    read_cpu: bool = False,
) -> None:
    if worker:
        use_stand_in(root)
    ws = Workspace(root)
    cfg = ws.config(env={}, flags={"server.base_path": "/", "server.port": port})
    app = create_app(ws, cfg, TOKEN, start_worker=worker)
    app.state.sessions.pin(TOKEN)
    if worker and steps is not None:
        from tools.perf.steps import StepRecord

        record = StepRecord(path=steps)
        record.attach(app.state.worker)
        if stacks is not None:
            sample_stacks(app.state.worker, record, stacks)
    config_current.warm(ws.config_dir)  # as the real starts do once the app is built
    gc_policy.settle()  # as the real starts do once the app is built
    if read_cpu:
        count_read_cpu(app.state.store)
    if collections is not None:
        time_collections(collections)
    served = RequestLog(app, requests) if requests is not None else app
    uvicorn.run(served, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    refuse_when_low("The measured app")
    extra = sys.argv[3:]
    record = next((Path(a.split("=", 1)[1]) for a in extra if a.startswith("steps=")), None)
    logged = next((Path(a.split("=", 1)[1]) for a in extra if a.startswith("requests=")), None)
    sampled = next((Path(a.split("=", 1)[1]) for a in extra if a.startswith("stacks=")), None)
    timed_gc = next((Path(a.split("=", 1)[1]) for a in extra if a.startswith("gc=")), None)
    main(Path(sys.argv[1]), int(sys.argv[2]), "worker" in extra, record, logged, sampled, timed_gc, "cpu" in extra)
