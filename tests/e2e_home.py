"""The home folder of a browser-test server: a throwaway one of its own, never the computer's.

The app looks inside the home folder for cloud drives to back up to, for the workspace started last, for an earlier
version's folders and for the app's own data place. A test server that kept the real home would show the names of the
drives the person running the tests is signed in to, and could write beside them. Every server the browser tests start
calls `use_home` before it makes a workspace.
"""

from __future__ import annotations

import os
import platform
from collections.abc import MutableMapping
from pathlib import Path

#: Places a system names apart from the home folder, which would still lead to the person's own ones.
_PLACES = (
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "XDG_CACHE_HOME",
    "XDG_STATE_HOME",
    "XDG_BIN_HOME",
    "HOMEDRIVE",
    "HOMEPATH",
    "APPDATA",
    "LOCALAPPDATA",
)


def use_home(home: Path, env: MutableMapping[str, str] | None = None, system: str | None = None) -> Path:
    """Make `home` the home folder of this process and of all it starts, on every system: `HOME` (macOS, Linux and many
    programs on Windows), `USERPROFILE` (Windows), and none of the places a system names on its own left pointing at
    the real one. Windows programs expect the two app-data places to be named, so there they are, inside `home`."""
    env = os.environ if env is None else env
    home = home.resolve()
    home.mkdir(parents=True, exist_ok=True)
    env["HOME"] = env["USERPROFILE"] = str(home)
    for name in _PLACES:
        env.pop(name, None)
    if (system or platform.system()) == "Windows":
        for name, folder in (("APPDATA", "Roaming"), ("LOCALAPPDATA", "Local")):
            place = home / "AppData" / folder
            place.mkdir(parents=True, exist_ok=True)
            env[name] = str(place)
    return home
