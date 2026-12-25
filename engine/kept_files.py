"""Opening a kept file with the computer's own program for it, from the installed app's window.

The window (a system web view) ignores downloads and pop-ups, so the page asks the app to hand the file over. The app
opens only a file this workspace keeps (a record of kind `file`, its bytes checked against their hash), saves it first
under the workspace's private folder (a folder that never leaves this computer, never a shared one), and hands that copy
to the computer's default program, but only for a document or media kind: its name's last ending (which decides even
when the stored type claims otherwise) and its stored media type must both be on the lists in `storage.files`. Any
other kind (a program, a script, a shortcut) is never started: it is shown in its folder. Anything that is not a kept
file is refused. A file that arrived from outside (a mail's attachment) gets the system's own mark for one that came
from the internet before anything is shown or started, so the program that opens it and the system's checks treat it
as such. Programs are started and marks written by injected functions, so tests start nothing.

The copy is the person's once they save in it: a copy that differs from the kept file is opened as it is, never written
over, and they are told it is their edited copy. A copy that equals the kept file is cleared at the next start
(`clear_same`), and every copy of a forgotten file is deleted (`clear_forgotten`)."""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from engine.files import read_bytes
from engine.state_file import put_in_place, write_beside
from engine.storage import StoreError

#: The folder inside the private folder that holds the copies handed to the computer's programs.
FOLDER = "opened"
#: What `open_kept` did: the file was opened, or it was only shown in its folder (a kind that is never started).
OPENED, SHOWN = "opened", "shown"
#: Left in that folder once the person was told that a file's mark couldn't be written: they are told once.
UNMARKED_TOLD = ".unmarked-told"
#: The system's marks for a file that came from the internet: a stream beside it on Windows, an attribute on a Mac.
WINDOWS_STREAM = "Zone.Identifier"
MAC_ATTRIBUTE = "com.apple.quarantine"
#: Who the Mac says the file came through.
PRODUCT = "Thimbleby"
#: How office programs mark a folder's file as one they have open: a small file beside it, by the start of its name.
IN_USE = ("~$", ".~lock.")
#: The ending of a copy still being written; it takes its own name once it is whole.
PART = ".part"
_ID = re.compile(r"FILE-\d+")
_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def _safe_name(name: str) -> str:
    """A file name that can only be a name: no folders, no characters a system refuses, never empty or a dot."""
    cleaned = _UNSAFE.sub("_", Path(str(name)).name).strip(" .")
    return cleaned or "file"


def start_program(path: Path, system: str | None = None) -> None:
    """Hand a file to the computer's default program for it."""
    system = system or sys.platform
    if system == "win32":
        os.startfile(path)  # type: ignore[attr-defined]  # noqa: S606
        return
    subprocess.Popen(["open" if system == "darwin" else "xdg-open", str(path)])  # noqa: S603


def show_in_folder(path: Path, system: str | None = None) -> None:
    """Show a file in its folder, without starting it."""
    system = system or sys.platform
    if system == "win32":
        subprocess.Popen(["explorer", f"/select,{path}"])  # noqa: S603, S607
    elif system == "darwin":
        subprocess.Popen(["open", "-R", str(path)])  # noqa: S603, S607
    else:
        subprocess.Popen(["xdg-open", str(path.parent)])  # noqa: S603, S607


def came_from_outside(view: Any, record: Any) -> bool:
    """Whether a kept file arrived from outside rather than from the person: its content is untrusted, and so was the
    write that kept it (a copy an add-on made for the person to work on is their own act)."""
    if record.data.get("trust") != "untrusted":
        return False
    first = view.first_entries("file", [record.id]).get(record.id)
    return first is None or first["trust"] != "trusted"


def mark_from_internet(path: Path, system: str | None = None, run: Callable[..., Any] = subprocess.run) -> bool:
    """Write the system's own mark that this file came from the internet. False when it couldn't be written (a disk that
    can't hold it, say); True where the system has no such mark."""
    system = system or sys.platform
    try:
        if system == "win32":
            write_beside(path, WINDOWS_STREAM, "[ZoneTransfer]\nZoneId=3\n")
        elif system == "darwin":
            value = f"0081;{int(time.time()):08x};{PRODUCT};"
            done = run(["/usr/bin/xattr", "-w", MAC_ATTRIBUTE, value, str(path)], capture_output=True, timeout=10)
            return done.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False
    return True


def _tell_once(folder: Path, tell: Callable[[], Any]) -> None:
    told = folder / UNMARKED_TOLD
    if told.exists():
        return
    tell()
    with contextlib.suppress(OSError):  # when this can't be kept, it is said again rather than never
        told.touch()


def may_open(name: str, media_type: str, extensions: list[str], types: list[str]) -> bool:
    """Whether a file of this name and stored type is a kind to start: its last ending and its type are both listed."""
    ending = Path(_safe_name(name)).suffix.lower().lstrip(".")
    return (
        bool(ending)
        and ending in {e.lower().lstrip(".") for e in extensions}
        and media_type.lower() in {t.lower() for t in types}
    )


