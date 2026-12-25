"""Folders the app never browses into or keeps anything in: the ones the computer uses for itself.

The rule is fixed (it does not depend on how the app is deployed) and it is the one place that names those folders, so
the folder chooser, the backup folder check and the synced folder check refuse the same ones. Anything inside the
person's own home folder is always allowed."""

from __future__ import annotations

import os
from pathlib import Path

#: Folders whose whole tree belongs to the computer, on the systems that have them (the first part of each is the root).
_TREES = (
    "/bin",
    "/boot",
    "/dev",
    "/etc",
    "/lib",
    "/lib32",
    "/lib64",
    "/proc",
    "/run",
    "/sbin",
    "/sys",
    "/usr",
    "/var/lib",
    "/var/log",
    "/var/run",
    "/var/spool",
    "/System",
    "/Library",
    "/Applications",
    "/private/etc",
    "/private/var/db",
)

#: Where this computer puts drives the person plugs in or connects (a USB drive, a second disk, a network share): the
#: folders inside them are the person's own even below a part the computer keeps for itself (`/run/media`).
MOUNT_ROOTS: tuple[str, ...] = ("/Volumes", "/media", "/run/media", "/mnt")

#: The most other drives the folder chooser lists.
MOST_PLACES = 50

#: The plain reason shown where one of these was chosen.
SYSTEM_FOLDER_PROBLEM = "That folder belongs to the computer itself. Choose one of your own folders."


def _windows_trees() -> tuple[Path, ...]:
    names = ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData")
    return tuple(Path(v) for v in (os.environ.get(n) for n in names) if v)


def _home() -> Path | None:
    try:
        return Path.home().resolve()
    except (OSError, RuntimeError):
        return None


def is_system_folder(folder: Path) -> bool:
    """Whether a folder (already resolved) is the top of a drive or inside one the computer keeps for itself. A folder
    inside the person's home is never one."""
    home = _home()
    if home is not None and (folder == home or folder.is_relative_to(home)):
        return False
    if any(folder.is_relative_to(root) and folder != Path(root) for root in MOUNT_ROOTS):
        return False
    if folder == Path(folder.anchor):
        # The top of the computer's own drive; the top of another drive (a USB drive, say) is the person's to use.
        drive = os.environ.get("SYSTEMDRIVE", "C:").upper()
        return os.name != "nt" or folder.drive.upper() == drive
    if os.name == "nt":
        return any(folder == tree or folder.is_relative_to(tree) for tree in _windows_trees())
    return any(folder == Path(tree) or folder.is_relative_to(tree) for tree in _TREES)


def system_folder_problem(folder: Path) -> str | None:
    """Why a folder can't be browsed or used, in plain words, or None."""
    return SYSTEM_FOLDER_PROBLEM if is_system_folder(folder) else None


def trail(folder: Path) -> list[tuple[str, str, bool]]:
    """The folders from where the person can start down to this one, each as (name, path, is the home folder): inside
    the home folder it starts there, on another drive at the drive, and elsewhere below the parts the computer keeps for
    itself, so a breadcrumb never offers one."""
    home = _home()
    steps = [*reversed(folder.parents), folder]
    if home is not None and folder.is_relative_to(home):
        steps = [s for s in steps if s == home or s.is_relative_to(home)]
    elif drive := next((Path(p) for _, p in other_drives() if folder.is_relative_to(p)), None):
        # On another drive the way starts at the drive, as the chooser's top level lists it.
        steps = [s for s in steps if s.is_relative_to(drive)]
    found: list[tuple[str, str, bool]] = []
    for step in steps:
        if not found and is_system_folder(step):
            continue
        found.append((step.name or step.drive or str(step), str(step), step == home))
    return found


def _user() -> str:
    try:
        return os.getlogin()
    except OSError:
        return os.environ.get("USER") or os.environ.get("USERNAME") or ""


def other_drives() -> list[tuple[str, str]]:
    """The drives besides the computer's own that the person can keep things on, each as (name, path): on Windows the
    other drive letters, elsewhere the drives under the places in `MOUNT_ROOTS` (a folder there named after the
    person is opened, as `/media/<name>/<drive>` is). None the computer keeps for itself, none that is the top of the
    computer's own drive, at most `MOST_PLACES`."""
    found: list[tuple[str, str]] = []
    if os.name == "nt":
        own = os.environ.get("SYSTEMDRIVE", "C:").upper()
        for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            top = Path(f"{letter}:\\")
            if f"{letter}:" != own and _there(top):
                found.append((f"{letter}:", str(top)))
        return found[:MOST_PLACES]
    user = _user()
    for root in MOUNT_ROOTS:
        for inside in _folders_in(Path(root)):
            drives = _folders_in(inside) if user and inside.name == user else [inside]
            for drive in drives:
                try:
                    at = drive.resolve()
                except (OSError, RuntimeError):
                    continue
                if at == Path(at.anchor) or is_system_folder(at) or any(at == Path(p) for _, p in found):
                    continue
                found.append((drive.name, str(at)))
    return found[:MOST_PLACES]


def _there(folder: Path) -> bool:
    try:
        return folder.is_dir()
    except OSError:
        return False


def _folders_in(folder: Path) -> list[Path]:
    try:
        return sorted(
            (p for p in folder.iterdir() if not p.name.startswith(".") and p.is_dir()), key=lambda p: p.name.lower()
        )
    except OSError:
        return []


def same_disk(folder: Path, other: Path) -> bool:
    """Whether two folders are on the same disk, so a copy in one is lost with the other. False when either can't be
    read."""
    try:
        return os.stat(folder).st_dev == os.stat(other).st_dev
    except OSError:
        return False
