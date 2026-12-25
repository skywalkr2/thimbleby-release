"""Leases: one holder at a time for a named role (the running instance, the scheduler).

A lease has an expiry that the holder keeps pushing forward with heartbeats. Another process may take it after it
expires, at once when its holder is a process on this computer that is no longer running, or by an explicit takeover.
The holder id starts with the process id, so this computer can tell a stopped copy from one that is still open.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import socket
import sqlite3
import sys
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from engine.storage.store import Store, StoreError

INSTANCE = "instance"

log = logging.getLogger(__name__)

_HOLDER_WITH_PID = re.compile(r"^(\d+)-.+$")


@dataclass(frozen=True)
class LeaseInfo:
    name: str
    holder: str
    host: str
    heartbeat: str
    expires: str


def holder_pid(holder: str) -> int | None:
    """The process id a holder id starts with, or None for an id that doesn't name one."""
    match = _HOLDER_WITH_PID.match(holder)
    return int(match.group(1)) if match else None


def process_running(pid: int) -> bool | None:
    """Whether a process with this id is running on this computer; None when this computer can't tell."""
    if pid <= 0:
        return None
    if sys.platform == "win32":
        return _running_on_windows(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return None
    return True


#: What Windows answers: the right to wait for a process, the wait that found it still running, and why it couldn't be
#: opened (no such process, or one this account may not touch, which is running all the same).
_SYNCHRONIZE, _STILL_RUNNING, _NO_SUCH, _DENIED = 0x00100000, 0x102, 87, 5


def _running_on_windows(pid: int, kernel32: Any = None, last_error: Callable[[], int] | None = None) -> bool | None:
    import ctypes

    if kernel32 is None or last_error is None:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        last_error = ctypes.get_last_error  # type: ignore[attr-defined]
        kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel32.WaitForSingleObject.restype = ctypes.c_uint32
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    process = kernel32.OpenProcess(_SYNCHRONIZE, False, pid)
    if not process:
        return {_NO_SUCH: False, _DENIED: True}.get(last_error())
    try:
        # An ended process can still be opened while something holds it; it is over when the wait finds it ended.
        return {0: False, _STILL_RUNNING: True}.get(kernel32.WaitForSingleObject(process, 0))
    finally:
        kernel32.CloseHandle(process)


def process_running_for(holder: str) -> bool:
    """True when the holder id names a process that is running here."""
    pid = holder_pid(holder)
    return pid is not None and process_running(pid) is True


class LeaseHeld(Exception):
    """Someone else holds the lease and it hasn't expired."""

    def __init__(self, info: LeaseInfo):
        self.info = info
        #: Whether a copy on this computer holds it, rather than one on another.
        self.here = this_computer = info.host == socket.gethostname()
        if this_computer and process_running_for(info.holder):
            text = "It is already open in another window on this computer. Close it there."
        else:
            where = "on this computer" if this_computer else f"on {info.host}"
            text = (
                f"This workspace is already open {where} (last heartbeat {info.heartbeat}). Close it there. "
                "If that copy has stopped without closing, run `thimbleby takeover` to open it here."
            )
        super().__init__(text)


def wait_out(info: LeaseInfo, database: Path, stop: threading.Event, *, pause: float = 1.0) -> None:
    """Wait for a lease another copy left to run out. It returns sooner when the lease changes: that copy closed and
    gave it back, or renewed it, so it is alive and waiting longer would be for nothing. `stop` ends the wait."""
    until = datetime.fromisoformat(info.expires)
    while (left := (until - _now()).total_seconds()) > 0 and not stop.wait(min(pause, left)):
        try:
            with contextlib.closing(sqlite3.connect(f"file:{database}?mode=ro", uri=True)) as db:
                row = db.execute("SELECT holder, heartbeat FROM leases WHERE name=?", (info.name,)).fetchone()
        except sqlite3.Error:
            continue  # it can't be read this moment; the time it runs out is known
        if row != (info.holder, info.heartbeat):
            return


class LeaseLost(StoreError):
    """Another copy took the workspace over (while this one was asleep or stalled), so this copy writes nothing more."""

    code = "taken"

    def __init__(self) -> None:
        super().__init__("Another copy of the app took over this workspace, so this copy stopped saving.")


def _now() -> datetime:
    return datetime.now(UTC)


class Lease:
    def __init__(self, store: Store, name: str = INSTANCE, *, ttl_seconds: int = 60, holder: str | None = None):
        self.store = store
        self.name = name
        self.ttl = timedelta(seconds=ttl_seconds)
        self.holder = holder or f"{os.getpid()}-{uuid.uuid4().hex}"
        self.host = socket.gethostname()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        #: When the lease was last renewed (or taken), on the clock that moves while the computer sleeps.
        self._beat = _now()
        #: Set once another holder is found to have the lease; nothing is written after that.
        self.lost = False

    def current(self) -> LeaseInfo | None:
        row = self.store.read().sql("SELECT * FROM leases WHERE name=?", (self.name,)).fetchone()
        return LeaseInfo(**dict(row)) if row else None

    def acquire(self, *, force: bool = False) -> None:
        with self.store.transaction() as tx:
            row = tx.sql("SELECT * FROM leases WHERE name=?", (self.name,)).fetchone()
            now = _now()
            if row and not force and row["holder"] != self.holder and datetime.fromisoformat(row["expires"]) > now:
                if not self._stopped_on_this_computer(row):
                    raise LeaseHeld(LeaseInfo(**dict(row)))
                log.info("Took over the lease %r from a copy on this computer that is no longer running.", self.name)
            tx.sql(
                "INSERT INTO leases(name, holder, host, heartbeat, expires) VALUES(?,?,?,?,?) "
                "ON CONFLICT(name) DO UPDATE SET holder=excluded.holder, host=excluded.host, "
                "heartbeat=excluded.heartbeat, expires=excluded.expires",
                (self.name, self.holder, self.host, now.isoformat(), (now + self.ttl).isoformat()),
            )
        self._beat = now

    def _stopped_on_this_computer(self, row: Any) -> bool:
        """True when the held lease belongs to a process on this computer that is no longer running."""
        if row["host"] != self.host:
            return False
        pid = holder_pid(row["holder"])
        return pid is not None and process_running(pid) is False

    def heartbeat(self) -> bool:
        """Push the expiry forward. Returns False if the lease was taken over."""
        if self.lost:
            return False
        with self.store.unguarded(), self.store.transaction() as tx:
            now = _now()
            cur = tx.sql(
                "UPDATE leases SET heartbeat=?, expires=? WHERE name=? AND holder=?",
                (now.isoformat(), (now + self.ttl).isoformat(), self.name, self.holder),
            )
            kept = cur.rowcount == 1
        if kept:
            self._beat = now
        else:
            self.lost = True
        return kept

    def guard(self) -> None:
        """Before a write: when the lease has not been renewed for half its time (a laptop waking, a stalled
        process), renew it now, and refuse the write with `LeaseLost` when another copy holds it. A lease that
        expired with nobody taking it is simply renewed."""
        if self.lost:
            raise LeaseLost
        if _now() - self._beat > self.ttl / 2 and not self.heartbeat():
            raise LeaseLost

    def guard_writes(self) -> None:
        """Have the store call `guard` before every write, and let the app find out (`store.lease`) that it was lost."""
        self.store.write_guard = self.guard
        self.store.lease = self  # type: ignore[attr-defined]

    def release(self) -> None:
        self._stop.set()
        with self.store.unguarded(), self.store.transaction() as tx:  # closing is never refused for a lost lease
            tx.sql("DELETE FROM leases WHERE name=? AND holder=?", (self.name, self.holder))

    def keep_alive(self, on_lost: Callable[[], None] | None = None) -> None:
        """Heartbeat in the background every third of the lease time until released. A renewal that fails (the database
        busy, the disk away for a moment) says nothing about who holds the lease: it is tried again soon, and as often
        as it takes. Only a lease found in another copy's name ends it."""
        interval = self.ttl.total_seconds() / 3
        self.guard_writes()

        def run() -> None:
            wait = interval
            while not self._stop.wait(wait):
                try:
                    kept = self.heartbeat()
                except Exception:
                    if self._stop.is_set():
                        return
                    log.warning("Couldn't renew the hold on this workspace; trying again", exc_info=True)
                    wait = interval / 4
                    continue
                if self._stop.is_set():
                    return  # given back while the renewal waited its turn: closed, not taken
                if not kept:
                    if on_lost:
                        on_lost()
                    return
                wait = interval

        self._thread = threading.Thread(target=run, name=f"lease-{self.name}", daemon=True)
        self._thread.start()
