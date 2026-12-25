"""S-1998: a browser-test server never reads the home folder of the computer it runs on. Each one gets a throwaway home,
so the cloud drives the person running the tests is signed in to are never on a screen, in a picture or in a log."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

from engine import cloud_folders
from engine.app_dirs import app_dirs
from tests.e2e_home import use_home
from tests.platforms import WINDOWS
from tests.test_fake_services import free_port

ROOT = Path(__file__).resolve().parents[1]


def _computers_home(folder: Path) -> Path:
    """A home folder as a person's computer has it: signed in to every drive the app looks for on this system."""
    folder.mkdir()
    for drive in cloud_folders.shipped():
        for place in getattr(drive, cloud_folders.system_name()):
            (folder / place.replace("*", "rowan@example.com")).mkdir(parents=True, exist_ok=True)
    (folder / "Private papers").mkdir()
    assert cloud_folders.found(cloud_folders.shipped(), folder), "nothing planted, so the test would prove nothing"
    return folder


def _everything(folder: Path) -> list[str]:
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*"))


def _ask(port: int, path: str) -> dict:
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers={"Authorization": "Bearer e2e-token"})
    with urllib.request.urlopen(request, timeout=10) as answer:
        return json.load(answer)


def _until_it_answers(port: int, server: subprocess.Popen, seconds: float = 120) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        assert server.poll() is None, f"the server ended with {server.returncode}"
        try:
            _ask(port, "/api/health")
            return
        except OSError:
            time.sleep(0.2)
    raise AssertionError("the server never answered")


@pytest.mark.parametrize(
    ("module", "flags"),
    [
        ("tests.e2e_server", []),
        ("tests.e2e_server", ["--just-me", "--plain-stages"]),  # a new workspace looks for the shipped list of drives
        ("tests.e2e_fresh_server", ["--state"]),
    ],
    ids=["fixture workspace", "new workspace", "fresh install"],
)
def test_a_browser_test_server_sees_none_of_the_computers_own_home(module, flags, tmp_path):
    real = _computers_home(tmp_path / "computers-home")
    before = _everything(real)
    port = free_port()
    if flags == ["--state"]:
        flags = ["--state", str(tmp_path / "state")]
    server = subprocess.Popen(
        [sys.executable, "-m", module, "--port", str(port), *flags],
        cwd=ROOT,
        env={
            **os.environ,
            "HOME": str(real),
            "USERPROFILE": str(real),
            "XDG_DATA_HOME": str(real / ".local" / "share"),
            "TMPDIR": str(tmp_path),
        },
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        _until_it_answers(port, server)
        assert _ask(port, "/api/setup/backup-folders")["folders"] == []
        chooser = _ask(port, "/api/setup/folders")
        assert not Path(chooser["path"]).is_relative_to(real.resolve())
        assert "Private papers" not in chooser["folders"]
    finally:
        server.terminate()
        server.wait(timeout=30)
    assert _everything(real) == before, "the server wrote in the computer's own home folder"


_its_own_paths = pytest.mark.skipif(WINDOWS, reason="a Windows folder is no place on the Mac or Linux")


@pytest.mark.parametrize(
    "system",
    [pytest.param("Darwin", marks=_its_own_paths), pytest.param("Linux", marks=_its_own_paths), "Windows"],
)
def test_no_place_a_system_names_still_leads_to_the_real_home(system, tmp_path):
    real = tmp_path / "real"
    env = {
        "HOME": str(real),
        "USERPROFILE": str(real),
        "HOMEDRIVE": "C:",
        "HOMEPATH": r"\Users\rowan",
        "APPDATA": str(real / "AppData" / "Roaming"),
        "LOCALAPPDATA": str(real / "AppData" / "Local"),
        "XDG_DATA_HOME": str(real / ".local" / "share"),
        "XDG_STATE_HOME": str(real / ".local" / "state"),
        "XDG_CACHE_HOME": str(real / ".cache"),
        "XDG_CONFIG_HOME": str(real / ".config"),
        "XDG_BIN_HOME": str(real / ".local" / "bin"),
        "PATH": "/usr/bin",
    }
    home = use_home(tmp_path / "own", env, system)
    assert env["PATH"] == "/usr/bin", "only the places in the home folder change"
    assert not [name for name, value in env.items() if value.startswith(str(real)) or "rowan" in value]
    assert env["HOME"] == env["USERPROFILE"] == str(home) and home.is_dir()
    if system == "Windows":
        assert Path(env["LOCALAPPDATA"]).is_relative_to(home) and Path(env["LOCALAPPDATA"]).is_dir()
        assert Path(env["APPDATA"]).is_relative_to(home) and Path(env["APPDATA"]).is_dir()
    else:
        assert str(app_dirs(system, env, home, "thimbleby").data).startswith(str(home))
