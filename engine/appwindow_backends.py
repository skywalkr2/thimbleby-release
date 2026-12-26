"""The real window and menu-bar or tray item behind `engine/appwindow.py`: pywebview for the window (WebKit on the Mac,
WebView2 on Windows), a small native status item through PyObjC on the Mac, and pystray for the Windows tray.

These classes only translate calls; the rules (which thread, what the menu says, what closing does) are in
`appwindow.py` and are tested there. They need a display and run for real only on the systems' own runners.

**Why the Mac's item is not pystray.** pystray's Mac backend builds the menu once, when it is updated, so the state line
and Restart would go stale or need a refresh loop; it draws no template image; and it touches AppKit from whichever
thread calls it. A status item made here, on the window loop's thread, rebuilds its menu each time it opens
(`menuNeedsUpdate:`), is a template image the menu bar tints for light and dark, and shares the one loop that
pywebview already runs. PyObjC is already there for pywebview."""

from __future__ import annotations

import contextlib
import io
import platform
import queue
import sys
import threading
from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path
from typing import Any

from engine import brandmark
from engine.appwindow import APP_REQUESTS, AppShell, MenuLine, PageRequest, fit_window, page_request
from engine.system_end import MAY_END

#: The size the window prefers, its smallest size, and the share of a screen it may take (see `fit_window`).
WINDOW_SIZE = (1280, 860)
WINDOW_MINIMUM = (760, 560)
WINDOW_SCREEN_SHARE = 0.9
#: Whether the page in the window shows any text (the start page, the app or a message: a blank white page does not).
DRAWN_SCRIPT = "document.readyState === 'complete' && !!document.body && document.body.innerText.trim().length > 0"
#: The picture of the mark, in pixels: twice the menu bar's size on the Mac, the tray's size on Windows.
MAC_ICON_PIXELS = 44
TRAY_ICON_PIXELS = 64


def primary_screen() -> tuple[int, int] | None:
    """The size, in points, of the screen the window opens on; None when the system does not say."""
    try:
        import webview

        screen = webview.screens[0]
        return (int(screen.width), int(screen.height)) if screen.width > 0 and screen.height > 0 else None
    except Exception:
        return None


#: The window library's function that answers the Mac's application-level Quit (the application menu, its shortcut and
#: the Dock's Quit all reach it) and reports it as a close of each window.
MAC_TERMINATE_HANDLER = "applicationShouldTerminate_"


def asked_by_quit(frame: Any = None) -> bool:
    """Whether the call being answered is the Mac's application-level Quit rather than the window's own close."""
    frame = frame or sys._getframe(1)
    while frame is not None:
        if frame.f_code.co_name == MAC_TERMINATE_HANDLER:
            return True
        frame = frame.f_back
    return False


def _note(words: str) -> None:
    with contextlib.suppress(Exception):
        from engine.launcher import note

        note(words)


def wake_mac_loop() -> None:
    """Post an empty application event, so a stop the app was asked for takes effect now, not at the next input."""
    import AppKit

    event = (
        AppKit.NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
            AppKit.NSEventTypeApplicationDefined, (0, 0), 0, 0, 0, None, 0, 0, 0
        )
    )
    AppKit.NSApp.postEvent_atStart_(event, True)


#: The window library's function that answers a close on Windows; its `args` say why the window is closing.
WINDOWS_CLOSE_HANDLER = "on_closing"


def session_ending(frame: Any = None) -> bool:
    """Whether the close being answered is Windows ending the session (a log-out, a restart, a shut-down)."""
    frame = frame or sys._getframe(1)
    while frame is not None:
        if frame.f_code.co_name == WINDOWS_CLOSE_HANDLER and "args" in frame.f_locals:
            return str(getattr(frame.f_locals["args"], "CloseReason", "")).endswith("WindowsShutDown")
        frame = frame.f_back
    return False


class SystemQuit:
    """The answer to the Mac's application-level Quit: the application menu, the Dock, and a log-out, a restart or a
    shut-down, which ask every app the same way. Saying no would stop a log-out, so the answer is "later" while the work
    stops, and yes once it has; the system then ends the process. Every call is on the loop's thread."""

    NOW, LATER = 1, 2

    def __init__(self, on_quit: Callable[[], None], reply: Callable[[], None]):
        self.on_quit, self.reply = on_quit, reply
        self.asked = self.stopped = False

    def should_terminate(self) -> int:
        _note("the system asked the app to quit")
        if self.stopped:
            return self.NOW
        self.asked = True
        self.on_quit()
        return self.LATER

    def work_stopped(self) -> bool:
        """The work is done: a Quit that waits is answered (true), else the app ends its own loop."""
        self.stopped = True
        if self.asked:
            _note("answering the system's quit: the work has stopped")
            self.reply()
        return self.asked


