"""Delete a workspace and everything the app keeps of it (design 12.4).

Deleting one item keeps its history (the ledger, the readable export and the backups still hold what it said), so this
is the one action that takes the content out: the workspace folder with its database, its own history of changes, the
readable export, the text of what came in, the files, the settings and the private files, and every backup copy of
this workspace in the folders backups go to, finished or not. `plan` lists exactly that, each with how many files and
how much space; `erase` deletes what the plan lists, and only after the person has seen it: it takes the plan's
`token`, a hash of the list, and refuses (deleting nothing) when what would go is no longer what they saw. A place the
app can't remove is reported, never skipped silently, and the rest still goes. What stays is said too, each with why:
the synced folder is shared with another computer, so its files stay until the person removes them; a workspace restored
from a copy beside the original (or yet to say whether it was moved) leaves the copies made at another place, which may
be the original's; a backup place that isn't connected may hold copies nobody can reach now; a place backups went to
earlier still holds this workspace's copies; and a workspace set aside when it couldn't be opened is a folder of its own
beside this one.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import subprocess
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from engine import kept_copies
from engine.backup import LOCAL_KEY, leaves_copies_made_elsewhere, made_elsewhere, unfinished_copies, used_earlier
from engine.config import Config
from engine.folders import remove as remove_folder
from engine.startup_recovery import left_beside
from engine.storage import StoreError
from engine.workspace import Workspace

#: What each kind of thing in the plan is. The screens and the command say these in words of their own.
WORKSPACE = "workspace"  # an entry of the workspace folder
BACKUP = "backup"  # a finished backup copy of this workspace
UNFINISHED = "unfinished_backup"  # a backup copy that was never finished
SYNCED = "synced_folder"  # the folder kept in step with another computer (stays)
AWAY = "backup_place_away"  # a place backups go or went to that isn't connected or doesn't answer (stays)
EARLIER = "backup_place_earlier"  # a place backups went to earlier that still holds copies of this workspace (stays)
UNOWNED = "unowned_backup"  # a copy with this workspace's folder name that doesn't say who made it (stays)
LEFT = "set_aside_folder"  # the workspace as it was set aside beside this one when it couldn't be opened (stays)


class EraseRefused(StoreError):
    """The workspace can't be deleted: the folder isn't a workspace's own, or the list the person saw has changed."""


@dataclass(frozen=True)
class Item:
    kind: str
    path: str
    name: str  # the entry's own name (the database, .git, data, a backup folder)
    files: int
    bytes: int
    commits: int | None = None  # for the workspace's own history: how many changes it holds, when it can be counted
    elsewhere: bool = False  # for a backup copy: it says it was made while the workspace was at another place


@dataclass(frozen=True)
class Plan:
    workspace: str  # the workspace folder's path
    name: str  # its name, which the person types to confirm at the command line
    items: list[Item]  # what goes
    # what stays, said so the person knows: the synced folder, the copies made at another place when this workspace was
    # restored beside the original or is yet to say whether it was moved (a backup with `elsewhere` set), and the places
    # that couldn't be read, were used earlier or were set aside, and copies that don't say who made them
    stays: list[Item]
    token: str  # a hash of the list of what goes


@dataclass(frozen=True)
class Result:
    removed: list[str]
    failed: list[tuple[str, str]]  # (path, why it stayed)


def _size(path: Path) -> tuple[int, int]:
    """How many files and bytes are under a path (a file counts as one), without following links."""
    if path.is_symlink() or path.is_file():
        try:
            return 1, path.lstat().st_size
        except OSError:
            return 1, 0
    files = size = 0
    for here, _dirs, names in os.walk(path):
        for name in names:
            files += 1
            with contextlib.suppress(OSError):
                size += (Path(here) / name).lstat().st_size
    return files, size


def _commits(root: Path) -> int | None:
    if not (root / ".git").exists() or shutil.which("git") is None:
        return None
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "rev-list", "--count", "HEAD"], capture_output=True, text=True, timeout=10
        )
        return int(out.stdout.strip()) if out.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _guard(ws: Workspace) -> Path:
    root = ws.root.resolve()
    if root == Path(root.anchor) or root == Path.home().resolve() or not (root / "config").is_dir():
        raise EraseRefused("That folder isn't a workspace's own, so nothing was deleted.")
    return root


