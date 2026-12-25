"""What the logs say about each run of the app (design 6.13): one kept line at every start naming the build and the
computer, the hooks that write down an error nothing else caught, and a mark that tells the next start the last run
ended without quitting.

The start line holds no content: the version, build number and commit, whether the app is installed or run from
source, the system with its real version and processor type, the Python version, the add-ons turned on with their
versions, how many records and ledger entries the workspace holds, and the log's level. It is written at warning level
(or the log's own level when that is higher), so the log always keeps it, and the installed app adds it to its desktop
log too.

The running mark is a small file in the workspace's private folder, written when the app starts and taken away when it
stops cleanly, or when the system asks it to end (`engine/system_end.py`). When a start finds one, the last run ended
with neither: a crash, a kill or a power cut, which can't be told apart. The log says so with that run's build and
when it was last seen, and Today offers Report a problem until the person reports it or sets the line aside.
"""

from __future__ import annotations

import contextlib
import faulthandler
import json
import logging
import platform
import sys
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from engine.state_file import write_whole

log = logging.getLogger("engine.start")
crash_log = logging.getLogger("engine.crash")

#: The running mark, in the workspace's private folder.
MARK = "run_mark.json"
#: What a start found of a run that ended without quitting, kept until the person reports it or sets it aside.
ENDED = "ended_unexpectedly.json"
#: The file beside the desktop log that the fault handler writes a crash of Python itself to.
FAULTS = "faults.log"


def system_text() -> str:
    """The operating system with its real version and the processor type, such as "macOS 15.2 arm64" or "Windows 11
    10.0.26100 AMD64": no computer name and no user."""
    name = platform.system()
    machine = platform.machine()
    if name == "Darwin":
        shown = f"macOS {platform.mac_ver()[0]}"
    elif name == "Windows":
        shown = f"Windows {platform.release()} {platform.version()}"
    else:
        shown = f"{name} {platform.release()}"
    return " ".join(part for part in (shown.strip(), machine) if part)


def build_text() -> str:
    """The app's version with its build number and commit, such as "0.1.0 build 412 (6fb3249a1c2d)"; a copy with no
    build stamp (run from source, or frozen outside the release build) says it has no build number."""
    from engine import build_info

    found = build_info.current()
    if found.number is None:
        return f"{found.version} (no build number)"
    return f"{found.version} build {found.number}" + (f" ({found.commit})" if found.commit else "")


def _addons(cfg: Any, store: Any) -> str:
    enabled = list(getattr(getattr(getattr(cfg, "workspace", None), "plugins", None), "enabled", []) or [])
    if not enabled:
        return "none"
    status: dict[str, Any] = {}
    with contextlib.suppress(Exception):  # an add-on host that can't be read still lets the names be written
        status = dict(getattr(getattr(store, "plugins", None), "status", {}) or {})
    shown = []
    for name in enabled:
        found = status.get(name)
        version = getattr(found, "version", None)
        shown.append(f"{name} {version}" if version else name)
    return ", ".join(shown)


def _counts(store: Any) -> str:
    try:
        view = store.read()
        records = view.sql("SELECT COUNT(*) FROM records").fetchone()[0]
        ledger = view.sql("SELECT COUNT(*) FROM ledger").fetchone()[0]
    except Exception:  # a store that can't be counted is said so; the line is still written
        return "records ?, ledger ?"
    return f"records {records}, ledger {ledger}"


def start_facts(cfg: Any = None, store: Any = None) -> str:
    """The start line's facts, in one line with no content."""
    parts = [
        f"Thimbleby {build_text()}",
        "installed" if getattr(sys, "frozen", False) else "run from source",
        system_text(),
        f"Python {platform.python_version()}",
    ]
    if cfg is not None:
        parts.append(f"add-ons: {_addons(cfg, store)}")
    if store is not None:
        parts.append(_counts(store))
    if cfg is not None:
        parts.append(f"log level {cfg.server.log_level}")
    return "; ".join(parts)


def write_start_line(cfg: Any, store: Any) -> str:
    """Write the start line to the app's log, at a level it keeps, and to the desktop log when the installed app runs.
    Returns the line."""
    from engine import launcher

    line = "Started: " + start_facts(cfg, store)
    level = max(logging.WARNING, getattr(logging, str(cfg.server.log_level).upper(), logging.WARNING))
    log.log(level, "%s", line)
    launcher.note(line)
    return line


# --- what nothing else caught ----------------------------------------------------------------------------------------

_hooks_installed = False
_fault_file: Any = None
_earlier_faults = False


def _uncaught(kind: type[BaseException], error: BaseException, trace: Any, where: str) -> None:
    if issubclass(kind, KeyboardInterrupt | SystemExit):
        return
    with contextlib.suppress(Exception):  # writing down a crash must never be a second one
        crash_log.critical("An error nothing caught ended %s", where, exc_info=(kind, error, trace))
        from engine import launcher

        launcher.note(f"an error nothing caught ended {where}: {kind.__name__}")


