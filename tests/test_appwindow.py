"""The app's own window and its menu-bar item (engine/appwindow.py), run with no display: a fake window loop owns the
test's thread, and every call the shell makes to the window or the item records which thread it came from."""

import contextlib
import json
import queue
import threading
from pathlib import Path

import pytest

from engine import appwindow
from engine.appwindow import AppShell, MenuLine, PageApi, menu_lines
from engine.appwindow_backends import closing_handler, do_without_answer, guard_page_messages
from engine.sides import words_sheet

WORDS = {k: str(v) for k, v in words_sheet().items() if k.startswith("desktop.")}


class FakeWindow:
    """A window loop on the thread that calls run; posted calls run there."""

    def __init__(self):
        self.calls = []
        self.queue = queue.Queue()
        self.closing = None
        self.done = threading.Event()

    def _note(self, name, *args):
        self.calls.append((name, args, threading.current_thread() is threading.main_thread()))

    def post(self, call):
        self.queue.put(call)

    def create(self, title, html, api, on_closing, on_quit):
        self._note("create", title)
        self.html, self.closing, self.quit_requested = html, on_closing, on_quit

    def run(self, worker):
        threading.Thread(target=worker).start()
        while not self.done.is_set():
            with contextlib.suppress(queue.Empty):
                self.queue.get(timeout=0.05)()

    def show(self):
        self._note("show")

    def hide(self):
        self._note("hide")

    def load_url(self, url):
        self._note("load_url", url)

    def load_html(self, html):
        self._note("load_html")

    def script(self, code):
        self._note("script", code)

    def zoom(self, factor):
        self._note("zoom", factor)

    def view_menu(self, items):
        self._note("view_menu", [(words, key) for words, key, _ in items])
        self.view_actions = [action for _, _, action in items]

    def page_state(self):
        return {"address": "http://127.0.0.1:1/", "drawn": True}

    def engine_missing(self):
        return False

    def remark(self, title, text, button):
        self._note("remark", title, text, button)

    def end_remark(self):
        self._note("end_remark")

    def destroy(self):
        self._note("destroy")
        self.done.set()


class FakeTray:
    def __init__(self, window):
        self.window = window
        self.started = threading.Event()

    def start(self, lines, act, title):
        self.window._note("tray.start")
        self.lines, self.act = lines, act
        self.started.set()

    def refresh(self):
        self.window._note("tray.refresh")

    def dock(self, shown):
        self.window._note("tray.dock", shown)

    def stop(self):
        self.window._note("tray.stop")


def make(system="Darwin", **options):
    window = FakeWindow()
    tray = FakeTray(window)
    return AppShell(window, tray, dict(WORDS), system=system, **options), window, tray


def test_no_window_or_menu_call_leaves_the_main_thread():
    """The Mac stops an app that touches a status item from another thread, so every call from the server's threads,
    the menu's actions and the restart loop reaches the toolkit on the loop's own thread."""
    shell, window, _ = make()

    def work():
        shell.show_starting()
        shell.step(1)
        shell.show_app("http://127.0.0.1:1/")
        shell.set_state("restarting")
        shell.set_state("live")
        shell.bring_forward("#setup")
        shell.quit()
        return 0

    assert shell.run(work) == 0
    off = [name for name, _, on_main in window.calls if not on_main]
    assert off == [] and len(window.calls) > 8


def test_menu_lines_state_choices_and_login_wording_per_system():
    mac = menu_lines(WORDS, "Darwin", "live", restart_on=False, login_on=True)
    assert [line.key for line in mac] == ["state", "open", "update", "restart", "login", "help", "quit"]
    assert [line.text for line in mac] == [
        "All good",
        "Open Thimbleby",
        "Check for a new version",
        "Restart",
        "Open at login",
        "Help",
        "Quit",
    ]
    assert not mac[0].enabled and not mac[3].enabled and mac[4].checked is True and mac[1].default
    windows = menu_lines(WORDS, "Windows", "restart", restart_on=True, login_on=False)
    assert windows[0].text == "Restart to finish" and windows[3].enabled
    assert windows[4] == MenuLine("login", "Start when I sign in", checked=False, separator_before=True)
    assert menu_lines(WORDS, "Darwin", "starting", restart_on=False, login_on=False)[0].text == "Starting"


def test_the_menu_reads_the_current_state_each_time_it_is_asked():
    shell, _, _ = make()
    shell.restart_enabled = lambda: False
    assert shell.lines()[3].enabled is False
    shell.restart_enabled = lambda: True
    shell.set_state("restart")
    assert shell.lines()[0].text == "Restart to finish" and shell.lines()[3].enabled
    with pytest.raises(ValueError):
        shell.set_state("unknown")