def plan(ws: Workspace, cfg: Config) -> Plan:
    """What deleting this workspace would remove, and what it can't."""
    root = _guard(ws)
    items = []
    for entry in sorted(root.iterdir(), key=lambda p: p.name):
        files, size = _size(entry)
        items.append(
            Item(WORKSPACE, str(entry), entry.name, files, size, _commits(root) if entry.name == ".git" else None)
        )
    stays = []
    # A workspace restored beside the original (or yet to say whether it was moved) may share its id with the original,
    # which still runs elsewhere: the copies made at another place are left and said, never deleted from here.
    leave_elsewhere = leaves_copies_made_elsewhere(ws)
    settings = cfg.storage.backups
    seen: set[Path] = set()
    for key, _name, base, _keep in kept_copies.places(ws, settings):
        real = base.resolve()
        if real.is_relative_to(root):
            continue
        seen.add(real)
        # Only the copies that say they are this workspace's. One that doesn't say who made it may be another install's,
        # whatever its folder is called, so it stays and is named.
        copies = kept_copies.copies_in(ws, base)
        if copies is None:
            # The folder beside the workspace is on this disk, so when it isn't there it holds nothing.
            if key != LOCAL_KEY or settings.local_folder.strip():
                stays.append(Item(AWAY, str(base), base.name, 0, 0))
            continue
        mine, unchecked = copies
        begun = unfinished_copies(base, ws, owned_only=True)
        nobodys = [p for p in [*unchecked, *unfinished_copies(base, ws)] if p not in begun and not p.is_symlink()]
        stays += [Item(UNOWNED, str(p), p.name, *_size(p)) for p in sorted(nobodys, key=lambda p: p.name)]
        found = [(BACKUP, p) for p in mine] + [(UNFINISHED, p) for p in begun]
        for kind, folder in sorted(found, key=lambda x: x[1].name):
            if folder.is_symlink():
                continue
            files, size = _size(folder)
            item = Item(kind, str(folder), folder.name, files, size, elsewhere=made_elsewhere(folder, ws))
            (stays if leave_elsewhere and item.elsewhere else items).append(item)
    for base in used_earlier(ws, settings):
        real = base.resolve()
        if real in seen or real.is_relative_to(root):
            continue
        seen.add(real)
        copies = kept_copies.copies_in(ws, base)
        if copies is None:
            stays.append(Item(AWAY, str(base), base.name, 0, 0))
        elif held := [*copies[0], *copies[1], *unfinished_copies(base, ws)]:
            sizes = [_size(p) for p in held]
            stays.append(Item(EARLIER, str(base), base.name, sum(f for f, _ in sizes), sum(b for _, b in sizes)))
    stays += [Item(LEFT, str(folder), folder.name, *_size(folder)) for folder in left_beside(root)]
    shared = (cfg.storage.sync.folder or "").strip()
    if shared:
        folder = Path(shared).expanduser()
        files, size = _size(folder) if folder.is_dir() else (0, 0)
        stays.append(Item(SYNCED, str(folder), folder.name, files, size))
    return Plan(str(root), root.name, items, stays, _token(items))


def _token(items: list[Item]) -> str:
    listed = json.dumps([[i.kind, i.path] for i in items], separators=(",", ":"))
    return hashlib.sha256(listed.encode()).hexdigest()[:32]


def _remove(path: Path, held: Path | None = None) -> str | None:
    """Remove a file or folder; the reason it stayed, or None. `held` is a file the running app keeps open until it has
    stopped: it and the folders it is in may stay for now without being a reason."""
    try:
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.exists():
            errors: list[str] = []

            def note(_func: Callable[..., object], failed: str, exc: BaseException) -> None:
                if held is None or not held.exists() or not held.is_relative_to(failed):
                    errors.append(f"{failed}: {exc}")

            remove_folder(path, onexc=note)
            if errors:
                return errors[0]
        return None
    except OSError as err:
        return str(err)


def erase(
    ws: Workspace,
    cfg: Config,
    token: str,
    *,
    before: Callable[[], None] | None = None,
    held: Path | None = None,
) -> Result:
    """Delete what `plan` lists, for the plan whose `token` the person was shown. `before` runs once the list has been
    checked and just before anything is removed (the running app lets go of its database there; it may refuse, and then
    nothing is deleted). Backups go first, then the workspace's own entries, then the folder itself when nothing is
    left in it. `held` is the one file the running app keeps open until it has stopped (some systems don't delete an
    open file); `sweep` takes it, with anything written back meanwhile, once the app has let go of it."""
    now = plan(ws, cfg)
    if token != now.token:
        raise EraseRefused("What would be deleted has changed since you looked, so nothing was deleted. Look again.")
    if before is not None:
        before()
    removed, failed = [], []
    for item in sorted(now.items, key=lambda i: i.kind == WORKSPACE):
        why = _remove(Path(item.path), held)
        if why is None:
            removed.append(item.path)
        else:
            failed.append((item.path, why))
    root = Path(now.workspace)
    try:
        root.rmdir()
        removed.append(str(root))
    except FileNotFoundError:
        pass
    except OSError as err:
        if not (held is not None and held.exists()) and not any(p == str(root) for p, _ in failed):
            failed.append((str(root), str(err)))
    return Result(removed, failed)


def sweep(root: Path, paths: Iterable[str], held: Path | None = None) -> list[str]:
    """Once the app has stopped, delete what is still there of `paths` (what an `erase` was to delete: a file that was
    open then, or one a last answer wrote back). While the app still keeps `held` open, that file stays for
    `sweep_held`. Returns what stayed."""
    home = root.resolve()
    left = [str(p) for p in map(Path, paths) if p.resolve() != home and _remove(p, held) is not None]
    with contextlib.suppress(OSError):
        root.rmdir()
    return left


def sweep_held(root: Path, held: Path) -> None:
    """The last of a deleted workspace, once the app has let go of the one file it kept open: that file, and the folders
    it was in when nothing else is in them, so a workspace made there meanwhile is never touched."""
    with contextlib.suppress(OSError):
        held.unlink(missing_ok=True)
    for folder in (held.parent, root):
        with contextlib.suppress(OSError):
            folder.rmdir()