#: The application's delegate class, made once: the Objective-C runtime keeps one class of a name per process.
_APP_DELEGATE: list[Any] = []


def answer_system_quit(answer: SystemQuit) -> None:
    """Make `answer` the one that is asked, in place of the window library's own delegate, which can only say yes or no
    at once. Called before the library makes the window, which keeps the delegate it finds."""
    import Foundation
    from webview.platforms.cocoa import BrowserView

    if not _APP_DELEGATE:

        class ThimblebyAppDelegate(Foundation.NSObject):
            def applicationShouldTerminate_(self, app: Any) -> int:
                return int(self.answer.should_terminate())

            def applicationSupportsSecureRestorableState_(self, app: Any) -> bool:
                return True

        _APP_DELEGATE.append(ThimblebyAppDelegate)
    delegate = _APP_DELEGATE[0].alloc().init()
    delegate.answer = answer
    BrowserView._shared_app_delegate = delegate


def closing_handler(
    on_closing: Callable[[], bool],
    on_quit: Callable[[], None],
    asked: Callable[[], bool] = asked_by_quit,
    session: Callable[[], bool] = session_ending,
) -> Callable[[], bool]:
    """The window's closing event: a Quit ends the app and keeps the window until the app ends it; a close hides. As
    Windows ends the session the window is let go: refusing would stop the log-out, and the work is stopped as Quit
    stops it once the session does end (`engine/system_end.py`), since another program may still refuse."""

    def handle() -> bool:
        if session():
            _note("the window is closing because the session is ending")
            return True
        quitting = asked()
        _note(f"the window library asked to close the window ({'a Quit' if quitting else 'a close'})")
        if quitting:
            on_quit()
            return False
        return on_closing()

    return handle


#: The engine the app's screens run in on Windows, as the window library names it. Without its runtime the library falls
#: back to one that can't run them.
WINDOWS_ENGINE = "edgechromium"


def guard_page_messages(chrome: Any, api: Any, address: Callable[[], str]) -> None:
    """Check every message a page sends the Windows window (`page_request`) before the window library's own function for
    them sees it: that function runs whatever name it is given, from any page. `chrome` is the library's class for the
    web view, `api` what the pages may ask of the app and `address` the page the window was last sent to.

    What the app's page asks is done here, on a thread as the library does it, and gets no answer: the library answers
    with a script the app's content policy refuses. The starting window's page waits for its answers and gets them."""
    library = chrome.on_script_notify
    refused: list[bool] = []

    def on_script_notify(self: Any, sender: Any, args: Any) -> None:
        try:
            request = page_request(str(args.WebMessageAsJson), str(args.Source), address())
        except Exception:  # an error left to the web view's own event would end the app
            request = None
        if request is None:
            if not refused:  # once: a page could fill the log with them
                _note("a page in the window asked for something it may not ask for; nothing was done")
            refused.append(True)
        elif request.from_app:
            threading.Thread(target=lambda: _do_request(api, request), name="page-request", daemon=True).start()
        else:
            library(self, sender, args)

    chrome.on_script_notify = on_script_notify


def do_without_answer(cocoa: Any, api: Any, address: Callable[[], str]) -> None:
    """On the Mac, do what the app's page asks (`APP_REQUESTS`) and send no answer back. `cocoa` is the library's module
    for the Mac window, whose bridge looks up the function it calls there; `api` and `address` as in
    `guard_page_messages`. The library answers with a script the app's content policy refuses, and the refusal is an
    error nothing catches. Any other request goes to the library as before: the starting window's page waits for its
    answers and gets them."""
    library = cocoa.js_bridge_call

    def js_bridge_call(window: Any, name: str, params: Any, value_id: str) -> None:
        if not address() or name not in APP_REQUESTS:
            library(window, name, params, value_id)
            return
        request = PageRequest(name, tuple(params) if isinstance(params, list) else (), True)
        threading.Thread(target=lambda: _do_request(api, request), name="page-request", daemon=True).start()

    cocoa.js_bridge_call = js_bridge_call


def _do_request(api: Any, request: PageRequest) -> None:
    try:
        getattr(api, request.name)(*request.params)
    except Exception as error:
        _note(f"what the page asked for couldn't be done ({request.name}: {type(error).__name__})")


