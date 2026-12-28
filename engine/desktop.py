"""The start of the installed app: opening it, with nothing typed, starts the person's own workspace in the app-data
place, in the app's own window, behind a menu-bar or tray item.

The workspace is in the app-data folder (`engine/app_dirs.py`), made the first time with no template, unless the
environment names another (`THIMBLEBY_WORKSPACE`). A second open while the app runs brings its window forward. A
failure to start shows in the starting window as one message with Try again, never as raw text.
Everything goes through the same pieces `thimbleby serve` uses (`engine.cli.make_app`); this module adds the window, the
item, the one-instance lock and the folder."""

from __future__ import annotations

import datetime
import os
import platform
import sys
import threading
import time
import traceback
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from engine import gc_policy
from engine.app_dirs import app_dirs
from engine.config import current as config_current
from engine.legacy_names import app_name, workspace_from_env

#: The folder inside the app's data folder that holds the workspace.
WORKSPACE_FOLDER = "workspace"
#: The file in the app's data folder that says the window has been closed before, and the person told what that does.
CLOSED_BEFORE = "window-closed-before"
#: The file in the app's logs folder that says why the app could not start.
LOG_FILE = "desktop.log"
#: The add-ons bundled in the installed app that its first workspace starts with turned on (a workspace made any other
#: way keeps the setting `server.new_workspace_addons`, empty by default).
INSTALLED_APP_ADDONS: tuple[str, ...] = ()


def places(
    env: Mapping[str, str] | None = None, home: Path | None = None, system: str | None = None
) -> tuple[Path, Path]:
    """The workspace folder and the logs folder: the workspace the environment names, else one inside the app's data
    folder; the logs folder is the system's place for them."""
    env = os.environ if env is None else env
    home = Path.home() if home is None else home
    system = system or platform.system() or "Linux"
    dirs = app_dirs(system, env, home, app_name(system, env, home))
    chosen = workspace_from_env(env)
    return (Path(chosen).expanduser() if chosen else Path(dirs.data) / WORKSPACE_FOLDER), Path(dirs.logs)


def closed_before(env: Mapping[str, str] | None = None, home: Path | None = None, system: str | None = None) -> Path:
    """The mark of `first_close`, in the app's data folder whichever workspace is open: it is about the app."""
    env = os.environ if env is None else env
    home = Path.home() if home is None else home
    system = system or platform.system() or "Linux"
    return Path(app_dirs(system, env, home, app_name(system, env, home)).data) / CLOSED_BEFORE


def first_close(mark: Path) -> bool:
    """Whether the window was never closed before on this computer, which the file kept here says from then on. When it
    can't be kept the answer is no: what is said once would otherwise be said at every start."""
    try:
        mark.parent.mkdir(parents=True, exist_ok=True)
        mark.open("x").close()
    except OSError:
        return False
    return True


def note_failure(logs: Path, told: str) -> None:
    """Write why the start failed where a person can find it: a windowed app has no terminal to say it in."""
    try:
        logs.mkdir(parents=True, exist_ok=True)
        with (logs / LOG_FILE).open("a", encoding="utf-8") as out:
            out.write(told + "\n")
    except OSError:
        pass


def _first_workspace(root: Path, shell: Any) -> bool:
    """Make the app's own workspace. When the command-line version left one on this computer, ask once whether to
    use it:
    "Use it" brings in a copy and leaves the original as it was, "Start fresh" leaves it alone. False when the person
    quit instead of answering (nothing is made)."""
    from engine import earlier_workspace
    from engine.legacy_names import db_file
    from engine.workspace import init_workspace

    found = earlier_workspace.find(Path.home(), root)
    if found is not None and hasattr(shell, "ask_earlier"):
        used = datetime.datetime.fromtimestamp(db_file(found.path).stat().st_mtime)
        answer = shell.ask_earlier(
            _shown_path(found.path), found.sides, found.todos, found.people, f"{used:%b} {used.day}"
        )
        if answer is None:
            return False
        if answer:
            earlier_workspace.bring_in(found.path, root)
            return True
    init_workspace(root, addons=INSTALLED_APP_ADDONS, git=False)
    return True


