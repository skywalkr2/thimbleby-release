"""Helper processes that build what the assistant is shown, so the screens stay quick while it works (design 6.7).

A packet build is the heavy, read-only part of a step of background work. A helper opens the workspace's database with
connections that refuse every write, builds the packet, works out which records it shows (`reads_of`) and hands both
back; every write, the ledger, Undo and the version check at apply stay in the server. The pool is not tied to the
dispatcher: a caller gives `build` the in-process way to do the same work, which runs when there are no helpers
(`size` 0), when a helper hangs past its time, or when it dies.

* Helpers are started with `spawn` on every platform, never forked, so they hold nothing of the server's threads, locks
  or open files.
* Each job carries a stamp of the settings and add-ons the caller expects. A helper whose loaded settings carry another
  stamp loads them again before the job. `rebuild()` replaces every helper.
* A job that runs over its time, or whose helper dies, kills that helper, rebuilds the pool once and runs in the
  caller's own process; the pool counts it (`fallbacks`) and logs why. If that run fails too, the failure is the
  caller's. After `STOP_AFTER_FAILURES` failures in a row the pool stops using helpers (every job then runs in the
  caller's process, with no helper started and no wait) until `configure` is called or the app restarts; the caller
  reads `stopped` and tells the person.
* Each job carries the add-ons the app has turned off, which the helper turns off in its own copy before it builds; an
  add-on turned off during the build comes back with the refusal (`PacketRefused.turned_off`), for the caller to turn
  off in the app.
* A helper ends when the process that started it ends, however that happens, so none outlives the app."""

from __future__ import annotations

import contextlib
import contextvars
import hashlib
import importlib
import logging
import multiprocessing
import os
import queue
import threading
import time
import traceback
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

from engine.packet import PacketRefused, build, reads_of

log = logging.getLogger(__name__)

#: How many failures in a row (a helper that did not answer) stop the pool using helpers. Not a setting: a person
#: has no reason to want it different, and a lower or higher number only changes how long a broken start is paid for.
STOP_AFTER_FAILURES = 3

#: What a helper says once it runs, before it is given a job.
READY = ("ready", None)

#: The job a helper runs for a packet, by the name `PacketPool.run` takes.
BUILD_JOB = "engine.packet_helpers:build_job"

#: How long the installed add-ons are kept before they are looked at again for the stamp.
_INSTALLED_KEEP_SECONDS = 5.0
_installed_kept: tuple[float, tuple[str, ...]] | None = None
_installed_lock = threading.Lock()


class HelperFailed(Exception):
    """A helper did not give an answer: it ran over its time, ended, or raised something that is not a refusal.
    `broken` is whether the helper itself is gone (over its time or ended), and not only that the job raised."""

    def __init__(self, message: str, *, broken: bool = True):
        super().__init__(message)
        self.broken = broken

    def summary(self) -> str:
        """Why, in a line that holds no content: a helper that raised is named by the error's type alone (its text can
        carry what it was working on); one that went is named by what happened."""
        if self.broken:
            return str(self)
        last = str(self).strip().splitlines()[-1] if str(self).strip() else ""
        return "raised " + (last.partition(":")[0].strip() or "an error")


def build_packet(ws: Any, store: Any, cfg: Any, request_id: str, today: date) -> tuple[Any, dict[tuple[str, str], int]]:
    """The packet for a request and the records it shows with their versions, on any store. The versions are held
    from before the build, so an edit meanwhile is never taken as seen. The same function runs in a helper and in the
    app, so the two give the same answer."""
    known = store.version_snapshot()
    try:
        packet = build(ws, store, cfg, request_id, today)
        return packet, reads_of(store, packet, known)
    finally:
        known.close()


def settings_stamp(root: Path) -> str:
    """What the settings and the installed add-ons are now, as one short text: it changes when a settings file, an
    override in the environment, an add-on's manifest or the set of installed add-ons changes."""
    from engine.config.current import _installed, _signature

    global _installed_kept
    now = time.monotonic()
    with _installed_lock:
        if _installed_kept is None or now - _installed_kept[0] >= _INSTALLED_KEEP_SECONDS:
            _installed_kept = (now, _installed())
        installed = _installed_kept[1]
    digest = hashlib.sha256(_signature(Path(root) / "config", os.environ).encode())
    digest.update("\n".join(installed).encode())
    return digest.hexdigest()


