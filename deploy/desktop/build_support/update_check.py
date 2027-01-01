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

On a Mac the release lists both disk images, the other chip's first, as a release with an Intel and an Apple-chip
build does; the app must download its own chip's and never the other (S-1542). On Windows the throwaway home has an
account folder's awkward name (`fresh_install_check.WINDOWS_HOME`, S-1543).

With `--from <installer>` the app that is updated is a published one (S-2966): it is installed as people have it, with
nothing in it changed, on a made-up workspace its own version made (`tests/fixtures/published/<version>.zip`), and after
the update every record, the settings, the kept sign-in and the add-on must still be there. The built installer must be
newer than the published one. When it is the same version, as between two releases, the check says so and passes, but on
a version tag that fails.

With `--rollback` it makes the update fail on purpose instead: the feed lists the same installer under a version it is
not (`FEED_VERSION`), so its signed list and checksum pass, but the version that opens never says it is the one the
update was for. The hand-over must put the old version back and write the failed result, the old version must be
running again from the files it had, and the marker must still be in the workspace.

Usage: python update_check.py [--rollback] [--from <published installer>] <setup .exe or disk image .dmg>
<folder for the pictures> [port] [feed port]"""

from __future__ import annotations

import argparse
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
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import release_manifest
from fresh_install_check import install_windows, keep_log, mount_mac, put_mac, start_app, throwaway_home, wait_exit
from session_check import capture, marker, page_drawn, pause, running_pids, stop_now, wait_drawn

from engine.desktop import places
from engine.launcher import InstanceLock, ask_state, ask_to_show, wait_ready
from engine.legacy_names import private_dir

ROOT = Path(__file__).resolve().parents[3]
#: For each published version, a made-up workspace its own program made.
PUBLISHED = ROOT / "tests" / "fixtures" / "published"
_RECORDS = "SELECT kind, id, data FROM records WHERE deleted=0"
#: The version the feed states for the installer when the caller names none.
FEED_VERSION = "999.0.0"
#: The version written into the installed copy before it is started, so the built installer is newer than it.
EARLIER_VERSION = "0.0.1"
OFFER_SECONDS = 300
UPDATE_SECONDS = 900
LOCAL = "http://127.0.0.1"
# The hand-over script tries to remove the old copy for up to 60 seconds; the check waits a little longer than that.
REMOVE_SECONDS = 75
#: How long the old version has, once the hand-over put it back, to start, take in the failed result and put the copy of
#: the work back.
BACK_SECONDS = 180
#: What the release serves as the other chip's disk image: listed and signed like the real one, and never to be fetched.
OTHER_IMAGE = b"The other chip's disk image, listed so the app has to choose; it is never installed.\n"
#: The failed results that mean the version that opened never said it was the one the update was for.
NOT_ANSWERED = ("wrong_version", "no_answer")


def working_copies(place: Path) -> list[Path]:
    """The update's own leftovers beside the installed app: the old copy and a half-placed new one."""
    return [p for p in place.iterdir() if re.search(r"\.old$|\.new$", p.name)]


def _own_facts(app: Path) -> list[tuple[Path, str, re.Match[str]]]:
    """Each copy of the installed app's own package facts (the `METADATA` of its own distribution): the file, its text
    and the match of its version line."""
    found = []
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
        if version is not None:
            found.append((real, text, version))
    return found


def make_older(app: Path) -> str:
    """Write `EARLIER_VERSION` into the installed copy's package facts and return the version it had: the copy then is
    an older install, and the built installer a real newer version."""
    found = ""
    for real, text, version in _own_facts(app):
        found = version.group(1)
        real.write_text(text.replace(version.group(0), f"Version: {EARLIER_VERSION}", 1), encoding="utf-8")
    if not found:
        raise SystemExit(f"The installed app's own version was not found under {app}.")
    return found


def installed_version(app: Path) -> str | None:
    """The version the installed copy's package facts state now, or none when they can't be read."""
    try:
        versions = {version.group(1) for _, _, version in _own_facts(app)}
    except OSError:
        return None
    return versions.pop() if len(versions) == 1 else None


def mac_chip() -> str:
    """This computer's chip as the disk images name it."""
    return "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x86_64"


def installer_names(system: str, version: str, chip: str) -> tuple[str, str | None]:
    """The name the release gives this computer's installer, and on a Mac the other chip's disk image's."""
    if system != "Darwin":
        return f"Thimbleby-{version}-windows-x64-setup.exe", None
    other = "x86_64" if chip == "arm64" else "arm64"
    return f"Thimbleby-{version}-macos-{chip}.dmg", f"Thimbleby-{version}-macos-{other}.dmg"


