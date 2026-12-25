"""An end the system asks for is an ordinary end (S-1931): a log-out, a shut-down, a closed terminal or a stop from
another program stops the app as Quit does, once, and the next start says nothing of it."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.error import URLError
from urllib.request import urlopen

import pytest

from engine import desktop, run_record, system_end
from tests.platforms import set_home
from tests.test_fake_services import free_port

on_posix = pytest.mark.skipif(sys.platform == "win32", reason="signals; Windows tells the end by an event")


def _until(true, seconds: float = 60) -> bool:
    end = time.monotonic() + seconds
    pause = threading.Event()
    while not true():
        if time.monotonic() > end:
            return False
        pause.wait(0.02)
    return True


def _answers(port: int) -> bool:
    try:
        with urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1) as found:
            return found.status == 200
    except (URLError, OSError):
        return False


@pytest.fixture
def served(tmp_path):
    """Start `thimbleby serve` on a new workspace as a person does, with whatever else the start needs."""
    from engine.workspace import init_workspace

    root = tmp_path / "ws"
    init_workspace(root)
    port = free_port()
    environment = {**os.environ, "HOME": str(tmp_path / "home"), "THIMBLEBY__STORAGE__BACKUPS__AUTOMATIC": "false"}
    command = [sys.executable, "-m", "engine.cli", "serve", "-w", str(root), "--port", str(port), "--no-open"]
    runs: list[subprocess.Popen] = []

    def start(**options) -> tuple[subprocess.Popen, Path, int]:
        streams = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, **options}
        runs.append(subprocess.Popen(command, env=environment, cwd=Path(__file__).parents[1], **streams))
        return runs[-1], root / ".thimbleby", port

    yield start
    for run in runs:
        if run.poll() is None:
            run.kill()
        run.wait(30)


@on_posix
@pytest.mark.parametrize("when", ["serving", "starting"])
def test_a_stop_from_another_program_ends_a_command_line_run_as_ctrl_c_does(served, when):
    run, private, port = served()
    mark = private / run_record.MARK
    assert _until(mark.exists)
    if when == "serving":
        assert _until(lambda: _answers(port))
    run.send_signal(signal.SIGTERM)
    assert run.wait(60) == 0
    assert not mark.exists()


@on_posix
def test_closing_the_terminal_ends_a_command_line_run_as_ctrl_c_does(served):
    import fcntl
    import pty
    import termios

    def in_its_own_terminal() -> None:
        os.setsid()
        fcntl.ioctl(0, termios.TIOCSCTTY, 0)

    ours, theirs = pty.openpty()
    run, private, port = served(stdin=theirs, stdout=theirs, stderr=theirs, preexec_fn=in_its_own_terminal)
    os.close(theirs)
    try:
        assert _until(lambda: (private / run_record.MARK).exists() and _answers(port))
    finally:
        os.close(ours)  # the terminal is gone: the system hangs up on what ran in it
    assert run.wait(60) == 0
    assert not (private / run_record.MARK).exists()


@on_posix
def test_a_run_started_to_outlive_its_terminal_does():
    earlier = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        watching = system_end.SystemEnd(lambda: None)
        assert signal.getsignal(signal.SIGHUP) == signal.SIG_IGN
        watching.close()
    finally:
        signal.signal(signal.SIGHUP, earlier)


@on_posix
def test_a_crash_of_python_itself_under_serve_leaves_its_trace_in_the_logs_folder(served):
    run, private, port = served()
    assert _until(lambda: _answers(port))
    run.send_signal(signal.SIGSEGV)
    assert run.wait(60) == -signal.SIGSEGV
    assert "Segmentation fault" in (private / "logs" / run_record.FAULTS).read_text(encoding="utf-8")
    assert (private / run_record.MARK).exists(), "a crash is still told as an end nobody asked for"


@on_posix
@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP"])
def test_the_installed_app_quits_as_its_menu_does_when_the_system_asks(tmp_path, monkeypatch, name):
    """The window library's loop holds the main thread, so Python never runs a signal handler of its own there."""
    set_home(monkeypatch, str(tmp_path / "home"))
    environment = {"XDG_DATA_HOME": str(tmp_path / "share"), "XDG_STATE_HOME": str(tmp_path / "state")}
    root, _ = desktop.places(environment, tmp_path / "home")
    before = signal.getsignal(getattr(signal, name))
    mark = root / ".thimbleby" / run_record.MARK
    seen = {}

    class Shell:
        def __init__(self, words, **options):
            self.quit_event = threading.Event()

        def on(self, key, action):
            pass

        def quit(self):
            seen["mark"] = mark.exists()
            self.quit_event.set()

        def run(self, work):
            assert signal.getsignal(getattr(signal, name)) is not before
            mark.parent.mkdir(parents=True, exist_ok=True)
            mark.write_text(json.dumps({"build": "x"}), encoding="utf-8")
            signal.raise_signal(getattr(signal, name))
            return 0 if self.quit_event.wait(10) else 1

    assert desktop.main(environment, tmp_path / "home", argv=[], make_shell=Shell) == 0
    assert seen == {"mark": False}
    assert signal.getsignal(getattr(signal, name)) is before


