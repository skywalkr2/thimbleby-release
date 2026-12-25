"""The installed app opened as a person opens it: a start that fails, a second open at every awkward moment, a quit
asked from outside, and a system that ends the app or can't draw its window."""

import errno
import os
import socket
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from engine import appwindow_backends, brandmark, desktop, launcher, startpage
from engine.handover import Refused
from engine.legacy_names import DB_NAME, HELD_FILES, PRIVATE_DIR, private_dir
from engine.shipped import product
from engine.storage import Store
from engine.storage import lease as leases
from engine.workspace import init_workspace, resolve
from tests.platforms import set_home
from tests.test_appwindow import WORDS, FakeWindow, make
from tests.test_desktop import Shell, env_for


@pytest.fixture
def place(tmp_path, monkeypatch):
    """The environment, the home folder and the workspace folder of an app never opened before, on a free port."""
    home = tmp_path / "home"
    set_home(monkeypatch, str(home))
    with socket.socket() as pick:
        pick.bind(("127.0.0.1", 0))
        port = pick.getsockname()[1]
    env = env_for(tmp_path, THIMBLEBY__SERVER__PORT=str(port))
    return env, home, desktop.places(env, home)[0]


def title(kind):
    return startpage.message(WORDS, kind)[0]


class Recording(FakeWindow):
    """A window that keeps its pages and tells the test when it shows the app or a message."""

    def __init__(self, on_message, on_app=lambda count: None):
        super().__init__()
        self.pages, self.scripts, self.apps = [], [], 0
        self.on_message, self.on_app = on_message, on_app

    def _tell(self, call, *args):
        threading.Thread(target=call, args=args).start()

    def script(self, code):
        self.scripts.append(code)
        if code.startswith("problem("):
            self._tell(self.on_message)

    def load_html(self, html):
        self.pages.append(html)
        if "<script>problem(" in html:
            self._tell(self.on_message)

    def load_url(self, url):
        self.apps += 1
        self._tell(self.on_app, self.apps)


def opened(place, window, factory, **options):
    """Run the app's start in the real shell on this window, with `factory` making the app. Returns the exit code."""
    env, _, root = place
    shell, _, tray = make()
    shell.window = window
    shell.main = type(shell.main)(window.post)

    def launch(_build, port, folder, **given):
        launcher.launch(factory, port, folder, **{**given, **options, "startup_timeout": 5})

    return (
        shell,
        tray,
        lambda: shell.run(lambda: desktop.run(root, root.parent / "logs", shell, environ=env, launch=launch)),
    )


def page_app():
    return Starlette(routes=[Route("/api/health", lambda request: PlainTextResponse("ok"))])


# ---- a start that fails says why (S-1820) ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "kind", "named"),
    [
        (Refused("open elsewhere"), "elsewhere", "Refused"),
        (OSError(errno.ENOSPC, "No space left on device"), "disk_full", "No space left"),
    ],
)
def test_what_stopped_the_app_on_the_servers_thread_picks_the_message_and_is_in_the_details(place, error, kind, named):
    def fails():
        raise error

    window = Recording(lambda: shell.quit())
    shell, _, go = opened(place, window, fails)
    assert go() == 1
    assert any(title(kind) in code for code in window.scripts)
    assert named in shell.details and "SystemExit" not in shell.details


# ---- a restart that fails can be tried again (S-1823) ----------------------------------------------------------------


def test_a_failed_restart_says_so_on_a_page_that_can_and_try_again_starts_the_app_again(place):
    built = []

    def factory():
        built.append(True)
        if len(built) == 2:
            raise OSError(errno.ENOSPC, "No space left on device")
        return page_app()

    window = Recording(
        lambda: shell.retry_event.set(),
        lambda count: tray.act("restart") if count == 1 else shell.quit(),
    )
    shell, tray, go = opened(place, window, factory, restart_waiting=lambda: True)
    assert go() == 0
    # The app's page can't show the message, so the starting page is loaded with it; then the app opens a second time.
    said = [page for page in window.pages if "<script>problem(" in page]
    assert len(said) == 1 and title("disk_full") in said[0] and "Traceback" not in said[0]
    assert window.apps == 2 and len(built) == 3 and shell.state == "live"


