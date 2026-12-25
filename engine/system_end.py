"""The system asking the app to end: a log-out, a shut-down, a closed terminal, a stop from another program (design
6.13). Each is an ordinary end, so the app stops as Quit stops it, and the next start doesn't take it for a crash.

- On the Mac and Linux it is a signal: SIGTERM from a shut-down or a program that stops it, SIGHUP from a terminal that
  was closed or a session that ended. A SIGHUP the person had ignored (`nohup`) stays ignored.
- On Windows it is an event: a closed console window, or the session ending, which every window of a program is told.
  Windows ends the program a few seconds after it was told, so the answer waits until the work has stopped.

SIGINT (Ctrl+C) is the web server's own, and an end that gives no notice (a kill, a power cut) can't be seen here.
"""

from __future__ import annotations

import contextlib
import itertools
import signal
import socket
import sys
import threading
from collections.abc import Callable
from typing import Any

#: How long Windows waits for the answer while the work stops, in seconds. It ends the program by itself after about
#: five, so a longer wait would never be used.
ANSWER_WITHIN = 4.0
#: The console events that end a program: its window closed, the person signing out, the computer shutting down.
CONSOLE_ENDS = (2, 5, 6)
#: What Windows tells every window as a session ends: first the question whether it may, then that it does.
MAY_END, ENDS = 0x0011, 0x0016
_CLOSE, _DESTROY = 0x0010, 0x0002
#: Numbers the kinds of window made to hear a session end, so no watcher is ever given an earlier one's.
_KINDS = itertools.count(1)


class SystemEnd:
    """Calls `stop` when the system asks the app to end, from when it is made until `close`. `stop` may be called more
    than once and from any thread. With `native_loop` the main thread is inside a window library's own loop, where
    Python runs no signal handler; the signal is then read on a thread."""

    def __init__(self, stop: Callable[[], None], *, native_loop: bool = False, answer_within: float = ANSWER_WITHIN):
        self._stop = stop
        self._answer_within = answer_within
        self._finished = threading.Event()
        self._undo: list[Callable[[], None]] = []
        self._catch_signals(native_loop)
        if sys.platform == "win32":
            with contextlib.suppress(Exception):  # an end that can't be watched for is no reason not to start
                self._undo.append(_watch_console(self.console_event))
            with contextlib.suppress(Exception):
                self._undo.append(_watch_session(self.window_message))

    def finished(self) -> None:
        """The work has stopped: an answer that waits for it is given."""
        self._finished.set()

    def close(self) -> None:
        """Stop watching, on the thread that made this: what handled the signals before does so again."""
        self.finished()
        while self._undo:
            with contextlib.suppress(Exception):
                self._undo.pop()()

    def console_event(self, event: int) -> bool:
        """A console event, on a thread of its own: True when it is an end, once the work has stopped."""
        if event not in CONSOLE_ENDS:
            return False
        self._stop_and_wait()
        return True

    def window_message(self, message: int, value: int) -> int | None:
        """The answer to a message Windows sent the watching window; None for one that isn't about the session. The
        session may always end; the work stops only once it does, since another program may still refuse."""
        if message == MAY_END:
            return 1
        if message == ENDS:
            if value:
                self._stop_and_wait()
            return 0
        return None

    def _stop_and_wait(self) -> None:
        with contextlib.suppress(Exception):  # an answer is given whatever the stop met
            self._stop()
        self._finished.wait(self._answer_within)

    def _catch_signals(self, native_loop: bool) -> None:
        if threading.current_thread() is not threading.main_thread():
            return  # only the main thread may say how a signal is handled
        ends = {}
        for name in ("SIGTERM", "SIGHUP", "SIGBREAK"):
            number = getattr(signal, name, None)
            if number is None or signal.getsignal(number) == signal.SIG_IGN:
                continue
            ends[int(number)] = signal.getsignal(number)
        if native_loop:
            self._read_signals(frozenset(ends))
        for number, earlier in ends.items():
            signal.signal(number, (lambda *_: None) if native_loop else (lambda *_: self._stop()))
            self._undo.append(lambda number=number, earlier=earlier: signal.signal(number, earlier or signal.SIG_DFL))

    def _read_signals(self, ends: frozenset[int]) -> None:
        """Python writes the number of each signal it catches to a socket, whatever the main thread is doing; a thread
        reads them there."""
        told, tells = socket.socketpair()
        tells.setblocking(False)
        before = signal.set_wakeup_fd(tells.fileno(), warn_on_full_buffer=False)

        def read() -> None:
            with contextlib.suppress(OSError), told:
                while found := told.recv(1):
                    if found[0] in ends:
                        self._stop()

        threading.Thread(target=read, name="system-end", daemon=True).start()

        def undo() -> None:
            signal.set_wakeup_fd(before)
            tells.close()  # the reading thread sees the end of it and stops

        self._undo.append(undo)


