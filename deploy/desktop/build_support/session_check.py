"""Open the frozen app the way a person does, in the runner's desktop session, and check that it stays up.

It opens the app (`open` on the Mac, `Start-Process` on Windows), waits for the app to answer, checks that it is still
running a minute later, asks the app (over the control listener's `GET /state`, with the install token) for the
window's address and whether the page has drawn, fails if it has not drawn within 30 seconds, takes a picture once it
has, takes a picture of the screen with the window showing (and, on the Mac, with the menu-bar
item's menu open, when the session lets the script click it), then, on the Mac, closes the window and checks that the
app is still running, and sends it the system's Quit (command-Q through System Events, else the Quit the Dock sends) and
checks that the process is gone within its timeout and that the workspace is unlocked. On Windows it quits the app
through the menu's own path (the loopback "quit" the app offers with its install token) and checks that it exits.
On the Mac the app runs under Apple's main-thread checker, set to stop the app on any report;
a crash report written during the run fails the check.

On both systems the window's state names the engine that draws it; on Windows any but WebView2 fails the check.

More runs, each on a home of its own:
  --log-out (Windows): each window of the app is told that the session is ending, as Windows tells it at a log-out. None
    may refuse, and the app must stop as Quit stops it and exit (S-1825). The Mac's own is done by hand: it ends the
    session the check runs in.
  --stop-and-reopen (Windows): once the window has drawn, a marker row goes in the workspace's database, the app's
    process is stopped by its id with no warning, as a crash or a power cut ends it; the workspace's lock must be free,
    and the app started again must answer, draw itself, and still have the marker; then it is quit by the menu's path.
  --copy (the Mac): the workspace holds one person with a to-do to tell them about; the check presses Follow-ups
    and Copy message in the real window, through the system's accessibility, and the clipboard, read with `pbpaste`,
    must hold the message the app shows (S-1423).

Usage: python session_check.py [--stop-and-reopen | --log-out | --copy] <the app: Thimbleby.app or Thimbleby.exe>
<folder for the pictures> [port]"""

from __future__ import annotations

import os
import platform
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path

from engine.desktop import places
from engine.launcher import InstanceLock, ask_state, ask_to_show, wait_ready
from engine.legacy_names import private_dir

STAY_UP_SECONDS = 60
DRAW_SECONDS = 30
APP_ADDRESS = "http://127.0.0.1:"
PROCESS_NAME = "Thimbleby"


def pause(seconds: float) -> None:
    threading.Event().wait(seconds)


def running_pids(system: str) -> list[int]:
    """The ids of the running app's processes (looked up, never signalled)."""
    if system == "Windows":
        out = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH", "/FI", f"IMAGENAME eq {PROCESS_NAME}.exe"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout
        return [int(line.split('","')[1]) for line in out.splitlines() if line.startswith('"') and '","' in line]
    out = subprocess.run(["ps", "-axo", "pid=,comm="], capture_output=True, text=True, check=False).stdout
    pids = []
    for line in out.splitlines():
        pid, _, command = line.strip().partition(" ")
        if command.strip().endswith(f"/MacOS/{PROCESS_NAME}"):
            pids.append(int(pid))
    return pids


def page_drawn(state: dict | None) -> bool:
    """Whether the app's window shows the app itself (an address on this computer) with something drawn on it."""
    return bool(state) and str(state.get("address", "")).startswith(APP_ADDRESS) and state.get("drawn") is True


def wait_drawn(
    ask: Callable[[], dict | None],
    seconds: float = DRAW_SECONDS,
    clock: Callable[[], float] = time.monotonic,
    wait: Callable[[float], None] = pause,
) -> dict | None:
    """Ask for the window's state until the page has drawn or the time is up; returns the last answer either way."""
    deadline = clock() + seconds
    state = ask()
    while not page_drawn(state) and clock() < deadline:
        wait(1)
        state = ask()
    return state