def test_closing_the_window_hides_it_and_the_app_keeps_running():
    shell, window, _ = make()

    def work():
        shell.show_app("http://127.0.0.1:1/")
        assert shell.window.closing() is False
        shell.bring_forward()
        return 0

    shell.run(work)
    names = [name for name, _, _ in window.calls]
    assert "hide" in names and names[-1] == "destroy"
    assert shell._quitting  # only the end of the run lets the window close


def remarks(window):
    return [args for name, args, _ in window.calls if name == "remark"]


def test_the_first_close_ever_says_once_that_the_app_still_runs_and_later_closes_say_nothing(tmp_path):
    from engine.desktop import first_close

    mark = tmp_path / "data" / "closed"

    def closes(times):
        shell, window, _ = make(first_close=lambda: first_close(mark))

        def work():
            shell.show_app("http://127.0.0.1:1/")
            for _ in range(times):
                shell.main.call(shell.window.closing)
                shell.bring_forward()
            return 0

        shell.run(work)
        return window

    window = closes(3)
    names = [name for name, _, _ in window.calls]
    assert len(remarks(window)) == 1 and names.index("hide") < names.index("remark")  # the window goes, then it is said
    assert all(on_main for _, _, on_main in window.calls)
    assert remarks(closes(1)) == []  # the app was started again


def test_nothing_is_said_when_that_it_was_said_cant_be_kept(tmp_path):
    """Said without being kept, it would be said at every start."""
    from engine.desktop import first_close

    (tmp_path / "file").write_text("", encoding="utf-8")
    assert first_close(tmp_path / "file" / "closed") is False


def test_a_close_while_the_app_is_quitting_says_nothing_and_leaves_the_first_close_unsaid():
    asked = []
    shell, window, tray = make(first_close=lambda: asked.append(1) or True)

    def work():
        shell.show_app("http://127.0.0.1:1/")
        shell.quit()  # the menu's Quit, the system's Quit and a shut-down all come here
        shell.main.call(shell.window.closing)
        return 0

    shell.run(work)
    assert shell.window.closing() is True  # the end of the run closes the window itself
    assert remarks(window) == [] and asked == []


def test_a_window_the_session_closes_or_a_quit_asks_to_close_says_nothing():
    shell, window, _ = make(first_close=lambda: True)
    shell.run(lambda: 0)
    shell._quitting = False
    closing_handler(shell._closing, shell._quit_requested, session=lambda: True)()
    closing_handler(shell._closing, shell._quit_requested, asked=lambda: True)()
    assert remarks(window) == []


def test_quitting_takes_down_what_the_first_close_said():
    shell, window, _ = make(first_close=lambda: True)

    closed = threading.Event()

    def work():
        shell.main.call(shell.window.closing)
        shell.main.call(closed.set)
        assert closed.wait(30)  # a close still on its way when the app quits says nothing
        shell.quit()
        return 0

    shell.run(work)
    names = [name for name, _, _ in window.calls]
    assert names.index("remark") < names.index("end_remark")


@pytest.mark.parametrize("system, place", [("Darwin", "menu bar"), ("Windows", "by the clock")])
def test_what_the_first_close_says_names_the_icons_place_on_this_system_and_the_menus_own_quit(system, place):
    shell, window, _ = make(system=system, first_close=lambda: True)
    shell.run(lambda: shell.main.call(shell.window.closing) or 0)
    [(title, text, button)] = remarks(window)
    assert "still running" in title and place in text and button
    assert WORDS["desktop.quit"] in text and WORDS["desktop.open"] in text


def test_on_windows_the_box_is_a_plain_one_and_holds_nothing_up(monkeypatch):
    """The box waits for its OK, so it is on a thread of its own: a Quit or a log-out goes on beside it."""
    import ctypes

    from engine import appwindow_backends

    shown, closed = threading.Event(), threading.Event()
    boxes = []

    def box(owner, text, title, flags):
        boxes.append((owner, text, title, flags))
        shown.set()
        closed.wait(5)

    library = type("Library", (), {"user32": type("User", (), {"MessageBoxW": staticmethod(box)})})
    monkeypatch.setattr(ctypes, "windll", library, raising=False)
    monkeypatch.setattr(appwindow_backends.platform, "system", lambda: "Windows")
    appwindow_backends.WebviewWindow().remark("a title", "some text", "OK")
    assert shown.wait(5) and not closed.is_set()
    closed.set()
    assert boxes == [(None, "some text", "a title", 0x40 | 0x10000)]  # an information icon, never the error's