def test_an_app_that_fails_as_it_starts_lets_the_workspace_go_so_try_again_can_open_it(place, monkeypatch):
    env, _, root = place
    from starlette.testclient import TestClient

    from engine.worker import Worker

    health = []

    def launch(build, port, folder, **options):
        with monkeypatch.context() as broken:
            broken.setattr(Worker, "start", lambda self: 1 / 0)
            with pytest.raises(ZeroDivisionError), TestClient(build()):
                pass
        with TestClient(build()) as client:
            health.append(client.get("/api/health").status_code)

    desktop.start(root, Shell(), launch=launch, environ=env)
    assert health == [200]


def test_a_message_in_the_page_can_not_end_the_pages_script():
    page = startpage.page(WORDS, problem=("a </script><b>", "text"))
    assert "</script><b>" not in page and "\\u003c/script>\\u003cb>" in page


# ---- a second open (S-1821) ------------------------------------------------------------------------------------------


class Entry(Shell):
    """The shell `main` makes, with no window: it runs the work here and says it was made."""

    made: list = []

    def __init__(self, words, **options):
        super().__init__(words)
        self.made.append(self)

    def run(self, work):
        return work()


@pytest.fixture
def shells(monkeypatch):
    monkeypatch.setattr(Entry, "made", [])
    return Entry.made


def no_window(*args, **options):
    raise AssertionError("a second open made a window")


def test_a_second_open_reads_the_token_the_first_made_while_it_waited(place):
    env, home, root = place
    ws = init_workspace(root, git=False)
    ws.install_token()
    first = launcher.InstanceLock(ws.private_dir)
    assert first.acquire()
    shown = []
    control = launcher.ControlServer(ws.install_token, lambda: shown.append(True))

    def starts():
        ws.new_install_token()  # as each start makes a new one
        first.publish(8123, "/api/health", control.start())

    later = threading.Timer(0.5, starts)
    later.start()
    try:
        assert desktop.main(env, home, argv=[], make_shell=no_window) == 0 and shown == [True]
    finally:
        later.join()
        control.stop()
        first.release()


@pytest.mark.parametrize("listening", [True, False])
def test_quit_then_open_at_once_waits_for_the_first_to_end_and_opens(place, shells, monkeypatch, listening):
    env, home, root = place
    ws = init_workspace(root, git=False)
    first = desktop.instance_for(root)
    assert first.take()
    if listening:
        ending = Shell()
        ending.quit_event.set()
        first.listen(ending)
    ran = []
    monkeypatch.setattr(launcher, "launch", lambda *a, **k: ran.append(launcher.is_running(ws.private_dir)))
    later = threading.Timer(0.5, first.close)
    later.start()
    assert desktop.main(env, home, argv=[], make_shell=Entry) == 0
    later.join()
    # It started, holding the folder itself, and said nothing was wrong.
    assert ran == [True] and shells[0].problems == [] and not launcher.is_running(ws.private_dir)


def test_a_double_click_twice_on_the_first_start_makes_one_workspace_and_one_window(place, shells, monkeypatch):
    env, home, root = place
    import engine.workspace as workspace

    made, codes = [], []
    real = workspace.init_workspace

    def slow(*args, **options):
        made.append(True)
        if len(made) == 1:
            codes.append(desktop.main(env, home, argv=[], make_shell=Entry))  # the second click, before one is made
        return real(*args, **options)

    monkeypatch.setattr(workspace, "init_workspace", slow)
    monkeypatch.setattr(launcher, "launch", lambda *a, **k: None)
    assert desktop.main(env, home, argv=[], make_shell=Entry) == 0
    assert codes == [0] and made == [True] and len(shells) == 1
    assert "forward" in shells[0].calls and shells[0].problems == [] and resolve(root).db_path.is_file()


def test_another_copy_that_never_answers_is_said_in_the_window_and_try_again_looks_again(place, shells, monkeypatch):
    env, home, root = place
    ws = init_workspace(root, git=False)
    first = launcher.InstanceLock(ws.private_dir)
    assert first.acquire()

    def silent(*args, **options):
        raise launcher.NotAnswering("did not show its window")

    def again(self, kind, details, facts=None):
        self.problems.append((kind, details))
        first.release()
        return True

    monkeypatch.setattr(launcher, "show_running", silent)
    monkeypatch.setattr(Entry, "problem", again)
    monkeypatch.setattr(launcher, "launch", lambda *a, **k: None)
    assert desktop.main(env, home, argv=[], make_shell=Entry) == 0
    assert [kind for kind, _ in shells[0].problems] == ["not_answering"]


