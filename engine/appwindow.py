"""The installed app's own window and its menu-bar or tray item.

One design on both systems: the window is the system's web view (WebKit on the Mac, WebView2 on Windows) showing a
bundled starting page and then the app; the item lists the state and the person's choices. Everything the shell does
to the window or the item goes through `MainThread`, so a call from the server's threads or the menu's own loop never
reaches the system's toolkit from the wrong thread (the Mac stops an app that does).

The toolkits themselves are behind two small interfaces (`WindowBackend`, `TrayBackend`; the real ones are in
`engine/appwindow_backends.py`), so the rules here run, and are tested, with no display."""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import threading
import webbrowser
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from urllib.parse import urlsplit

from engine import startpage
from engine.shipped import product

#: The states the menu's top line names, in the words of the app's header chip (wording sheet `desktop.state.*`).
STATES = ("starting", "live", "restart", "restarting", "failed")
#: Schemes a link may be handed to the person's own browser with.
EXTERNAL_SCHEMES = {"http", "https", "mailto"}


class WindowBackend(Protocol):
    """The system's web view window and its main loop."""

    def post(self, call: Callable[[], None]) -> None:
        """Run a call on the loop's thread."""

    def create(
        self, title: str, html: str, api: Any, on_closing: Callable[[], bool], on_quit: Callable[[], None]
    ) -> None:
        """Make the window, hidden, showing a page. on_closing returns False to keep the window (it is hidden).
        on_quit is called when the system's own Quit reaches the window library (the application menu, its shortcut,
        the Dock), which the library reports as a close of the window; it ends the app."""

    def run(self, worker: Callable[[], None]) -> None:
        """Run the loop on this (the main) thread, with the worker on another thread, until the window is destroyed."""

    def show(self) -> None: ...
    def hide(self) -> None: ...
    def load_url(self, url: str) -> None: ...
    def load_html(self, html: str) -> None: ...
    def script(self, code: str) -> None: ...
    def destroy(self) -> None:
        """The work has stopped: end the loop, or tell the system that is waiting for that (a log-out)."""

    def engine_missing(self) -> bool:
        """Whether the system draws the window with an engine the app's screens don't run in."""

    def tell(self, title: str, text: str) -> None:
        """Say something in a box of the system's own, for when the window can't; returns once it is closed."""

    def remark(self, title: str, text: str, button: str) -> None:
        """Say something beside the work in a box of the system's own, with one button; returns at once, and the box
        holds up neither the loop nor the system's Quit."""

    def end_remark(self) -> None:
        """Take that box down, when it is still there."""

    def zoom(self, factor: float) -> None:
        """Draw the page this many times its size, as a browser's own zoom does: the text, the spacing and the room the
        layout has (a window drawn twice as big lays out as one half as wide)."""

    def view_menu(self, items: list[tuple[str, str, Callable[[], None]]]) -> None:
        """Add (words, key, action) lines to the window's View menu, each with Cmd and its key, where the system has
        one (the Mac's menu bar); elsewhere the page's own keys do the same."""

    def page_state(self) -> dict[str, Any]:
        """The page now in the window: {"address": its address or "", "drawn": whether it shows any text}."""


class TrayBackend(Protocol):
    """The menu-bar or tray item."""

    def start(self, lines: Callable[[], list[MenuLine]], act: Callable[[str], None], title: str) -> None: ...
    def refresh(self) -> None: ...
    def dock(self, shown: bool) -> None: ...
    def badge(self, on: bool) -> None:
        """Show or take off the dot on the item's mark, which says something waits for the person."""

    def stop(self) -> None: ...


@dataclass(frozen=True)
class MenuLine:
    """One line of the menu: a key the choice is named by, its words, and whether it can be chosen or is ticked."""

    key: str
    text: str
    enabled: bool = True
    checked: bool | None = None
    default: bool = False
    separator_before: bool = False


@dataclass(frozen=True)
class WindowFit:
    """Where and how large the window opens on a screen: size, smallest size and top-left corner, in points."""

    width: int
    height: int
    min_width: int
    min_height: int
    x: int
    y: int