def test_every_quit_path_ends_the_app_through_quit_and_closing_the_window_does_not():
    """The menu-bar item's Quit, the control listener's quit and the system's own Quit (application menu, its
    shortcut, the Dock) each set the quit event; the window's close only hides."""
    paths = {
        "menu item": lambda shell, tray: tray.act("quit"),
        "control listener": lambda shell, tray: shell.quit_from_menu(),
        "system quit": lambda shell, tray: shell.window.quit_requested(),
    }
    for name, path in paths.items():
        shell, window, tray = make()
        seen = {}

        def work(shell=shell, tray=tray, path=path, seen=seen):
            assert tray.started.wait(5)
            shell.show_app("http://127.0.0.1:1/")
            assert not shell.quit_event.is_set()
            path(shell, tray)
            seen["quit"] = shell.quit_event.is_set()
            return 0

        shell.run(work)
        assert seen == {"quit": True}, name
    shell, window, tray = make()

    def close_only():
        shell.show_app("http://127.0.0.1:1/")
        assert shell.window.closing() is False
        assert not shell.quit_event.is_set()
        return 0

    shell.run(close_only)


def test_the_window_librarys_quit_is_told_from_a_close_by_the_call_that_asked():
    quits, closes = [], []
    handle = closing_handler(lambda: closes.append(1) or False, lambda: quits.append(1))
    assert handle() is False and closes == [1] and quits == []

    def applicationShouldTerminate_():  # noqa: N802 (the window library's own name for the Mac's Quit)
        return handle()

    assert applicationShouldTerminate_() is False and quits == [1] and closes == [1]


def test_the_dock_icon_shows_with_the_window_and_not_without_it():
    shell, window, _ = make()

    def work():
        shell.show_starting()
        shell.quit()
        return 0

    shell.run(work)
    docks = [args[0] for name, args, _ in window.calls if name == "tray.dock"]
    assert True in docks and docks[-1] is False


def test_started_at_login_it_shows_nothing_until_the_person_opens_it():
    shell, window, _ = make(quiet=True)

    def work():
        shell.show_starting()
        shell.show_app("http://127.0.0.1:1/")
        assert "show" not in [name for name, _, _ in window.calls]
        shell.bring_forward()
        return 0

    shell.run(work)
    assert [name for name, _, _ in window.calls].count("show") == 1


def test_a_second_open_with_a_place_moves_the_app_there():
    shell, window, _ = make()

    def work():
        shell.show_app("http://127.0.0.1:1/")
        shell.bring_forward("#setup")
        return 0

    shell.run(work)
    assert ("script", ("location.hash = '#setup'",), True) in window.calls


def test_a_link_to_another_address_goes_to_the_browser_never_the_window():
    opened = []
    shell, window, _ = make(external=opened.append)
    api = PageApi(shell)
    assert api.open_external("http://192.0.2.1/page") and api.open_external("mailto:a@example.com")
    assert not api.open_external("file:///etc/passwd") and not api.open_external("javascript:alert(1)")
    assert not api.open_external(None)
    assert opened == ["http://192.0.2.1/page", "mailto:a@example.com"]
    assert "load_url" not in [name for name, _, _ in window.calls]


APP = "http://127.0.0.1:8765/base/?token=t"


class Message:
    """What WebView2 hands over with a page's message: the message as JSON, and the address of the page that sent it."""

    def __init__(self, body, source="http://127.0.0.1:8765/base/#today"):
        self.WebMessageAsJson, self.Source = json.dumps(body), source


def windows_window(address, monkeypatch, **options):
    """A stand-in for the window library's Windows web view, with the app's own check of the page's messages in it."""
    passed_on = []

    class EdgeChrome:
        def on_script_notify(self, sender, args):
            passed_on.append(json.loads(args.WebMessageAsJson)[0])

    class Now:
        """A thread that runs its work where it is started, so a test sees what a message did."""

        def __init__(self, target, **_):
            self.start = target

    monkeypatch.setattr("engine.appwindow_backends.threading.Thread", Now)
    shell, window, _ = make(system="Windows", **options)
    guard_page_messages(EdgeChrome, shell.api, lambda: address)
    return (lambda *message: EdgeChrome().on_script_notify(None, Message(*message))), shell, window, passed_on


def test_the_windows_window_does_what_the_apps_page_asks_for(monkeypatch):
    opened = []
    say, shell, window, passed_on = windows_window(APP, monkeypatch, external=opened.append)
    shell.open_kept = lambda file: opened.append(file) or "opened"
    say(["page_drawn", "[]", "1"])
    say(["zoom", "[1.5]", "2"])
    say(["open_external", '["http://192.0.2.1/page"]', "3"])
    say(["open_file", '["file-1"]', "4"])
    assert shell.page_drawn and ("zoom", (1.5,)) in [(name, args) for name, args, _ in window.calls]
    assert opened == ["http://192.0.2.1/page", "file-1"]
    assert passed_on == []  # the library answers by a script the app's page refuses, so it is not asked to


