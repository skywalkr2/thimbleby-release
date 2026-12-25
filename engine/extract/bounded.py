"""Reading a file in a helper process with a time limit and a memory limit (design 6.2).

A crafted file can make a reader run for minutes or take gigabytes while it holds the interpreter, so a timer or a
signal in the same process never gets to stop it, and every screen waits. `read_bounded` asks plugins' readers first in
the caller's process, as `read_file` does, then hands the core's own reading to one helper process and waits for its
answer. Past the time limit, or once the helper's size passes the memory limit, the helper is stopped and the file is
named as not read with the reason; the next file starts a new helper.

* The helper is started with `spawn` on every platform, never forked, so it holds nothing of the server's threads,
  locks or open files. The installed app's entry calls `multiprocessing.freeze_support()` first, so a frozen app starts
  it too.
* The memory limit is kept by the caller looking at the helper's size while it reads, on every platform: the size the
  operating system counts for the process (macOS: its footprint; Windows: its committed and working memory; Linux: its
  resident memory). Where the size can't be read, the time limit alone bounds the read.
* One file is read at a time; a caller waits for the one before it. A helper left large by a big file is replaced after
  it, so the next file starts from a small process.
* When no helper can be started, the file is read in the caller's process, as before, and that is logged; after
  `STOP_AFTER_FAILURES` starts in a row that failed, no helper is tried again until the app restarts.
* A helper ends when the process that started it ends, however that happens.
"""

from __future__ import annotations

import contextlib
import ctypes
import ctypes.util
import logging
import multiprocessing
import os
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

from engine.extract import Read, ReadBounds, media_type_of, read_file
from engine.extract.core import COULDNT_READ, ExtractError, Unsupported

log = logging.getLogger(__name__)

#: How long a new helper may take to start, in seconds, before the file is named as not read. Its start is not counted
#: against the time limit, which is for the reading alone.
START_SECONDS = 120

#: How many helper starts in a row may fail before files are read in the caller's process until the app restarts. Not
#: a setting: a person has no reason to want it different.
STOP_AFTER_FAILURES = 3

#: How often, in seconds, the helper's size and the time are looked at while it reads. Not a setting: it only changes
#: how far past the memory limit a fast-growing read gets before it is stopped.
LOOK_EVERY = 0.02

TOO_SLOW = "it took longer than {seconds:g} seconds to read, so it was stopped"
TOO_BIG = "reading it needed more than {mb:g} MB of memory, so it was stopped"
ENDED = "the reading stopped part-way; the file may be damaged"


# ---- the helper's side ---------------------------------------------------------------------------


def _watch_parent() -> None:
    """End this process when the one that started it ends. Waiting on the parent's handle, never polling."""
    parent = multiprocessing.parent_process()
    if parent is not None:
        parent.join()
    os._exit(0)


def _read_here(
    data: bytes, name: str, media_type: str | None, max_chars: int, max_bytes: int, bounds: Any = None
) -> tuple:
    """One file read with the core's readers, as a plain answer that crosses between processes."""
    try:
        read = read_file(data, name, media_type, max_chars=max_chars, max_bytes=max_bytes, bounds=bounds)
    except Unsupported as err:
        return ("unsupported", err.media_type)
    except ExtractError as err:
        return ("error", err.reason, err.kind, err.place)
    except MemoryError:
        return ("memory",)
    return ("ok", read.text, read.cut, read.kind, read.authors)


def _answer(args: tuple) -> tuple:
    """The helper's answer to one read. Where a reader failed (code, never the file's words) goes with the reason for
    the app to log, since this process has no log of its own. A fault `read_file` didn't turn into a reason is the
    app's own: the answer says the app couldn't read the file, never that it is damaged."""
    try:
        return _read_here(*args)
    except Exception as err:  # a reader never stops the helper
        from engine.app_log import error_place

        return ("error", COULDNT_READ, None, error_place(err))


def _helper_main(conn: Any) -> None:
    threading.Thread(target=_watch_parent, daemon=True, name="parent-watch").start()
    try:
        conn.send(("ready",))
    except (OSError, ValueError):
        return
    while True:
        try:
            args = conn.recv()
        except (EOFError, OSError):
            return
        reply = _answer(args)
        try:
            conn.send(reply)
        except (OSError, ValueError):
            return


# ---- a process's size ----------------------------------------------------------------------------


class _RusageInfo(ctypes.Structure):
    """macOS's `rusage_info_v0`, from `proc_pid_rusage`."""

    _fields_ = [
        ("uuid", ctypes.c_uint8 * 16),
        *[
            (field, ctypes.c_uint64)
            for field in (
                "user_time",
                "system_time",
                "pkg_idle_wkups",
                "interrupt_wkups",
                "pageins",
                "wired_size",
                "resident_size",
                "phys_footprint",
                "proc_start_abstime",
                "proc_exit_abstime",
            )
        ],
    ]


