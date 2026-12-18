"""One real update of the built app on this system (S-0625): the installed app updates itself to the built installer.

It installs the built installer into a throwaway place with an empty home, as the fresh-install check does, and writes
an earlier version number into that installed copy's own package facts, so it is an older install of the same program.
It serves a release feed from this computer (a loopback address; nothing leaves it) that lists the installer under the
version it really is, with the release's list of files signed by a key made for this run. The app is told where its
feed is and which key to trust by the settings `updates.feed_address` and `updates.trusted_keys` (environment variables
here), so it runs the code a person's click runs and nothing else is special. The new version must be the one the feed
named: any other would be put back as a failed update.
  1. the app looks at the feed and Today offers the update (the row's install is POST /api/update/<version>/install);
  2. the check puts a marker in the workspace's database, then makes the same request the row's button makes;
  3. the app copies the work, downloads the installer from the feed, checks its SHA-256, hands over and ends; the script
     outside the app swaps the programs (the Mac) or runs the setup silently (Windows), opens the new version, and
     waits for it to say it runs;
  4. the check waits for that, then confirms the new version answers and shows its page, the old copy is gone, the
     marker is still in the workspace, and a copy of the work was made first.
Each step's time is printed, taken from the app's own log, so a slow disk shows where the time went.

Usage: python update_check.py <setup .exe or disk image .dmg> <folder for the pictures> [port] [feed port]"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import release_manifest
from fresh_install_check import install_windows, keep_log, mount_mac, put_mac, start_app, wait_exit
from session_check import capture, page_drawn, pause, running_pids, wait_drawn

from engine.desktop import places
from engine.launcher import InstanceLock, ask_state, ask_to_show, wait_ready
from engine.legacy_names import private_dir

#: The version the feed states for the installer when the caller names none.
FEED_VERSION = "999.0.0"
#: The version written into the installed copy before it is started, so the built installer is newer than it.
EARLIER_VERSION = "0.0.1"
OFFER_SECONDS = 300
UPDATE_SECONDS = 900
LOCAL = "http://127.0.0.1"
# The hand-over script tries to remove the old copy for up to 60 seconds; the check waits a little longer than that.
REMOVE_SECONDS = 75


def working_copies(place: Path) -> list[Path]:
    """The update's own leftovers beside the installed app: the old copy and a half-placed new one."""
    return [p for p in place.iterdir() if re.search(r"\.old$|\.new$", p.name)]


def make_older(app: Path) -> str:
    """Write `EARLIER_VERSION` into the installed copy's package facts (the `METADATA` of its own distribution) and
    return the version it had: the copy then is an older install, and the built installer a real newer version."""
    found = ""
    seen: set[Path] = set()
    for facts in app.rglob("*.dist-info/METADATA"):
        real = facts.resolve()
        if real in seen:
            continue
        seen.add(real)
        text = real.read_text(encoding="utf-8")
        if not re.search(r"(?mi)^Name: thimbleby\s*$", text):
            continue
        version = re.search(r"(?m)^Version: (\S+)[ \t]*$", text)
        if version is None:
            continue
        found = version.group(1)
        real.write_text(text.replace(version.group(0), f"Version: {EARLIER_VERSION}", 1), encoding="utf-8")
    if not found:
        raise SystemExit(f"The installed app's own version was not found under {app}.")
    return found


