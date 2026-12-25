"""What differs between Windows and the other systems for a test: the home folder's name in the environment, the
app-data places, who may open a file, and the shape of a path."""

import os
import signal
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path

import pytest

WINDOWS = sys.platform == "win32"

#: How a made-up agent program starts: it reads its packet (`prompt`) and finds the whole path of the file its answer
#: goes in (`path`, none when the packet names none), as either system writes a path.
AGENT_STARTS = r"""
import re, sys
prompt = sys.stdin.buffer.read().decode("utf-8")
path = (re.findall(r"((?:/|\b[A-Za-z]:[\\/])\S+?answer\.json)", prompt) or [None])[-1]
"""


def set_home(monkeypatch: pytest.MonkeyPatch, home: Path | str) -> None:
    """Make this the person's home folder: `HOME` names it on a Mac or Linux, `USERPROFILE` on Windows."""
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))


def private_mode(path: Path | str) -> bool:
    """Whether only the person's own account may open this file (0600) or folder (0700). Windows has no such bits, and
    there the person's own profile folder keeps other accounts out, so the path only has to exist."""
    mode = os.stat(path).st_mode
    return WINDOWS or stat.S_IMODE(mode) == (0o700 if stat.S_ISDIR(mode) else 0o600)


@dataclass(frozen=True)
class AppPlaces:
    """The app-data places under a test's own folder, by the rule of a system whose paths this computer has."""

    base: Path
    system: str = field(default="Windows" if WINDOWS else "Linux")

    @property
    def env(self) -> dict[str, str]:
        if self.system == "Windows":
            return {"LOCALAPPDATA": str(self.base / "local")}
        return {"XDG_DATA_HOME": str(self.base / "share"), "XDG_STATE_HOME": str(self.base / "state")}

    def data(self, app: str) -> Path:
        return self.base / "local" / app / "data" if self.system == "Windows" else self.base / "share" / app

    def logs(self, app: str) -> Path:
        return (self.base / "local" if self.system == "Windows" else self.base / "state") / app / "logs"


def end_at_once(pid: int) -> None:
    """End a process with no chance to tidy up: the kill signal, or on Windows its own end of a process."""
    os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))
