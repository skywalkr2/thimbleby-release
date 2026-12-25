"""Drive a frozen build as a person's start would: an empty home folder, the restricted path a Finder start gets, the
app's own sign-in, and its menu's Quit. For the packaged proofs (`batch_1a.py`, `batch_1b.py`); not shipped.

Everything it does goes through the app's own doors: the session the app gives for its install token, the API, and the
launcher's loopback control. Nothing reaches a service: the proofs use a fake local agent and the stand-in account.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from engine.desktop import places
from engine.launcher import wait_ready

#: The path a Mac app opened from Finder gets.
RESTRICTED = "/usr/bin:/bin:/usr/sbin:/sbin"
_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class Packaged:
    """One frozen app on its own empty home folder. `start` and `quit` may be repeated: the workspace stays."""

    def __init__(self, executable: str, port: int, out: Path, extra_env: dict[str, str] | None = None):
        self.executable, self.port, self.out = executable, port, out
        self.out.mkdir(parents=True, exist_ok=True)
        self.home = Path(tempfile.mkdtemp(prefix="thimbleby-proof-")).resolve()
        self.base = f"http://127.0.0.1:{port}"
        self.env = {
            "HOME": str(self.home),
            "PATH": RESTRICTED,
            "LANG": "C.UTF-8",
            "XDG_DATA_HOME": str(self.home / ".local" / "share"),
            "XDG_STATE_HOME": str(self.home / ".local" / "state"),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
            "THIMBLEBY__SERVER__PORT": str(port),
            "BROWSER": "true",  # a program that does nothing, so no browser opens
            **(extra_env or {}),
        }
        self.workspace, self.logs = places(self.env, self.home, platform.system())
        self.app: subprocess.Popen | None = None
        self.session = ""
        self.starts = 0

    # ---- the app's life -------------------------------------------------------------------------------------------

    def start(self) -> None:
        self.starts += 1
        output = (self.out / f"app-start-{self.starts}.txt").open("wb")
        self.app = subprocess.Popen([self.executable], env=self.env, stdout=output, stderr=output)
        alive = self.app.poll
        if not wait_ready(
            self.base + "/api/health", timeout=120, interval=0.5, request_timeout=2, alive=lambda: alive() is None
        ):
            raise SystemExit(f"The app did not become ready (start {self.starts}), exit {self.app.poll()}")
        request = urllib.request.Request(self.base + "/api/session", data=b"", method="POST")
        request.add_header("Origin", self.base)
        request.add_header("Authorization", f"Bearer {self.install_token()}")
        with _DIRECT.open(request, timeout=10) as answer:
            self.session = json.loads(answer.read())["session"]

    def quit(self) -> dict[str, Any]:
        """Quit as the menu's Quit does, through the launcher's loopback control; a kill only if that fails."""
        details = json.loads((self.workspace / ".thimbleby" / "launcher.json").read_text(encoding="utf-8"))
        request = urllib.request.Request(f"http://127.0.0.1:{details['control_port']}/quit", data=b"", method="POST")
        request.add_header("Authorization", f"Bearer {self.install_token()}")
        try:
            with _DIRECT.open(request, timeout=10) as answer:
                how = f"quit answered {answer.status}"
        except Exception as err:  # noqa: BLE001 - reported, then the process is waited for or killed
            how = f"quit failed: {err}"
        try:
            return {"how": how, "exit": self.app.wait(60)}
        except subprocess.TimeoutExpired:
            self.app.kill()
            return {"how": how, "exit": "killed after 60 s"}

    def close(self) -> None:
        """Kill a copy still running, keep the app's own log beside the proof's output, and remove the home folder."""
        if self.app is not None and self.app.poll() is None:
            self.app.kill()
        if self.logs.exists():
            shutil.copytree(self.logs, self.out / "logs", dirs_exist_ok=True)
        shutil.rmtree(self.home, ignore_errors=True)

    def install_token(self) -> str:
        return (self.workspace / ".thimbleby" / "token").read_text(encoding="utf-8").strip()

    # ---- what it answers ------------------------------------------------------------------------------------------

    def call(self, method: str, path: str, body: Any = None, timeout: float = 120) -> tuple[int, Any]:
        data = json.dumps(body).encode() if body is not None else (b"{}" if method == "POST" else None)
        request = urllib.request.Request(self.base + path, data=data, method=method)
        request.add_header("Origin", self.base)
        request.add_header("Authorization", f"Bearer {self.session}")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        try:
            with _DIRECT.open(request, timeout=timeout) as answer:
                raw = answer.read()
                return answer.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as err:
            raw = err.read()
            try:
                return err.code, json.loads(raw)
            except ValueError:
                return err.code, raw[:300].decode(errors="replace")

    def handles(self) -> dict[str, int]:
        """The app's processes (the launcher and any it started): open files, database and log (WAL) files, threads."""
        pids = [self.app.pid]
        listed = subprocess.run(["ps", "-o", "pid=", "--ppid", str(self.app.pid)], capture_output=True, text=True)
        pids += [int(p) for p in listed.stdout.split()]
        total = db = wal = threads = 0
        for pid in pids:
            try:
                fds = os.listdir(f"/proc/{pid}/fd")
                threads += len(os.listdir(f"/proc/{pid}/task"))
            except OSError:
                continue
            for fd in fds:
                try:
                    target = os.readlink(f"/proc/{pid}/fd/{fd}")
                except OSError:
                    continue
                total += 1
                db += target.endswith(".db")
                wal += target.endswith(".db-wal")
        return {"fds": total, "db": db, "wal": wal, "threads": threads}

    def settings(self, name: str) -> Path:
        return self.workspace / "config" / f"{name}.yaml"


def fake_agent(home: Path, program: str, python: str) -> Path:
    """A command-line agent installed as npm installs one: `~/.local/bin/<program>` linked to a script whose first line
    asks `env` for its interpreter, `fakenode`, which sits beside the link and nowhere on the restricted path. It
    answers a version, a signed-in identity, and `{"ok": true}` to any prompt. Returns the link."""
    package = home / ".fake-agent" / "lib"
    package.mkdir(parents=True, exist_ok=True)
    script = package / "cli.js"
    script.write_text(
        "#!/usr/bin/env fakenode\n"
        "import json, sys\n"
        "args = sys.argv[1:]\n"
        'if args == ["--version"]:\n'
        '    print("fake-agent 9.9.9")\n'
        'elif args == ["whoami"]:\n'
        '    print(json.dumps({"account": "rowan@example.com"}))\n'
        "else:\n"
        "    sys.stdin.read()\n"
        '    print(json.dumps({"result": json.dumps({"ok": True})}))\n',
        encoding="utf-8",
    )
    script.chmod(0o755)
    folder = home / ".local" / "bin"
    folder.mkdir(parents=True, exist_ok=True)
    link = folder / program
    link.symlink_to(Path("..") / ".." / ".fake-agent" / "lib" / "cli.js")
    interpreter = folder / "fakenode"
    interpreter.write_text(f'#!/bin/sh\nexec "{python}" "$@"\n', encoding="utf-8")
    interpreter.chmod(0o755)
    return link