def serve_feed(
    installer: Path, system: str, port: int, version: str = FEED_VERSION
) -> tuple[ThreadingHTTPServer, str, str]:
    """A release feed, the installer's download and the release's signed list of files, on this computer only. The
    list is signed with a key made here for this one run and never kept; the app is told to trust its public half by
    the setting `updates.trusted_keys`. Returns the server, the feed's address and that public key."""
    import base64

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    suffix = ".dmg" if system == "Darwin" else ".exe"
    name = f"Thimbleby-{version}-{'macos-arm64' if system == 'Darwin' else 'windows-x64-setup'}{suffix}"
    with installer.open("rb") as payload:
        digest = hashlib.file_digest(payload, "sha256").hexdigest()
    size = installer.stat().st_size
    key = Ed25519PrivateKey.generate()
    listing = {"format": release_manifest.FORMAT, "version": version}
    listing["files"] = [{"name": name, "size": size, "sha256": digest}]
    manifest = (json.dumps(listing, indent=2) + "\n").encode("ascii")
    signed = {
        release_manifest.MANIFEST_NAME: manifest,
        release_manifest.SIGNATURE_NAME: base64.b64encode(key.sign(manifest)) + b"\n",
    }

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/releases":
                body = json.dumps(
                    [
                        {
                            "tag_name": f"v{version}",
                            "prerelease": False,
                            "draft": False,
                            "published_at": "2026-01-01T00:00:00Z",
                            "html_url": f"https://releases.example.com/tag/v{version}",
                            "body": "- Installed by the release build's update check",
                            "assets": [
                                {
                                    "name": name,
                                    "browser_download_url": f"{LOCAL}:{self.server.server_address[1]}/download/{name}",
                                    "digest": f"sha256:{digest}",
                                },
                                *(
                                    {
                                        "name": listed,
                                        "browser_download_url": f"{LOCAL}:{self.server.server_address[1]}"
                                        f"/download/{listed}",
                                    }
                                    for listed in signed
                                ),
                            ],
                        }
                    ]
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif self.path.removeprefix("/download/") in signed:
                body = signed[self.path.removeprefix("/download/")]
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif self.path == f"/download/{name}":
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(size))
                self.end_headers()
                with installer.open("rb") as payload:
                    shutil.copyfileobj(payload, self.wfile, 1024 * 1024)
            else:
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()

        def log_message(self, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, name="release-feed", daemon=True).start()
    return server, f"{LOCAL}:{server.server_address[1]}/releases", release_manifest.public_text(key)


_SESSIONS: dict[tuple[int, str], str] = {}


def _send(method: str, url: str, bearer: str, port: int) -> object:
    request = urllib.request.Request(
        url,
        method=method,
        data=b"" if method == "POST" else None,
        headers={"Authorization": f"Bearer {bearer}", "Origin": f"{LOCAL}:{port}"},
    )
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=30) as answer:
        text = answer.read().decode()
    return json.loads(text) if text else None


def session(port: int, token: str) -> str:
    """The session the app gives for its install token, as its own page gets one (`POST /api/session`); every other
    route takes the session, never the token."""
    key = (port, token)
    if key not in _SESSIONS:
        opened = _send("POST", f"{LOCAL}:{port}/api/session", token, port)
        if not isinstance(opened, dict) or not isinstance(opened.get("session"), str):
            raise OSError("the app gave no session for its install token")
        _SESSIONS[key] = opened["session"]
    return _SESSIONS[key]


def call(method: str, url: str, token: str, port: int) -> object:
    """A request to the app as its own page makes it: the session its install token opens, and the page's own
    origin."""
    return _send(method, url, session(port, token), port)


def wait_for_offer(port: int, token: str) -> dict:
    """The update row on Today, with an install (its state is not "manual")."""
    deadline = time.monotonic() + OFFER_SECONDS
    while time.monotonic() < deadline:
        try:
            lines = call("GET", f"{LOCAL}:{port}/api/today/queue", token, port)
        except OSError:
            lines = []
        for line in lines or []:
            if line.get("kind") == "update":
                if line.get("state") == "manual":
                    raise SystemExit(
                        "The app offered the update but cannot install it: it doesn't know it is installed."
                    )
                return line
        pause(3)
    raise SystemExit(f"Today offered no update within {OFFER_SECONDS} seconds.")


