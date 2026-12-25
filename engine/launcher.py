"""Run a local ASGI app in the app's own window, behind a menu-bar or tray item, with a per-folder process lock.

The window and the item belong to `engine/appwindow.py`; this module owns the server, the lock and the loop that
reacts to the person's choices. Nothing here touches a window or the item except through the shell it is given."""

from __future__ import annotations

import asyncio
import contextlib
import errno
import hmac
import json
import os
import socket
import socketserver
import sys
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

#: Where the installed app keeps its notes as well (the logs folder's desktop log); None outside the installed app.
NOTE_FILE: Path | None = None
#: Whether a note is also printed on the error stream; off when that stream already goes to the note file.
NOTE_TO_STDERR = True


def note(words: str) -> None:
    """One line on the app's own error stream, which nobody sees but the build machines' start check prints; the
    installed app also adds it to its desktop log, which the build machines' checks print when one fails."""
    line = f"launcher[{os.getpid()}]: {words}"
    if NOTE_TO_STDERR:
        with contextlib.suppress(OSError, ValueError, AttributeError):
            print(line, file=sys.stderr, flush=True)
    if NOTE_FILE is not None:
        with contextlib.suppress(OSError):
            NOTE_FILE.parent.mkdir(parents=True, exist_ok=True)
            with NOTE_FILE.open("a", encoding="utf-8") as out:
                out.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}\n")


class InstanceLock:
    """Hold an OS lock on a persistent file; process exit releases ownership.

    The file is deliberately never unlinked, avoiding lock-inode races. Instances
    sharing a data folder reuse the owner's published port and readiness path, which
    the owner writes whole to a separate file beside the lock: the lock file is for
    locking only, since how a locked file can be written and read differs by system.
    """

    def __init__(self, data_folder: str | Path):
        self.path = Path(data_folder) / "launcher.lock"
        self.details = Path(data_folder) / "launcher.json"
        self.file = None

    @property
    def held(self) -> bool:
        return self.file is not None

    def hand_over(self) -> InstanceLock:
        """Move the hold to another object, for work that goes on after this one is done with it. Nothing published
        stays: a copy opened meanwhile waits for the lock and never asks one that is ending."""
        other = InstanceLock(self.path.parent)
        other.file, self.file = self.file, None
        self.details.unlink(missing_ok=True)
        return other

    def acquire(self) -> bool:
        if self.file is not None:
            raise RuntimeError("Lock acquisition already attempted successfully")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.open("a+b")
        try:
            if handle.seek(0, os.SEEK_END) == 0:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            handle.close()
            return False
        except OSError as error:
            handle.close()
            if sys.platform == "win32" and error.errno in {13, 11, 36}:
                return False
            raise
        self.details.unlink(missing_ok=True)  # a previous owner's, left by a crash
        self.file = handle
        return True

    def publish(
        self,
        port: int | None,
        readiness_path: str | None,
        control_port: int | None = None,
        identity: dict[str, Any] | None = None,
    ) -> None:
        """Say where this copy answers. With no port it only listens for a second open: it is still starting, or it
        couldn't start and its window says why."""
        if self.file is None:
            raise RuntimeError("Only the lock owner can publish connection details")
        details: dict[str, Any] = {} if port is None else {"port": port, "readiness_path": readiness_path}
        if identity:
            details["identity"] = identity
        if control_port is not None:
            details["control_port"] = control_port
        from engine.state_file import write_whole

        write_whole(self.details, json.dumps(details))  # whole or not at all, for a reader in another process

    def _published(self) -> dict:
        data = json.loads(self.details.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("not an object")
        return data

    def control_port(self) -> int | None:
        """The port the running instance listens on for "show your window", when it published one."""
        try:
            port = self._published().get("control_port")
            return port if type(port) is int and 1 <= port <= 65535 else None
        except (OSError, ValueError, AttributeError):
            return None

    def identity(self) -> dict[str, Any] | None:
        """What the running instance said about its own build (version, build number, commit), when it said any."""
        try:
            found = self._published().get("identity")
            return found if isinstance(found, dict) else None
        except (OSError, ValueError, AttributeError):
            return None

    def connection(self) -> tuple[int, str] | None:
        try:
            data = self._published()
            port, path = data["port"], data["readiness_path"]
            if (
                type(port) is int
                and 1 <= port <= 65535
                and isinstance(path, str)
                and path.startswith("/")
                and not any(char in path for char in "?#\r\n")
            ):
                return port, path
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return None

    def release(self) -> None:
        handle, self.file = self.file, None
        if handle is None:
            return
        self.details.unlink(missing_ok=True)
        try:
            handle.seek(0)
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()


def readiness_probe(url: str, timeout: float) -> bool:
    """Check an HTTP readiness endpoint without using system proxy settings."""
    parsed = urlsplit(url)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or parsed.username or parsed.password:
        raise ValueError("Readiness must be an HTTP loopback URL")

    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, request, fp, code, msg, headers, newurl):
            return None

    opener = build_opener(ProxyHandler({}), NoRedirect())
    try:
        with opener.open(url, timeout=timeout) as response:
            return response.status == 200 and response.url == url
    except (OSError, URLError):
        return False


