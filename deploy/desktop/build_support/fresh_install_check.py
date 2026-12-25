"""A fresh install of the built app, from the first start to the uninstall, in the runner's desktop session (S-0459).

It installs the built installer into a throwaway place with an empty home, opens the app as a person does, and
drives its page in a browser (`web/e2e-install/fresh-install.spec.ts`, through `web/playwright.install.config.ts`):
  1. first start: the walkthrough opens by itself, and skipping every step reaches Today;
  2. close the app, start it again: Today opens straight away, so the work was kept;
  3. update: the same installer is put over the installed version, the app starts again on the same work;
  4. uninstall: the app is gone, and the work is still where it was (nothing deletes work).
On Windows the update and the uninstall are each done with the app left running in the tray, its window closed: the
setup and the uninstaller ask it to quit, so nothing holds its files and no part of an older version stays (S-1824).
On Windows the installer runs silently into the throwaway folder and is removed by its own uninstaller; on the Mac the
disk image's app is copied to a throwaway folder (put over the old one for the update) and removed by deleting it, which
is how a Mac removes an app.
On Windows the throwaway home has an account folder's awkward name, a letter outside ASCII, a space and an apostrophe
(`WINDOWS_HOME`), and the app is installed where a per-user install puts it, under that home (S-1543).

Usage: python fresh_install_check.py <setup .exe or disk image .dmg> <folder for the pictures> [port]"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from session_check import (
    answering,
    capture,
    close_window_windows,
    page_drawn,
    pause,
    running_pids,
    stop_now,
    wait_drawn,
)

from engine.desktop import places
from engine.launcher import InstanceLock, ask_state, ask_to_show, wait_ready
from engine.legacy_names import private_dir

WEB = Path(__file__).resolve().parents[3] / "web"
#: The throwaway home's folder name on Windows: a letter outside ASCII, a space and an apostrophe, as an account folder
#: can have, so the install, the workspace and the update's hand-over run under such a path (S-1543).
WINDOWS_HOME = "J\u00fcrgen \u00d1and\u00fa O'Brien"


def throwaway_home(scratch: Path, system: str) -> tuple[Path, Path]:
    """The empty home the check runs the app under, and the folder the app is installed into, both made. On Windows the
    home is named `WINDOWS_HOME` and the app goes where a per-user install puts it, under the home's local application
    data; elsewhere the home is plain and the app sits beside it."""
    home = scratch / (WINDOWS_HOME if system == "Windows" else "home")
    place = home / "AppData" / "Local" / "Programs" if system == "Windows" else scratch / "installed"
    home.mkdir()
    place.mkdir(parents=True)
    return home, place


def start_command(app: Path) -> list[str]:
    """The PowerShell start of the app on Windows, with the path in single quotes and each quote in it doubled."""
    quoted = str(app).replace("'", "''")
    return ["powershell", "-NoProfile", "-Command", f"Start-Process -FilePath '{quoted}'"]


def start_app(system: str, app: Path, env: dict[str, str]) -> None:
    """Open the installed app the way a person does: `open` on the Mac, Start-Process on Windows."""
    if system == "Darwin":
        subprocess.run(
            ["open", "-n", *[a for k, v in env.items() for a in ("--env", f"{k}={v}")], str(app)], check=True
        )
        return
    os.environ.update(env)
    subprocess.run(start_command(app), check=True)


def wait_exit(system: str, what: str) -> None:
    for _ in range(60):
        if not running_pids(system):
            return
        pause(1)
    raise SystemExit(f"The app was still running after {what}.")


def visit(system: str, app: Path, env: dict[str, str], port: int, which: str, pictures: Path) -> None:
    """Start the app, run one visit of the browser test against it, and quit it through the menu's own path."""
    workspace, logs = places({**os.environ, **env}, Path(env["HOME"]), system)
    start_app(system, app, env)
    try:
        _walk(system, workspace, logs, env, port, which, pictures)
    finally:
        keep_log(logs, pictures / f"app-log-{which.replace(' ', '-')}")