# ---- the helper's side ---------------------------------------------------------------------------


class HelperState:
    """What a helper holds between jobs: the workspace's settings and a store that refuses writes, loaded when a job
    first needs them and dropped when a job arrives with another stamp."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.stamp: str | None = None
        #: How many times the settings were dropped to be loaded again (a stamp that differed).
        self.reloads = 0
        self._parts: tuple[Any, Any, Any] | None = None

    def expect(self, stamp: str | None) -> None:
        if stamp != self.stamp:
            if self.stamp is not None:
                self.reloads += 1
            self.close()
            self.stamp = stamp

    def parts(self, sent: Any = None) -> tuple[Any, Any, Any]:
        """The workspace, its store (every connection refuses writes) and its settings, loaded on first use. Settings
        the server sent with the job are the ones used; with none, they are read from the files."""
        if self._parts is None:
            from engine.config.loader import load_config
            from engine.storage import Store
            from engine.workspace import Workspace

            ws = Workspace(self.root)
            cfg = sent if sent is not None else load_config(ws.config_dir, env=dict(os.environ))
            self._parts = (ws, Store(ws.db_path, cfg=cfg, query_only=True), cfg)
        ws, store, cfg = self._parts
        return ws, store, (sent if sent is not None else cfg)

    def close(self) -> None:
        if self._parts is not None:
            with contextlib.suppress(Exception):
                self._parts[1].close()
            self._parts = None


def turned_off(host: Any) -> dict[str, str]:
    """The add-ons a plugin host has turned off, with the reason each gives."""
    return {name: status.reason or "" for name, status in host.status.items() if status.state == "disabled"}


def build_job(state: HelperState, request_id: str, today: date, sent: Any = None, off: dict[str, str] | None = None):
    """The packet job. `off` is what the app has turned off now: the helper's own copy is brought to the same before the
    build. A refusal carries what the build itself turned off (`turned_off`), which the app turns off too."""
    ws, store, cfg = state.parts(sent)
    host = store.plugins
    for name, reason in (off or {}).items():
        if name in host.status and host.active(name):
            host.disable(name, reason)
    before = turned_off(host)
    try:
        return build_packet(ws, store, cfg, request_id, today)
    except PacketRefused as err:
        err.turned_off = {n: r for n, r in turned_off(host).items() if n not in before}
        raise


def _resolve(job: str) -> Callable[..., Any]:
    module, _, name = job.partition(":")
    return getattr(importlib.import_module(module), name)


def _watch_parent() -> None:
    """End this process when the one that started it ends. Waiting on the parent's handle, never polling."""
    parent = multiprocessing.parent_process()
    if parent is not None:
        parent.join()
    os._exit(0)


def _helper_main(conn: Any, root: str) -> None:
    threading.Thread(target=_watch_parent, daemon=True, name="parent-watch").start()
    with contextlib.suppress(OSError, ValueError):
        conn.send(READY)
    state = HelperState(Path(root))
    try:
        while True:
            try:
                job, args, stamp = conn.recv()
            except (EOFError, OSError):
                return
            try:
                state.expect(stamp)
                reply: tuple[str, Any] = ("ok", _resolve(job)(state, *args))
            except PacketRefused as err:
                reply = ("refused", (str(err), dict(getattr(err, "turned_off", None) or {})))
            except Exception:
                reply = ("error", traceback.format_exc())
            try:
                conn.send(reply)
            except (OSError, ValueError):
                return
    finally:
        state.close()


# ---- the server's side ---------------------------------------------------------------------------


class _Helper:
    def __init__(self, process: Any, conn: Any, generation: int):
        self.process = process
        self.conn = conn
        self.generation = generation
        self.ready = False
        self.dead = False

    @property
    def pid(self) -> int | None:
        return self.process.pid

    def kill(self) -> None:
        with contextlib.suppress(Exception):
            self.conn.close()
        with contextlib.suppress(Exception):
            if self.process.is_alive():
                self.process.kill()
            self.process.join(5)
            self.process.close()