def wait_ready(
    url: str,
    *,
    timeout: float = 15,
    interval: float = 0.1,
    request_timeout: float = 0.5,
    probe: Callable[[str, float], bool] = readiness_probe,
    clock: Callable[[], float] = time.monotonic,
    pause: Callable[[float], None] = time.sleep,
    cancelled: Callable[[], bool] = lambda: False,
    alive: Callable[[], bool] = lambda: True,
) -> bool:
    """Wait within a deadline; injectable I/O and clock make tests deterministic."""
    if timeout <= 0 or interval <= 0 or request_timeout <= 0:
        raise ValueError("Readiness timing values must be positive")
    deadline = clock() + timeout
    while not cancelled() and alive():
        remaining = deadline - clock()
        if remaining <= 0:
            return False
        if probe(url, min(request_timeout, remaining)):
            return not cancelled() and alive()
        remaining = deadline - clock()
        if remaining <= 0:
            return False
        pause(min(interval, remaining))
    return False


def restart_enabled(restart_waiting: Callable[[], bool], busy: bool = False) -> bool:
    """Enable Restart only for a pending restart while no operation is running."""
    return not busy and bool(restart_waiting())


class _AppLifespan:
    """Drive one ASGI app's lifespan by hand, so an app can be started and stopped while the server keeps listening."""

    def __init__(self, app: Any):
        self.app = app
        self.to_app: asyncio.Queue = asyncio.Queue()
        self.from_app: asyncio.Queue = asyncio.Queue()
        self.task: asyncio.Task | None = None

    async def _answer(self) -> dict:
        assert self.task is not None
        getting = asyncio.ensure_future(self.from_app.get())
        await asyncio.wait({getting, self.task}, return_when=asyncio.FIRST_COMPLETED)
        if getting.done():
            return getting.result()
        getting.cancel()
        raise RuntimeError("The app ended before it answered") from self.task.exception()

    async def start(self) -> None:
        async def receive() -> dict:
            return await self.to_app.get()

        async def send(message: dict) -> None:
            await self.from_app.put(message)

        self.task = asyncio.ensure_future(
            self.app({"type": "lifespan", "asgi": {"version": "3.0"}, "state": {}}, receive, send)
        )
        await self.to_app.put({"type": "lifespan.startup"})
        message = await self._answer()
        if message["type"] != "lifespan.startup.complete":
            # The app says only that it failed; what it failed with ends its task.
            ended = await asyncio.gather(self.task, return_exceptions=True)
            cause = ended[0] if isinstance(ended[0], BaseException) else None
            raise RuntimeError(message.get("message") or "The app could not start") from cause

    async def stop(self) -> None:
        if self.task is None:
            return
        await self.to_app.put({"type": "lifespan.shutdown"})
        try:
            await self._answer()
        finally:
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None