def step_times(logs: Path) -> list[str]:
    """The app's own notes of each update step, with the time each began."""
    try:
        text = (logs / "desktop.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return [line for line in text.splitlines() if "update step" in line]


def hand_over_log(workspace: Path) -> str:
    """The hand-over's own log, then whatever its script printed before the log began (a refusal to run)."""
    folder = private_dir(workspace) / "update-helper"
    try:
        text = (folder / "hand-over.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = "no hand-over log"
    for printed in sorted(folder.glob("*.out")):
        text += f"\n{printed.name}:\n" + printed.read_text(encoding="utf-8", errors="replace")[-4000:]
    return text


#: Windows' process-creation flags, spelled out so the probe runs the same start as the app's on any build machine.
DETACHED = 0x00000008
NEW_GROUP = 0x00000200
NO_WINDOW = 0x08000000
BREAKAWAY = 0x01000000


def script_head(workspace: Path) -> str:
    """The hand-over script's size and first lines, so a script written empty or cut short shows in the log."""
    folder = private_dir(workspace) / "update-helper"
    lines = []
    for script in sorted(folder.glob("hand-over.*")):
        if script.suffix in (".ps1", ".sh"):
            data = script.read_bytes()
            lines.append(f"{script.name}: {len(data)} bytes, starts {data[:120]!r}")
    return "\n".join(lines) or "no hand-over script"


def probe_powershell(folder: Path) -> list[str]:
    """Start a two-line script the way the app starts its hand-over, then with one part of that start left out each
    time, and say what each did: the exit code, what it printed, and whether it wrote its file. A hand-over that ends at
    once with nothing printed is then traced to the part of the start that stops it."""
    folder.mkdir(parents=True, exist_ok=True)
    marker_file = folder / "probe.log"
    script = folder / "probe.ps1"
    script.write_text(f"Add-Content -LiteralPath '{marker_file}' -Value 'ran'\nWrite-Output 'probe ran'\nexit 5\n")
    base = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass"]
    hidden = ["-WindowStyle", "Hidden"]
    flags = DETACHED | NEW_GROUP | NO_WINDOW
    cases = [
        ("as the app does", base + hidden, flags | BREAKAWAY, True),
        ("without breakaway", base + hidden, flags, True),
        ("without a hidden window", base, flags | BREAKAWAY, True),
        ("without detaching", base + hidden, NEW_GROUP | NO_WINDOW, True),
        ("plain, output read", base, 0, False),
    ]
    found = []
    for name, args, creation, to_file in cases:
        marker_file.unlink(missing_ok=True)
        out_path = folder / "probe.out"
        argv = [*args, "-File", str(script)]
        try:
            if to_file:
                with out_path.open("wb") as out:
                    done = subprocess.Popen(
                        argv,
                        creationflags=creation,
                        close_fds=True,
                        stdin=subprocess.DEVNULL,
                        stdout=out,
                        stderr=subprocess.STDOUT,
                    )
                    code = done.wait(timeout=60)
                printed = out_path.read_text(encoding="utf-8", errors="replace").strip()
            else:
                run = subprocess.run(argv, capture_output=True, text=True, timeout=60, check=False)
                code, printed = run.returncode, (run.stdout + run.stderr).strip()
        except (OSError, subprocess.SubprocessError) as err:
            found.append(f"probe {name}: could not start: {err!r}")
            continue
        found.append(f"probe {name}: code {code}, wrote its file: {marker_file.exists()}, printed: {printed[:200]!r}")
    return found


def app_log_lines(logs: Path) -> list[str]:
    try:
        return (logs / "desktop.log").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []


def wait_for_result(workspace: Path, logs: Path, started: float) -> dict:
    """The result file the new version writes once it runs; a failed result, or none in time, fails the check."""
    path = private_dir(workspace) / "update-result.json"
    deadline = time.monotonic() + UPDATE_SECONDS
    while time.monotonic() < deadline:
        try:
            result = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            result = None
        if result and result.get("status") == "ok":
            print(f"the new version says it runs, {time.monotonic() - started:.0f} seconds after the click")
            return result
        if result and result.get("status") == "failed":
            print("\n".join(step_times(logs)))
            print(hand_over_log(workspace))
            raise SystemExit(f"The update failed and was rolled back: {result}")
        ended = [line for line in app_log_lines(logs) if "hand-over ended at once" in line]
        if ended:
            print("\n".join(step_times(logs)))
            print("\n".join(ended))
            print(hand_over_log(workspace))
            print(script_head(workspace))
            if sys.platform == "win32":
                print("\n".join(probe_powershell(Path(tempfile.mkdtemp(prefix="hand-over-probe-")))))
            raise SystemExit("The update's hand-over ended as soon as it started.")
        pause(2)
    print("\n".join(step_times(logs)))
    print("\n".join(line for line in app_log_lines(logs) if "hand-over" in line))
    print(hand_over_log(workspace))
    raise SystemExit(f"No result from the update within {UPDATE_SECONDS} seconds.")


def marker(workspace: Path, write: bool = False) -> str | None:
    """A row the check puts in the workspace's database, standing for the person's work; read it back after."""
    from engine.legacy_names import db_file

    conn = sqlite3.connect(db_file(workspace), timeout=60)
    try:
        if write:
            conn.execute("CREATE TABLE IF NOT EXISTS update_check_marker(v TEXT)")
            conn.execute("INSERT INTO update_check_marker VALUES('kept')")
            conn.commit()
            return "kept"
        row = conn.execute("SELECT v FROM update_check_marker").fetchone()
        return row[0] if row else None
    except sqlite3.Error:
        return None
    finally:
        conn.close()


def main(installer: str, pictures_folder: str, port: int = 8794, feed_port: int = 8795) -> None:
    system = platform.system()
    pictures = Path(pictures_folder)
    pictures.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix="thimbleby-update-")).resolve()
    home = scratch / "home"
    home.mkdir()
    place = scratch / "installed"
    place.mkdir()
    env = {
        "HOME": str(home),
        "USERPROFILE": str(home),
        "LOCALAPPDATA": str(home / "AppData" / "Local"),
        "THIMBLEBY__SERVER__PORT": str(port),
    }
    workspace, logs = places({**os.environ, **env}, home, system)
    mounted: Path | None = None
    server: ThreadingHTTPServer | None = None
    try:
        if system == "Darwin":
            mounted = mount_mac(Path(installer), scratch)
            app = put_mac(mounted, place)
        else:
            app = install_windows(Path(installer), place / "Thimbleby")
        built = make_older(Path(app) if Path(app).is_dir() else Path(app).parent)
        print(f"installed at {app}, as version {EARLIER_VERSION}; the installer is version {built}")
        server, feed, trusted = serve_feed(Path(installer), system, feed_port, built)
        env["THIMBLEBY__UPDATES__FEED_ADDRESS"] = feed
        env["THIMBLEBY__UPDATES__TRUSTED_KEYS"] = json.dumps([trusted])
        start_app(system, app, env)
        if not wait_ready(f"{LOCAL}:{port}/api/health", timeout=180, interval=0.5, request_timeout=2):
            raise SystemExit("The installed app did not answer.")
        lock = InstanceLock(private_dir(workspace))
        token_file = private_dir(workspace) / "token"
        for _ in range(30):
            if lock.control_port() is not None and token_file.is_file():
                break
            pause(1)
        token = token_file.read_text(encoding="utf-8").strip()
        old_pids = running_pids(system)
        offered = wait_for_offer(port, token)
        print(f"Today offers {offered.get('subject')}")
        marker(workspace, write=True)
        started = time.monotonic()
        call("POST", f"{LOCAL}:{port}/api/update/{offered['subject']}/install", token, port)
        wait_for_result(workspace, logs, started)
        print("\n".join(step_times(logs)))
        # The new version answers, shows its page, and is a different process from the one that was updated.
        if not wait_ready(f"{LOCAL}:{port}/api/health", timeout=180, interval=0.5, request_timeout=2):
            raise SystemExit("The new version did not answer.")
        for _ in range(30):
            if lock.control_port() is not None:
                break
            pause(1)
        new_token = token_file.read_text(encoding="utf-8").strip()
        state = wait_drawn(lambda: ask_state(lock.control_port(), new_token))
        capture(system, pictures / "after-update.png")
        if not page_drawn(state):
            raise SystemExit(f"The new version's window had not drawn the app: {state}")
        now_pids = running_pids(system)
        if not now_pids or set(now_pids) & set(old_pids):
            raise SystemExit(f"The running program did not change: before {old_pids}, now {now_pids}")
        # The hand-over removes its working copies only once the new version has said it runs, and on Windows it
        # retries for up to a minute while the old program's files are let go; wait for that, then judge.
        left = working_copies(place)
        for _ in range(REMOVE_SECONDS):
            if not left:
                break
            pause(1)
            left = working_copies(place)
        if left:
            raise SystemExit(f"The update left its working copies behind: {left}")
        if marker(workspace) != "kept":
            raise SystemExit("The workspace lost its work in the update.")
        if not any((private_dir(workspace) / "update-backup").glob("*.db*")):
            raise SystemExit("No copy of the work was made before the update.")
        rows = call("GET", f"{LOCAL}:{port}/api/today/queue", new_token, port)
        if not any(line.get("kind") == "updated" for line in rows or []):
            raise SystemExit("Today did not say the app was updated.")
        print("Today says the app was updated; the work is kept; the old copy is gone")
        if not ask_to_show(lock.control_port(), new_token, what="quit"):
            raise SystemExit("The updated app did not take the quit by the menu's path.")
        wait_exit(system, "Quit")
        print("update: passed")
    finally:
        keep_log(logs, pictures / "app-log-update")
        if server is not None:
            server.shutdown()
        if mounted is not None:
            subprocess.run(["hdiutil", "detach", str(mounted.parent), "-force", "-quiet"], check=False)
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4, 5):
        raise SystemExit(__doc__)
    main(sys.argv[1], sys.argv[2], *(int(a) for a in sys.argv[3:]))