def chose_own_image(downloads: list[str], own: str, other: str | None) -> str | None:
    """None when the app downloaded its own installer and never the other chip's; else what it did, in one line."""
    if other is not None and other in downloads:
        return f"The app downloaded the other chip's disk image {other} (downloads: {downloads}); it must take {own}."
    if own not in downloads:
        return f"The app never downloaded its own installer {own} (downloads: {downloads})."
    return None


class Feed(ThreadingHTTPServer):
    """The release feed's server, with what it offers and what the app fetched from it."""

    def __init__(self, address: tuple[str, int], handler: type[BaseHTTPRequestHandler]) -> None:
        super().__init__(address, handler)
        self.downloads: list[str] = []
        self.own = ""
        self.other: str | None = None


def serve_feed(
    installer: Path, system: str, port: int, version: str = FEED_VERSION, chip: str | None = None
) -> tuple[Feed, str, str]:
    """A release feed, the installer's download and the release's signed list of files, on this computer only. The
    list is signed with a key made here for this one run and never kept; the app is told to trust its public half by
    the setting `updates.trusted_keys`. On a Mac (`chip`, this computer's by default) the release also lists the other
    chip's disk image, first, as signed as the real one. Returns the server (which notes each download), the feed's
    address and that public key."""
    import base64

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    name, other = installer_names(system, version, chip or mac_chip())
    with installer.open("rb") as payload:
        digest = hashlib.file_digest(payload, "sha256").hexdigest()
    size = installer.stat().st_size
    other_digest = hashlib.sha256(OTHER_IMAGE).hexdigest()
    key = Ed25519PrivateKey.generate()
    listing = {"format": release_manifest.FORMAT, "version": version}
    listing["files"] = [
        *([{"name": other, "size": len(OTHER_IMAGE), "sha256": other_digest}] if other else []),
        {"name": name, "size": size, "sha256": digest},
    ]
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
                                *(
                                    [
                                        {
                                            "name": other,
                                            "browser_download_url": f"{LOCAL}:{self.server.server_address[1]}"
                                            f"/download/{other}",
                                            "digest": f"sha256:{other_digest}",
                                        }
                                    ]
                                    if other
                                    else []
                                ),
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
            elif other and self.path == f"/download/{other}":
                self.server.downloads.append(other)
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(OTHER_IMAGE)))
                self.end_headers()
                self.wfile.write(OTHER_IMAGE)
            elif self.path == f"/download/{name}":
                self.server.downloads.append(name)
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

    server = Feed(("127.0.0.1", port), Handler)
    server.own, server.other = name, other
    threading.Thread(target=server.serve_forever, name="release-feed", daemon=True).start()
    return server, f"{LOCAL}:{server.server_address[1]}/releases", release_manifest.public_text(key)


_SESSIONS: dict[tuple[int, str], str] = {}