@pytest.mark.parametrize(
    ("came", "told"),
    [("opened", []), ("shown", ["file-shown"]), (None, ["open-failed"]), (OSError("no program"), ["open-failed"])],
)
def test_the_page_is_told_what_came_of_a_file_it_asked_the_windows_window_for(came, told, monkeypatch):
    """The window can't answer the page itself, so the app says it over its own stream (S-2411)."""
    say, shell, _, passed_on = windows_window(APP, monkeypatch)
    heard = []

    def open_kept(file):
        if isinstance(came, Exception):
            raise came
        return came

    shell.open_kept, shell.tell = open_kept, heard.append
    say(["open_file", '["file-1"]', "1"])
    assert heard == told and passed_on == []


def test_the_page_is_told_when_an_address_it_asked_for_didnt_open(monkeypatch):
    def no_browser(url):
        raise OSError("no browser")

    say, shell, _, _ = windows_window(APP, monkeypatch, external=no_browser)
    heard = []
    shell.tell = heard.append
    say(["open_external", '["http://192.0.2.1/page"]', "1"])
    say(["open_external", '["file:///etc/hosts"]', "2"])
    assert heard == ["open-failed", "open-failed"]


@pytest.mark.parametrize(
    "body",
    [
        ["quit_from_menu", "[]", "1"],  # not something a page may ask
        ["_shell.quit", "[]", "1"],  # what the library would look up behind the page's own functions
        ["_shell.external", '["http://192.0.2.1/"]', "1"],
        ["pywebviewMoveWindow", "[1, 1]", "1"],  # the library's own requests
        ["pywebviewStateUpdate", '{"key": "a", "value": 1}', "1"],
        ["_pywebviewAlert", '"hello"', "alert"],
        ["choose", '["quit"]', "1"],  # the starting page's, not the app page's
        ["zoom", "[7]", "1"],
        ["zoom", "[true]", "1"],
        ["zoom", "[]", "1"],
        ["zoom", '{"factor": 2}', "1"],
        ["open_external", '["file:///etc/hosts"]', "1"],
        ["open_external", '[["http://192.0.2.1/"]]', "1"],
        ["open_external", "not json", "1"],
        ["open_external", 5, "1"],
        ["open_external"],
        {"funcName": "open_external", "params": ["http://192.0.2.1/"]},
        [["open_external"], '["http://192.0.2.1/"]', "1"],
        ["zoom", "[" * 100_000, "1"],
        "FilesDropped",
        None,
    ],
)
def test_the_windows_window_refuses_a_request_it_doesnt_know_or_cant_read(body, monkeypatch):
    done = []
    say, shell, window, passed_on = windows_window(APP, monkeypatch, external=done.append)
    say(body)
    assert done == passed_on == window.calls == [] and not shell.quit_event.is_set() and not shell.answer


@pytest.mark.parametrize(
    "source",
    [
        "http://192.0.2.1/base/",
        "http://127.0.0.1:8766/base/",  # another program on this computer
        "https://127.0.0.1:8765/base/",
        "http://127.0.0.1:8765@192.0.2.1/",
        "http://127.0.0.1:87650/",
        "about:blank",
        "data:text/html,x",
        "file:///base/index.html",
        "null",
        "",
    ],
)
def test_the_windows_window_refuses_a_page_that_isnt_the_app(source, monkeypatch):
    opened = []
    say, _, _, passed_on = windows_window(APP, monkeypatch, external=opened.append)
    say(["open_external", '["http://192.0.2.1/page"]', "1"], source)
    assert opened == passed_on == []


def test_the_windows_starting_page_still_has_its_own_buttons_and_no_others(monkeypatch):
    """The starting page is the app's own text, with no address: the library answers it as before."""
    opened = []
    say, _, window, passed_on = windows_window("", monkeypatch, external=opened.append)
    for source in ("about:blank", "data:text/html;charset=utf-8;base64,PA=="):
        for name, params in (("retry", "[]"), ("copy_details", "[]"), ("choose", '["use"]')):
            say([name, params, "1"], source)
    assert passed_on == ["retry", "copy_details", "choose"] * 2
    say(["retry", "[]", "1"], "http://192.0.2.1/")  # a page from elsewhere in its place
    say(["open_external", '["http://192.0.2.1/"]', "1"], "about:blank")
    say(["_shell.quit", "[]", "1"], "about:blank")
    assert len(passed_on) == 6 and opened == window.calls == []


def test_the_window_knows_which_page_it_shows_before_that_page_can_ask_anything(monkeypatch):
    from engine.appwindow_backends import WebviewWindow

    seen = []
    window = WebviewWindow()
    window.window = type(
        "Library",
        (),
        {
            "load_url": lambda self, url: seen.append(("url", window.address)),
            "load_html": lambda self, html: seen.append(("html", window.address)),
        },
    )()
    monkeypatch.setattr(window, "_later", lambda call: call())
    assert window.address == ""
    window.load_url(APP)
    window.load_html("<p>")
    assert seen == [("url", APP), ("html", "")]