class PacketPool:
    """`size` helper processes for the workspace at `root`; `size` 0 runs every job in the caller's process."""

    def __init__(self, root: Path | str, size: int, timeout: float):
        self.root = Path(root)
        self.size = size
        self.timeout = timeout
        #: Jobs that ran in the caller's process because a helper failed to answer, since the pool was made.
        self.fallbacks = 0
        #: Helper failures since the last job a helper answered.
        self.failures_in_a_row = 0
        #: Why the pool stopped using helpers (None while it uses them); set after `STOP_AFTER_FAILURES` in a row.
        self.stopped_for: str | None = None
        #: How many times every helper was replaced (by `rebuild`, including after a failure).
        self.rebuilds = 0
        self._ctx = multiprocessing.get_context("spawn")
        self._lock = threading.Lock()
        self._generation = 0
        self._started = False
        self._helpers: list[_Helper] = []
        self._idle: queue.Queue[_Helper] = queue.Queue()

    # -- helpers -----------------------------------------------------------------------------

    def _start_locked(self) -> None:
        self._idle = queue.Queue()
        for _ in range(self.size):
            parent_end, child_end = self._ctx.Pipe()
            process = self._ctx.Process(
                target=_helper_main, args=(child_end, str(self.root)), daemon=True, name="packet-helper"
            )
            process.start()
            child_end.close()
            helper = _Helper(process, parent_end, self._generation)
            self._helpers.append(helper)
            self._idle.put(helper)
        self._started = True

    def start(self) -> None:
        """Start the helpers now (otherwise the first job does)."""
        with self._lock:
            if not self._started and self.size > 0:
                self._start_locked()

    def pids(self) -> list[int]:
        """The processes of the helpers now running."""
        with self._lock:
            return [h.pid for h in self._helpers if h.pid is not None]

    def rebuild(self) -> None:
        """Replace every helper (settings or add-ons changed, or one failed). New ones start with the next job."""
        with self._lock:
            old, self._helpers = self._helpers, []
            self._generation += 1
            self._started = False
            self._idle = queue.Queue()
            self.rebuilds += 1
        for helper in old:
            helper.kill()

    @property
    def stopped(self) -> bool:
        """Whether helpers have been given up on until the settings change or the app restarts."""
        return self.stopped_for is not None

    @property
    def in_use(self) -> bool:
        """Whether a job now goes to a helper."""
        return self.size > 0 and not self.stopped

    def configure(self, size: int, timeout: float) -> None:
        """Take a new size or time limit: a changed size replaces the helpers; a new time applies to the next job.
        Changed settings also give helpers another chance after the pool stopped using them."""
        changed = size != self.size
        self.size = size
        self.timeout = timeout
        with self._lock:
            self.stopped_for, self.failures_in_a_row = None, 0
        if changed:
            self.rebuild()

    def close(self) -> None:
        with self._lock:
            old, self._helpers = self._helpers, []
            self._generation += 1
            self._started = False
            self._idle = queue.Queue()
        for helper in old:
            helper.kill()

    # -- jobs --------------------------------------------------------------------------------

    def build(
        self,
        request_id: str,
        today: date,
        stamp: str | None,
        local: Callable[[], Any],
        cfg: Any = None,
        off: dict[str, str] | None = None,
    ) -> Any:
        """The packet and its reads for a request. `local` does the same in the caller's process. `cfg`, when given,
        is the server's settings as they are now (flags, environment and profile included), sent with the job. `off`
        is the add-ons the app has turned off, with their reasons; the helper turns them off in its own copy."""
        args: tuple = (request_id, today)
        if cfg is not None or off:
            args += (cfg, dict(off) if off else None)
        return self.run(BUILD_JOB, args, stamp, local, cfg)

    def run(self, job: str, args: tuple, stamp: str | None, local: Callable[[], Any], cfg: Any = None) -> Any:
        """Run `job` ("module:function", called with the helper's state and `args`) in a helper and give its result. A
        refusal (`PacketRefused`) comes back as itself. If no helper answers in time, the job runs through `local`,
        held to the same time limit (`in_app`); `cfg` words the refusal when that runs over too."""
        if not self.in_use:
            return local()
        if stamp is None:
            stamp = settings_stamp(self.root)
        helper = self._take()
        broken = True
        try:
            result = self._ask(helper, job, args, stamp)
        except PacketRefused:
            self._answered()  # a refusal is an answer
            raise
        except HelperFailed as err:
            broken = err.broken
            reason = err.summary()
        else:
            self._answered()
            return result
        finally:
            self._give_back(helper)
        # A helper that went is replaced along with the others (they may share the cause), once; then the job runs here.
        if broken and helper.generation == self._generation:
            self.rebuild()
        self._failed(job, reason, broken)
        return self.in_app(local, cfg)

    def in_app(self, local: Callable[[], Any], cfg: Any = None) -> Any:
        """`local` run in the caller's process in place of a helper, held to the helpers' time limit: it runs on a
        thread of its own, and when it has not finished in time the caller gets a refusal for the person
        (`input.too_slow`) and goes on with other work. A thread can't be stopped, so that run ends by itself and what
        it built is dropped; building only reads, so nothing is left half done."""
        finished = threading.Event()
        outcome: dict[str, Any] = {}
        context = contextvars.copy_context()

        def work() -> None:
            try:
                outcome["value"] = context.run(local)
            except BaseException as err:  # given to the caller as it was raised
                outcome["error"] = err
            finally:
                finished.set()

        threading.Thread(target=work, name="packet-in-app", daemon=True).start()
        if not finished.wait(self.timeout):
            from engine.sides import word

            log.error("A packet built in the app ran over the helpers' time of %ss and was left", self.timeout)
            raise PacketRefused(word(cfg, "input.too_slow").format(seconds=f"{self.timeout:g}"))
        if "error" in outcome:
            raise outcome["error"]
        return outcome["value"]

    def _answered(self) -> None:
        with self._lock:
            self.failures_in_a_row = 0

    def _failed(self, job: str, reason: str, broken: bool) -> None:
        """Count a job that ran in the caller's process, say why, and stop using helpers after enough in a row. The log
        line holds the job's name and the reason's first words, never what the job was working on."""
        with self._lock:
            self.fallbacks += 1
            self.failures_in_a_row += 1
            row = self.failures_in_a_row
            stopping = row >= STOP_AFTER_FAILURES and self.stopped_for is None
            if stopping:
                self.stopped_for = reason
        log.warning(
            "A packet helper gave no answer for %s (%s; %s), so it was built in the app (%d in a row)",
            job,
            reason,
            "the helper was replaced" if broken else "the helper is still there",
            row,
        )
        if stopping:
            log.error("Packet helpers stopped after %d failures in a row (%s); building in the app", row, reason)

    def _take(self) -> _Helper:
        self.start()
        while True:
            with self._lock:
                idle = self._idle
            try:
                helper = idle.get(timeout=1)
            except queue.Empty:
                continue
            if helper.generation == self._generation:
                return helper
            helper.kill()

    def _give_back(self, helper: _Helper) -> None:
        if helper.generation == self._generation and not helper.dead:
            with self._lock:
                self._idle.put(helper)

    def _wait_ready(self, helper: _Helper, until: float) -> None:
        """Wait for a new helper's first word. Until it has said it, its end of the pipe may still be held here on some
        systems, so a send to a helper that ended while it started would wait for ever instead of failing."""
        while not helper.ready:
            if helper.conn.poll(min(0.2, max(0.0, until - time.monotonic()))):
                helper.ready = helper.conn.recv() == READY
            elif not helper.process.is_alive():
                raise HelperFailed("ended while it started")
            elif time.monotonic() >= until:
                raise HelperFailed("ran over its time")

    def _ask(self, helper: _Helper, job: str, args: tuple, stamp: str) -> Any:
        until = time.monotonic() + self.timeout
        try:
            self._wait_ready(helper, until)
            helper.conn.send((job, args, stamp))
            if not helper.conn.poll(max(0.0, until - time.monotonic())):
                raise HelperFailed("ran over its time")
            kind, value = helper.conn.recv()
        except HelperFailed:
            self._drop(helper)
            raise
        except (EOFError, OSError, ValueError) as err:
            self._drop(helper)
            raise HelperFailed(f"ended without an answer ({err.__class__.__name__})") from err
        if kind == "ok":
            return value
        if kind == "refused":
            text, off = value
            refusal = PacketRefused(text)
            refusal.turned_off = off
            raise refusal
        raise HelperFailed(value, broken=False)

    def _drop(self, helper: _Helper) -> None:
        helper.dead = True
        helper.kill()
        with self._lock:
            if helper in self._helpers:
                self._helpers.remove(helper)