class SwappableApp:
    """A thin ASGI front that hands each request to the current app, so the app can be replaced while the server keeps
    its port and keeps answering.

    A swap holds new requests (they wait, and are answered by the new app, so the screen sees a slower answer and no
    error; after `hold_seconds` a request that is still waiting gets a 503), ends the old app's live streams, waits for
    the requests it is answering, stops it (its worker, its database and its instance lease: the new app takes the lease
    the old one gives back, so the old goes first), then builds, starts and switches to the new one."""

    def __init__(self, factory: Callable[[], Any], *, hold_seconds: float = 30, drain_seconds: float = 10):
        self.factory = factory
        self.hold_seconds = hold_seconds
        self.drain_seconds = drain_seconds
        self.current: Any = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self._run: _AppLifespan | None = None
        self._serving: asyncio.Event | None = None
        self._idle: asyncio.Event | None = None
        self._busy = 0
        self.swaps = 0
        #: Why the first app could not start. The server that runs this only ends, with an exit code.
        self.error: BaseException | None = None

    def close_streams(self) -> None:
        """End the live streams of the current app (the screen reconnects); safe from any thread."""
        events = getattr(getattr(self.current, "state", None), "events", None)
        if events is not None:
            events.close()

    async def _start(self) -> None:
        app = await asyncio.to_thread(self.factory)
        run = _AppLifespan(app)
        await run.start()
        self.current, self._run = app, run

    async def __call__(self, scope: dict, receive: Callable, send: Callable) -> None:
        if scope["type"] == "lifespan":
            await self._lifespan(receive, send)
            return
        assert self._serving is not None and self._idle is not None
        try:
            await asyncio.wait_for(self._serving.wait(), self.hold_seconds)
        except TimeoutError:
            if scope["type"] == "http":
                body = b'{"detail":"The app is not ready yet."}'
                headers = [
                    (b"content-type", b"application/json"),
                    (b"retry-after", b"2"),
                    (b"content-length", str(len(body)).encode()),
                ]
                await send({"type": "http.response.start", "status": 503, "headers": headers})
                await send({"type": "http.response.body", "body": body})
            else:
                await send({"type": "websocket.close", "code": 1013})
            return
        self._busy += 1
        self._idle.clear()
        try:
            await self.current(scope, receive, send)
        finally:
            self._busy -= 1
            if self._busy == 0:
                self._idle.set()

    async def _lifespan(self, receive: Callable, send: Callable) -> None:
        self.loop = asyncio.get_running_loop()
        self._serving, self._idle = asyncio.Event(), asyncio.Event()
        self._idle.set()
        await receive()
        try:
            await self._start()
        except BaseException as error:
            self.error = error
            await send({"type": "lifespan.startup.failed", "message": str(error)})
            raise
        self._serving.set()
        await send({"type": "lifespan.startup.complete"})
        await receive()
        self._serving.clear()
        if self._run is not None:
            await self._run.stop()
        await send({"type": "lifespan.shutdown.complete"})

    async def swap(self) -> None:
        """Replace the app with a new one built by the factory. A failure to build leaves the front holding requests
        (the old app has given back what the new one needs) and is raised to the caller."""
        assert self._serving is not None and self._idle is not None
        self._serving.clear()
        old, run = self.current, self._run
        self.current = self._run = None
        if old is not None and run is not None:
            events = getattr(getattr(old, "state", None), "events", None)
            if events is not None:
                events.close()
            try:
                await asyncio.wait_for(self._idle.wait(), self.drain_seconds)
            except TimeoutError:
                note("a request was still running when the app was replaced")
            await run.stop()
        await self._start()
        self.swaps += 1
        self._serving.set()


class PortsTaken(OSError):
    """Every port in the range tried is held by another program."""

    def __init__(self, first: int, last: int):
        super().__init__(errno.EADDRINUSE, f"ports {first} to {last} are all in use")
        self.first, self.last = first, last


def port_is_free(port: int) -> bool:
    """Whether nothing listens on this port: not on loopback and not on all interfaces (a program on all interfaces
    holds the loopback port too, though a loopback bind may still succeed beside it on some systems)."""
    for host in ("127.0.0.1", "0.0.0.0"):  # noqa: S104 - a probe that is bound and closed, never served on
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            elif sys.platform != "win32":
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind((host, port))
        except OSError:
            return False
        finally:
            probe.close()
    return True


def serving_port(data_folder: str | Path, configured: int) -> int:
    """The port the workspace's running app serves on: the one it published when it started (it may have moved off the
    configured one), else the configured port."""
    if is_running(data_folder):
        found = InstanceLock(data_folder).connection()
        if found is not None:
            return found[0]
    return configured


def choose_port(port: int, tries: int, free: Callable[[int], bool] = port_is_free) -> int:
    """The first free port from `port` up, looking at `tries` ports after it; PortsTaken when none is free."""
    last = min(port + max(tries, 0), 65535)
    for candidate in range(port, last + 1):
        if free(candidate):
            return candidate
    raise PortsTaken(port, last)