def test_the_library_still_hands_a_pages_message_to_the_function_the_check_replaces():
    """Read as text: its Windows part can't be imported elsewhere."""
    import importlib.util

    spec = importlib.util.find_spec("webview")
    if spec is None:
        pytest.skip("the window library is not installed here")
    source = (Path(spec.origin).parent / "platforms" / "edgechromium.py").read_text(encoding="utf-8")
    assert "class EdgeChrome:" in source and "WebMessageReceived += self.on_script_notify" in source
    assert "def on_script_notify(self, _, args)" in source
    window = (Path(spec.origin).parent / "window.py").read_text(encoding="utf-8")
    assert "self.events.initialized = Event(self, True)" in window  # answered before the window is made


def test_a_failure_becomes_one_message_with_try_again_and_copy_details():
    copied = []
    shell, window, _ = make(copy=copied.append)
    outcome = []

    def work():
        threading.Timer(0.1, lambda: (PageApi(shell).copy_details(), PageApi(shell).retry())).start()
        outcome.append(shell.problem("disk_full", "Traceback: the disk"))
        return 0

    shell.run(work)
    assert outcome == [True] and copied == ["Traceback: the disk"]
    scripts = [args[0] for name, args, _ in window.calls if name == "script"]
    assert any("Your disk is full" in code and "50 MB" in code for code in scripts)
    assert not any("Traceback" in code for code in scripts)  # raw text is never on screen


def test_quitting_while_a_message_waits_ends_it_without_trying_again():
    shell, _, _ = make()
    outcome = []

    def work():
        threading.Timer(0.1, shell.quit).start()
        outcome.append(shell.problem("other", "details"))
        return 1

    assert shell.run(work) == 1 and outcome == [False]


def test_the_menus_quit_ends_the_loop_and_its_other_choices_run_off_the_menu_thread():
    shell, _, tray = make()
    ran = []

    def work():
        assert tray.started.wait(5)
        shell.on("help", lambda: ran.append(threading.current_thread() is threading.main_thread()))
        tray.act("help")
        threading.Event().wait(0.2)
        tray.act("quit")
        assert shell.quit_event.is_set()
        return 0

    shell.run(work)
    assert ran == [False]


def test_copy_text_uses_the_systems_clipboard_program(monkeypatch):
    seen = []
    monkeypatch.setattr(appwindow.subprocess, "run", lambda command, **kw: seen.append((command, kw["input"])))
    appwindow.copy_text("hi", "darwin")
    appwindow.copy_text("hi", "win32")
    assert seen[0] == (["pbcopy"], b"hi") and seen[1][0] == ["clip"]


def test_the_tray_menu_builds_with_the_tray_library_and_each_line_runs_its_own_action():
    """pystray counts an action's arguments, defaults included; lambdas with bound defaults stopped the Windows tray."""
    import importlib.util

    found = importlib.util.find_spec("pystray")
    if found is None or not found.submodule_search_locations:
        pytest.skip("pystray is in the desktop extra")
    # The library's menu classes alone: importing the package picks a desktop backend, which a test machine has none of.
    spec = importlib.util.spec_from_file_location(
        "pystray_menu_classes", Path(found.submodule_search_locations[0]) / "_base.py"
    )
    pystray = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pystray)
    from engine.appwindow import MenuLine
    from engine.appwindow_backends import tray_items

    class Lib:  # the two names tray_items uses, from the real library
        Menu = pystray.Menu
        MenuItem = pystray.MenuItem

    ran = []
    lines = [
        MenuLine(key="open", text="Open Thimbleby", default=True),
        MenuLine(key="login", text="Start when I sign in", checked=True, separator_before=True),
    ]
    items = [i for i in tray_items(Lib, lines, ran.append) if i is not pystray.Menu.SEPARATOR]
    assert [i.text for i in items] == ["Open Thimbleby", "Start when I sign in"]
    for item in items:
        item(None)  # pystray calls an item with the icon
    assert ran == ["open", "login"] and items[1].checked is True


def test_the_windows_tray_item_never_holds_up_a_shut_down():
    """The tray library answers "no" to a message it has no handler for, so Windows was told the session may not end."""
    from types import SimpleNamespace

    from engine.appwindow_backends import let_session_end
    from engine.system_end import MAY_END

    icon = SimpleNamespace(_message_handlers={0x0205: lambda _value, _more: None})

    def answered(message):  # as the library's own window procedure answers
        return int(icon._message_handlers.get(message, lambda _value, _more: 0)(0, 0) or 0)

    assert answered(MAY_END) == 0
    let_session_end(icon)
    assert answered(MAY_END) == 1 and answered(0x0205) == 0
    let_session_end(SimpleNamespace())  # an item with no such handlers is left as it is


