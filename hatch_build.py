"""Wheel build hook: copies the files the product ships beside its code into `engine/_shipped/`, where
`engine.shipped` finds them in an installed package. An editable install reads them from the checkout instead.

A wheel without the built web screens would install an app with no screens, so the build stops and says how to build
them, unless PM_COCKPIT_WITHOUT_SCREENS=1 asks for a wheel without them (for a plugin's tests, which need the engine
and the API but no screens).
"""

from __future__ import annotations

import fnmatch
import os
from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

#: Each shipped folder: where it is in the checkout, and its name under engine/_shipped/.
FOLDERS = {"templates": "templates", "catalog": "catalog", "web/dist": "web", "docs/licenses": "licenses"}
#: The made-up test workspaces, shipped (under `engine/_shipped/made-up/`) only from a source tree that holds the
#: sandbox module: a build for a plugin's own tests. The public export leaves that module out, so its builds carry none.
MADE_UP_MODULE = "engine/sandbox_command.py"
MADE_UP_FOLDER = "tests/workspaces"
MADE_UP = ("made-up-a", "made-up-b")
#: Runtime files a workspace may hold after someone ran it from the checkout; never shipped.
SKIP = (
    "thimbleby.db",
    "thimbleby.db-*",
    ".thimbleby",
    "cockpit.db",
    "cockpit.db-*",
    ".cockpit",
    "__pycache__",
    "*.pyc",
    ".git",
)


def _files(folder: Path):
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(folder)
        if path.is_file() and not any(fnmatch.fnmatch(part, pattern) for part in rel.parts for pattern in SKIP):
            yield path, rel


def made_up_files(root: Path) -> dict[str, str]:
    """The made-up workspaces' files to include, by source path; none unless the sandbox module is in the tree."""
    if not (root / MADE_UP_MODULE).is_file():
        return {}
    found = {}
    for name in MADE_UP:
        folder = root / MADE_UP_FOLDER / name
        if folder.is_dir():
            for path, rel in _files(folder):
                found[str(path)] = f"engine/_shipped/made-up/{name}/{rel.as_posix()}"
    return found


class ShippedFiles(BuildHookInterface):
    PLUGIN_NAME = "custom"

    def initialize(self, version: str, build_data: dict) -> None:
        if self.target_name != "wheel" or version == "editable":
            return
        root = Path(self.root)
        without_screens = os.environ.get("PM_COCKPIT_WITHOUT_SCREENS") == "1"
        if not without_screens and not (root / "web" / "dist" / "index.html").is_file():
            raise RuntimeError(
                "The web screens aren't built. Run: npm --prefix web ci && npm --prefix web run build "
                "(or set PM_COCKPIT_WITHOUT_SCREENS=1 for a wheel without them, for tests)"
            )
        folders = {k: v for k, v in FOLDERS.items() if not (without_screens and k == "web/dist")}
        sources = {root / src: f"engine/_shipped/{dest}" for src, dest in folders.items()}
        for folder, dest in sources.items():
            for path, rel in _files(folder):
                build_data["force_include"][str(path)] = f"{dest}/{rel.as_posix()}"
        build_data["force_include"].update(made_up_files(root))