class LocalServer:
    """Own one server thread and a prebound socket, detecting bind failures first."""

    def __init__(self, app_factory: Callable[[], Any], port: int, *, shutdown_timeout: float = 10):
        if not 1 <= port <= 65535:
            raise ValueError("port must be between 1 and 65535")
        self.app_factory = app_factory
        self.front = SwappableApp(app_factory)
        self.port = port
        self.shutdown_timeout = shutdown_timeout
        self.thread = None
        self.server = None
        self.socket = None
        self.error = None

    def start(self) -> None:
        import uvicorn

        if self.thread is not None and self.thread.is_alive():
            raise RuntimeError("Server is already running")
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            elif sys.platform != "win32":
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("127.0.0.1", self.port))
            listener.listen(128)
            front = self.front
            config = uvicorn.Config(
                lambda: front,
                factory=True,
                host="127.0.0.1",
                port=self.port,
                reload=False,
                workers=1,
                lifespan="on",
                timeout_graceful_shutdown=self.shutdown_timeout,
                # The server's own lines go through the app's logging, so its errors reach the app's log.
                log_config=None,
            )
            self.server = uvicorn.Server(config)
            self.socket = listener
            self.error = None

            def serve() -> None:
                try:
                    self.server.run(sockets=[listener])
                except BaseException as error:
                    self.error = error
                finally:
                    listener.close()

            self.thread = threading.Thread(target=serve, name="local-web-server", daemon=False)
            self.thread.start()
        except BaseException:
            listener.close()
            raise

    def alive(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def failure(self) -> BaseException | None:
        """What stopped the app or the server, when something did: never the server's own exit, which says nothing."""
        if self.front.error is not None:
            return self.front.error
        return None if isinstance(self.error, SystemExit) else self.error

    def swap(self, timeout: float = 60) -> None:
        """Replace the app behind the listening server, in place: the port stays and keeps answering."""
        if self.front.loop is None or not self.alive():
            raise RuntimeError("The server is not running")
        asyncio.run_coroutine_threadsafe(self.front.swap(), self.front.loop).result(timeout)

    def stop(self) -> None:
        if self.server is None or self.thread is None:
            return
        self.front.close_streams()  # a screen's open live stream would hold the shutdown for its whole wait
        self.server.should_exit = True
        self.thread.join(self.shutdown_timeout + 2)
        if self.thread.is_alive():
            raise RuntimeError("Server did not stop; refusing to start a duplicate")
        if self.socket is not None:
            self.socket.close()
        self.thread = self.server = self.socket = None


class _LoopbackServer(ThreadingHTTPServer):
    """The standard threading HTTP server, bound without looking up the computer's full name, which the standard one
    does as it starts and a Mac can take half a minute or more to answer."""

    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name, self.server_port = str(host), int(port)


#: How long quitting waits for the control listener to stop before closing its socket anyway.
CONTROL_STOP_SECONDS = 2.0


class ControlServer:
    """A loopback listener on its own port where a second open of the app asks this one to show its window.

    The request must carry the install token as a bearer header; "/show" brings the window forward and "/quit" ends the
    app by the same path as the menu's Quit (Setup and the runners' checks use it). Both are POSTs answered with 204; a
    copy that is ending answers "/show" with 409 (`on_show` returns False), so the asker waits for it to go. "GET
    /state" answers with the window's state as JSON (its address and whether the page has drawn); nothing else is
    served."""

    def __init__(
        self,
        token: Callable[[], str],
        on_show: Callable[[], Any],
        on_quit: Callable[[], None] = lambda: None,
        on_state: Callable[[], dict[str, Any]] = lambda: {},
    ):
        self.token = token
        self.on_show = on_show
        self.on_quit = on_quit
        self.on_state = on_state
        self.server: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None

    def start(self) -> int:
        control = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                offered = self.headers.get("Authorization", "")
                expected = "Bearer " + control.token()
                if self.path != "/state" or not hmac.compare_digest(offered.encode(), expected.encode()):
                    self.send_response(401)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                body = json.dumps(control.on_state()).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:
                offered = self.headers.get("Authorization", "")
                expected = "Bearer " + control.token()
                known = self.path in ("/show", "/quit")
                if not known or not hmac.compare_digest(offered.encode(), expected.encode()):
                    self.send_response(401)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                refused = (control.on_show if self.path == "/show" else control.on_quit)() is False
                self.send_response(409 if refused else 204)
                if refused:
                    self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args: Any) -> None:
                pass

        self.server = _LoopbackServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, name="show-window-listener", daemon=True)
        self.thread.start()
        return self.server.server_address[1]

    def stop(self, wait_seconds: float = CONTROL_STOP_SECONDS) -> None:
        """Stop listening. Quitting never waits on it for long: past `wait_seconds` the socket is closed anyway."""
        if self.server is None:
            return
        server, self.server = self.server, None
        stopping = threading.Thread(target=server.shutdown, name="control-listener-stop", daemon=True)
        stopping.start()
        stopping.join(wait_seconds)
        if stopping.is_alive():
            note(f"the control listener had not stopped after {wait_seconds} seconds; closing it anyway")
        server.server_close()
        note("the control listener stopped")