def test_the_tray_library_still_keeps_its_answers_where_the_app_puts_its_own():
    import importlib.util

    found = importlib.util.find_spec("pystray")
    if found is None or not found.submodule_search_locations:
        pytest.skip("pystray is in the desktop extra")
    source = (Path(found.submodule_search_locations[0]) / "_win32.py").read_text(encoding="utf-8")
    assert "self._message_handlers = {" in source and "icon._message_handlers.get(" in source


@pytest.mark.parametrize(
    "screen,size",
    [((1024, 768), (921, 691)), ((1440, 900), (1280, 810)), ((2560, 1440), (1280, 860))],
)
def test_the_window_fits_the_screen_it_opens_on(screen, size):
    """On a 1024 by 768 screen the window was wider than the screen and its right side was out of reach."""
    fit = appwindow.fit_window(screen)
    assert (fit.width, fit.height) == size
    assert fit.width <= screen[0] * 0.9 and fit.height <= screen[1] * 0.9
    assert fit.min_width <= fit.width and fit.min_height <= fit.height
    assert fit.x == (screen[0] - fit.width) // 2 and fit.y == (screen[1] - fit.height) // 2


def test_the_window_state_names_the_menu_state_and_the_page():
    shell, _, _ = make()
    assert shell.window_state() == {
        "state": "starting",
        "shown": False,
        "address": "http://127.0.0.1:1/",
        "drawn": True,
    }


def test_a_window_call_never_runs_on_the_loop_thread_that_made_it():
    """The Mac's web view waits for a reply only the loop's thread can give, so a script or page load made on that
    thread never returned and the window stayed blank. The real window makes each such call on its own worker."""
    from engine.appwindow_backends import WebviewWindow

    seen = {}
    done = threading.Event()

    class Page:
        def load_url(self, url):
            seen["load_url"] = threading.current_thread()

        def evaluate_js(self, code):
            seen["script"] = threading.current_thread()
            done.set()

    window = WebviewWindow()
    window.window = Page()
    window.load_url("http://127.0.0.1:1/")
    window.script("1")
    assert done.wait(10)
    assert set(seen) == {"load_url", "script"}
    assert all(thread is not threading.current_thread() for thread in seen.values())


def test_a_script_reaches_the_app_page_whose_content_policy_refuses_eval():
    """The app's page refuses the page's eval, which the window library's evaluate_js runs code through: the tray's
    Help, every jump to a screen and the View menu's text sizes did nothing in the window. A script is run as it is."""
    from engine.appwindow_backends import WebviewWindow

    ran = []
    done = threading.Event()

    class AppPage:
        def evaluate_js(self, code):
            raise RuntimeError("EvalError: Refused to evaluate a string as JavaScript")

        def run_js(self, code):
            ran.append(code)
            done.set()

    window = WebviewWindow()
    window.window = AppPage()
    window.script("location.hash = '#guide'")
    assert done.wait(10)
    assert ran == ["location.hash = '#guide'"]


def test_the_page_saying_it_has_drawn_counts_as_drawn_even_when_a_script_cannot_be_read(monkeypatch):
    """On the Mac a script run in the window from outside came back with nothing although the page showed Welcome."""
    shell, window, _ = make()
    monkeypatch.setattr(window, "page_state", lambda: {"address": "http://127.0.0.1:1/#setup", "drawn": False})
    assert shell.window_state()["drawn"] is False
    shell.api.page_drawn()
    assert shell.window_state()["drawn"] is True
    shell.show_app("http://127.0.0.1:1/")  # a new page has to say so again
    assert shell.window_state()["drawn"] is False


def test_the_question_about_earlier_work_shows_the_path_and_what_it_holds_and_returns_the_answer():
    shell, window, _ = make()
    outcome = []

    def work():
        threading.Timer(0.1, lambda: PageApi(shell).choose("use")).start()
        outcome.append(shell.ask_earlier("~/Work", 2, 48, 3, "Nov 2"))
        return 0

    shell.run(work)
    assert outcome == [True]
    scripts = [args[0] for name, args, _ in window.calls if name == "script"]
    asked = next(code for code in scripts if code.startswith("choice("))
    for text in ("Use the work you already have?", "~/Work", "Sides 2", "To-dos 48", "People 3", "Nov 2"):
        assert text in asked
    assert "ockpit" not in asked  # the earlier name is never in what the window says


def test_start_fresh_answers_false_and_quitting_while_it_waits_answers_none():
    shell, _, _ = make()
    outcome = []

    def work():
        threading.Timer(0.1, lambda: PageApi(shell).choose("fresh")).start()
        outcome.append(shell.ask_earlier("~/Work", 1, 0, 0, "Nov 2"))
        PageApi(shell).choose("anything else")  # not an answer: ignored
        threading.Timer(0.1, shell.quit).start()
        outcome.append(shell.ask_earlier("~/Work", 1, 0, 0, "Nov 2"))
        return 0

    shell.run(work)
    assert outcome == [False, None]