def fit_window(
    screen: tuple[int, int],
    preferred: tuple[int, int] = (1280, 860),
    minimum: tuple[int, int] = (760, 560),
    share: float = 0.9,
) -> WindowFit:
    """The window's size for a screen: the preferred size, but never more than a share of the screen's width and
    height, centred, and with a smallest size that is never larger than the window itself."""
    width = max(1, min(preferred[0], int(screen[0] * share)))
    height = max(1, min(preferred[1], int(screen[1] * share)))
    return WindowFit(
        width,
        height,
        min(minimum[0], width),
        min(minimum[1], height),
        max(0, (screen[0] - width) // 2),
        max(0, (screen[1] - height) // 2),
    )


def _note(words: str) -> None:
    """A line on the app's own error stream (the build machines' checks print it)."""
    with contextlib.suppress(Exception):
        from engine.launcher import note

        note(words)


#: Seconds the window loop has to end after quitting before the process ends itself.
END_GRACE_SECONDS = 10.0


class MainThread:
    """Runs calls on the thread that owns the window loop; a call from any other thread is posted to it."""

    def __init__(self, post: Callable[[Callable[[], None]], None], owner: threading.Thread | None = None):
        self.post = post
        self.owner = owner or threading.current_thread()

    def call(self, function: Callable[..., None], *args: Any) -> None:
        if threading.current_thread() is self.owner:
            function(*args)
        else:
            self.post(lambda: function(*args))


def menu_lines(
    words: Mapping[str, str],
    system: str,
    state: str,
    *,
    restart_on: bool,
    login_on: bool,
    update: str | None = None,
) -> list[MenuLine]:
    """The menu as the person sees it now: the state, then Open, (when a newer version is on offer) Update to it, Check
    for a new version, Restart, the login choice, Help and Quit."""
    login = words["desktop.login.mac" if system == "Darwin" else "desktop.login.windows"]
    offered = [MenuLine("install", words["desktop.update.menu"].format(version=update))] if update is not None else []
    return [
        MenuLine("state", words[f"desktop.state.{state}"], enabled=False),
        MenuLine("open", words["desktop.open"], default=True, separator_before=True),
        *offered,
        MenuLine("update", words["desktop.update"]),
        MenuLine("restart", words["desktop.restart"], enabled=restart_on),
        MenuLine("login", login, checked=login_on, separator_before=True),
        MenuLine("help", words["desktop.help"]),
        MenuLine("quit", words["desktop.quit"], separator_before=True),
    ]


def copy_text(text: str, system: str | None = None) -> None:
    """Put text on the system clipboard, with the system's own program."""
    system = system or sys.platform
    command = (
        ["pbcopy"] if system == "darwin" else ["clip"] if system == "win32" else ["xclip", "-selection", "clipboard"]
    )
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(
            command, input=text.encode("utf-16-le" if system == "win32" else "utf-8"), check=False, timeout=10
        )


def outside_address(url: str) -> bool:
    """Whether a link is one to hand to the person's browser: a web or mail address."""
    return urlsplit(url).scheme.lower() in EXTERNAL_SCHEMES


#: How many times its size the window draws the page at each text size (the setting `ui.text_size`): normal, larger,
#: largest. The largest is twice, the size WCAG 1.4.4 asks text to reach.
TEXT_ZOOMS = (1.0, 1.5, 2.0)

#: The View menu's lines: what each asks the page to do with its text size, its words and its key with Cmd.
VIEW_MENU = (
    ("bigger", "desktop.view.bigger", "="),
    ("smaller", "desktop.view.smaller", "-"),
    ("actual", "desktop.view.actual", "0"),
)


#: What the app's page may ask the window for, and what the starting window's own page may (the names of `PageApi`).
APP_REQUESTS = frozenset({"page_drawn", "open_file", "zoom", "open_external"})
STARTING_REQUESTS = frozenset({"retry", "copy_details", "choose"})


@dataclass(frozen=True)
class PageRequest:
    """One thing a page asked for: a name of `PageApi`, what it was given, and whether the app's page asked."""

    name: str
    params: tuple[str | int | float, ...]
    from_app: bool


def _origin(address: str) -> tuple[str, str | None, int | None]:
    parts = urlsplit(address)
    return parts.scheme, parts.hostname, parts.port or {"http": 80, "https": 443}.get(parts.scheme)


def page_request(message: str, source: str, address: str) -> PageRequest | None:
    """A page's message to the window, `[name, its parameters as JSON, an id]` as JSON, when it is one to answer; none
    for a request that isn't known, can't be read or comes from a page that isn't the app's own.

    `source` is the address of the page that sent it and `address` the one the window was last sent to, empty while it
    shows a page of the app's own text (the starting window), which has no address."""
    try:
        name, given, _ = json.loads(message)
        params = json.loads(given)
        if address:
            known = APP_REQUESTS if _origin(source) == _origin(address) else frozenset()
        else:
            known = STARTING_REQUESTS if urlsplit(source).scheme in ("about", "data") else frozenset()
        if name not in known or not isinstance(params, list):
            return None
    except (ValueError, TypeError):
        return None
    if any(isinstance(p, bool) or not isinstance(p, (str, int, float)) for p in params):
        return None
    return PageRequest(name, tuple(params), bool(address))


#: What the page is told of a file or an address it asked the window to open, when that didn't simply open.
FILE_SHOWN, OPEN_FAILED = "file-shown", "open-failed"


class PageApi:
    """What the pages in the window may ask of the app (pywebview exposes its public methods to them)."""

    def __init__(self, shell: AppShell):
        self._shell = shell

    def retry(self) -> None:
        self._shell.retry_event.set()

    def copy_details(self) -> None:
        self._shell.copy(self._shell.details)

    def choose(self, answer: str) -> None:
        """The person's answer to the question the starting window asks: "use" or "fresh", or on the failed-update
        screen "again" or "open", or "quit" where the app can't go on."""
        if answer in ("use", "fresh", "again", "open", "quit"):
            self._shell.answer = answer
            self._shell.answer_event.set()

    def page_drawn(self) -> None:
        """The app's page says it has drawn: the surest sign there is, since a system web view may not answer a script
        run in it from outside."""
        self._shell.page_drawn = True

    def open_file(self, file_id: str) -> str:
        """Open a file this workspace keeps with the computer's own program for it: "opened", or "shown" when its kind
        is never started and it is only shown in its folder. Anything but the id of a kept file is refused ("")."""
        came = ""
        try:
            came = self._shell.open_kept(file_id) or ""
        finally:
            if came != "opened":
                self._shell.tell(FILE_SHOWN if came == "shown" else OPEN_FAILED)
        return came

    def zoom(self, factor: float) -> bool:
        """Draw the app's page at one of the text sizes (`TEXT_ZOOMS`); any other value is refused (False)."""
        if not isinstance(factor, (int, float)) or isinstance(factor, bool) or float(factor) not in TEXT_ZOOMS:
            return False
        self._shell.window.zoom(float(factor))
        return True

    def open_external(self, url: str) -> bool:
        """Open a link to another address in the person's own browser, never in this window."""
        opened = False
        try:
            if isinstance(url, str) and outside_address(url):
                self._shell.external(url)
                opened = True
        finally:
            if not opened:
                self._shell.tell(OPEN_FAILED)
        return opened


class AppShell:
    """The window and the item, and the state the menu names. Every method is safe to call from any thread."""

    def __init__(
        self,
        window: WindowBackend,
        tray: TrayBackend | None,
        words: Mapping[str, str],
        *,
        system: str,
        version: str = "",
        copy: Callable[[str], None] = copy_text,
        external: Callable[[str], Any] = webbrowser.open,
        login_on: Callable[[], bool] = lambda: False,
        first_close: Callable[[], bool] = lambda: False,
        quiet: bool = False,
    ):
        self.window, self.tray, self.words, self.system, self.version = window, tray, words, system, version
        self.copy, self.external, self.login_on = copy, external, login_on
        #: Whether this close of the window is the first one ever; asking keeps that there was one.
        self.first_close = first_close
        #: Started at login: nothing shows until the person opens it from the menu.
        self.quiet = quiet
        self.state = "starting"
        self.details = ""
        self.restart_enabled: Callable[[], bool] = lambda: False
        #: The version on offer, when a newer one is: the item's dot and its Update line.
        self.update_offered: str | None = None
        #: Opens a kept file by its id with the computer's program (set once the workspace is open):
        #: "opened", "shown" or None.
        self.open_kept: Callable[[str], str | None] = lambda file_id: None
        #: Tells the page what came of something it asked the window for, over the app's own stream: the window's
        #: own answer to a page is a script the app's content policy refuses.
        self.tell: Callable[[str], None] = lambda word: None
        self.quit_event = threading.Event()
        self.retry_event = threading.Event()
        self.answer = ""
        self.answer_event = threading.Event()
        self.main = MainThread(window.post)
        self._actions: dict[str, Callable[[], None]] = {}
        self._quitting = False
        #: Set when the window loop has returned; the end guard waits for it after the work is done.
        self._ended = threading.Event()
        #: How long the loop has to end once the work is done and the window destroyed, before the process ends itself.
        self.end_grace_seconds = END_GRACE_SECONDS
        self._exit: Callable[[int], None] = os._exit
        self._shown = False
        self._app_loaded = False
        self._starting_page = True  # the page now in the window is the one a message can be said in
        self.page_drawn = False  # set by the app's page itself, through the window's bridge
        self.api = PageApi(self)

    # --- the loop -------------------------------------------------------------------------------------------------

    def run(self, work: Callable[[], int]) -> int:
        """Own this (the main) thread for the window loop and run the work on another; returns the work's result."""
        self.main = MainThread(self.window.post)
        result: list[int] = [1]

        worked = threading.Event()

        def worker() -> None:
            try:
                if self.window.engine_missing():
                    _note("the system's web view is missing or too old for the app's screens; saying so and ending")
                    self.window.tell(*startpage.engine_message(self.words, product()))
                    return
                self.main.call(self._start_item)
                result[0] = work()
            finally:
                worked.set()
                self.main.call(self._finish)

        self.window.create(
            self.words["desktop.title"],
            startpage.page(self.words, self.version),
            self.api,
            self._closing,
            self._quit_requested,
        )
        try:
            self.window.run(worker)
            if not worked.is_set():
                # The window went first (the session is ending on Windows): the work is stopped as Quit stops it, and
                # the process waits for that.
                self.quit()
                worked.wait(self.end_grace_seconds)
        finally:
            self._ended.set()
        return result[0]

    def _start_item(self) -> None:
        self.window.view_menu(
            [(self.words[words], key, lambda step=step: self.text_size(step)) for step, words, key in VIEW_MENU]
        )
        if self.tray is not None:
            self.tray.start(self.lines, self._act, self.words["desktop.title"])
            # The item's start never decides the Dock; the Dock follows the window, whichever came first.
            self.tray.dock(self._shown)

    def _finish(self) -> None:
        _note("the work has stopped; closing the window")
        self._quitting = True
        if self.tray is not None:
            self.tray.stop()
        self.window.destroy()
        threading.Thread(target=self._end_guard, name="end-guard", daemon=True).start()

    def _end_guard(self) -> None:
        """Every Quit ends the app: the work is done by now (the server stopped and the workspace unlocked), so a window
        loop that still hasn't returned after the grace period is ended with the process."""
        if self._ended.wait(self.end_grace_seconds):
            return
        _note(f"the window loop was still running {self.end_grace_seconds} seconds after quitting; ending the app")
        self._exit(0)

    def _closing(self) -> bool:
        """Closing the window leaves the app running in the menu bar or tray: it only hides. The first time ever, the
        person is told so, since nothing else on the screen says it."""
        if self._quitting:
            return True
        self.main.call(self._hide)
        if not self.quit_event.is_set() and self.first_close():
            place = "mac" if self.system == "Darwin" else "windows"
            self.main.call(
                self.window.remark,
                self.words["desktop.closed.title"],
                self.words[f"desktop.closed.text.{place}"],
                self.words["desktop.closed.ok"],
            )
        return False

    def _quit_requested(self) -> None:
        """The system's own Quit (application menu, its shortcut, the Dock) ends the app by the same path as the
        menu-bar item's Quit: the work stops, the server and lock are released, and the loop ends."""
        self.quit()

    def text_size(self, step: str) -> None:
        """A View menu line: the page makes its text bigger, smaller or the actual size, keeps the choice and asks the
        window to draw at it (`PageApi.zoom`). A page that is not the app's (the starting window) has nothing to do."""
        if step in {s for s, _, _ in VIEW_MENU}:
            self.window.script(f"window.dispatchEvent(new CustomEvent('thimbleby:text-size', {{detail: '{step}'}}))")

    # --- what the menu shows and does -----------------------------------------------------------------------------

    def lines(self) -> list[MenuLine]:
        return menu_lines(
            self.words,
            self.system,
            self.state,
            restart_on=self.restart_enabled(),
            login_on=self.login_on(),
            update=self.update_offered,
        )

    def on(self, key: str, action: Callable[[], None]) -> None:
        self._actions[key] = action

    def _act(self, key: str) -> None:
        """A choice in the menu: quit ends the loop at once, the rest run off the menu's thread."""
        if key == "quit":
            self.quit()
            return
        action = self._actions.get(key)
        if action is not None:
            threading.Thread(target=action, name=f"menu-{key}", daemon=True).start()

    def quit_from_menu(self) -> None:
        """Quit by the path the menu's Quit takes."""
        self._act("quit")

    def set_state(self, state: str) -> None:
        if state not in STATES:
            raise ValueError(f"unknown state {state!r}")
        self.state = state
        if self.tray is not None:
            self.main.call(self.tray.refresh)

    def set_update(self, version: str | None) -> None:
        """A newer version is on offer (or no longer): the item's dot and its Update line follow."""
        if version == self.update_offered:
            return
        self.update_offered = version
        if self.tray is not None:
            self.main.call(self.tray.badge, version is not None)
            self.main.call(self.tray.refresh)

    def quit(self) -> None:
        _note("quitting: the work is asked to stop")
        self.quit_event.set()
        self.retry_event.set()
        self.answer_event.set()
        self.main.call(self._hide)
        self.main.call(self.window.end_remark)  # it says the app is running, which is about to be untrue

    # --- the window -----------------------------------------------------------------------------------------------

    def _show(self) -> None:
        self._shown = True
        if self.tray is not None:
            self.tray.dock(True)
        self.window.show()

    def _hide(self) -> None:
        self._shown = False
        self.window.hide()
        if self.tray is not None:
            self.tray.dock(False)

    def show_starting(self) -> None:
        """The starting window, at once; nothing at login."""
        if not self.quiet:
            self.main.call(self._show)

    def step(self, done: int) -> None:
        self.main.call(self.window.script, startpage.script_tick(done))

    def show_app(self, url: str) -> None:
        """Turn the window into the app (and show it, unless the app started quietly at login)."""
        self._app_loaded = True
        self._starting_page = False
        self.page_drawn = False
        self.main.call(self.window.load_url, url)
        if not self.quiet:
            self.main.call(self._show)

    def show_update(self, version: str = "") -> None:
        """Turn the window into the update's progress, shown now (an update starts only from the person's click)."""
        self.quiet = False
        self._starting_page = False
        self.main.call(self.window.load_html, startpage.page(self.words, version, view="update"))
        self.main.call(self._show)

    def update_step(self, step: str, fraction: float | None = None, detail: str = "") -> None:
        """Show how far the update is: the step it is on (a name from `app_update.STEPS`), how far along that step is
        and a short detail such as the megabytes so far."""
        names = [k.rsplit(".", 1)[-1] for k in startpage.UPDATE_STEPS]
        index = names.index(step) if step in names else 0
        shown = detail
        if step == "download" and "/" in detail:
            done, _, total = detail.partition("/")
            shown = self.words["desktop.update.progress"].format(done=done, total=total)
        self.main.call(self.window.script, startpage.script_update_tick(index, fraction, shown))

    def update_failed(self, version: str, reason: str, details: str) -> str:
        """Turn the window into the failed-update screen and wait for the person: "again", "open", or "" when they
        quit instead. Nothing has changed: `version` is the one still running."""
        self.details = details
        self.answer, _ = "", self.answer_event.clear()
        self.quiet = False
        self._starting_page = False
        self.main.call(self.window.load_html, startpage.page(self.words, version, view="failed", reason=reason))
        self.main.call(self._show)
        self.answer_event.wait()
        if self.quit_event.is_set() or self.answer not in ("again", "open"):
            return ""
        return self.answer

    def restore_failed(self, version: str, reason: str, details: str) -> str:
        """Turn the window into the screen that says the copy of the work isn't back yet, and wait for the person:
        "again", or "" when they quit. There is no going on to the app from here."""
        self.details = details
        self.answer, _ = "", self.answer_event.clear()
        self.quiet = False
        self._starting_page = False
        self.main.call(self.window.load_html, startpage.page(self.words, version, view="unrestored", reason=reason))
        self.main.call(self._show)
        self.answer_event.wait()
        return "again" if self.answer == "again" and not self.quit_event.is_set() else ""

    def resume_starting(self) -> None:
        """Back to the starting page, after another screen."""
        self._starting_page, self._app_loaded = True, False
        self.main.call(self.window.load_html, startpage.page(self.words, self.version))

    def window_state(self) -> dict[str, Any]:
        """What the control listener's state answer reports: the menu's state, whether the window is showing, the
        page's address and whether the page has drawn. Asked from the listener's thread, never the window's."""
        try:
            page = self.window.page_state()
        except Exception:
            page = {"address": "", "drawn": False}
        page = {**page, "drawn": bool(page.get("drawn")) or self.page_drawn}
        return {"state": self.state, "shown": self._shown, **page}

    def bring_forward(self, fragment: str = "") -> None:
        """Show the window and put it in front; a fragment (such as "#setup") moves the app to that place."""
        self.quiet = False
        self.main.call(self._show)
        if fragment and self._app_loaded:
            self.main.call(self.window.script, f"location.hash = {fragment!r}")

    def say_update_look(self, looked: bool) -> None:
        """Bring the window forward and have the app's page say how the look for a new version ended (it reads that
        from the app itself), or that it couldn't be made. The starting page has nothing to say it with."""
        self.bring_forward()
        detail = "ended" if looked else "failed"
        self.main.call(
            self.window.script,
            f"window.dispatchEvent(new CustomEvent('thimbleby:update-looked', {{detail: '{detail}'}}))",
        )

    def say_unmarked(self) -> None:
        """Have the app's page say that a file from outside was opened without the system's mark for one."""
        self.main.call(self.window.script, "window.dispatchEvent(new CustomEvent('thimbleby:open-unmarked'))")

    def say_edited(self) -> None:
        """Have the app's page say that the copy just opened is the person's own edited one."""
        self.main.call(self.window.script, "window.dispatchEvent(new CustomEvent('thimbleby:open-edited'))")

    def ask_earlier(self, path: str, sides: int, todos: int, people: int, used: str) -> bool | None:
        """Ask in the starting window whether to use the work already on this computer: true for "Use it", false for
        "Start fresh", none when the person quit instead of answering."""
        w = self.words
        facts = w["desktop.earlier.facts"].format(path=path, sides=sides, todos=todos, people=people)
        self.answer, _ = "", self.answer_event.clear()
        self.quiet = False
        self.main.call(self._show)
        self.main.call(
            self.window.script,
            startpage.script_choice(
                w["desktop.earlier.title"],
                w["desktop.earlier.found"].format(used=used),
                facts,
                w["desktop.earlier.text"],
            ),
        )
        self.answer_event.wait()
        if self.quit_event.is_set():
            return None
        self.main.call(
            self.window.script,
            startpage.script_resume(w["desktop.starting.title"], w["desktop.starting.subtitle"]),
        )
        return self.answer == "use"

    def waiting(self, until: str) -> None:
        """Say on the starting page why the start waits, and until when (an ISO time): another copy's hold runs out."""
        at = datetime.fromisoformat(until).astimezone()
        self.main.call(
            self.window.script,
            startpage.script_resume(
                self.words["desktop.starting.title"], self.words["desktop.waiting"].format(time=f"{at:%H:%M:%S}")
            ),
        )

    def problem(self, kind: str, details: str, facts: Mapping[str, Any] | None = None) -> bool:
        """Turn the window into one message with Try again and Copy details; true when the person chose Try again.
        `facts` fill the message's own places. With another page in the window (the app, an update's screen) the
        starting page is loaded with the message on it: that page knows nothing of the message."""
        self.details = details
        title, text = startpage.message(self.words, kind)
        text = text.format(**facts) if facts else text
        self.retry_event.clear()
        if self.quit_event.is_set():
            return False
        self.quiet = False
        if self._starting_page:
            self.main.call(self._show)
            self.main.call(self.window.script, startpage.script_problem(title, text))
        else:
            self._starting_page, self._app_loaded = True, False
            self.main.call(self.window.load_html, startpage.page(self.words, self.version, problem=(title, text)))
            self.main.call(self._show)
        self.retry_event.wait()
        if self.quit_event.is_set():
            return False
        self.set_state("starting")
        self.resume_starting()
        return True