def ask_to_show(port: int, token: str, timeout: float = 3, what: str = "show") -> bool:
    """Ask the running instance, over loopback with the install token, to show its window (or to quit)."""
    opener = build_opener(ProxyHandler({}))
    request = Request(
        f"http://127.0.0.1:{port}/{what}", data=b"", method="POST", headers={"Authorization": "Bearer " + token}
    )
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.status == 204
    except (OSError, URLError):
        return False


def ask_state(port: int, token: str, timeout: float = 20) -> dict[str, Any] | None:
    """Ask the running instance, over loopback with the install token, for its window's state."""
    opener = build_opener(ProxyHandler({}))
    request = Request(f"http://127.0.0.1:{port}/state", headers={"Authorization": "Bearer " + token})
    try:
        with opener.open(request, timeout=timeout) as response:
            data = json.loads(response.read())
            return data if response.status == 200 and isinstance(data, dict) else None
    except (OSError, URLError, ValueError):
        return None


def is_running(data_folder: str | Path) -> bool:
    """Whether another instance holds the folder's lock (the lock is only looked at, never kept)."""
    path = Path(data_folder) / "launcher.lock"
    if not path.exists():
        return False
    probe = InstanceLock(data_folder)
    if probe.acquire():
        probe.release()
        return False
    return True


class NotAnswering(RuntimeError):
    """Another copy holds the workspace, and it neither showed its window nor ended in the time given."""


def _asked(
    data_folder: str | Path,
    token: str | Callable[[], str],
    what: str,
    *,
    timeout: float,
    clock: Callable[[], float],
    pause: Callable[[float], None],
) -> tuple[bool, bool]:
    """Ask the running copy for something until it takes it, it lets go of the folder, or the time is up. The token is
    read again at each try, since a copy that is starting makes a new one. Returns (it took it, the folder is free)."""
    lock = InstanceLock(data_folder)
    deadline = clock() + timeout
    while is_running(data_folder):
        control = lock.control_port()
        if control is not None and ask_to_show(control, token() if callable(token) else token, what=what):
            return True, False
        if clock() >= deadline:
            return False, False
        pause(0.1)
    return False, True


def stop_running(
    data_folder: str | Path,
    token: str | Callable[[], str],
    *,
    wait: float,
    clock: Callable[[], float] = time.monotonic,
    pause: Callable[[float], None] = time.sleep,
) -> bool:
    """Ask the running instance to quit as the menu's Quit does, then wait up to `wait` seconds for it to let go of the
    folder. True when the folder is free; False when it couldn't be asked, or didn't finish in time."""
    taken, free = _asked(data_folder, token, "quit", timeout=min(wait, 5), clock=clock, pause=pause)
    if free:
        return True
    if not taken:
        note("the running copy could not be asked to quit")
        return False
    freed = wait_ready(
        "http://127.0.0.1/",
        timeout=wait,
        interval=0.25,
        request_timeout=1,
        probe=lambda _url, _wait: not is_running(data_folder),
        clock=clock,
        pause=pause,
    )
    note("the running copy quit" if freed else f"the running copy did not quit within {wait} seconds")
    return freed


def show_running(
    data_folder: str | Path,
    token: str | Callable[[], str],
    *,
    timeout: float = 15,
    clock: Callable[[], float] = time.monotonic,
    pause: Callable[[float], None] = time.sleep,
) -> bool:
    """A second open: ask the running copy to bring its window forward. True once it has; False as soon as it lets go
    of the folder (it was quitting), so the caller starts as if nothing had been running."""
    taken, free = _asked(data_folder, token, "show", timeout=timeout, clock=clock, pause=pause)
    if taken or free:
        note("the running copy shows its window" if taken else "the running copy has ended")
        return taken
    lock = InstanceLock(data_folder)
    where = "it listens nowhere" if lock.control_port() is None else f"it was asked at port {lock.control_port()}"
    raise NotAnswering(f"The existing instance did not show its window in {timeout} seconds: {where} ({lock.details})")