# --- Windows ----------------------------------------------------------------------------------------------------------


def _watch_console(answer: Callable[[int], bool]) -> Callable[[], None]:
    """Hear the console's events, when the program has a console. Returns what stops it."""
    import ctypes
    from ctypes import wintypes

    kernel32: Any = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    handler = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)(answer)  # type: ignore[attr-defined]
    kernel32.SetConsoleCtrlHandler(handler, True)
    return lambda: kernel32.SetConsoleCtrlHandler(handler, False)


def _watch_session(answer: Callable[[int, int], int | None]) -> Callable[[], None]:
    """Hear the session end. Windows tells only windows, so one that is never shown is kept on a thread of its own.
    Returns what stops it.

    Windows calls the function a window's kind was registered with, for as long as that kind is registered. So each
    watcher has a kind of its own, taken back before its function goes: a second watcher in the same run would otherwise
    call the first one's, which is no longer there, and that ends the program."""
    import ctypes
    from ctypes import wintypes

    user32: Any = ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]
    kernel32: Any = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    message_of = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    procedure = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, *message_of)  # type: ignore[attr-defined]

    class WindowClass(ctypes.Structure):
        _fields_ = [
            ("style", wintypes.UINT),
            ("procedure", procedure),
            ("class_extra", ctypes.c_int),
            ("window_extra", ctypes.c_int),
            ("instance", wintypes.HINSTANCE),
            ("icon", wintypes.HANDLE),
            ("cursor", wintypes.HANDLE),
            ("background", wintypes.HANDLE),
            ("menu", wintypes.LPCWSTR),
            ("name", wintypes.LPCWSTR),
        ]

    user32.DefWindowProcW.argtypes, user32.DefWindowProcW.restype = message_of, ctypes.c_ssize_t
    user32.PostMessageW.argtypes = message_of
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.CreateWindowExW.argtypes = [
        *(wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD),
        *[ctypes.c_int] * 4,
        *(wintypes.HWND, wintypes.HANDLE, wintypes.HINSTANCE, wintypes.LPVOID),
    ]
    kernel32.GetModuleHandleW.argtypes, kernel32.GetModuleHandleW.restype = [wintypes.LPCWSTR], wintypes.HINSTANCE
    user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
    window: list[Any] = []
    stopped = threading.Event()

    def told(handle: Any, message: int, value: int, more: int) -> int:
        if (found := answer(message, value)) is not None:
            return found
        if message == _CLOSE:
            user32.DestroyWindow(handle)
            return 0
        if message == _DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return int(user32.DefWindowProcW(handle, message, value, more))

    def listen() -> None:
        called = procedure(told)
        instance = kernel32.GetModuleHandleW(None)
        kind = WindowClass(procedure=called, instance=instance, name=f"ThimblebySystemEnd{next(_KINDS)}")
        user32.RegisterClassW(ctypes.byref(kind))
        handle = user32.CreateWindowExW(0, kind.name, "", 0, 0, 0, 0, 0, None, None, instance, None)
        if handle:
            window.append(handle)
            if stopped.is_set():  # stopped before the window was there to be told
                user32.PostMessageW(handle, _CLOSE, 0, 0)
            message = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                user32.DispatchMessageW(ctypes.byref(message))
        user32.UnregisterClassW(kind.name, instance)

    threading.Thread(target=listen, name="session-end", daemon=True).start()

    def stop() -> None:
        stopped.set()
        if window:
            user32.PostMessageW(window[0], _CLOSE, 0, 0)

    return stop