def keep_log(logs: Path, into: Path) -> None:
    """Copy the app's log folder beside the pictures after every visit, passed or failed, so a slow or failing install
    shows what the app said (the browser test keeps its own list of slow or failed requests in the same place)."""
    try:
        if logs.is_dir():
            shutil.copytree(logs, into, dirs_exist_ok=True)
    except OSError as err:
        # A log that cannot be copied never hides why the visit failed.
        print(f"The app's log could not be kept: {err}")


def leave_in_tray(system: str, app: Path, env: dict[str, str], port: int) -> tuple[InstanceLock, Path]:
    """Start the app and close its window as a person does, which leaves it running in the tray. Returns the
    workspace's lock and the app's logs."""
    workspace, logs = places({**os.environ, **env}, Path(env["HOME"]), system)
    start_app(system, app, env)
    token, control = answering(workspace, logs, port)
    if not page_drawn(wait_drawn(lambda: ask_state(control, token))):
        raise SystemExit("The window had not drawn the app before it was closed.")
    close_window_windows()
    pause(3)
    state = ask_state(control, token)
    if not running_pids(system) or not state or state.get("shown"):
        raise SystemExit(f"Closing the window did not leave the app running in the tray: {state}")
    return InstanceLock(private_dir(workspace)), logs


def ended_by_quit(system: str, lock: InstanceLock, logs: Path, what: str) -> None:
    """The copy left in the tray has ended by the path its menu's Quit takes: never stopped under its work."""
    if running_pids(system) or not lock.acquire():
        raise SystemExit(f"The app left in the tray was still running after {what}.")
    lock.release()
    log = (logs / "desktop.log").read_text(encoding="utf-8", errors="replace")
    if "quitting: the work is asked to stop" not in log.rsplit("Opened: ", 1)[-1]:
        raise SystemExit(f"The app left in the tray ended without its own Quit during {what}.\n{log[-3000:]}")
    print(f"{what}: the app left in the tray quit by itself first")


def stale_files(folder: Path, before: set[str], marked: Path) -> None:
    """The file put in the old version's folder must be gone: Setup empties that folder, which a running app would
    prevent. And every file the version has must be there."""
    if marked.exists():
        raise SystemExit("A file of the version installed before is still in the app's folder.")
    now = {p.relative_to(folder).as_posix() for p in (folder / "_internal").rglob("*") if p.is_file()}
    if missing := before - now:
        raise SystemExit(f"The install over the running app left files out: {sorted(missing)[:5]}")


def browser_test(config: str, port: int, token: str, pictures: Path, more: dict[str, str]) -> int:
    """Run the browser test `config` names against the app on this port, with the pictures it takes in `pictures` and
    what else it reads in `more`; its exit code."""
    npx = shutil.which("npx") or "npx"
    env = {
        **os.environ,
        "FRESH_INSTALL_URL": f"http://127.0.0.1:{port}/",
        "FRESH_INSTALL_TOKEN": token,
        "FRESH_INSTALL_PICTURES": str(pictures),
        **more,
    }
    return subprocess.run([npx, "playwright", "test", "-c", config], cwd=WEB, env=env, check=False).returncode


def _walk(system: str, workspace: Path, logs: Path, env: dict[str, str], port: int, which: str, pictures: Path) -> None:
    """The visit itself: wait for the app, find its sign-in link, run the browser test, quit by the menu path."""
    if not wait_ready(f"http://127.0.0.1:{port}/api/health", timeout=120, interval=0.5, request_timeout=2):
        problem = (logs / "desktop.log").read_text(encoding="utf-8") if (logs / "desktop.log").exists() else "no log"
        raise SystemExit(f"The app did not answer on the {which} visit.\n{problem}")
    token_file = private_dir(workspace) / "token"
    lock = InstanceLock(private_dir(workspace))
    for _ in range(30):
        if lock.control_port() is not None and token_file.is_file():
            break
        pause(1)
    if lock.control_port() is None or not token_file.is_file():
        raise SystemExit("The app published no control address.")
    token = token_file.read_text(encoding="utf-8").strip()
    state = wait_drawn(lambda: ask_state(lock.control_port(), token))
    capture(system, pictures / f"window-{which}.png")
    if not page_drawn(state):
        raise SystemExit(f"The window had not drawn the app on the {which} visit: {state}")
    visit = {"FRESH_INSTALL_VISIT": "first" if which == "first start" else "again"}
    if browser_test(
        "playwright.install.config.ts", port, token, pictures / f"browser-{which.replace(' ', '-')}", visit
    ):
        raise SystemExit(f"The browser test failed on the {which} visit.")
    if not ask_to_show(lock.control_port(), token, what="quit"):
        raise SystemExit("The app did not take the quit by the menu's path.")
    wait_exit(system, "Quit")
    print(f"{which}: passed")