def window_icon(storage: Path) -> Path:
    """The Windows icon file: the one the build shipped, else one drawn once and kept (drawing it takes seconds)."""
    if brandmark.SHIPPED_ICO.is_file():
        return brandmark.SHIPPED_ICO
    kept = storage / brandmark.SHIPPED_ICO.name
    return kept if kept.is_file() else brandmark.write_ico(kept)


class WebviewWindow:
    """The window, drawn by the system's web view.

    The web view's own calls (load a page, run a script, show) wait for the page or the window and, on the Mac, for a
    reply that only the window loop's thread can deliver, so a call made on that thread never returns and the page
    stays blank. Every such call is made from one worker thread, in order, never from the loop's thread."""

    def __init__(self, storage: Path | None = None):
        self.storage = storage
        self.window: Any = None
        self.calls: queue.Queue[Callable[[], None]] = queue.Queue()
        self.worker: threading.Thread | None = None
        self.worker_lock = threading.Lock()
        self.system_quit: SystemQuit | None = None
        #: The address the window was last sent to; empty while it shows a page of the app's own text.
        self.address = ""

    def post(self, call: Callable[[], None]) -> None:
        if platform.system() == "Darwin":
            from PyObjCTools import AppHelper

            AppHelper.callAfter(call)
        else:
            call()  # the Windows web view and tray take calls from any thread

    def _later(self, call: Callable[[], None]) -> None:
        """Run a call on the worker thread, after the calls made before it."""
        with self.worker_lock:
            if self.worker is None:

                def drain() -> None:
                    while True:
                        item = self.calls.get()
                        try:
                            item()
                        except Exception as error:
                            print(f"window call failed: {error!r}", file=sys.stderr, flush=True)

                self.worker = threading.Thread(target=drain, name="window-calls", daemon=True)
                self.worker.start()
        self.calls.put(call)

    def create(
        self, title: str, html: str, api: Any, on_closing: Callable[[], bool], on_quit: Callable[[], None]
    ) -> None:
        import webview

        with contextlib.suppress(Exception):  # where the bridge's scripts come from, for the build machines' check
            from webview.util import get_js_dir

            from engine.launcher import note

            scripts = Path(get_js_dir())
            note(f"window scripts at {scripts} (there: {scripts.is_dir() and any(scripts.glob('*.js'))})")
        if platform.system() == "Darwin":

            def reply() -> None:
                import AppKit

                AppKit.NSApp.replyToApplicationShouldTerminate_(True)

            quit_asked = SystemQuit(on_quit, reply)
            try:
                answer_system_quit(quit_asked)
                self.system_quit = quit_asked
            except Exception as error:  # the closing event below then answers a Quit, as "not now"
                _note(f"the system's quit can't be answered later ({type(error).__name__})")
            try:
                from webview.platforms import cocoa

                do_without_answer(cocoa, api, lambda: self.address)
            except Exception as error:  # the page's requests are then answered as the library does it
                _note(f"the page's requests can't be done without an answer ({type(error).__name__})")
        fit = fit_window(primary_screen() or WINDOW_SIZE, WINDOW_SIZE, WINDOW_MINIMUM, WINDOW_SCREEN_SHARE)
        self.window = webview.create_window(
            title,
            html=html,
            js_api=api,
            hidden=True,
            width=fit.width,
            height=fit.height,
            x=fit.x,
            y=fit.y,
            min_size=(fit.min_width, fit.min_height),
            text_select=True,
        )
        self.window.events.closing += closing_handler(on_closing, on_quit)

        def guard(renderer: str) -> None:
            """Before the library makes the web view, which keeps the function it finds."""
            if renderer == WINDOWS_ENGINE:
                from webview.platforms.edgechromium import EdgeChrome

                guard_page_messages(EdgeChrome, api, lambda: self.address)

        self.window.events.initialized += guard

    def run(self, worker: Callable[[], None]) -> None:
        import webview

        folder = None
        icon = None
        if self.storage is not None:
            self.storage.mkdir(parents=True, exist_ok=True)
            folder = str(self.storage)
            if platform.system() == "Windows":
                icon = str(window_icon(self.storage))
        webview.start(worker, private_mode=False, storage_path=folder, icon=icon)

    def show(self) -> None:
        self._later(self.window.show)

    def hide(self) -> None:
        self._later(self.window.hide)

    def load_url(self, url: str) -> None:
        def load() -> None:
            self.address = url
            self.window.load_url(url)

        self._later(load)

    def load_html(self, html: str) -> None:
        def load() -> None:
            self.address = ""
            self.window.load_html(html)

        self._later(load)

    def script(self, code: str) -> None:
        # The code is run as it is: the library's evaluate_js wraps it in the page's eval, which the app's own content
        # policy refuses, so a screen change or a text size sent that way never reached the app. A page that is still
        # loading or was replaced answers with an error; a missed tick is not worth stopping for.
        def run() -> None:
            run_as_is = getattr(self.window, "run_js", None) or self.window.evaluate_js
            with contextlib.suppress(Exception):
                run_as_is(code)

        self._later(run)

    def zoom(self, factor: float) -> None:
        """The web view's own page zoom, on the loop's thread: WebKit's pageZoom on the Mac, WebView2's ZoomFactor on
        Windows. A window not drawn yet has nothing to zoom; the page asks again once it loads."""

        def mac() -> None:
            native = getattr(self.window, "native", None)
            view = native.contentView() if native is not None else None
            if view is not None and hasattr(view, "setPageZoom_"):
                view.setPageZoom_(factor)

        def windows() -> None:
            native = getattr(self.window, "native", None)
            control = getattr(getattr(native, "browser", None), "webview", None)
            if control is None:
                return
            from System import Action  # type: ignore[import-not-found]

            native.Invoke(Action(lambda: setattr(control, "ZoomFactor", factor)))

        def run() -> None:
            try:
                (mac if platform.system() == "Darwin" else windows)()
            except Exception as error:
                print(f"window zoom failed: {error!r}", file=sys.stderr, flush=True)

        self.post(run)

    def view_menu(self, items: list[tuple[str, str, Callable[[], None]]]) -> None:
        """On the Mac, the lines are added to the View menu the window library makes (the one holding Enter Full
        Screen), each with Cmd and its key. Windows has no menu bar in the window: the page's own keys do the same."""
        if platform.system() == "Darwin":
            self.post(lambda: add_view_menu_lines(items))

    def page_state(self) -> dict[str, Any]:
        """Called from the control listener's thread, which is not the window loop's, so the waits are safe."""
        address, drawn = "", False
        with contextlib.suppress(Exception):
            address = self.window.get_current_url() or ""
        with contextlib.suppress(Exception):
            drawn = bool(self.window.evaluate_js(DRAWN_SCRIPT))
        return {"address": address, "drawn": drawn, "renderer": self._renderer()}

    def _renderer(self) -> str:
        """The engine the window library chose once its loop began."""
        import webview

        return str(webview.renderer or "")

    def engine_missing(self) -> bool:
        found = self._renderer()
        _note(f"the window is drawn by {found or 'nothing yet'}")
        return platform.system() == "Windows" and found != WINDOWS_ENGINE

    def tell(self, title: str, text: str) -> None:
        if platform.system() != "Windows":
            return
        import ctypes

        # An error's icon (0x10), in front of what is open (0x10000).
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10 | 0x10000)  # type: ignore[attr-defined]

    def remark(self, title: str, text: str, button: str) -> None:
        system = platform.system()
        if system == "Darwin":
            show_mac_remark(title, text, button)
        elif system == "Windows":

            def box() -> None:
                import ctypes

                # An information icon (0x40), in front of what is open (0x10000); the system words its OK itself.
                ctypes.windll.user32.MessageBoxW(None, text, title, 0x40 | 0x10000)  # type: ignore[attr-defined]

            # The box waits for its OK, so it has a thread that ends with the app.
            threading.Thread(target=box, name="window-remark", daemon=True).start()

    def end_remark(self) -> None:
        """On Windows the box goes with the process, a moment later."""
        if _REMARK:
            _REMARK.pop().window().orderOut_(None)

    def destroy(self) -> None:
        if self.system_quit is not None and self.system_quit.work_stopped():
            return
        self.window.destroy()
        if platform.system() == "Darwin":
            from PyObjCTools import AppHelper

            # Queued after the library's own close, which stops the app when the last window goes; a Mac app stops
            # only on its next event, and a close asked off an event (a Quit) has none to follow it.
            AppHelper.callAfter(wake_mac_loop)