def capture(system: str, target: Path) -> None:
    if system == "Darwin":
        subprocess.run(["screencapture", "-x", str(target)], check=True)
        return
    script = (
        "Add-Type -AssemblyName System.Windows.Forms, System.Drawing; "
        "$b = [System.Windows.Forms.SystemInformation]::VirtualScreen; "
        "$bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height; "
        "$g = [System.Drawing.Graphics]::FromImage($bmp); "
        "$g.CopyFromScreen($b.Left, $b.Top, 0, 0, $bmp.Size); "
        f"$bmp.Save('{target}', [System.Drawing.Imaging.ImageFormat]::Png)"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", script], check=True)


def open_menu_on_mac(pictures: Path) -> bool:
    """Click the menu-bar item through the system's scripting and take a picture with the menu open; false when the
    session does not let the script do it (the window picture is still kept)."""
    click = 'tell application "System Events" to tell process "Thimbleby" to click menu bar item 1 of menu bar 2'
    if subprocess.run(["osascript", "-e", click], capture_output=True, check=False).returncode != 0:
        return False
    pause(1.5)
    capture("Darwin", pictures / "menu-open.png")
    subprocess.run(["osascript", "-e", 'tell application "System Events" to key code 53'], check=False)
    return True


CLOSE_WINDOW = 'tell application "System Events" to tell process "Thimbleby" to click button 1 of window 1'
#: The Quit the Dock and the application menu send, addressed to the app itself. A keystroke through System Events goes
#: to whichever app is in front, and an app whose window is closed lives in the menu bar and is never in front.
QUIT_EVENT = 'tell application "Thimbleby" to quit'
QUIT_SECONDS = 30


def close_keeps_running(
    run: Callable[[list[str]], int], pids: Callable[[], list[int]], wait: Callable[[float], None]
) -> bool:
    """Close the window as the red button does; true when the script could and the app is still running after it."""
    if run(["osascript", "-e", CLOSE_WINDOW]) != 0:
        raise SystemExit("The session did not let the script close the window, so the close was not checked.")
    wait(3)
    return bool(pids())


def system_quit_ends_app(
    run: Callable[[list[str]], int],
    pids: Callable[[], list[int]],
    unlocked: Callable[[], bool],
    wait: Callable[[float], None],
    seconds: int = QUIT_SECONDS,
) -> str | None:
    """Send the system's Quit; None when the process is gone and the workspace unlocked in time, else why not."""
    # The app answers "later" and then yes once its work has stopped. A refusal, which the script reports as a cancel,
    # is what would stop a log-out.
    if run(["osascript", "-e", QUIT_EVENT]) != 0:
        return "The app refused the system's Quit, as it would refuse a log-out."
    for _ in range(seconds):
        if not pids():
            return None if unlocked() else "The app exited but left the workspace locked."
        wait(1)
    return f"The app was still running {seconds} seconds after the system's Quit."


#: What Windows tells each window as a session ends: the question, then the end; and that it is a log-out.
WINDOWS_MAY_END, WINDOWS_ENDS, WINDOWS_LOG_OUT = 0x0011, 0x0016, 0x80000000
WINDOWS_CLOSE = 0x0010


def windows_of(pids: list[int]) -> list[tuple[int, str]]:
    """The top-level windows of these processes, hidden ones too, each with its title."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32")  # type: ignore[attr-defined]
    found: list[tuple[int, str]] = []

    def look(window: int, _more: int) -> bool:
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(window), ctypes.byref(owner))
        if owner.value in pids:
            title = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(wintypes.HWND(window), title, 256)
            found.append((window, title.value))
        return True

    kind = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)  # type: ignore[attr-defined]
    user32.EnumWindows(kind(look), 0)
    return found


def tell_window(window: int, message: int, value: int, more: int, seconds: int = 20) -> int | None:
    """Send a window a message and wait for its answer; None when it gave none in time or was gone."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32")  # type: ignore[attr-defined]
    send = user32.SendMessageTimeoutW
    send.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, ctypes.c_ssize_t, wintypes.UINT, wintypes.UINT]
    send.argtypes = [*send.argtypes, ctypes.POINTER(ctypes.c_size_t)]
    answer = ctypes.c_size_t()
    return answer.value if send(window, message, value, more, 0, seconds * 1000, ctypes.byref(answer)) else None