class Instance:
    """One copy's hold on a workspace folder, from before it touches anything there until its work has ended: the lock
    and, once it has a window, the listener where a second open asks for that window. A copy that can't take the lock
    asks the one that has it, and never touches the workspace. `token` makes the token when there is none yet."""

    def __init__(self, data_folder: str | Path, token: Callable[[], str], identity: dict[str, Any] | None = None):
        self.lock = InstanceLock(data_folder)
        self.token = token
        self.identity = identity
        self.control: ControlServer | None = None
        self.control_port: int | None = None

    def take(self) -> bool:
        return self.lock.held or self.lock.acquire()

    def listen(self, shell: Any) -> None:
        """Answer a second open from now on, whatever the app is doing: starting, asking, or saying why it can't."""
        if self.control is None:

            def show() -> bool:
                if shell.quit_event.is_set():
                    return False
                shell.bring_forward()
                return True

            self.token()  # there is one before anybody can ask with it
            self.control = ControlServer(self.token, show, lambda: shell.quit_from_menu(), lambda: shell.window_state())
            self.control_port = self.control.start()
        self.publish()

    def publish(self, port: int | None = None, readiness_path: str | None = None) -> None:
        self.lock.publish(port, readiness_path, self.control_port, self.identity)

    def close(self) -> None:
        """Stop listening, then let the lock go."""
        control, self.control = self.control, None
        if control is not None:
            note("stopping the control listener")
            control.stop()
        self.lock.release()


def asking_token(data_folder: str | Path) -> Callable[[], str]:
    """How a copy that doesn't hold the folder reads the token to ask with: as it is now, never making one."""

    def read() -> str:
        try:
            return (Path(data_folder) / "token").read_text(encoding="utf-8").strip()
        except OSError:
            return ""

    return read


#: The name of the mark a running copy holds on Windows while its process lives (Setup looks for the same name).
RUNNING_MARK = "ThimblebyRunning"
_marks: list[Any] = []


def hold_running_mark() -> None:
    """On Windows, hold a named mutex until this process has ended, so Setup and the uninstaller know that the app's
    files are in use, and that this version can be asked to quit (`--quit`)."""
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes

    kernel32: Any = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    _marks.append(kernel32.CreateMutexW(None, False, RUNNING_MARK))


def _quietly(call: Callable[[], None], what: str) -> None:
    """A side call of the loop that must never stop the app: a failure is noted and the loop goes on."""
    try:
        call()
    except Exception as error:
        note(f"{what} failed: {error.__class__.__name__}")