#: The box now on the screen beside the work, if any.
_REMARK: list[Any] = []
#: The object the box's button calls, made once: the Objective-C runtime keeps one class of a name per process.
_REMARK_TARGET: list[Any] = []


def show_mac_remark(title: str, text: str, button: str) -> None:
    """Show the system's own alert as an ordinary window. Run the usual way it is modal, and a modal alert refuses the
    system's Quit, which would stop a log-out while it waits for its OK."""
    import AppKit
    import Foundation

    if not _REMARK_TARGET:

        class RemarkTarget(Foundation.NSObject):
            def done_(self, sender: Any) -> None:
                sender.window().orderOut_(None)
                _REMARK.clear()

        _REMARK_TARGET.append(RemarkTarget.alloc().init())
    alert = AppKit.NSAlert.alloc().init()
    alert.setAlertStyle_(AppKit.NSAlertStyleInformational)
    alert.setMessageText_(title)
    alert.setInformativeText_(text)
    ok = alert.addButtonWithTitle_(button)
    ok.setTarget_(_REMARK_TARGET[0])
    ok.setAction_("done:")
    alert.layout()
    _REMARK[:] = [alert]
    window = alert.window()
    window.center()
    AppKit.NSApp.activateIgnoringOtherApps_(True)
    window.makeKeyAndOrderFront_(None)