def close_window_windows() -> None:
    """Close the app's window as its X does."""
    shown = [w for w, title in windows_of(running_pids("Windows")) if title == PROCESS_NAME]
    if not shown:
        raise SystemExit("The app's window was not found, so it was not closed.")
    for window in shown:
        tell_window(window, WINDOWS_CLOSE, 0, 0)


def log_out_problem(
    windows: list[tuple[int, str]],
    tell: Callable[[int, int, int, int], int | None],
    pids: Callable[[], list[int]],
    wait: Callable[[float], None],
    seconds: int = QUIT_SECONDS,
) -> str | None:
    """Ask every window whether the session may end, then tell each that it does; None when none refused and the app has
    exited in time, else why not."""
    if not windows:
        return "The app had no window to tell that the session is ending."
    refused = [
        title or str(window) for window, title in windows if tell(window, WINDOWS_MAY_END, 0, WINDOWS_LOG_OUT) == 0
    ]
    if refused:
        return f"The app refused the end of the session: {refused}"
    for window, _ in windows:
        tell(window, WINDOWS_ENDS, 1, WINDOWS_LOG_OUT)
    for _ in range(seconds):
        if not pids():
            return None
        wait(1)
    return f"The app was still running {seconds} seconds after the session ended."


def log_out(app: str, pictures: Path, port: int = 8801) -> None:
    """Tell the running app that the Windows session is ending; see the module's notes."""
    from fresh_install_check import start_app

    system = platform.system()
    if system != "Windows":
        raise SystemExit("The log-out run speaks to Windows' own windows; on a Mac it is done by hand.")
    home, env = _home("thimbleby-log-out-", port)
    workspace, logs = places({**os.environ, **env}, home, system)
    start_app(system, Path(app), env)
    try:
        token, control = answering(workspace, logs, port)
        if not page_drawn(wait_drawn(lambda: ask_state(control, token))):
            raise SystemExit("The window had not drawn the app before the log-out.")
        capture(system, pictures / "before-log-out.png")
        problem = log_out_problem(windows_of(running_pids(system)), tell_window, lambda: running_pids(system), pause)
        log = (logs / "desktop.log").read_text(encoding="utf-8", errors="replace")
        if problem is None and not lock_is_free(private_dir(workspace)):
            problem = "The app exited but left the workspace locked."
        if problem is None and "the server stopped" not in log:
            problem = "The app exited before its work had stopped."
        if problem:
            raise SystemExit(f"{problem}\nThe app's log, last lines:\n{log[-6000:]}")
        print("told that the session is ending: no window refused, the work stopped and the app exited")
    finally:
        for pid in running_pids(system):
            stop_now(pid)
        shutil.rmtree(home, ignore_errors=True)


def marker(workspace: Path, write: bool = False) -> str | None:
    """A row the check puts in the workspace's database, standing for the person's work; read it back after."""
    from engine.legacy_names import db_file

    conn = sqlite3.connect(db_file(workspace), timeout=60)
    try:
        if write:
            conn.execute("CREATE TABLE IF NOT EXISTS check_marker(v TEXT)")
            conn.execute("INSERT INTO check_marker VALUES('kept')")
            conn.commit()
            return "kept"
        row = conn.execute("SELECT v FROM check_marker").fetchone()
        return row[0] if row else None
    except sqlite3.Error:
        return None
    finally:
        conn.close()


def stop_now(pid: int) -> None:
    """End one of the app's processes at once, with no warning it could answer: on Windows this is the system's
    terminate, as a crash or Task Manager's End task does."""
    try:
        os.kill(pid, signal.SIGTERM if sys.platform == "win32" else signal.SIGKILL)
    except OSError as err:
        print(f"process {pid} could not be stopped: {err}")


def lock_is_free(folder: Path) -> bool:
    """Whether nothing holds the workspace's lock: it is taken and let go again at once."""
    probe = InstanceLock(folder)
    if not probe.acquire():
        return False
    if probe.file is not None:
        probe.file.close()
    return True