def install_windows(setup: Path, folder: Path) -> Path:
    subprocess.run(
        [str(setup), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER", f"/DIR={folder}", "/TASKS="],
        check=True,
    )
    exe = folder / "Thimbleby.exe"
    if not exe.is_file():
        raise SystemExit("The setup finished but the app is not in its folder.")
    return exe


def uninstall_windows(folder: Path) -> None:
    subprocess.run([str(folder / "unins000.exe"), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], check=True)
    for _ in range(60):
        if not (folder / "Thimbleby.exe").exists():
            return
        pause(1)
    raise SystemExit("The uninstaller finished but the app is still there.")


def mount_mac(image: Path, into: Path) -> Path:
    mount = into / "volume"
    mount.mkdir()
    subprocess.run(["hdiutil", "attach", str(image), "-mountpoint", str(mount), "-nobrowse", "-quiet"], check=True)
    return mount / "Thimbleby.app"


def put_mac(source: Path, folder: Path) -> Path:
    target = folder / "Thimbleby.app"
    shutil.rmtree(target, ignore_errors=True)
    subprocess.run(["ditto", str(source), str(target)], check=True)
    return target


def main(installer: str, pictures_folder: str, port: int = 8793) -> None:
    system = platform.system()
    pictures = Path(pictures_folder)
    pictures.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix="thimbleby-fresh-")).resolve()
    home, place = throwaway_home(scratch, system)
    print(f"the throwaway home is {home}")
    env = {
        "HOME": str(home),
        "USERPROFILE": str(home),
        "LOCALAPPDATA": str(home / "AppData" / "Local"),
        "THIMBLEBY__SERVER__PORT": str(port),
    }
    workspace, _ = places({**os.environ, **env}, home, system)
    mounted: Path | None = None
    try:
        if system == "Darwin":
            mounted = mount_mac(Path(installer), scratch)
            app = put_mac(mounted, place)
        else:
            app = install_windows(Path(installer), place / "Thimbleby")
        visit(system, app, env, port, "first start", pictures)
        if not (workspace / "config").is_dir():
            raise SystemExit("The first start made no workspace.")
        visit(system, app, env, port, "start again", pictures)
        # The update: the same installer over the installed version, with the work in place.
        if system == "Darwin":
            app = put_mac(mounted, place)
        else:
            folder = place / "Thimbleby"
            before = {p.relative_to(folder).as_posix() for p in (folder / "_internal").rglob("*") if p.is_file()}
            (marked := folder / "_internal" / "from-the-version-before.txt").write_text("stale", encoding="utf-8")
            lock, logs = leave_in_tray(system, app, env, port)
            app = install_windows(Path(installer), folder)
            ended_by_quit(system, lock, logs, "the install over the running app")
            stale_files(folder, before, marked)
        visit(system, app, env, port, "after the update", pictures)
        if system == "Darwin":
            shutil.rmtree(app)
            gone = not app.exists()
        else:
            lock, logs = leave_in_tray(system, app, env, port)
            uninstall_windows(place / "Thimbleby")
            ended_by_quit(system, lock, logs, "the uninstall of the running app")
            gone = not (place / "Thimbleby" / "Thimbleby.exe").exists()
        if not gone:
            raise SystemExit("The app is still there after it was removed.")
        if not (workspace / "config").is_dir() or not (workspace / "data").is_dir():
            raise SystemExit("Removing the app removed the person's work.")
        print("uninstalled: the app is gone and the work is still there")
    finally:
        # A visit that failed leaves its app open, and the checks after this one would meet it instead of their own.
        for pid in running_pids(system):
            stop_now(pid)
        if mounted is not None:
            subprocess.run(["hdiutil", "detach", str(mounted.parent), "-force", "-quiet"], check=False)
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        raise SystemExit(__doc__)
    main(sys.argv[1], sys.argv[2], *(int(a) for a in sys.argv[3:]))