#: The object the View menu's lines call, made once: the Objective-C runtime keeps one class of a name per process.
_VIEW_TARGET: list[Any] = []
#: What each of the View menu's lines does, by its tag.
_VIEW_ACTIONS: list[Callable[[], None]] = []


def add_view_menu_lines(items: list[tuple[str, str, Callable[[], None]]]) -> None:
    """Add the lines to the View menu the window library made (found by its Enter Full Screen line), after a separator.
    Without that menu nothing is added: the page's own keys still work."""
    import AppKit
    import Foundation

    if not _VIEW_TARGET:

        class ViewMenuTarget(Foundation.NSObject):
            def choose_(self, sender: Any) -> None:
                _VIEW_ACTIONS[int(sender.tag())]()

        _VIEW_TARGET.append(ViewMenuTarget.alloc().init())
    target = _VIEW_TARGET[0]
    main = AppKit.NSApp.mainMenu()
    view = None
    for index in range(main.numberOfItems() if main is not None else 0):
        submenu = main.itemAtIndex_(index).submenu()
        if submenu is not None and submenu.indexOfItemWithTarget_andAction_(None, "toggleFullScreen:") >= 0:
            view = submenu
            break
    if view is None:
        _note("the window's View menu was not found; the text size is changed by the page's keys only")
        return
    _VIEW_ACTIONS[:] = [action for _, _, action in items]
    view.addItem_(AppKit.NSMenuItem.separatorItem())
    for number, (words, key, _) in enumerate(items):
        line = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(words, "choose:", key)
        line.setKeyEquivalentModifierMask_(AppKit.NSEventModifierFlagCommand)
        line.setTarget_(target)
        line.setTag_(number)
        view.addItem_(line)


class MacStatusItem:
    """The menu-bar item and the Dock icon, through AppKit, always on the loop's thread."""

    def __init__(self) -> None:
        self.item: Any = None
        self.bar: Any = None
        self.delegate: Any = None
        self.lines: Callable[[], list[MenuLine]] = lambda: []
        self.act: Callable[[str], None] = lambda key: None

    def start(self, lines: Callable[[], list[MenuLine]], act: Callable[[str], None], title: str) -> None:
        import AppKit
        import Foundation

        self.lines, self.act = lines, act
        owner = self

        class Delegate(Foundation.NSObject):
            def menuNeedsUpdate_(self, menu: Any) -> None:
                owner.fill(menu)

            def choose_(self, sender: Any) -> None:
                owner.act(str(sender.representedObject()))

        self.delegate = Delegate.alloc().init()
        self.bar = AppKit.NSStatusBar.systemStatusBar()
        self.item = self.bar.statusItemWithLength_(AppKit.NSVariableStatusItemLength)
        self.item.button().setImage_(self._image(False))
        self.item.button().setToolTip_(title)
        menu = AppKit.NSMenu.alloc().initWithTitle_(title)
        menu.setAutoenablesItems_(False)
        menu.setDelegate_(self.delegate)
        self.item.setMenu_(menu)
        self.fill(menu)

    def _image(self, dotted: bool) -> Any:
        """The menu-bar picture: the one-colour template mark, with a dot when something waits for the person."""
        import AppKit
        import Foundation

        picture = brandmark.render(brandmark.mark_svg(), MAC_ICON_PIXELS, template=True)
        if dotted:
            picture = brandmark.with_dot(picture, template=True)
        buffer = io.BytesIO()
        picture.save(buffer, "PNG")
        data = Foundation.NSData.dataWithBytes_length_(buffer.getvalue(), len(buffer.getvalue()))
        image = AppKit.NSImage.alloc().initWithData_(data)
        image.setSize_((MAC_ICON_PIXELS / 2, MAC_ICON_PIXELS / 2))
        image.setTemplate_(True)
        return image

    def badge(self, on: bool) -> None:
        if self.item is not None:
            self.item.button().setImage_(self._image(on))

    def fill(self, menu: Any) -> None:
        import AppKit

        menu.removeAllItems()
        for line in self.lines():
            if line.separator_before:
                menu.addItem_(AppKit.NSMenuItem.separatorItem())
            entry = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(line.text, "choose:", "")
            entry.setTarget_(self.delegate)
            entry.setRepresentedObject_(line.key)
            entry.setEnabled_(line.enabled)
            if line.checked is not None:
                entry.setState_(AppKit.NSOnState if line.checked else AppKit.NSOffState)
            menu.addItem_(entry)

    def refresh(self) -> None:
        if self.item is not None:
            self.fill(self.item.menu())

    def dock(self, shown: bool) -> None:
        import AppKit

        app = AppKit.NSApplication.sharedApplication()
        policy = AppKit.NSApplicationActivationPolicyRegular if shown else AppKit.NSApplicationActivationPolicyAccessory
        app.setActivationPolicy_(policy)
        if shown:
            app.activateIgnoringOtherApps_(True)

    def stop(self) -> None:
        if self.bar is not None and self.item is not None:
            self.bar.removeStatusItem_(self.item)
            self.item = None