def _send(method: str, url: str, bearer: str, port: int, body: object = None) -> object:
    headers = {"Authorization": f"Bearer {bearer}", "Origin": f"{LOCAL}:{port}"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        url,
        method=method,
        data=json.dumps(body).encode() if body is not None else b"" if method == "POST" else None,
        headers=headers,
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


def call(method: str, url: str, token: str, port: int, body: object = None) -> object:
    """A request to the app as its own page makes it: the session its install token opens, the page's own origin, and
    `body`, when there is one, as JSON."""
    return _send(method, url, session(port, token), port, body)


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
    script.write_text(
        f"Add-Content -LiteralPath '{marker_file}' -Value 'ran'\nWrite-Output 'probe ran'\nexit 5\n", encoding="utf-8"
    )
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


def page_was_shown(workspace: Path) -> bool:
    """Whether the new version's window opened the page of what's new, which marks the update as seen."""
    try:
        result = json.loads((private_dir(workspace) / "update-result.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return False
    return isinstance(result, dict) and result.get("seen") is True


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


def rollback_verdict(
    result: dict | None,
    running: bool,
    version_now: str | None,
    kept: str | None,
    taken_in: bool,
    earlier: str = EARLIER_VERSION,
) -> str | None:
    """None when an update whose new version never said it was the one expected was put back whole: the hand-over's
    failed result for that reason, with the copy of the work to put back; the old version running again from its own
    files and having taken the result in; the marker still in the workspace. Else the first thing wrong, in one line."""
    if not result or result.get("status") != "failed":
        return f"The hand-over wrote no failed result: {result}"
    if result.get("reason") not in NOT_ANSWERED or result.get("restore") is not True:
        return f"The update failed for another reason than the new version not answering: {result}"
    if not running:
        return "The hand-over put the old version back but it is not running."
    if version_now != earlier:
        return f"The installed program is version {version_now}, not the old {earlier} put back."
    if not taken_in:
        return "The old version did not take in the failed result and put the copy of the work back."
    if kept != "kept":
        return "The workspace lost its work when the update was put back."
    return None


def wait_for_failed(workspace: Path, logs: Path, started: float) -> dict:
    """The failed result the hand-over writes, caught before the old version it starts again takes it in and clears
    it; a result that says the update went through fails the check."""
    path = private_dir(workspace) / "update-result.json"
    deadline = time.monotonic() + UPDATE_SECONDS
    while time.monotonic() < deadline:
        try:
            result = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            result = None
        if result and result.get("status") == "ok":
            raise SystemExit(f"The update that was made to fail went through: {result}")
        if result and result.get("status") == "failed":
            print(f"the hand-over wrote {result}, {time.monotonic() - started:.0f} seconds after the click")
            return result
        pause(0.2)
    print("\n".join(step_times(logs)))
    print(hand_over_log(workspace))
    raise SystemExit(f"No result from the update within {UPDATE_SECONDS} seconds.")


def wait_old_back(workspace: Path, system: str) -> tuple[list[int], bool]:
    """The old version's processes once it has taken in the failed result (only the app clears it) and put the copy of
    the work back (its note is gone), and whether it got that far in time."""
    private = private_dir(workspace)
    deadline = time.monotonic() + BACK_SECONDS
    while time.monotonic() < deadline:
        pids = running_pids(system)
        settled = not (private / "update-result.json").exists() and not (private / "update-restore.json").exists()
        if pids and settled:
            return pids, True
        pause(1)
    return running_pids(system), False


def built_version() -> str:
    """The version the source this installer was built from states."""
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    found = re.search(r'(?m)^version = "([^"]+)"', text)
    if found is None:
        raise SystemExit("pyproject.toml states no version.")
    return found.group(1)


def newer(built: str, published: str) -> bool:
    return tuple(map(int, re.findall(r"\d+", built))) > tuple(map(int, re.findall(r"\d+", published)))


def put_published_work(version: str, workspace: Path) -> None:
    """The made-up workspace the published version's own program made, where the installed app looks for its own."""
    kept = PUBLISHED / f"{version}.zip"
    if not kept.is_file():
        raise SystemExit(f"There is no workspace made by {version} ({kept}); a release adds one.")
    workspace.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(kept) as work:
        work.extractall(workspace)


def whole_work(workspace: Path) -> dict[str, str]:
    """What of the person's the workspace holds, each with its content in short: every record by kind and id, every
    setting as it is read (the app may write a settings file anew, never what it says), and every file of the kept
    sign-ins, the add-ons and their settings."""
    from engine.config import load_config
    from engine.legacy_names import db_file

    def short(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    def settings(name: str, value: object) -> None:
        if isinstance(value, dict) and value:
            for key, part in value.items():
                settings(f"{name}.{key}", part)
        else:
            held[f"setting {name}"] = json.dumps(value, sort_keys=True)

    conn = sqlite3.connect(db_file(workspace), timeout=60)
    try:
        held = {f"record {k} {i}": short(str(d).encode()) for k, i, d in conn.execute(_RECORDS)}
    finally:
        conn.close()
    for name, part in load_config(workspace / "config", env={}).files.items():
        settings(name, part.model_dump(mode="json"))
    for folder in (workspace / "config" / "plugins", workspace / "plugins", private_dir(workspace) / "keys"):
        for path in sorted(folder.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                held[f"file {path.relative_to(workspace).as_posix()}"] = short(path.read_bytes())
    return held


def what_is_gone(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """What the workspace held before and doesn't now. A record may have been carried forward, so only that it is there
    counts; a setting and a file must be as they were."""
    return sorted(k for k, v in before.items() if k not in after or (not k.startswith("record ") and after[k] != v))


def main(
    installer: str,
    pictures_folder: str,
    port: int = 8794,
    feed_port: int = 8795,
    rollback: bool = False,
    published: str | None = None,
) -> None:
    system = platform.system()
    pictures = Path(pictures_folder)
    pictures.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix="thimbleby-update-")).resolve()
    home, place = throwaway_home(scratch, system)
    print(f"the throwaway home is {home}")
    env = {
        "HOME": str(home),
        "USERPROFILE": str(home),
        "LOCALAPPDATA": str(home / "AppData" / "Local"),
        "THIMBLEBY__SERVER__PORT": str(port),
    }
    workspace, logs = places({**os.environ, **env}, home, system)
    first = published or installer
    held: dict[str, str] = {}
    mounted: Path | None = None
    server: ThreadingHTTPServer | None = None
    try:
        if system == "Darwin":
            mounted = mount_mac(Path(first), scratch)
            app = put_mac(mounted, place)
        else:
            app = install_windows(Path(first), place / "Thimbleby")
        programs = Path(app) if Path(app).is_dir() else Path(app).parent
        if published is None:
            built, earlier = make_older(programs), EARLIER_VERSION
        else:
            built, earlier = built_version(), installed_version(programs) or "0"
            if not newer(built, earlier):
                said = f"The built installer is version {built}, and {earlier} is published already"
                if os.environ.get("GITHUB_REF_TYPE") == "tag":
                    raise SystemExit(f"{said}: nobody would be offered it.")
                print(f"{said}: no update to prove until the version is raised")
                return
            put_published_work(earlier, workspace)
        print(f"installed at {app}, as version {earlier}; the installer is version {built}")
        # The update that is made to fail lists the installer under a version it is not.
        server, feed, trusted = serve_feed(Path(installer), system, feed_port, FEED_VERSION if rollback else built)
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
        if published is not None:
            held = whole_work(workspace)
            print(f"the published version's work: {len(held)} records and files")
        started = time.monotonic()
        call("POST", f"{LOCAL}:{port}/api/update/{offered['subject']}/install", token, port)
        if rollback:
            result = wait_for_failed(workspace, logs, started)
            pids, taken_in = wait_old_back(workspace, system)
            capture(system, pictures / "after-rollback.png")
            print("\n".join(step_times(logs)))
            print(hand_over_log(workspace))
            problem = rollback_verdict(
                result,
                bool(pids) and not set(pids) & set(old_pids),
                installed_version(programs),
                marker(workspace),
                taken_in,
                earlier,
            ) or chose_own_image(server.downloads, server.own, server.other)
            # The old version waits on its failed-update screen for the person; the check ends it by its id.
            for pid in pids:
                stop_now(pid)
            wait_exit(system, "it was stopped")
            if not problem and (gone := what_is_gone(held, whole_work(workspace)) if held else []):
                problem = f"After the old version came back, these were missing or changed: {gone}"
            if problem:
                raise SystemExit(problem)
            print("rollback: the old version is back, the work is kept, and the result says the update failed")
            return
        wait_for_result(workspace, logs, started)
        print("\n".join(step_times(logs)))
        if problem := chose_own_image(server.downloads, server.own, server.other):
            raise SystemExit(problem)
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
        if gone := what_is_gone(held, whole_work(workspace)) if held else []:
            raise SystemExit(f"The workspace lost its work in the update: {gone}")
        if not any((private_dir(workspace) / "update-backup").glob("*.db*")):
            raise SystemExit("No copy of the work was made before the update.")
        # Today says it on a line, or the window already showed it on the page of what's new, which takes the line away.
        rows = call("GET", f"{LOCAL}:{port}/api/today/queue", new_token, port)
        told = any(line.get("kind") == "updated" for line in rows or [])
        if not told and not page_was_shown(workspace):
            raise SystemExit("Today did not say the app was updated.")
        print("The app said that it was updated; the work is kept; the old copy is gone")
        if not ask_to_show(lock.control_port(), new_token, what="quit"):
            raise SystemExit("The updated app did not take the quit by the menu's path.")
        wait_exit(system, "Quit")
        print("update: passed")
    finally:
        for pid in running_pids(system):  # left open when the check failed; the checks after this one need it gone
            stop_now(pid)
        keep_log(logs, pictures / "app-log-update")
        if server is not None:
            server.shutdown()
        if mounted is not None:
            subprocess.run(["hdiutil", "detach", str(mounted.parent), "-force", "-quiet"], check=False)
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--rollback", action="store_true")
    parser.add_argument("--from", dest="published")
    parser.add_argument("installer")
    parser.add_argument("pictures")
    parser.add_argument("ports", nargs="*", type=int)
    said = parser.parse_args()
    # Ports of its own for each way, so nothing the one before left behind is in its way.
    first = 8794 + 3 * said.rollback + 6 * bool(said.published)
    usual = [first, first + 1]
    ports = [*said.ports, *usual[len(said.ports) :]]
    main(said.installer, said.pictures, ports[0], ports[1], said.rollback, said.published)