class StuckWindow(FakeWindow):
    """A window loop that doesn't return when its window is destroyed, as a Mac's does when no event follows a Quit."""

    def destroy(self):
        self._note("destroy")


def test_a_quit_whose_window_loop_never_returns_still_ends_the_app_once_the_work_is_done():
    window = StuckWindow()
    shell = AppShell(window, FakeTray(window), dict(WORDS), system="Darwin")
    shell.end_grace_seconds = 0.05
    exits = []

    def exit_now(code):
        exits.append(code)
        window.done.set()  # the process ending is what ends a stuck loop

    shell._exit = exit_now

    def work():
        shell.show_app("http://127.0.0.1:1/")
        shell.quit()
        return 0

    assert shell.run(work) == 0
    assert exits == [0]


def test_a_quit_whose_window_loop_returns_never_ends_the_process():
    shell, window, _ = make()
    shell.end_grace_seconds = 0.05
    exits = []
    shell._exit = exits.append

    def work():
        shell.show_app("http://127.0.0.1:1/")
        shell.quit()
        return 0

    assert shell.run(work) == 0
    for guard in [t for t in threading.enumerate() if t.name == "end-guard"]:
        guard.join(5)
    assert exits == []


def test_the_menu_offers_the_update_only_while_a_newer_version_is_on_offer():
    plain = menu_lines(WORDS, "Darwin", "live", restart_on=False, login_on=False)
    assert "install" not in [line.key for line in plain]
    offered = menu_lines(WORDS, "Darwin", "live", restart_on=False, login_on=False, update="0.2.0")
    assert [line.key for line in offered][:4] == ["state", "open", "install", "update"]
    assert offered[2].text == "Update to 0.2.0 and restart" and offered[2].enabled


def test_the_dot_and_the_update_line_follow_the_offer_and_nothing_is_redrawn_when_it_is_unchanged():
    shell, window, tray = make()
    tray.badge = lambda on: window._note("tray.badge", on)

    def work():
        shell.set_update("0.2.0")
        shell.set_update("0.2.0")
        shell.set_update(None)
        shell.quit()
        return 0

    shell.run(work)
    assert [args for name, args, _ in window.calls if name == "tray.badge"] == [(True,), (False,)]
    assert shell.update_offered is None


@pytest.mark.parametrize(("looked", "detail"), [(True, "ended"), (False, "failed")])
def test_a_look_asked_for_from_the_menu_is_answered_in_the_window_brought_forward(looked, detail):
    shell, window, _ = make()

    def work():
        shell.show_app("http://127.0.0.1:1/")
        shell.say_update_look(looked)
        shell.quit()
        return 0

    assert shell.run(work) == 0
    said = [i for i, (name, args, _) in enumerate(window.calls) if name == "script" and "update-looked" in args[0]]
    assert len(said) == 1 and f"detail: '{detail}'" in window.calls[said[0]][1][0]
    assert any(name == "show" for name, _, _ in window.calls[: said[0]])


def test_the_update_window_shows_its_steps_and_the_failed_screen_waits_for_the_persons_choice():
    shell, window, _ = make(version="0.1.0")
    result = []

    def work():
        shell.show_update("0.1.0")
        shell.update_step("download", 0.5, "12/40")
        threading.Timer(0.1, lambda: PageApi(shell).choose("again")).start()
        result.append(shell.update_failed("0.1.0", "It stopped.", "details"))
        threading.Timer(0.1, lambda: PageApi(shell).choose("open")).start()
        result.append(shell.update_failed("0.1.0", "It stopped.", "details"))
        shell.quit()
        return 0

    shell.run(work)
    assert result == ["again", "open"] and shell.details == "details"
    script = [args[0] for name, args, _ in window.calls if name == "script"]
    assert script == ['update_tick(1, 0.5, "12 of 40 MB")']
    assert [name for name, _, _ in window.calls].count("load_html") == 3  # the update view, then the screen twice


def test_the_screen_for_work_that_is_not_back_yet_offers_try_again_and_quit_and_no_way_on_to_the_app():
    """H5-28, H2: while the copy of the work can't be put back, the only answers are trying again and quitting."""
    shell, window, _ = make(version="0.1.0")
    result = []

    def work():
        threading.Timer(0.1, lambda: PageApi(shell).choose("again")).start()
        result.append(shell.restore_failed("0.1.0", "It couldn't be put back.", "details"))
        threading.Timer(0.1, lambda: PageApi(shell).choose("open")).start()  # not offered there: never a way on
        result.append(shell.restore_failed("0.1.0", "It couldn't be put back.", "details"))
        threading.Timer(0.1, lambda: PageApi(shell).choose("quit")).start()
        result.append(shell.restore_failed("0.1.0", "It couldn't be put back.", "details"))
        shell.quit()
        return 0

    shell.run(work)
    assert result == ["again", "", ""] and shell.details == "details"
    assert [name for name, _, _ in window.calls].count("load_html") == 3  # the screen, each time it was asked