def reopen_verdict(gone: bool, free: bool, answered: bool, drawn: bool, kept: str | None) -> str | None:
    """None when an app stopped with no warning came back whole: its process gone, the workspace's lock let go, the
    app started again answering and drawn, the marker still there. Else the first thing wrong, in one line."""
    if not gone:
        return "The app's process was still there after it was stopped by its id."
    if not free:
        return "The workspace stayed locked after the app's process was stopped."
    if not answered:
        return "The app started again after being stopped did not answer."
    if not drawn:
        return "The app started again after being stopped did not draw its window."
    if kept != "kept":
        return "The work put in before the stop was not there when the app started again."
    return None


def _home(prefix: str, port: int) -> tuple[Path, dict[str, str]]:
    home = Path(tempfile.mkdtemp(prefix=prefix)).resolve()
    return home, {
        "HOME": str(home),
        "USERPROFILE": str(home),
        "LOCALAPPDATA": str(home / "AppData" / "Local"),
        "THIMBLEBY__SERVER__PORT": str(port),
    }


def answering(workspace: Path, logs: Path, port: int, after: str = "") -> tuple[str, int]:
    """Wait for the app to answer and publish its control address with a token other than `after`; the token and the
    control port, or the check fails saying which was missing."""
    if not wait_ready(f"{APP_ADDRESS}{port}/api/health", timeout=120, interval=0.5, request_timeout=2):
        problem = (
            (logs / "desktop.log").read_text(encoding="utf-8")[-6000:] if (logs / "desktop.log").exists() else "no log"
        )
        raise SystemExit(f"The app did not answer.\n{problem}")
    token_file = private_dir(workspace) / "token"
    lock = InstanceLock(private_dir(workspace))
    for _ in range(30):
        token = token_file.read_text(encoding="utf-8").strip() if token_file.is_file() else ""
        control = lock.control_port()
        if control is not None and token and token != after:
            return token, control
        pause(1)
    raise SystemExit("The app published no control address for this start.")


def stop_and_reopen(app: str, pictures: Path, port: int = 8799) -> None:
    """Stop the running app with no warning and start it again; see the module's notes."""
    from fresh_install_check import start_app, wait_exit

    system = platform.system()
    home, env = _home("thimbleby-reopen-", port)
    workspace, logs = places({**os.environ, **env}, home, system)
    start_app(system, Path(app), env)
    try:
        token, control = answering(workspace, logs, port)
        if not page_drawn(wait_drawn(lambda: ask_state(control, token))):
            raise SystemExit("The window had not drawn the app before the stop.")
        marker(workspace, write=True)
        stopped = running_pids(system)
        print(f"stopping the app's processes {stopped} by their ids")
        for pid in stopped:
            stop_now(pid)
        for _ in range(30):
            if not running_pids(system):
                break
            pause(1)
        gone = not running_pids(system)
        free = gone and lock_is_free(private_dir(workspace))
        start_app(system, Path(app), env)
        answered, drawn = True, False
        try:
            token, control = answering(workspace, logs, port, after=token)
        except SystemExit as err:
            print(err)
            answered = False
        if answered:
            drawn = page_drawn(wait_drawn(lambda: ask_state(control, token)))
        capture(system, pictures / "after-stop-and-reopen.png")
        if problem := reopen_verdict(gone, free, answered, drawn, marker(workspace)):
            raise SystemExit(problem)
        print("stopped with no warning, started again: the lock was free, the app drew itself, the work is kept")
        if not ask_to_show(control, token, what="quit"):
            raise SystemExit("The app started again did not take the quit by the menu's path.")
        wait_exit(system, "Quit")
    finally:
        for pid in running_pids(system):
            stop_now(pid)
        shutil.rmtree(home, ignore_errors=True)


#: What the clipboard holds before the press, so a Copy that put nothing there shows as that.
CLIPBOARD_BEFORE = "The copy check put this here; Copy message has not replaced it."
#: The made-up person and to-do the Copy run's workspace holds.
COPY_PERSON = "Sample Recipient"
COPY_TODO = "Send the printer the final proofs of the spring catalog"
#: How long an accessibility search of the window may take, and how long the clipboard is watched after the press.
PRESS_SECONDS = 180
CLIPBOARD_SECONDS = 15