class _MemoryCounters(ctypes.Structure):
    """Windows' `PROCESS_MEMORY_COUNTERS`, from `GetProcessMemoryInfo`."""

    _fields_ = [
        ("cb", ctypes.c_uint32),
        ("PageFaultCount", ctypes.c_uint32),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


_libproc: Any = None


def _mac_size(pid: int) -> int | None:
    global _libproc
    if _libproc is None:
        _libproc = ctypes.CDLL(ctypes.util.find_library("proc") or "/usr/lib/libproc.dylib")
        _libproc.proc_pid_rusage.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
    info = _RusageInfo()
    if _libproc.proc_pid_rusage(pid, 0, ctypes.byref(info)) != 0:
        return None
    return max(info.phys_footprint, info.resident_size)


def _windows_size(pid: int) -> int | None:
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
    query_limited, vm_read = 0x1000, 0x0010
    handle = kernel32.OpenProcess(query_limited | vm_read, False, pid)
    if not handle:
        return None
    try:
        counters = _MemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        if not kernel32.K32GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            return None
        return max(counters.PagefileUsage, counters.WorkingSetSize)
    finally:
        kernel32.CloseHandle(handle)


def _linux_size(pid: int) -> int | None:
    with open(f"/proc/{pid}/statm", encoding="ascii") as handle:
        return int(handle.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")


def process_size(pid: int) -> int | None:
    """The memory a process holds, in bytes, as the operating system counts it; None when it can't be read."""
    try:
        if sys.platform == "darwin":
            return _mac_size(pid)
        if sys.platform == "win32":
            return _windows_size(pid)
        return _linux_size(pid)
    except (OSError, ValueError, AttributeError, IndexError):
        return None


# ---- the caller's side ---------------------------------------------------------------------------


class _Gone(Exception):
    """The helper ended or couldn't be reached before it answered."""


class _NoHelper(Exception):
    """No helper could be started."""


class _Reader:
    """The one helper process files are read in, started when the first file needs it."""

    def __init__(self) -> None:
        self._ctx = multiprocessing.get_context("spawn")
        self._lock = threading.Lock()
        self._process: Any = None
        self._conn: Any = None
        #: Helper starts that failed since the last one that worked.
        self.failed_starts = 0

    @property
    def pid(self) -> int | None:
        return self._process.pid if self._process is not None else None

    def _start(self) -> None:
        if self.failed_starts >= STOP_AFTER_FAILURES:
            raise _NoHelper
        try:
            parent_end, child_end = self._ctx.Pipe()
            process = self._ctx.Process(target=_helper_main, args=(child_end,), daemon=True, name="file-reader")
            process.start()
            child_end.close()
            self._process, self._conn = process, parent_end
            if parent_end.poll(START_SECONDS) and parent_end.recv() == ("ready",):
                self.failed_starts = 0
                return
        except (EOFError, OSError) as err:
            log.warning("the helper process that reads files didn't start: %s", err)
        self._stop()
        self.failed_starts += 1
        raise _NoHelper

    def _stop(self) -> None:
        process, conn, self._process, self._conn = self._process, self._conn, None, None
        with contextlib.suppress(Exception):
            conn.close()
        if process is not None:
            with contextlib.suppress(Exception):
                if process.is_alive():
                    process.kill()
                process.join(5)
                process.close()

    def read(self, args: tuple, seconds: float, memory: int) -> tuple:
        """The helper's answer for one file, or ("time",) or ("memory",) when it was stopped at a limit."""
        with self._lock:
            if self._process is None or not self._process.is_alive():
                self._stop()
                self._start()
            try:
                self._conn.send(args)
            except (OSError, ValueError):
                self._stop()
                raise _Gone from None
            deadline = time.monotonic() + seconds
            while True:
                try:
                    if self._conn.poll(LOOK_EVERY):
                        reply = self._conn.recv()
                        break
                except (EOFError, OSError):
                    self._stop()
                    raise _Gone from None
                if not self._process.is_alive():
                    self._stop()
                    raise _Gone
                size = process_size(self._process.pid)
                if size is not None and size > memory:
                    self._stop()
                    return ("memory",)
                if time.monotonic() > deadline:
                    self._stop()
                    return ("time",)
            # A helper left large by a big file is replaced, so the next file is measured from a small process.
            size = process_size(self._process.pid)
            if reply[0] == "memory" or (size is not None and size > memory // 2):
                self._stop()
            return reply

    def close(self) -> None:
        with self._lock:
            self._stop()


_reader = _Reader()


def reader_pid() -> int | None:
    """The helper process now reading files, if one is running."""
    return _reader.pid


def read_bounded(
    data: bytes,
    name: str,
    media_type: str | None,
    *,
    max_chars: int,
    max_bytes: int,
    seconds: float,
    memory_mb: float,
    plugin: Callable[[str, bytes, str], tuple[str, str] | None] | None = None,
    bounds: ReadBounds | None = None,
) -> Read:
    """The text of one file, as `read_file` gives it, with the core's reading done in the helper process: past
    `seconds`, or once the helper holds more than `memory_mb` megabytes, it is stopped and `ExtractError` says which.
    Plugins' readers are asked first, in this process, as `read_file` asks them."""
    media = media_type_of(name, media_type)
    if len(data) > max_bytes:
        return read_file(data, name, media_type, max_chars=max_chars, max_bytes=max_bytes, bounds=bounds)
    taken = plugin(media, data, name) if plugin is not None else None
    if taken is not None:
        return read_file(
            data, name, media_type, max_chars=max_chars, max_bytes=max_bytes, plugin=lambda *_: taken, bounds=bounds
        )
    args = (data, name, media_type, max_chars, max_bytes, bounds)
    try:
        reply = _reader.read(args, seconds, int(memory_mb * 1024 * 1024))
    except _Gone:
        raise ExtractError(ENDED) from None
    except _NoHelper:
        log.warning("no helper process could be started to read files; reading a file in the app's own process")
        return read_file(data, name, media_type, max_chars=max_chars, max_bytes=max_bytes, bounds=bounds)
    if reply[0] == "ok":
        return Read(reply[1], reply[2], reply[3], reply[4])
    if reply[0] == "unsupported":
        raise Unsupported(reply[1])
    if reply[0] == "error":
        if reply[3]:
            from engine.app_log import log_place

            log_place(log, "A file reader failed in its helper process", place=reply[3])
        raise ExtractError(reply[1], reply[2], reply[3])
    if reply[0] == "time":
        raise ExtractError(TOO_SLOW.format(seconds=seconds))
    raise ExtractError(TOO_BIG.format(mb=memory_mb))