def test_a_choice_the_page_does_not_offer_is_ignored():
    shell, _, _ = make()
    PageApi(shell).choose("delete everything")
    assert not shell.answer_event.is_set()


def test_the_dock_follows_the_window_whether_the_menu_item_starts_before_or_after_it_shows():
    """Starting the menu item never hides the Dock icon of a window that is already open."""
    for show_first in (True, False):
        shell, window, _ = make()
        if show_first:
            shell._show()
            shell._start_item()
        else:
            shell._start_item()
            shell._show()
        docks = [args[0] for name, args, _ in window.calls if name == "tray.dock"]
        assert docks[-1] is True
    shell, window, _ = make()
    shell._start_item()
    assert [a[0] for n, a, _ in window.calls if n == "tray.dock"] == [False]


def test_the_menu_bar_item_start_does_not_touch_the_dock():
    import inspect

    from engine import appwindow_backends

    source = inspect.getsource(appwindow_backends.MacStatusItem.start)
    assert "dock(" not in source


def test_the_windows_view_menu_has_bigger_smaller_and_actual_size_and_each_asks_the_page():
    """S-1852: the View menu's three lines, each with Cmd and its key, ask the app's page to change its text size."""
    shell, window, tray = make()

    def work():
        assert tray.started.wait(5)
        window.view_actions[0]()
        window.view_actions[2]()
        shell.quit()
        return 0

    shell.run(work)
    menu = next(args[0] for name, args, _ in window.calls if name == "view_menu")
    assert menu == [
        (WORDS["desktop.view.bigger"], "="),
        (WORDS["desktop.view.smaller"], "-"),
        (WORDS["desktop.view.actual"], "0"),
    ]
    scripts = [args[0] for name, args, _ in window.calls if name == "script"]
    assert any("thimbleby:text-size" in s and "'bigger'" in s for s in scripts)
    assert any("thimbleby:text-size" in s and "'actual'" in s for s in scripts)


def test_the_page_can_zoom_the_window_only_to_a_text_size_step():
    shell, window, _ = make()
    for factor in (1, 1.5, 2.0):
        assert shell.api.zoom(factor) is True
    for wrong in (3, 0, -1, 1.25, float("nan"), True, "2", None):
        assert shell.api.zoom(wrong) is False
    assert [args[0] for name, args, _ in window.calls if name == "zoom"] == [1.0, 1.5, 2.0]
    shell.text_size("bigger; alert(1)")  # a step the menu never sends is never written into the page
    assert not any(name == "script" for name, _, _ in window.calls)


# ---- the Mac window --------------------------------------------------------------------------------------------------


def mac_window(address, monkeypatch, **options):
    """The library's Mac module as its bridge reads it: one function that runs what a page asked for and then answers
    with a script. `answered` is what it was still given."""
    answered = []

    class Cocoa:
        @staticmethod
        def js_bridge_call(window, name, params, value_id):
            answered.append(name)

    class Now:
        """A thread that does its work at once."""

        def __init__(self, target, **_):
            self.start = target

    monkeypatch.setattr("engine.appwindow_backends.threading.Thread", Now)
    shell, window, _ = make(**options)
    do_without_answer(Cocoa, shell.api, lambda: address)
    return (lambda name, params: Cocoa.js_bridge_call(None, name, params, "1")), shell, window, answered


def test_the_mac_window_does_what_the_apps_page_asks_and_sends_no_answer_the_page_would_refuse(monkeypatch):
    """The answer is a script the app's own content policy refuses, which left an error in the log at every start."""
    opened = []
    say, shell, window, answered = mac_window(APP, monkeypatch, external=opened.append)
    shell.open_kept = lambda file: opened.append(file) or "opened"
    say("page_drawn", [])
    say("page_drawn", None)
    say("zoom", [1.5])
    say("open_external", ["http://192.0.2.1/page"])
    say("open_file", ["file-1"])
    assert shell.page_drawn and ("zoom", (1.5,)) in [(name, args) for name, args, _ in window.calls]
    assert opened == ["http://192.0.2.1/page", "file-1"]
    assert answered == []


def test_the_mac_windows_starting_page_still_gets_its_answers(monkeypatch):
    say, shell, _, answered = mac_window("", monkeypatch)
    say("choose", ["fresh"])
    say("retry", [])
    assert answered == ["choose", "retry"] and not shell.page_drawn