def _put(path: Path, data: bytes) -> None:
    """Write a copy whole or not at all: a write that stopped would otherwise look like the person's edits."""
    part = path.with_name(f".{os.getpid()}.{threading.get_ident()}{PART}")
    try:
        part.write_bytes(data)
        put_in_place(part, path)
    except BaseException:
        with contextlib.suppress(OSError):
            part.unlink(missing_ok=True)
        raise


def _equals(path: Path, sha256: str, size: int) -> bool:
    """Whether a copy still holds the kept file's bytes. A size that differs settles it without reading."""
    return path.stat().st_size == size and hashlib.sha256(path.read_bytes()).hexdigest() == sha256


def _copy_of(view: Any, record: Any, folder: Path) -> tuple[Path, bool]:
    """The copy to open and whether the person has edited it: the one under the file's name, or one they edited under
    a name the file had before it was renamed. A copy that can't be read now is taken for theirs, never written over."""
    path = folder / _safe_name(record.data["name"])
    earlier = [e["before"] for e in reversed(view.ledger(kind="file", record_id=record.id, fields=["name"]))]
    for name in dict.fromkeys([path.name, *(_safe_name(n) for n in earlier if isinstance(n, str) and n)]):
        copy = folder / name
        try:
            if copy.is_file() and not _equals(copy, record.data["sha256"], record.data["size"]):
                return copy, True
        except OSError:
            return copy, False
    return path, False


def _opened_folders(private_dir: Path) -> list[Path]:
    root = Path(private_dir) / FOLDER
    if not root.is_dir():
        return []
    return sorted(p for p in root.iterdir() if p.is_dir() and not p.is_symlink() and _ID.fullmatch(p.name))


def clear_same(private_dir: Path, view: Any) -> None:
    """Delete the opened copies that still equal their kept file, which are only a second copy of it. One the person
    edited, anything else they saved beside it, and a folder a program says it has a file open in are left alone."""
    for folder in _opened_folders(private_dir):
        record = view.get("file", folder.name, include_deleted=True)
        if record is None or not record.data["sha256"]:
            continue
        found = [p for p in folder.iterdir() if p.is_file()]
        if any(p.name.startswith(IN_USE) for p in found):
            continue
        for path in found:
            with contextlib.suppress(OSError):  # held by a program: the next start looks again
                if path.name.endswith(PART) or _equals(path, record.data["sha256"], record.data["size"]):
                    path.unlink()
        with contextlib.suppress(OSError):
            folder.rmdir()


def clear_forgotten(private_dir: Path, view: Any) -> list[Path]:
    """Delete everything opened from the files that were forgotten, edited or not. Returns what couldn't be deleted (a
    program has it open)."""
    left = []
    for folder in _opened_folders(private_dir):
        record = view.get("file", folder.name, include_deleted=True)
        if record is None or not record.deleted or record.data["sha256"]:
            continue
        for path in sorted(folder.rglob("*"), reverse=True):  # what is in a folder before the folder
            try:
                path.rmdir() if path.is_dir() and not path.is_symlink() else path.unlink(missing_ok=True)
            except OSError:
                if not path.is_dir():
                    left.append(path)
        with contextlib.suppress(OSError):
            folder.rmdir()
    return left


def open_kept(
    store: Any,
    private_dir: Path,
    file_id: object,
    start: Callable[[Path], Any] = start_program,
    show: Callable[[Path], Any] = show_in_folder,
    *,
    extensions: list[str] | None = None,
    types: list[str] | None = None,
    mark: Callable[[Path], bool] = mark_from_internet,
    unmarked: Callable[[], Any] = lambda: None,
    edited: Callable[[], Any] = lambda: None,
) -> str | None:
    """Save the kept file `file_id` under the private folder and open it with the computer's program (`OPENED`), or only
    show it in its folder when it isn't a kind to start (`SHOWN`). None, with nothing saved or started, for
    anything that isn't the id of a file this workspace keeps. The lists default to the workspace's settings. A file
    that came from outside is marked first; when the mark can't be written the file is opened all the same and
    `unmarked` is called, once for the workspace. A copy the person has edited is opened as it is, and `edited` is
    called; the kept bytes are written only where no copy is."""
    if not isinstance(file_id, str) or not _ID.fullmatch(file_id):
        return None
    try:
        record, data = read_bytes(store, file_id)
    except (StoreError, OSError):
        return None
    if extensions is None or types is None:
        cfg = getattr(getattr(store, "plugins", None), "cfg", None)
        limits = cfg.storage.files if cfg is not None else None
        extensions = extensions if extensions is not None else (limits.open_extensions if limits else [])
        types = types if types is not None else (limits.open_types if limits else [])
    target = Path(private_dir) / FOLDER / file_id
    target.mkdir(parents=True, exist_ok=True)
    view = store.read()
    path, theirs = _copy_of(view, record, target)
    if not path.exists():
        _put(path, data)
    if came_from_outside(view, record) and not mark(path):
        _tell_once(target.parent, unmarked)
    if theirs:
        edited()
    if may_open(record.data["name"], str(record.data["media_type"]), extensions, types):
        start(path)
        return OPENED
    show(path)
    return SHOWN