def install_hooks(logs: Path | None = None) -> None:
    """Write any error that nothing else caught to the log with its traceback: in the main thread
    (`sys.excepthook`) and in any other (`threading.excepthook`). With `logs`, a crash of Python itself (a fault in a
    library written in C) is written to `faults.log` there. Installing twice does nothing more."""
    global _hooks_installed, _fault_file, _earlier_faults
    if not _hooks_installed:
        earlier_main, earlier_thread = sys.excepthook, threading.excepthook

        def main_hook(kind: type[BaseException], error: BaseException, trace: Any) -> None:
            _uncaught(kind, error, trace, "the app")
            earlier_main(kind, error, trace)

        def thread_hook(found: threading.ExceptHookArgs) -> None:
            name = found.thread.name if found.thread is not None else "a thread"
            if found.exc_value is not None:
                _uncaught(found.exc_type, found.exc_value, found.exc_traceback, f"the thread {name}")
            earlier_thread(found)

        sys.excepthook = main_hook
        threading.excepthook = thread_hook
        _hooks_installed = True
    if logs is not None and _fault_file is None:
        with contextlib.suppress(OSError, ValueError, RuntimeError):
            logs.mkdir(parents=True, exist_ok=True)
            _fault_file = (logs / FAULTS).open("a", encoding="utf-8")  # noqa: SIM115 - open for the whole run
            _earlier_faults = faulthandler.is_enabled()
            faulthandler.enable(file=_fault_file, all_threads=True)


def close_faults() -> None:
    """Let go of `faults.log`, before the folder it is in can be deleted."""
    global _fault_file
    if _fault_file is not None:
        faulthandler.disable()
        _fault_file.close()
        _fault_file = None
        if _earlier_faults:
            with contextlib.suppress(OSError, ValueError, RuntimeError, AttributeError):  # an error stream with no file
                faulthandler.enable(file=sys.__stderr__ or sys.stderr, all_threads=True)


def stderr_to(file: Path) -> bool:
    """In the installed app, send the error stream to `file` when it goes nowhere (the null device, or none at all),
    so what a library prints there is kept. A stream something reads (a terminal, a pipe) is left as it is. True when
    it was sent there."""
    import os

    stream = sys.stderr
    try:
        nowhere = stream is None or os.path.samefile(os.devnull, getattr(stream, "name", "")) or _is_null_fd(stream)
    except (OSError, ValueError, TypeError):
        nowhere = False
    if not nowhere:
        return False
    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        sys.stderr = file.open("a", encoding="utf-8", buffering=1)  # noqa: SIM115 - the stream for the whole run
    except OSError:
        return False
    return True


def _is_null_fd(stream: Any) -> bool:
    import os

    try:
        found = os.fstat(stream.fileno())
        null = os.stat(os.devnull)
    except (OSError, ValueError, AttributeError):
        return False
    return (found.st_dev, found.st_ino) == (null.st_dev, null.st_ino)


# --- the running mark ------------------------------------------------------------------------------------------------


def _read(path: Path) -> dict[str, Any] | None:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) else None


def mark_running(ws: Any, last_seen: str | None = None, now: datetime | None = None) -> dict[str, Any] | None:
    """Write the running mark for this run. When the last run left one, it ended without quitting: that is logged
    with its build and `last_seen` (when it last showed it was alive), kept for Today, and returned."""
    now = now or datetime.now(UTC)
    path = Path(ws.private_dir) / MARK
    earlier = _read(path) if path.exists() else None
    if earlier is not None:
        earlier = {**earlier, "last_seen": last_seen or earlier.get("started"), "found": now.isoformat()}
        log.warning(
            "The last run ended without quitting: Thimbleby %s, started %s, last seen %s",
            earlier.get("build") or "?",
            earlier.get("started") or "?",
            earlier.get("last_seen") or "?",
        )
        with contextlib.suppress(OSError):
            write_whole(Path(ws.private_dir) / ENDED, json.dumps(earlier, sort_keys=True), mode=0o600)
    with contextlib.suppress(OSError):
        write_whole(path, json.dumps({"build": build_text(), "started": now.isoformat()}, sort_keys=True), mode=0o600)
    return earlier


def mark_quit(ws: Any) -> None:
    """This run stops cleanly: its mark goes."""
    mark_ending(ws.private_dir)


def mark_ending(private_dir: Path | str) -> None:
    """The run in this private folder was asked to end: its mark goes now, since the system may not wait for the work
    to stop. Taking it away again when the run has stopped does nothing."""
    with contextlib.suppress(OSError):
        (Path(private_dir) / MARK).unlink(missing_ok=True)


def ended_unexpectedly(ws: Any) -> dict[str, Any] | None:
    """The last run that ended without quitting, while the person has neither reported it nor set it aside: its build,
    when it started and when it was last seen. None otherwise."""
    return _read(Path(ws.private_dir) / ENDED)


def set_aside_ended(ws: Any) -> None:
    """The person reported it, or set the line aside: Today stops offering it."""
    with contextlib.suppress(OSError):
        (Path(ws.private_dir) / ENDED).unlink(missing_ok=True)