def _recover(root: Path, shell: Any) -> bool | None:
    """A folder with no settings that already holds files: refused when anything in it isn't the app's own; otherwise
    set aside whole (never deleted) so a fresh workspace can be made. When its database holds records the person
    chooses: "Use it" brings them into the fresh workspace (true: the workspace is made), "Start fresh" leaves them set
    aside (false: the caller makes one), and quitting changes nothing (none)."""
    from engine import launcher, startup_recovery
    from engine.workspace import WorkspaceError, init_workspace

    found = startup_recovery.leftovers(root)
    if found is None:
        raise WorkspaceError(f"{root} already holds other files, so a workspace can't be made there.")
    use = False
    if found.records and hasattr(shell, "ask_earlier"):
        from engine.legacy_names import db_file

        used = datetime.datetime.fromtimestamp(db_file(root).stat().st_mtime)
        answer = shell.ask_earlier(_shown_path(root), found.sides, found.todos, found.people, f"{used:%b} {used.day}")
        if answer is None:
            return None
        use = bool(answer)
    aside = startup_recovery.set_aside(root)
    launcher.note(f"start: a folder with no settings was set aside at {aside} (records: {found.records})")
    if not use:
        return False
    init_workspace(root, addons=INSTALLED_APP_ADDONS, git=False)
    startup_recovery.bring_records(aside, root)
    return True


def _shown_path(path: Path) -> str:
    """The folder as a person reads it: under their home folder it starts with ~."""
    try:
        return "~/" + path.relative_to(Path.home()).as_posix()
    except ValueError:
        return str(path)


def instance_for(root: Path) -> Any:
    """This copy's hold on the workspace folder, not taken yet."""
    from engine import build_info
    from engine.launcher import Instance
    from engine.legacy_names import private_dir
    from engine.workspace import Workspace

    return Instance(private_dir(root), lambda: Workspace(root).install_token(), build_info.current().identity())


def _swap_staged(ws: Any) -> None:
    """Swap in a restore the person staged, before the workspace is opened (the same call `thimbleby serve` makes);
    how it went is in the log, and Today tells the person."""
    from engine import launcher, restore_in_app

    swapped, told = restore_in_app.swap_before_open(ws)
    if swapped and told is not None:
        launcher.note(f"restore: {told.state}" + (f" ({told.reason})" if told.reason else ""))


def kept_opener(
    ws: Any,
    cfg: Any,
    live: Callable[[], Any],
    unmarked: Callable[[], Any] = lambda: None,
    edited: Callable[[], Any] = lambda: None,
) -> Callable[[str], str | None]:
    """The window's way to open a kept file by its id, read through the running app's own store (`live`). Opening
    another store here would load every add-on a second time beside the running ones. While the app is being replaced
    (no store, or one already closed) the file is refused, as an unknown id is. `unmarked` says, once, that a
    file from outside was opened without the system's mark for one; `edited` says that the copy opened is the person's
    own edited one."""
    from engine import kept_files
    from engine.storage import StoreError

    def open_kept(file_id: str) -> str | None:
        store = live()
        if store is None:
            return None
        try:
            return kept_files.open_kept(
                store,
                ws.private_dir,
                file_id,
                extensions=cfg.storage.files.open_extensions,
                types=cfg.storage.files.open_types,
                unmarked=unmarked,
                edited=edited,
            )
        except StoreError:
            return None

    return open_kept