def seed_follow_up(workspace: Path) -> None:
    """Make the workspace as the app's first start does, with its walkthrough put away, one person, and one to-do of
    theirs they have not been told about, so Follow-ups has a message to copy to them."""
    from engine.applier import apply_as_person
    from engine.desktop import INSTALLED_APP_ADDONS
    from engine.setup import keep_walkthrough
    from engine.storage import Store
    from engine.workspace import init_workspace

    ws = init_workspace(workspace, addons=INSTALLED_APP_ADDONS, git=False)
    keep_walkthrough(ws, closed=True)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    try:
        apply_as_person(store, cfg, [{"op": "person.add", "full_name": COPY_PERSON}], "Added a person")
        person = next(r.id for r in store.read().list("person") if r.data.get("full_name") == COPY_PERSON)
        add = {"op": "action.add", "text": COPY_TODO, "owners": [person], "evidence": {"quote": COPY_TODO}}
        apply_as_person(store, cfg, [add], "Added a to-do", note=COPY_TODO)
    finally:
        store.close()


def _applescript_text(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def press_script(label: str, starts: bool = False) -> str:
    """AppleScript that presses the first button or link in the app's windows whose name, title or (for a web page's
    control) description is `label`, or starts with it; it says "pressed" or "not found" with what it saw. A press
    through the system's accessibility is a press by the person to the page, not a script's click. The parts are walked
    one level at a time, since a list of everything in the window leaves out the page, which another process draws."""
    test = "starts with" if starts else "is"
    wanted = _applescript_text(label)
    return f"""global seen, trouble, counted
set seen to ""
set trouble to ""
set counted to 0

on nameOf(thePart, whichName)
  tell application "System Events"
    try
      if whichName is 1 then set theWords to name of thePart
      if whichName is 2 then set theWords to description of thePart
      if whichName is 3 then set theWords to title of thePart
      if theWords is not missing value then return theWords as text
    end try
  end tell
  return ""
end nameOf

on walk(thePart, theDepth)
  global seen, trouble, counted
  set counted to counted + 1
  if theDepth > 60 then return false
  set theRole to ""
  set theParts to {{}}
  tell application "System Events"
    try
      set theRole to (role of thePart) as text
    on error theReason
      set trouble to trouble & "role: " & theReason & "; "
    end try
  end tell
  if theRole is "AXButton" or theRole is "AXLink" then
    repeat with whichName from 1 to 3
      set theWords to my nameOf(thePart, whichName)
      if theWords {test} {wanted} then
        tell application "System Events" to perform action "AXPress" of thePart
        return true
      end if
      if theWords is not "" then set seen to seen & theWords & " | "
    end repeat
  end if
  tell application "System Events"
    try
      set theParts to UI elements of thePart
    on error theReason
      set trouble to trouble & theRole & " parts: " & theReason & "; "
    end try
  end tell
  repeat with thisPart in theParts
    if my walk(contents of thisPart, theDepth + 1) then return true
  end repeat
  return false
end walk

tell application "System Events" to tell process "{PROCESS_NAME}"
  set frontmost to true
  set theWindows to windows
  set theTitles to name of windows
end tell
repeat with thisPart in theWindows
  if my walk(contents of thisPart, 0) then return "pressed"
end repeat
set AppleScript's text item delimiters to ", "
set summary to "not found; windows: " & (count of theWindows) & " (" & (theTitles as text) & "); parts: " & counted
return summary & "; on the screen: " & seen & "; trouble: " & trouble
"""


def press(label: str, starts: bool = False) -> None:
    done = subprocess.run(
        ["osascript", "-e", press_script(label, starts)],
        capture_output=True,
        text=True,
        timeout=PRESS_SECONDS,
        check=False,
    )
    if done.stdout.strip() != "pressed":
        said = (done.stdout + done.stderr).strip()
        raise SystemExit(
            f"The check could not press {label!r} in the window ({(said or str(done.returncode))[:1500]})."
        )
    pause(2)


def copy_verdict(expected: str, pasted: str, before: str = CLIPBOARD_BEFORE) -> str | None:
    """None when the clipboard holds the message shown; else what it holds instead, in one line."""

    def plain(text: str) -> str:
        return text.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")

    if plain(pasted) == plain(expected):
        return None
    if plain(pasted) == plain(before):
        return "Copy message put nothing on the clipboard: it still holds what the check put there."
    return f"Copy message put other words on the clipboard: {pasted[:200]!r}, not {expected[:200]!r}."


def _clipboard() -> str:
    env = {**os.environ, "LANG": "en_US.UTF-8"}
    return subprocess.run(["pbpaste"], capture_output=True, env=env, check=False).stdout.decode("utf-8", "replace")


def copy_in_window(app: str, pictures: Path, port: int = 8800) -> None:
    """Press Copy message in the Mac window and compare the clipboard; see the module's notes."""
    from fresh_install_check import start_app, wait_exit
    from update_check import call

    system = platform.system()
    if system != "Darwin":
        raise SystemExit("The Copy run reads the Mac's clipboard; it runs on a Mac.")
    home, env = _home("thimbleby-copy-", port)
    workspace, logs = places({**os.environ, **env}, home, system)
    seed_follow_up(workspace)
    start_app(system, Path(app), env)
    try:
        token, control = answering(workspace, logs, port)
        if not page_drawn(wait_drawn(lambda: ask_state(control, token))):
            raise SystemExit("The window had not drawn the app.")
        sections = call("GET", f"{APP_ADDRESS}{port}/api/followups", token, port)
        found = [s for s in sections or [] if not s.get("is_pm") and s.get("to_send") and s.get("message")]
        if not found:
            raise SystemExit(f"Follow-ups had no message to copy: {sections}")
        expected = found[0]["message"]
        subprocess.run(["pbcopy"], input=CLIPBOARD_BEFORE.encode("utf-8"), check=True)
        # The link's name goes on with what it counts ("Follow-ups, 1 follow-up to send"). The one person's message is
        # open when the screen is.
        capture(system, pictures / "copy-window.png")
        press("Follow-ups", starts=True)
        capture(system, pictures / "copy-message-open.png")
        press("Copy message")
        pasted = _clipboard()
        for _ in range(CLIPBOARD_SECONDS):
            if pasted != CLIPBOARD_BEFORE:
                break
            pause(1)
            pasted = _clipboard()
        capture(system, pictures / "copy-message-pressed.png")
        if problem := copy_verdict(expected, pasted):
            raise SystemExit(problem)
        print("Copy message put the message shown on the clipboard")
        if not ask_to_show(control, token, what="quit"):
            raise SystemExit("The app did not take the quit by the menu's path.")
        wait_exit(system, "Quit")
    finally:
        for pid in running_pids(system):
            stop_now(pid)
        shutil.rmtree(home, ignore_errors=True)


def crash_reports(since: float) -> list[Path]:
    folder = Path.home() / "Library" / "Logs" / "DiagnosticReports"
    return [p for p in folder.glob(f"{PROCESS_NAME}*") if p.stat().st_mtime >= since] if folder.is_dir() else []


def main(app: str, pictures_folder: str, port: int = 8792) -> None:
    system = platform.system()
    pictures = Path(pictures_folder)
    pictures.mkdir(parents=True, exist_ok=True)
    home = Path(tempfile.mkdtemp(prefix="thimbleby-session-")).resolve()
    env = {
        "HOME": str(home),
        "USERPROFILE": str(home),
        "LOCALAPPDATA": str(home / "AppData" / "Local"),
        "THIMBLEBY__SERVER__PORT": str(port),
    }
    workspace, logs = places({**os.environ, **env}, home, system)
    started = time.time()
    if system == "Darwin":
        checker = Path(
            subprocess.run(["xcode-select", "-p"], capture_output=True, text=True, check=True).stdout.strip()
        )
        checker = checker / "usr" / "lib" / "libMainThreadChecker.dylib"
        if not checker.is_file():  # the system would stop the app before it ran, which looks like the app crashing
            raise SystemExit(f"Apple's main-thread checker isn't on this Mac (it comes with Xcode): {checker}")
        env.update({"DYLD_INSERT_LIBRARIES": str(checker), "MTC_CRASH_ON_REPORT": "1"})
        command = ["open", "-n"] + [a for k, v in env.items() for a in ("--env", f"{k}={v}")] + [app]
        subprocess.run(command, check=True)
    else:
        for key, value in env.items():
            os.environ[key] = value
        quoted = app.replace("'", "''")
        subprocess.run(["powershell", "-NoProfile", "-Command", f"Start-Process -FilePath '{quoted}'"], check=True)
    try:
        if not wait_ready(f"http://127.0.0.1:{port}/api/health", timeout=120, interval=0.5, request_timeout=2):
            problem = (
                (logs / "desktop.log").read_text(encoding="utf-8") if (logs / "desktop.log").exists() else "no log"
            )
            raise SystemExit(f"The app did not answer in its desktop session.\n{problem}")
        print("answering")
        token_file = private_dir(workspace) / "token"
        lock = InstanceLock(private_dir(workspace))
        for _ in range(30):
            if lock.control_port() is not None and token_file.is_file():
                break
            pause(1)
        control_port = lock.control_port()
        if control_port is None or not token_file.is_file():
            raise SystemExit("The app published no control address.")
        token = token_file.read_text(encoding="utf-8").strip()
        state = wait_drawn(lambda: ask_state(control_port, token))
        print(f"window state: {state}")
        print(f"the window is drawn by {(state or {}).get('renderer') or 'an engine it did not name'}")
        capture(system, pictures / "drawn.png")
        if system == "Windows" and (state or {}).get("renderer") != "edgechromium":
            raise SystemExit(f"The window is not drawn by WebView2: {state}")
        if not page_drawn(state):
            raise SystemExit(f"The window had not drawn the app within {DRAW_SECONDS} seconds: {state}")
        capture(system, pictures / "window.png")
        if system == "Darwin" and not open_menu_on_mac(pictures):
            print("note: the session did not let the script open the menu; no menu picture")
        remaining = STAY_UP_SECONDS - (time.time() - started)
        deadline = time.time() + max(remaining, 0)
        while time.time() < deadline:
            if not running_pids(system):
                raise SystemExit("The app stopped by itself within its first minute.")
            pause(5)
        if not running_pids(system):
            raise SystemExit("The app is not running a minute after it opened.")
        if system == "Darwin" and (reports := crash_reports(started)):
            raise SystemExit(f"The app left a crash report: {[str(r) for r in reports]}")
        print(f"still running after {STAY_UP_SECONDS} seconds")
        print(f"window state: {ask_state(control_port, token)}")
        if system == "Darwin":
            osa = lambda command: subprocess.run(command, capture_output=True, check=False).returncode  # noqa: E731
            if not close_keeps_running(osa, lambda: running_pids(system), pause):
                raise SystemExit("Closing the window ended the app; it should only hide the window.")
            print("closing the window left the app running")
            problem = system_quit_ends_app(osa, lambda: running_pids(system), lock.acquire, pause)
            if problem:
                log = (
                    (logs / "desktop.log").read_text(encoding="utf-8")[-6000:]
                    if (logs / "desktop.log").exists()
                    else "no log"
                )
                raise SystemExit(f"{problem}\nThe app's log, last lines:\n{log}")
            print("the system's Quit ended the app and the workspace was unlocked")
            return
        connection_port = lock.control_port()
        if connection_port is None or not ask_to_show(connection_port, token, what="quit"):
            raise SystemExit("The app did not take the quit by the menu's path.")
        for _ in range(60):
            if not running_pids(system):
                print("quit through the menu's path, and exited")
                return
            pause(1)
        raise SystemExit("The app did not exit after Quit.")
    finally:
        shutil.rmtree(home, ignore_errors=True)


if __name__ == "__main__":
    flags = [a for a in sys.argv[1:] if a.startswith("--")]
    given = [a for a in sys.argv[1:] if not a.startswith("--")]
    runs = {"--stop-and-reopen": stop_and_reopen, "--log-out": log_out, "--copy": copy_in_window}
    if len(given) not in (2, 3) or len(flags) > 1 or set(flags) - set(runs):
        raise SystemExit(__doc__)
    folder = Path(given[1])
    folder.mkdir(parents=True, exist_ok=True)
    if flags:
        runs[flags[0]](given[0], folder, *(int(a) for a in given[2:]))
    else:
        main(given[0], given[1], *(int(a) for a in given[2:]))