def test_the_folder_stays_held_when_making_a_workspace_fails_or_leftovers_are_set_aside(tmp_path, monkeypatch):
    import engine.workspace as workspace
    from engine import startup_recovery

    root = tmp_path / "workspace"
    instance = desktop.instance_for(root)
    assert instance.take()
    instance.listen(Shell())
    try:
        monkeypatch.setattr(workspace, "seed_rules", lambda store: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            workspace.init_workspace(root, git=False)
        assert {p.name for p in root.iterdir()} == {PRIVATE_DIR}
        assert {p.name for p in private_dir(root).iterdir()} == HELD_FILES and launcher.is_running(private_dir(root))
        (root / DB_NAME).write_bytes(b"records")
        (private_dir(root) / "keys").mkdir()
        aside = startup_recovery.set_aside(root)
        assert (aside / DB_NAME).read_bytes() == b"records" and (aside / PRIVATE_DIR / "keys").is_dir()
        assert launcher.is_running(private_dir(root)) and not (root / DB_NAME).exists()
    finally:
        instance.close()


def test_leftovers_that_can_not_all_be_moved_are_put_back(tmp_path, monkeypatch):
    from engine import startup_recovery

    root = tmp_path / "workspace"
    root.mkdir()
    for name in ("a", "b"):
        (root / name).write_text(name, encoding="utf-8")
    real, moved, stuck = os.replace, [], []

    def replace(source, target):
        if len(moved) == 1 and not stuck:
            stuck.append(source)
        if source in stuck:  # in use for as long as the move tries
            raise PermissionError("in use")
        moved.append(source)
        return real(source, target)

    monkeypatch.setattr(os, "replace", replace)
    with pytest.raises(PermissionError):
        startup_recovery.set_aside(root)
    assert {p.name for p in root.iterdir()} == {"a", "b"}


# ---- a quit asked from outside (S-1824) ------------------------------------------------------------------------------


@pytest.mark.parametrize("finishes", [True, False])
def test_quit_ends_the_running_copy_and_says_whether_it_did(place, finishes):
    env, home, root = place
    ws = init_workspace(root, git=False)
    first = launcher.InstanceLock(ws.private_dir)
    assert first.acquire()
    asked = []
    control = launcher.ControlServer(
        ws.install_token, lambda: None, lambda: (asked.append(True), finishes and first.release())
    )
    first.publish(8123, "/api/health", control.start())
    try:
        env = {**env, "THIMBLEBY__UPDATES__TAKEOVER_WAIT_SECONDS": "5"}
        code = desktop.main(env, home, argv=["--quit"], make_shell=no_window)
        assert code == (0 if finishes else 1) and asked == [True]
    finally:
        control.stop()
        first.release()


def test_quit_with_nothing_running_opens_and_makes_nothing(place):
    env, home, root = place
    assert desktop.main(env, home, argv=["--quit"], make_shell=no_window) == 0 and not root.exists()


# ---- the system ends the app (S-1825) --------------------------------------------------------------------------------


def test_the_macs_quit_is_answered_later_and_yes_once_the_work_has_stopped():
    told = []
    asked = appwindow_backends.SystemQuit(lambda: told.append("quit"), lambda: told.append("yes"))
    assert asked.should_terminate() == asked.LATER and told == ["quit"]
    assert asked.work_stopped() and told == ["quit", "yes"]
    ended = appwindow_backends.SystemQuit(lambda: told.append("again"), lambda: told.append("again"))
    # The menu's own Quit: no system waits for an answer, and one that asks as the app ends is told yes at once.
    assert not ended.work_stopped() and ended.should_terminate() == ended.NOW and "again" not in told


@pytest.mark.parametrize(("reason", "closes"), [("WindowsShutDown", True), ("UserClosing", False)])
def test_windows_ending_the_session_is_never_refused_and_a_close_still_hides(reason, closes):
    asked = []
    handle = appwindow_backends.closing_handler(lambda: asked.append("hide") or False, lambda: asked.append("quit"))

    def on_closing(sender, args):  # as the window library calls it
        return handle()

    args = type("Args", (), {"CloseReason": reason})()
    assert on_closing(None, args) is closes and asked == ([] if closes else ["hide"])


def test_a_window_that_goes_before_the_work_has_stopped_stops_it_and_waits():
    shell, window, _ = make()
    stopped = []

    def work():
        window.done.set()  # the loop ends first, as it does when the session ends
        assert shell.quit_event.wait(5)
        stopped.append(True)
        return 0

    assert shell.run(work) == 0 and stopped == [True]


# ---- the window's engine and icon (S-1826, S-1822) -------------------------------------------------------------------


def test_a_computer_without_the_windows_engine_is_told_so_and_nothing_starts():
    shell, window, _ = make(system="Windows")
    told, worked = [], []
    window.engine_missing = lambda: True
    window.tell = lambda title, text: told.append((title, text))
    assert shell.run(lambda: worked.append(True) or 0) == 1
    ((title, text),) = told
    assert title == WORDS["desktop.problem.webview.title"] and worked == []
    assert product()["windows_engine_page"] in text and "{" not in text
    assert "{" not in startpage.engine_message(WORDS, {})[1]  # a build whose facts can't be read still says it


@pytest.mark.parametrize(
    ("system", "found", "missing"),
    [("Windows", "mshtml", True), ("Windows", "edgechromium", False), ("Darwin", "wkwebview", False)],
)
def test_only_the_engine_the_screens_run_in_will_do_on_windows(monkeypatch, system, found, missing):
    webview = pytest.importorskip("webview")
    monkeypatch.setattr(webview, "renderer", found)
    monkeypatch.setattr(appwindow_backends.platform, "system", lambda: system)
    assert appwindow_backends.WebviewWindow().engine_missing() is missing


def test_the_windows_icon_is_never_drawn_when_the_build_shipped_it_and_once_when_not(tmp_path, monkeypatch):
    drawn = []

    def draw(target, svg=None):
        drawn.append(target)
        target.write_bytes(b"icon")
        return target

    monkeypatch.setattr(brandmark, "write_ico", draw)
    shipped = tmp_path / "app" / "Thimbleby.ico"
    monkeypatch.setattr(brandmark, "SHIPPED_ICO", shipped)
    first, second = appwindow_backends.window_icon(tmp_path), appwindow_backends.window_icon(tmp_path)
    assert first == second == tmp_path / "Thimbleby.ico" and drawn == [first]
    shipped.parent.mkdir()
    shipped.write_bytes(b"icon")
    assert appwindow_backends.window_icon(tmp_path) == shipped and len(drawn) == 1


# ---- a hold another copy left behind (S-1565) ------------------------------------------------------------------------


class Kernel:
    """Windows' answers about a process: whether it opens, and what a wait for it finds."""

    def __init__(self, handle, wait=0):
        self.handle, self.wait, self.closed = handle, wait, []

    def OpenProcess(self, right, inherit, pid):  # noqa: N802
        return self.handle

    def WaitForSingleObject(self, process, milliseconds):  # noqa: N802
        return self.wait

    def CloseHandle(self, process):  # noqa: N802
        self.closed.append(process)


@pytest.mark.parametrize(
    ("kernel", "error", "running"),
    [
        (Kernel(None), 87, False),  # no such process
        (Kernel(None), 5, True),  # another account's
        (Kernel(None), 1, None),
        (Kernel(7, 0x102), 0, True),
        (Kernel(7, 0), 0, False),  # ended, and still held open by something
    ],
)
def test_windows_tells_a_process_that_ended_from_one_that_runs(kernel, error, running):
    assert leases._running_on_windows(42, kernel, lambda: error) is running
    assert kernel.closed == ([7] if kernel.handle else [])


def held_until(root, seconds, *, host=None):
    """A lease another copy left on the workspace, whose process can't be told, running out in this many seconds."""
    store = Store(resolve(root).db_path)
    now = datetime.now(UTC)
    info = leases.LeaseInfo(
        leases.INSTANCE,
        "copy",
        host or socket.gethostname(),
        now.isoformat(),
        (now + timedelta(seconds=seconds)).isoformat(),
    )
    with store.transaction() as tx:
        tx.sql(
            "INSERT OR REPLACE INTO leases(name, holder, host, heartbeat, expires) VALUES(?,?,?,?,?)",
            (info.name, info.holder, info.host, info.heartbeat, info.expires),
        )
    store.close()
    return info


class Waits(Shell):
    def __init__(self):
        super().__init__()
        self.waited = []

    def waiting(self, until):
        self.waited.append(until)


def starts(times, info):
    """A launch that finds the lease held this many times, then runs."""

    def launch(*args, **options):
        if times:
            times.pop()
            raise RuntimeError("The local server failed readiness") from leases.LeaseHeld(info)

    return launch


def test_a_hold_left_on_this_computer_is_waited_out_on_the_starting_page_and_the_app_opens(place, tmp_path):
    env, _, root = place
    init_workspace(root, git=False)
    info = held_until(root, 1.5)
    shell = Waits()
    assert desktop.run(root, tmp_path, shell, environ=env, launch=starts([1], info)) == 0
    assert shell.waited == [info.expires] and shell.problems == []
    assert datetime.now(UTC) >= datetime.fromisoformat(info.expires)


@pytest.mark.parametrize(("host", "kind", "waits"), [(None, "in_use", 1), ("elsewhere.example.com", "elsewhere", 0)])
def test_a_copy_that_still_runs_has_its_own_message(place, tmp_path, host, kind, waits):
    env, _, root = place
    init_workspace(root, git=False)
    info = held_until(root, 0.2, host=host)
    shell = Waits()
    assert desktop.run(root, tmp_path, shell, environ=env, launch=starts([1, 1], info)) == 1
    assert [k for k, _ in shell.problems] == [kind] and len(shell.waited) == waits


def test_a_hold_that_is_renewed_or_given_back_ends_the_wait_at_once(place):
    _, _, root = place
    init_workspace(root, git=False)
    earlier = held_until(root, 600)
    held_until(root, 600)  # renewed since
    leases.wait_out(earlier, resolve(root).db_path, threading.Event(), pause=0.01)


def test_quitting_while_it_waits_ends_the_app(place, tmp_path):
    env, _, root = place
    init_workspace(root, git=False)
    info = held_until(root, 600)
    shell = Waits()
    shell.waiting = lambda until: shell.quit_event.set()
    assert desktop.run(root, tmp_path, shell, environ=env, launch=starts([1], info)) == 0 and shell.problems == []


def test_the_starting_page_says_why_it_waits_and_until_when():
    shell, window, _ = make()
    until = datetime.now(UTC) + timedelta(seconds=30)
    shell.run(lambda: shell.waiting(until.isoformat()) or 0)
    said = [args[0] for name, args, _ in window.calls if name == "script" and args[0].startswith("resume(")]
    assert len(said) == 1 and f"{until.astimezone():%H:%M:%S}" in said[0]


# ---- what Setup and the runners' checks say (S-1822, S-1824, S-1825, S-1826) -----------------------------------------

BUILD = Path(__file__).resolve().parents[1] / "deploy" / "desktop" / "build_support"


@pytest.fixture
def checks(monkeypatch):
    monkeypatch.syspath_prepend(str(BUILD))


def test_setup_and_the_uninstaller_ask_the_running_app_to_quit_before_they_touch_its_files():
    setup = (BUILD / "windows.iss").read_text(encoding="utf-8")
    assert f"RunningMark = '{launcher.RUNNING_MARK}';" in setup
    asked = setup[setup.index("function AppHasQuit") : setup.index("procedure InitializeWizard")]
    # A copy that doesn't hold the mark is an earlier version, which would open when it is given a word it doesn't know.
    assert asked.index("if CheckForMutexes(RunningMark) then") < asked.index("'--quit'")
    assert "function PrepareToInstall" in asked and "CustomMessage('StillOpen')" in asked
    removing = setup[setup.index("procedure CurUninstallStepChanged") :]
    assert removing.index("usAppMutexCheck") < removing.index("AppHasQuit") < removing.index("Abort;")
    # With the directive Setup would stop at its first screen while the app is open, before it can ask it to quit.
    assert "\nAppMutex=" not in setup
    assert '"--quit"' in (BUILD / "launcher.py").read_text(encoding="utf-8")


def test_setup_stops_with_a_link_when_the_windows_engine_is_missing():
    setup = (BUILD / "windows.iss").read_text(encoding="utf-8")
    link = product()["windows_engine_page"]
    assert f"WebViewPage = '{link}';" in setup
    needs = next(line for line in setup.splitlines() if line.startswith("english.NeedsWebView="))
    assert link in needs and "function InitializeSetup: Boolean;" in setup
    # The two places the window library itself looks in for the same runtime.
    assert "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}" in setup
    assert "HKEY_LOCAL_MACHINE, 'SOFTWARE\\WOW6432Node\\'" in setup and "HKEY_CURRENT_USER, 'Software\\'" in setup


def test_the_build_ships_the_window_icon_it_draws():
    text = (BUILD / "freeze_common.py").read_text(encoding="utf-8")
    assert 'datas.append((str(icon), "engine/_shipped"))' in text
    assert brandmark.SHIPPED_ICO.parts[-3:] == ("engine", "_shipped", "Thimbleby.ico")


def test_the_log_out_check_passes_only_an_app_that_agrees_and_ends(checks):
    import session_check

    said = []

    def tell(answer):
        return lambda window, message, value, more: said.append((window, message)) or answer

    two = [(1, "Thimbleby"), (2, "")]
    ending = iter([[7], []])
    assert session_check.log_out_problem(two, tell(1), lambda: next(ending), lambda s: None) is None
    assert said == [(1, 0x11), (2, 0x11), (1, 0x16), (2, 0x16)]  # everyone is asked before anyone is told
    said.clear()
    assert "refused" in session_check.log_out_problem(two, tell(0), lambda: [], lambda s: None)
    assert (1, 0x16) not in said
    assert "still running" in session_check.log_out_problem(two, tell(1), lambda: [7], lambda s: None, 3)
    assert "no window" in session_check.log_out_problem([], tell(1), lambda: [], lambda s: None)


def test_the_release_runs_the_log_out_check_on_windows():
    import yaml

    # The workflow the public repository gets instead of this one is held to the same in `tests/private`.
    file = BUILD.parents[2] / ".github/workflows/release.yml"
    steps = yaml.safe_load(file.read_text(encoding="utf-8"))["jobs"]["desktop"]["steps"]
    (step,) = [s for s in steps if "--log-out" in s.get("run", "")]
    assert "runner.os == 'Windows'" in step["if"]


def test_the_install_over_a_running_app_must_leave_nothing_old_and_end_the_app_by_its_own_quit(checks, tmp_path):
    import fresh_install_check as check

    folder, marked = tmp_path / "app", tmp_path / "app" / "_internal" / "old.txt"
    marked.parent.mkdir(parents=True)
    (folder / "_internal" / "python.dll").write_text("x", encoding="utf-8")
    check.stale_files(folder, {"_internal/python.dll"}, marked)
    with pytest.raises(SystemExit, match="left files out"):
        check.stale_files(folder, {"_internal/other.dll"}, marked)
    marked.write_text("stale", encoding="utf-8")
    with pytest.raises(SystemExit, match="installed before"):
        check.stale_files(folder, set(), marked)


@pytest.mark.parametrize(("log", "passes"), [("quitting: the work is asked to stop\n", True), ("answering\n", False)])
def test_an_app_stopped_under_its_work_by_setup_fails_the_check(checks, tmp_path, monkeypatch, log, passes):
    import fresh_install_check as check

    monkeypatch.setattr(check, "running_pids", lambda system: [])
    (tmp_path / "desktop.log").write_text(
        f"Opened: one\nquitting: the work is asked to stop\nOpened: two\n{log}", encoding="utf-8"
    )
    lock = launcher.InstanceLock(tmp_path)
    if passes:
        return check.ended_by_quit("Windows", lock, tmp_path, "the install")
    with pytest.raises(SystemExit, match="without its own Quit"):
        check.ended_by_quit("Windows", lock, tmp_path, "the install")