def start(
    root: Path,
    shell: Any,
    *,
    launch: Callable[..., None] | None = None,
    environ: Mapping[str, str] | None = None,
    instance: Any = None,
) -> None:
    """Make the workspace when it isn't there, then run the app on it in the shell's window until the person quits.

    `instance` is this copy's hold on the folder (`instance_for`), taken before anything in the folder is touched and
    kept by the caller; one is made here when none is given. A second open of the app, while the first runs, only asks
    the first to bring its window forward."""
    if instance is None:
        instance = instance_for(root)
        try:
            return start(root, shell, launch=launch, environ=environ, instance=instance)
        finally:
            instance.close()
    from engine import cli, erase, launcher, update_flow
    from engine.handover import open_or_hold
    from engine.legacy_names import holds_work
    from engine.local_guards import local_address_problem
    from engine.sides import word
    from engine.workspace import Workspace, WorkspaceError, resolve

    folder = instance.lock.path.parent
    while not instance.take():
        if launcher.show_running(folder, launcher.asking_token(folder)):
            return
    instance.listen(shell)
    shell.show_starting()
    # First of all, and before the folder is judged by its settings: a restore the computer stopped in the middle of may
    # have them still to put in place.
    _swap_staged(Workspace(root))
    if not (root / "config").is_dir():
        if holds_work(root):
            recovered = _recover(root, shell)
            if recovered is None:
                return
            if not recovered and not _first_workspace(root, shell):
                return
        elif not _first_workspace(root, shell):
            return
    ws = resolve(root)
    env = dict(environ) if environ is not None else None
    cfg = ws.config(env=env)
    if cfg.server.mode == "hosted":
        raise WorkspaceError("The installed app runs on this computer only; set server.mode to local.")
    if problem := local_address_problem(cfg.server):
        raise WorkspaceError(problem)
    # The port the app serves on: the configured one, or the next free one when another program holds it. Everything
    # that reads the settings later (links, the host check, sign-in) sees the port chosen.
    port = launcher.choose_port(cfg.server.port, cfg.server.port_tries)
    if port != cfg.server.port:
        launcher.note(word(cfg, "desktop.port_moved").format(taken=cfg.server.port, port=port))
        if env is None:
            os.environ["THIMBLEBY__SERVER__PORT"] = str(port)
        else:
            env["THIMBLEBY__SERVER__PORT"] = str(port)
        cfg = ws.config(env=env)
    cli.remember_workspace(ws.root)
    shell.words = {**shell.words, **{k: word(cfg, k) for k in shell.words if k.startswith("desktop.")}}
    # What the last update left: a failed one shows its screen (and puts the copy of the work back when it was needed);
    # trying again starts the update here, before the workspace is opened.
    if not update_flow.settle(ws, cfg, shell, environ=env):
        return
    prefix = "" if cfg.server.base_path == "/" else cfg.server.base_path
    waiting = threading.Event()  # set when the app asked to restart, so the menu's Restart is on
    asked = threading.Event()
    finished = threading.Event()  # set when the workspace was deleted, so there is nothing left to run
    gone: list[str] = []  # what that deletion was to delete

    def ask_restart() -> None:
        waiting.set()
        asked.set()

    def erased(paths: list[str]) -> None:
        gone.extend(paths)
        finished.set()

    lock = launcher.InstanceLock(ws.private_dir).path
    running: list[Any] = []  # the app that is running now
    handed_over = threading.Event()  # set when an update waits for this copy to end

    def stopped() -> None:
        """Once nothing runs any more: after a deletion, what it couldn't take while it was open, or a last answer
        wrote back; before an update takes over, the copy of the work it can go back to."""
        if gone and (left := erase.sweep(ws.root, gone, lock)):
            launcher.note("the deleted workspace: these stayed: " + ", ".join(left))
        if handed_over.is_set():
            update_flow.last_copy(ws)

    updating_now = threading.Lock()

    def ask_update(version: str) -> None:
        """The person chose Update and restart: run the update's steps in the window on their own thread. When the
        hand-over has started the app ends; when it didn't finish, or the person chose to go on, the app comes back."""

        def work() -> None:
            if not updating_now.acquire(blocking=False):
                return
            try:
                worker = getattr(getattr(running[0], "state", None), "worker", None) if running else None
                if update_flow.install(ws, ws.config(env=env), shell, version, environ=env, work=worker):
                    handed_over.set()
                    shell.quit()
                elif not shell.quit_event.is_set():
                    shell.show_app(f"http://127.0.0.1:{port}{prefix}/?token={ws.install_token()}")
            finally:
                updating_now.release()

        threading.Thread(target=work, name="update", daemon=True).start()

    def look_at_update() -> None:
        """The item's dot and its Update line follow what the last look at the release feed kept, looked at every half
        minute (a read of one small file)."""
        from engine import update_offer

        if time.monotonic() < next_look[0]:
            return
        next_look[0] = time.monotonic() + 30
        found = update_offer.shown(ws, ws.config(env=env))
        shell.set_update(found.version if found is not None else None)

    next_look = [0.0]
    shell.on("install", lambda: shell.update_offered and ask_update(shell.update_offered))

    def build() -> Any:
        """A new app on the workspace, each time the server starts, with a new sign-in token for it."""
        # A restore the person staged goes in before the workspace is opened, at each start and restart.
        _swap_staged(ws)
        fresh = ws.config(env=env)
        opened = open_or_hold(ws, fresh)
        token = ws.new_install_token()
        app, _ = cli.make_app(ws, fresh, token, opened, on_restart=ask_restart, on_erased=erased, on_update=ask_update)
        running[:] = [app]
        unmarked = getattr(shell, "say_unmarked", lambda: None)
        edited = getattr(shell, "say_edited", lambda: None)
        shell.open_kept = kept_opener(ws, fresh, lambda: getattr(app.state, "store", None), unmarked, edited)
        shell.tell = app.state.events.say
        config_current.warm(ws.config_dir)
        gc_policy.settle()
        return app

    shell.step(1)
    (launch or launcher.launch)(
        build,
        port,
        ws.private_dir,
        shell=shell,
        open_path=lambda: f"{prefix}/?token={ws.install_token()}",
        readiness_path=f"{prefix}/api/health",
        restart_waiting=waiting.is_set,
        restarted=waiting.clear,
        restart_requested=asked,
        quit_requested=finished,
        token=ws.install_token,
        ready=lambda: update_flow.started(ws),
        poll=look_at_update,
        stopped=stopped,
        instance=instance,
    )
    if gone:
        instance.close()
        erase.sweep_held(ws.root, lock)