def launch(
    app_factory: Callable[[], Any],
    port: int,
    data_folder: str | Path,
    *,
    shell: Any,
    open_path: str | Callable[[], str],
    readiness_path: str = "/healthz",
    restart_waiting: Callable[[], bool] = lambda: False,
    restarted: Callable[[], None] = lambda: None,
    startup_timeout: float = 15,
    restart_requested: threading.Event | None = None,
    quit_requested: threading.Event | None = None,
    token: Callable[[], str] = lambda: "",
    ready: Callable[[], None] = lambda: None,
    poll: Callable[[], None] = lambda: None,
    identity: dict[str, Any] | None = None,
    stopped: Callable[[], None] = lambda: None,
    instance: Instance | None = None,
) -> None:
    """Run the app until the person quits: the server, the window's address and the loop that reacts to the menu.

    shell is the app's window and menu-bar item (`engine/appwindow.py`); every call to it is safe from this thread.
    open_path is the path (with the base path and any query) the window opens, on this instance's port; a function is
    asked each time, so a query that changes when the app starts again (a new sign-in link) is always the current one.
    A second launch asks the running instance to show its window and returns. instance, when given, is the caller's hold
    on the folder, which stays the caller's when this returns or raises; else one is taken here and let go at the end,
    with token and identity. restart_requested, when given, is set
    by the app itself when the person chose Restart in it: the restart then runs as the menu's would. quit_requested,
    when given, is set by the app when it has nothing left to run (the person deleted the workspace): the loop then
    ends as Quit would. identity, when given, is published beside the address so a newer copy opened later can tell
    which build this is. ready is called once the server answers (a new version after an update says so there), and poll
    about twice a second while the app runs (a cheap look at something the item shows); neither may stop the app.
    stopped is called once the server has ended, while this copy still holds the workspace.

    Restart replaces the ASGI app in this process, behind the same listening server (`SwappableApp`); it does not
    replace Python modules, install updates, or restart the interpreter.
    The waiting callback must be thread-safe.
    restarted acknowledges a successful server restart.
    """
    if not 1 <= port <= 65535:
        raise ValueError("port must be between 1 and 65535")
    if not readiness_path.startswith("/") or any(char in readiness_path for char in "?#\r\n"):
        raise ValueError("readiness_path must be a local absolute path without query or fragment")

    def url_now() -> str:
        path = open_path() if callable(open_path) else open_path
        if not path.startswith("/") or any(char in path for char in "\r\n"):
            raise ValueError("open_path must be a local absolute path")
        return f"http://127.0.0.1:{port}{path}"

    if not callable(open_path):
        url_now()
    health = f"http://127.0.0.1:{port}{readiness_path}"
    own = instance is None
    hold = Instance(data_folder, token, identity) if instance is None else instance
    lock = hold.lock
    while not hold.take():
        note(f"the lock at {lock.path} is held; asking the running copy to show its window")
        if show_running(data_folder, token, timeout=startup_timeout):
            return
    note(f"holding the lock at {lock.path}")
    controller = LocalServer(app_factory, port)
    failures: list[Exception] = []
    try:
        hold.listen(shell)
        controller.start()
        hold.publish(port, readiness_path)
        note(f"published to {lock.details} (there: {lock.details.exists()})")
        if not wait_ready(health, timeout=startup_timeout, alive=controller.alive):
            raise RuntimeError("The local server failed readiness") from controller.failure()
        shell.step(2)
        _quietly(ready, "ready")
        busy = threading.Lock()
        shell.on("open", shell.bring_forward)
        shell.on("help", lambda: shell.bring_forward("#guide"))

        def restart() -> None:
            if not busy.acquire(blocking=False):
                return
            try:
                if not restart_waiting():
                    return
                shell.set_state("restarting")
                # In place: the server keeps its port and the page stays open on its session, so no reload.
                controller.swap()
                if not wait_ready(health, timeout=startup_timeout, alive=controller.alive):
                    raise RuntimeError("Restarted server failed readiness") from controller.failure()
                restarted()
                shell.set_state("live")
            except Exception as error:
                # The loop below ends on this, not on a Quit: the caller says why, and Try again starts the app again.
                shell.set_state("failed")
                failures.append(error)
            finally:
                busy.release()

        shell.on("restart", restart)
        shell.restart_enabled = lambda: restart_enabled(restart_waiting, busy.locked())
        shell.show_app(url_now())
        shell.set_state("live")
        shell.step(3)
        while not shell.quit_event.is_set() and not failures:
            if quit_requested is not None and quit_requested.is_set():
                shell.quit()
                break
            if restart_requested is not None and restart_requested.is_set():
                restart_requested.clear()
                shell.set_state("restart")
                if restart_waiting():
                    restart()
            _quietly(poll, "poll")
            shell.quit_event.wait(0.5)
        if failures:
            raise RuntimeError("The server could not restart") from failures[0]
    finally:
        note("stopping the server")
        # Keep ownership until shutdown finishes; a hung server must not overlap a new one.
        try:
            controller.stop()
            note("the server stopped")
        except Exception:
            still_held = lock.hand_over()

            def release_after_exit() -> None:
                if controller.thread is not None:
                    controller.thread.join()
                still_held.release()

            threading.Thread(target=release_after_exit, name="server-lock-cleanup", daemon=True).start()
            # The person chose Quit and the server is still finishing work it can't cut short: that is a quit, not a
            # start-up problem. It ends by itself, the lock is let go once it has, and the next start picks up the work.
            if not (shell.quit_event.is_set() and not failures):
                raise
            note("the server was still finishing when the app quit; it ends by itself")
        else:
            _quietly(stopped, "after the stop")
            if not own:
                hold.publish()  # nothing serves now; a second open can still ask for the window
        finally:
            if own:
                hold.close()