def _run_line(act: Callable[[str], None], key: str, icon: Any, item: Any) -> None:
    act(key)


def _is_checked(value: bool, item: Any) -> bool:
    return value


def tray_items(pystray: Any, lines: list[MenuLine], act: Callable[[str], None]) -> Iterator[Any]:
    """The tray menu's items. pystray counts every argument of an action, defaults included, and refuses more than it
    passes (two for an action, one for a check), so the line's own values are bound with `partial`, which it accepts."""
    for line in lines:
        if line.separator_before:
            yield pystray.Menu.SEPARATOR
        yield pystray.MenuItem(
            line.text,
            partial(_run_line, act, line.key),
            enabled=line.enabled,
            checked=None if line.checked is None else partial(_is_checked, line.checked),
            default=line.default,
        )


def let_session_end(icon: Any) -> None:
    """Windows asks every window of a program, the tray item's hidden one too, whether the session may end. The tray
    library answers 0, "no", to a message it has no handler for, which holds up the shut-down; this one says yes. What
    stops the work is told separately (`engine/system_end.py`). Other systems' items have no such handlers."""
    handlers = getattr(icon, "_message_handlers", None)
    if isinstance(handlers, dict):
        handlers[MAY_END] = lambda _value, _more: 1


class PystrayTray:
    """The Windows tray item (and the tray where a desktop has one), drawn in full colour."""

    def __init__(self) -> None:
        self.icon: Any = None
        self.plain: Any = None

    def start(self, lines: Callable[[], list[MenuLine]], act: Callable[[str], None], title: str) -> None:
        import pystray

        def items() -> Any:
            yield from tray_items(pystray, lines(), act)

        picture = brandmark.render(brandmark.mark_svg(), TRAY_ICON_PIXELS, template=False)
        self.plain = picture
        self.icon = pystray.Icon(title, picture, title, menu=pystray.Menu(items))
        let_session_end(self.icon)
        self.icon.run_detached()

    def badge(self, on: bool) -> None:
        if self.icon is not None:
            self.icon.icon = brandmark.with_dot(self.plain, template=False) if on else self.plain

    def refresh(self) -> None:
        if self.icon is not None:
            self.icon.update_menu()

    def dock(self, shown: bool) -> None:
        pass

    def stop(self) -> None:
        if self.icon is not None:
            self.icon.stop()
            self.icon = None


def make_shell(
    words: dict[str, str],
    *,
    version: str,
    storage: Path | None,
    login_on: Callable[[], bool],
    first_close: Callable[[], bool],
    quiet: bool,
) -> AppShell:
    """The shell for this system: the web view window, and the item that fits it."""
    system = platform.system()
    tray = MacStatusItem() if system == "Darwin" else PystrayTray()
    return AppShell(
        WebviewWindow(storage),
        tray,
        words,
        system=system,
        version=version,
        login_on=login_on,
        first_close=first_close,
        quiet=quiet,
    )