def run(
    root: Path,
    logs: Path,
    shell: Any,
    *,
    environ: Mapping[str, str] | None = None,
    launch: Callable[..., None] | None = None,
    instance: Any = None,
) -> int:
    """Start the app, and while it can't start, show why in the window and start again each time the person says to.

    A workspace still held by a copy on this computer that stopped without closing is free once that hold runs out, so
    that is waited for, once, before anything is said."""
    from engine.legacy_names import db_file
    from engine.startpage import causes
    from engine.storage.lease import LeaseHeld, wait_out

    waited = False
    while True:
        try:
            start(root, shell, environ=environ, launch=launch, instance=instance)
            return 0
        except BaseException as err:
            if isinstance(err, SystemExit | KeyboardInterrupt):
                raise
            held = next((e for e in causes(err) if isinstance(e, LeaseHeld)), None)
            if held is not None and held.here and not waited:
                waited = True
                shell.waiting(held.info.expires)
                wait_out(held.info, db_file(root), shell.quit_event)
                if shell.quit_event.is_set():
                    return 0
                continue
            waited = False
            if not say_problem(err, logs, shell):
                return 1


def say_problem(err: BaseException, logs: Path, shell: Any) -> bool:
    """Show in the window why the app couldn't start, and keep it in the log; true when the person chose Try again."""
    from engine.config.loader import ConfigError
    from engine.launcher import PortsTaken
    from engine.run_record import start_facts
    from engine.startpage import causes, classify
    from engine.workspace import HalfRestored

    told = "".join(traceback.format_exception(err))
    note_failure(logs, told)
    kind, facts = classify(err), {}
    for item in causes(err):
        if kind == "ports" and isinstance(item, PortsTaken):
            facts = {"first": item.first, "last": item.last}
        elif kind == "config" and isinstance(item, ConfigError) and item.unknown:
            facts = {"keys": ", ".join(item.unknown)}
        elif kind == "half_restored" and isinstance(item, HalfRestored):
            facts = {"folder": str(item.folder)}
    # Copy details starts with which build and computer this is, then why it couldn't start.
    return shell.problem(kind, start_facts() + "\n\n" + told, facts)


#: What a second open found: no other copy ("none", this one goes on), the running copy shown ("shown"), or an older
#: copy that was asked to finish and didn't ("stuck", the person is told how to quit it).
NONE, SHOWN, STUCK = "none", "shown", "stuck"


def _quit_wait(root: Path, environ: Mapping[str, str] | None) -> float:
    """How long a running copy gets to finish once it is asked to; the default when the settings can't be read."""
    from engine.config.schema import UpdatesFile
    from engine.workspace import Workspace

    try:
        return Workspace(root).config(env=dict(environ) if environ is not None else None).updates.takeover_wait_seconds
    except Exception:
        return UpdatesFile().takeover_wait_seconds


def already_running(root: Path, environ: Mapping[str, str] | None, instance: Any) -> str:
    """Take the workspace folder for this copy (`instance`), before it makes any window of its own (a window, even
    hidden, would keep this copy running) or touches anything in the folder. When another copy has it:

    - a copy that is quitting lets go of it in a moment, and this one goes on (`NONE`);
    - a copy that is newer than the running one asks it to finish, and goes on to serve once it has (`NONE`), or is
      `STUCK` when the older one doesn't finish in `updates.takeover_wait_seconds`;
    - the same or an older copy asks the running one to bring its window forward (`SHOWN`)."""
    from engine import build_info, launcher

    lock = instance.lock
    folder = lock.path.parent
    token = launcher.asking_token(folder)
    while not instance.take():
        running = build_info.from_published(lock.identity())
        if lock.control_port() is not None and build_info.is_newer(build_info.current(), running):
            launcher.note(f"another copy holds {folder} and is older ({running}); asking it to finish")
            if not launcher.stop_running(folder, token, wait=_quit_wait(root, environ)):
                return STUCK
            continue
        launcher.note(f"another copy holds {folder}")
        if launcher.show_running(folder, token):
            return SHOWN
    launcher.note(f"took the lock at {lock.path}; starting")
    return NONE