# What Windows tells a program is played back here; only the calls that ask Windows to tell it are left to a hand check.


@pytest.fixture
def watching():
    stops: list[str] = []
    watched = system_end.SystemEnd(lambda: stops.append("stop"), answer_within=0.05)
    yield watched, stops
    watched.close()


def test_a_windows_session_may_always_end_and_the_app_stops_only_once_it_does(watching):
    watched, stops = watching
    assert watched.window_message(system_end.MAY_END, 0) == 1 and stops == []
    assert watched.window_message(system_end.ENDS, 0) == 0 and stops == [], "another program refused the shut-down"
    assert watched.window_message(system_end.ENDS, 1) == 0 and stops == ["stop"]
    assert watched.window_message(0x0200, 1) is None


@pytest.mark.parametrize(("event", "ends"), [(0, False), (1, False), (2, True), (5, True), (6, True)])
def test_closing_a_windows_console_ends_the_run_and_ctrl_c_is_left_to_the_server(watching, event, ends):
    watched, stops = watching
    assert watched.console_event(event) is ends
    assert stops == (["stop"] if ends else [])


def test_windows_is_answered_when_the_work_has_stopped_and_never_later_than_it_waits():
    asked = threading.Event()
    watched = system_end.SystemEnd(asked.set, answer_within=30)
    try:
        answers: list[bool] = []
        thread = threading.Thread(target=lambda: answers.append(watched.console_event(2)))
        thread.start()
        assert asked.wait(10) and answers == []
        watched.finished()
        thread.join(10)
        assert answers == [True]
    finally:
        watched.close()


def test_a_stop_that_fails_still_gives_windows_its_answer():
    def fail() -> None:
        raise RuntimeError("no")

    watched = system_end.SystemEnd(fail, answer_within=0.01)
    try:
        assert watched.window_message(system_end.ENDS, 1) == 0
    finally:
        watched.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Only Windows has windows that are told of the session's end")
def test_a_later_watching_window_answers_for_itself_once_the_first_one_is_gone(monkeypatch):
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32")
    user32.FindWindowW.argtypes, user32.FindWindowW.restype = [wintypes.LPCWSTR, wintypes.LPCWSTR], wintypes.HWND
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    for number in (9001, 9002, 9003):
        monkeypatch.setattr(system_end, "_KINDS", iter([number]))
        stopped = threading.Event()
        before = set(threading.enumerate())
        watched = system_end.SystemEnd(stopped.set, answer_within=0.05)
        try:
            [thread] = [t for t in threading.enumerate() if t.name == "session-end" and t not in before]
            assert _until(lambda n=number: user32.FindWindowW(f"ThimblebySystemEnd{n}", None), 10)
            window = user32.FindWindowW(f"ThimblebySystemEnd{number}", None)
            assert user32.SendMessageW(window, system_end.ENDS, 1, 0) == 0
            assert stopped.is_set()
        finally:
            watched.close()
        thread.join(10)
        assert not thread.is_alive()


def test_each_watcher_has_a_window_kind_of_its_own_and_takes_it_back_when_it_stops(monkeypatch):
    """Windows calls the function a kind was registered with for as long as it is registered, and one that is gone ends
    the program: so a kind is never registered twice, and never outlives the watcher that made it."""
    import ctypes

    registered: list[str] = []
    made: list[str] = []
    asked_to_close = threading.Event()

    def register(kind) -> int:
        assert kind._obj.name not in registered + made, "an earlier watcher's function would be called"
        registered.append(kind._obj.name)
        return 1

    def create(_extra, kind, *_rest) -> int:
        assert kind in registered
        made.append(kind)
        return len(made)

    def next_message(*_named) -> int:
        asked_to_close.wait(10)  # the window waits for its messages until it is closed
        return 0

    def calls(name: str, **_named) -> SimpleNamespace:
        if name == "kernel32":
            return SimpleNamespace(GetModuleHandleW=lambda _name: 1)
        return SimpleNamespace(
            DefWindowProcW=lambda *_: 0,
            PostMessageW=lambda *_: asked_to_close.set(),
            DestroyWindow=lambda *_: 1,
            CreateWindowExW=create,
            RegisterClassW=register,
            UnregisterClassW=lambda kind, _instance: registered.remove(kind),
            GetMessageW=next_message,
            DispatchMessageW=lambda *_: 0,
        )

    # Plain functions take attributes, as the system's own do (`argtypes`, `restype`).
    monkeypatch.setattr(ctypes, "WinDLL", calls, raising=False)
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE, raising=False)
    for watcher in range(1, 4):
        asked_to_close.clear()
        stop = system_end._watch_session(lambda _message, _value: None)
        assert _until(lambda count=watcher: len(made) == count, 10) and len(registered) == 1
        stop()
        assert _until(lambda: not registered, 10), "the kind outlived its watcher"