def quit_running(root: Path, environ: Mapping[str, str] | None) -> int:
    """`--quit`: ask the copy that runs on the workspace to quit as its menu's Quit does, and wait for its work to end.
    0 when none runs any more, 1 when it couldn't be asked or didn't finish in time."""
    from engine import launcher
    from engine.legacy_names import private_dir

    folder = private_dir(root)
    if not root.exists():
        return 0
    return 0 if launcher.stop_running(folder, launcher.asking_token(folder), wait=_quit_wait(root, environ)) else 1


def main(
    environ: Mapping[str, str] | None = None,
    home: Path | None = None,
    argv: list[str] | None = None,
    make_shell: Callable[..., Any] | None = None,
) -> int:
    """The frozen app's entry with no arguments (or with `--at-login`). Returns the exit code; a failure is shown in the
    window and written to the logs folder. `--find-program NAME` prints where that program was found and exits before
    any workspace starts; `--quit` ends the copy that is running (`quit_running`) and opens nothing."""
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["--find-program"]:
        from engine.ai.adapters.cli_agent import resolve_program

        if len(args) != 2:
            return 2
        found = resolve_program(args[1], environ if environ is not None else os.environ)
        if not found:
            return 1
        print(found)
        return 0
    from engine import __version__, login_item
    from engine.appwindow_backends import make_shell as real_shell
    from engine.sides import words_sheet

    root, logs = places(environ, home)
    from engine import launcher

    launcher.NOTE_FILE = logs / LOG_FILE
    if args == ["--quit"]:
        return quit_running(root, environ)
    launcher.hold_running_mark()
    from engine import run_record

    # The installed app has no terminal: what goes to the error stream is kept in the desktop log, an error nothing
    # caught is written with its traceback, and every start says which build and computer it is.
    if run_record.stderr_to(logs / LOG_FILE):
        launcher.NOTE_TO_STDERR = False
    run_record.install_hooks(logs if getattr(sys, "frozen", False) else None)
    launcher.note("Opened: " + run_record.start_facts())
    instance = instance_for(root)

    def look() -> str | Exception:
        """What another copy means for this one; an error when that couldn't be settled, for the window to say."""
        try:
            return already_running(root, environ, instance)
        except Exception as err:
            return err

    found = look()
    if found == SHOWN:
        return 0
    system = platform.system()
    words = {k: str(v) for k, v in words_sheet().items() if k.startswith("desktop.")}
    quiet = login_item.AT_LOGIN_FLAG in args
    shell = (make_shell or real_shell)(
        words,
        version=__version__,
        storage=logs.parent / "webview",
        login_on=lambda: login_item.is_enabled(system),
        first_close=lambda: first_close(closed_before(environ, home)),
        quiet=quiet,
    )

    def toggle_login() -> None:
        login_item.toggle(system)
        shell.set_state(shell.state)  # the item shows the new choice

    def check_for_update() -> None:
        """The menu's Check for a new version: look at the release feed now and bring the window forward, where the
        page says how the look ended: the version found (offered on Today), the newest already, or why it failed."""
        from engine import update_offer
        from engine.workspace import resolve as workspace

        looked = False
        try:
            ws = workspace(root)
            update_offer.check_now(ws, ws.config(env=dict(environ) if environ is not None else None))
            looked = True
        except Exception as err:
            launcher.note(f"the look for a new version couldn't be made ({type(err).__name__})")
        shell.say_update_look(looked)

    shell.on("login", toggle_login)
    shell.on("update", check_for_update)

    def go() -> int:
        # A copy that wouldn't finish or didn't answer: say what to do, and look again each time the person says to.
        now = found
        while now != NONE:
            if now == SHOWN:
                return 0
            again = shell.problem("older_running", "") if isinstance(now, str) else say_problem(now, logs, shell)
            if not again:
                return 1
            now = look()
        return run(root, logs, shell, environ=environ, instance=instance)

    from engine.legacy_names import private_dir
    from engine.system_end import SystemEnd

    def end() -> None:
        """The system asked for the end (a log-out, a shut-down): the same path as the menu's Quit."""
        launcher.note("the system asked the app to end")
        run_record.mark_ending(private_dir(root))
        shell.quit()

    system_end = SystemEnd(end, native_loop=True)

    def work() -> int:
        # The system may end the process as soon as it hears that the work is done, so nothing is left for after it.
        try:
            return go()
        finally:
            instance.close()
            system_end.finished()

    try:
        return shell.run(work)
    finally:
        instance.close()  # already let go, unless the window never got as far as the work
        system_end.close()
