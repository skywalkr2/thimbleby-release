"""Full backups to somewhere off this computer (design 4.15, 5.0).

A backup is a consistent copy of the database (SQLite's online backup), the config and the saved sources, in a dated
folder in each configured target. Older backups beyond `keep` are removed. The result of the last attempt per target is
kept in the workspace's private folder, so the app can show the age of the last backup and nag until one succeeds.

When `storage.backups.encrypt` names a key, every file of every copy is encrypted (`engine/backup_crypto.py`) and the
copy's folder says so; restoring one needs the key, and a wrong key is refused before anything is written.

Every copy says which workspace made it (the workspace's own id, kept in its private folder), so two workspaces that
share a backup folder, or have the same folder name, never list, count or remove each other's copies; a copy made
before that, which names no owner, is listed as of unchecked ownership and never removed by a clean-up. A copy also
lists its files, so a restore can tell a file the copy lost from one it never held (an encrypted copy's list is sealed
with the key); an older copy without the list restores and says its completeness can't be checked.

A backup folder can be made into a new workspace (`restore_backup`): its database is checked first, nothing is written
into a folder that already has files, and the backup itself is never changed.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from engine import backup_crypto
from engine.config import Config, ConfigError, load_config
from engine.config.schema import BackupSettings
from engine.legacy_names import DB_NAME, backup_database
from engine.secrets import SecretError, resolve_secret
from engine.state_file import changing, write_whole
from engine.storage import StoreError
from engine.workspace import WORKSPACE_GITIGNORE, Workspace

#: The folders a backup holds beside its database, copied into a restored workspace.
BACKUP_FOLDERS = ("config", "sources", "files", "texts", "plugin-data")
STATUS_FILE = "backups.json"
#: One backup at a time per process, whether started on schedule or on request.
_RUNNING = threading.Lock()


@dataclass(frozen=True)
class BackupState:
    configured: bool
    last_success: str | None
    age_hours: float | None
    needs_attention: bool
    message: str
    last_error: str | None = None
    encrypted: bool = False
    #: With more than one place, the one the message is about (its label, else its folder); None when all is well.
    place: str | None = None
    #: What is wrong with that place: failed, overdue, never or smaller; None when all is well.
    problem: str | None = None
    #: The folder off this computer the copies go to (its label, else its path); None while copies are only kept here.
    folder: str | None = None
    #: The age in hours of the newest copy of either kind (kept here or in a folder); None when there is none yet.
    newest_hours: float | None = None
    #: When the newest copy of either kind was made, an ISO time; None when there is none yet.
    newest_at: str | None = None
    #: Copies off this computer wait for the person to say the key made for them is saved.
    key_pending: bool = False
    #: The workspace was opened at a place other than the one it last ran at: nothing is copied until the person says
    #: whether it was moved or copied.
    place_asked: bool = False


def unlocked(cfg: Config) -> bool:
    """Whether copies go to a folder the person chose and are not locked with a key. A copy kept on this computer
    alone is not a folder chosen, so it never counts."""
    return bool(cfg.storage.backups.targets) and not cfg.storage.backups.encrypt


def run_backup(
    ws: Workspace, cfg: Config, now: datetime | None = None, *, only_if: Callable[[], bool] | None = None
) -> dict[str, Any]:
    """Make a backup. With `only_if`, it is asked once the lock is held, so two callers that both found a backup wanted
    (the scheduled one and the first one made when a folder is chosen) make one copy between them, not two."""
    with _RUNNING:
        if only_if is not None and not only_if():
            return _load(ws)
        return _run(ws, cfg, now or datetime.now(UTC))


def live(ws: Workspace, cfg: Config) -> Config:
    """The settings as the files hold them now (a backup folder chosen a moment ago counts), else `cfg`."""
    try:
        return load_config(ws.config_dir, env=dict(os.environ))
    except ConfigError:
        return cfg


class BackupFirstFailed(StoreError):
    """The backup made before a change that is hard to take back couldn't be made, so the change wasn't made. The
    message says why in plain words."""

    #: The cause alone, for the line Today shows (a failure that has one).
    reason: str = ""


def backup_before(ws: Workspace, cfg: Config, now: datetime | None = None) -> bool:
    """Make a backup before a change that is hard to take back (restoring from the synced folder, installing or updating
    an add-on, releasing everything an answer holds, loading data from files, removing many records), with the same
    function the schedule uses. Returns whether one was made: nothing is made when backups before changes are off or no
    place to back up to is set up. Raises `BackupFirstFailed` when places are set up and none of them got a copy, so
    the caller stops before changing anything."""
    settings = cfg.storage.backups
    if not settings.before_changes or not settings.targets:
        return False
    now = now or datetime.now(UTC)
    status = run_backup(ws, cfg, now)
    stamp = now.isoformat()
    if any(status.get(t.path, {}).get("last_success") == stamp for t in settings.targets):
        return True
    errors = [str(e) for t in settings.targets if (e := status.get(t.path, {}).get("last_error"))]
    why = f" {errors[0].rstrip('.')}." if errors else ""
    raise BackupFirstFailed(
        "Nothing was changed, because the backup made first couldn't be made." + why + " Check where backups go "
        "in Settings, then try again."
    )


def backup_before_many(ws: Workspace, cfg: Config, records: int, now: datetime | None = None) -> bool:
    """`backup_before` for a removal that touches `records` records: made only when that is at least
    `storage.backups.bulk_change_records`."""
    if records < cfg.storage.backups.bulk_change_records:
        return False
    return backup_before(ws, cfg, now)


def due(ws: Workspace, cfg: Config, now: datetime | None = None) -> bool:
    """Whether a scheduled backup should run now: some target's last success is older than `every_hours` (or there is
    none), and its last try is older than `retry_minutes`. Wall-clock based, so a computer waking from sleep catches up
    at once."""
    settings = cfg.storage.backups
    if not settings.automatic or not settings.targets:
        return False
    now = now or datetime.now(UTC)
    status = _load(ws)
    for target in settings.targets:
        entry = status.get(target.path, {})
        success, attempt = entry.get("last_success"), entry.get("last_attempt")
        if success and _hours(now, success) < settings.every_hours:
            continue
        if attempt and _hours(now, attempt) * 60 < settings.retry_minutes:
            continue
        return True
    return False


#: The key of the day the app first looked after this workspace's backups, so a copy never made can be noticed.
SINCE_KEY = "\0since"


def note_started(ws: Workspace, now: datetime | None = None) -> None:
    """Remember the first day backups were looked after here, once. A copy that has never been made is counted overdue
    from that day."""
    status = _load(ws)
    if status.get(SINCE_KEY) is None:
        status[SINCE_KEY] = (now or datetime.now(UTC)).isoformat()
        _save(ws, status)


def folder_label(path: str, label: str = "") -> str:
    """How a folder is named on screen: what the person called it, else its own name (the last part of its path); never
    the whole path, which has the account's name in it."""
    if label.strip():
        return label.strip()
    parts = [p for p in re.split(r"[\\/]+", path.strip()) if p]
    return parts[-1] if parts else path


def _plain(text: str | None, places: list[tuple[str, str]]) -> str | None:
    """`text` with each folder's full path replaced by its name in quotes. `places` pairs a path with its name."""
    if not text:
        return text
    for path, name in sorted(places, key=lambda x: -len(x[0])):
        for spelling in {path, str(Path(path).expanduser())}:
            if spelling:
                text = text.replace(spelling, f"'{name}'")
    return text


# ---- who a copy belongs to -------------------------------------------------------------------------------------------

#: The plain note in a finished unlocked copy (and in a copy being made, of either kind) naming the workspace that made
#: it and, for an unlocked copy, the files it holds. A locked copy's manifest carries the same two things sealed or
#: named, so every file but the manifest of a locked copy stays sealed.
ORIGIN = "origin.json"
ID_FILE = "workspace-id"
#: A dated folder's name whatever the workspace's folder was called when it was made: `<name>-YYYYMMDD-HHMMSS[-n]`.
_ANY_STAMP = re.compile(r".+-(\d{8}-\d{6})(?:-(\d+))?")
#: Said when a copy doesn't list its files (made before copies did).
UNCHECKED_NOTE = "This copy was made before copies listed their files, so it can't be checked that every file is there."


def workspace_id(ws: Workspace) -> str:
    """The id that marks this workspace's copies: made once and kept in its private folder. A restored workspace takes
    the id of the copy it was made from, so it carries on as the same workspace."""
    path = ws.private_dir / ID_FILE
    with changing(path):
        try:
            found = path.read_text(encoding="utf-8").strip()
        except OSError:
            found = ""
        if found:
            return found
        value = uuid.uuid4().hex
        write_whole(path, value + "\n")
        return value


# ---- a workspace opened at a new place: moved, or copied ---------------------------------------------------------

PLACE_FILE = "workspace-place"
PLACE_ANSWER_FILE = "workspace-place-answer.json"
#: Said in the status of every place while the question waits, and in the line Today shows.
PLACE_WAITING = (
    "This workspace was opened somewhere new, so nothing is copied until you say whether it was moved or copied."
)


def _here(ws: Workspace) -> str:
    return str(ws.root.resolve())


def place_asked(ws: Workspace) -> bool:
    """Whether this workspace is open at a place other than the one it last ran at, so the person is to say whether it
    was moved or copied before anything is copied. A workspace that has recorded no place yet records this one and is
    never asked (a new workspace, a restored one, a fixture)."""
    path = ws.private_dir / PLACE_FILE
    try:
        with changing(path):
            try:
                found = path.read_text(encoding="utf-8").strip()
            except OSError:
                found = ""
            if not found:
                ws.private_dir.mkdir(parents=True, exist_ok=True)
                write_whole(path, _here(ws) + "\n")
                return False
            return found != _here(ws)
    except OSError:
        return False


def answer_place(ws: Workspace, answer: str) -> None:
    """Say whether the workspace was moved (it keeps its id and its copies) or copied (it takes a new id, so the
    original's copies are never listed or removed from here). What it was is kept until the next copy is made, so the
    answer can be taken back. Raises `StoreError` when nothing is waiting or the answer is neither."""
    if answer not in ("moved", "copy"):
        raise StoreError("Say whether this workspace was moved or copied.")
    with _RUNNING:
        if not place_asked(ws):
            raise StoreError("Nothing is waiting to be answered: this workspace is where it was.")
        place_path, id_path = ws.private_dir / PLACE_FILE, ws.private_dir / ID_FILE
        try:
            before_id = id_path.read_text(encoding="utf-8").strip() or None
        except OSError:
            before_id = None
        before_place = place_path.read_text(encoding="utf-8").strip()
        write_whole(
            ws.private_dir / PLACE_ANSWER_FILE,
            json.dumps({"answer": answer, "place": before_place, "id": before_id}) + "\n",
        )
        if answer == "copy":
            write_whole(id_path, uuid.uuid4().hex + "\n")
        write_whole(place_path, _here(ws) + "\n")


def place_answer_undoable(ws: Workspace) -> bool:
    """Whether the last answer can still be taken back: no copy has been made since."""
    return (ws.private_dir / PLACE_ANSWER_FILE).is_file()


def undo_place_answer(ws: Workspace) -> None:
    """Take the answer back, so the question is asked again. Raises `StoreError` once a copy has been made."""
    with _RUNNING:
        path = ws.private_dir / PLACE_ANSWER_FILE
        try:
            held = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            held = None
        if not isinstance(held, dict) or not isinstance(held.get("place"), str):
            raise StoreError("The answer can't be taken back: a copy has been made since.")
        write_whole(ws.private_dir / PLACE_FILE, held["place"] + "\n")
        if held.get("answer") == "copy":
            if held.get("id"):
                write_whole(ws.private_dir / ID_FILE, held["id"] + "\n")
            else:
                (ws.private_dir / ID_FILE).unlink(missing_ok=True)
        path.unlink(missing_ok=True)


def _origin(folder: Path) -> dict[str, Any]:
    """What a copy says about itself: its locked manifest or its plain origin note; empty when it says nothing."""
    for name in (backup_crypto.MANIFEST, ORIGIN):
        try:
            data = json.loads((folder / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            return data
    return {}


def owner_of(folder: Path) -> str | None:
    """The id of the workspace that made a copy, or None for one that names no owner."""
    found = _origin(folder).get("workspace")
    return found if isinstance(found, str) and found else None


def _order(path: Path) -> tuple[str, int]:
    """Oldest first: by the moment in the folder's name, then by its -n."""
    found = _ANY_STAMP.fullmatch(path.name.removeprefix("."))
    return (found.group(1), int(found.group(2) or 1)) if found else ("", 0)


def owned_copies(base: Path, ws: Workspace) -> tuple[list[Path], list[Path]]:
    """The finished copies in `base` that are this workspace's, oldest first, and the ones whose owner can't be checked
    (no owner named, the workspace's folder name in the dated name): those are listed but never cleaned up. A copy
    another workspace made, whatever its folder was called, is in neither."""
    mine_id = workspace_id(ws)
    mine, unchecked = [], []
    for folder in sorted((p for p in base.iterdir() if p.is_dir()), key=_order):
        if not _ANY_STAMP.fullmatch(folder.name):
            continue
        owner = owner_of(folder)
        if owner == mine_id:
            mine.append(folder)
        elif owner is None and is_copy_of(folder.name, ws.root.name):
            unchecked.append(folder)
    return mine, unchecked


def unfinished_copies(base: Path, ws: Workspace, *, owned_only: bool = False) -> list[Path]:
    """The copies an earlier run left unfinished that are this workspace's: they say so, or (made before copies said who
    made them) carry its folder's name. With `owned_only`, only the ones that say so: a copy whose owner can't be told
    is never one a clean-up may remove."""
    mine_id = workspace_id(ws)
    found = []
    for folder in base.iterdir():
        if not folder.is_dir() or not folder.name.startswith(".") or not folder.name.endswith(".part"):
            continue
        owner = owner_of(folder)
        if owner == mine_id or (not owned_only and owner is None and _is_unfinished_copy_of(folder.name, ws.root.name)):
            found.append(folder)
    return found


# ---- a key made at setup that the person hasn't said is saved ------------------------------------------------

PENDING_FILE = "backup-key-pending.json"
#: Said in the status of every place while the key waits, and in the line Today shows.
KEY_WAITING = "Your backup key hasn't been saved yet, so nothing is copied. Say it is saved, or make a new key."


def key_pending(ws: Workspace, cfg: Config) -> bool:
    """Whether copies off this computer are held until the person says the key made for them is saved. The wait is
    kept in the workspace's private folder, so it outlasts a restart. It ends when the person says the key is saved,
    and it is no longer true once the folder or the key in the settings is not the one it was made for (a key the
    person gave themselves, or another folder, is their own choice)."""
    try:
        held = json.loads((ws.private_dir / PENDING_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    settings = cfg.storage.backups
    return (
        isinstance(held, dict)
        and bool(settings.targets)
        and held.get("reference") == settings.encrypt
        and bool(settings.encrypt)
    )


def hold_key(ws: Workspace, reference: str) -> None:
    """Hold copies off this computer until the key `reference` names is said to be saved."""
    write_whole(ws.private_dir / PENDING_FILE, json.dumps({"reference": reference}) + "\n")


def release_key(ws: Workspace) -> None:
    """The person has the key: copies may be made."""
    (ws.private_dir / PENDING_FILE).unlink(missing_ok=True)


# ---- the copy kept on this computer ----------------------------------------------------------------------------------

#: The key of the local copy's result in the status file; a folder path never takes this form.
LOCAL_KEY = "\0local"


def local_folder(ws: Workspace, settings: BackupSettings) -> Path:
    """Where this computer keeps its own copies: the folder the setting names, else a folder beside the workspace's
    folder (in the installed app, inside the app-data folder), never inside the workspace."""
    chosen = settings.local_folder.strip()
    return Path(chosen).expanduser() if chosen else ws.root.with_name(f"{ws.root.name}-backups")


#: How the reason starts when the backup settings can't be read; the Today line shows it as the reason the copy stopped.
SETTINGS_UNREADABLE = "the backup settings can't be read"


def settings_unreadable(error: str | None) -> bool:
    """Whether a stored last error is the one for settings that couldn't be read."""
    return bool(error) and str(error).startswith(SETTINGS_UNREADABLE)


def _settings_of(ws: Workspace) -> BackupSettings:
    """The backup settings as the files hold them. Raises `BackupFirstFailed` when they can't be read: the defaults
    have no key, so a copy made with them would be unlocked whatever the person set."""
    try:
        return load_config(ws.config_dir, env=dict(os.environ)).storage.backups
    except ConfigError as err:
        reason = f"{SETTINGS_UNREADABLE} ({err.plain})"
        failure = BackupFirstFailed(
            f"Nothing was changed, because {reason}, and a copy made without them wouldn't be locked with your key. "
            "Fix the settings file, then try again."
        )
        failure.reason = reason
        raise failure from None


def _make_local(ws: Workspace, settings: BackupSettings, now: datetime) -> dict[str, Any]:
    """Make one local copy, same format and checks as any other, and record how it went. Never raises."""
    status = _load(ws)
    prev = status.get(LOCAL_KEY, {})
    try:
        if place_asked(ws):
            raise ValueError(PLACE_WAITING)
        secret: str | None = None
        if settings.encrypt:
            try:
                secret = resolve_secret(settings.encrypt) or ""
                if not secret.strip():
                    raise SecretError("the key for encrypting backups is empty")
            except SecretError as err:
                raise ValueError(f"the key for encrypting backups can't be read: {err}") from None
        base = local_folder(ws, settings)
        if base.resolve().is_relative_to(ws.root.resolve()):
            raise ValueError("the folder for copies on this computer is inside the workspace, so it isn't a copy")
        base.mkdir(parents=True, exist_ok=True)
        size = _write_copy(ws, base, now.strftime("%Y%m%d-%H%M%S"), secret, settings.local_keep)
        entry = {
            "last_success": now.isoformat(),
            "last_attempt": now.isoformat(),
            "last_error": None,
            "size_bytes": size,
        }
    except Exception as err:  # any failure of one target is a failed try; the others are still made
        entry = {
            "last_success": prev.get("last_success"),
            "last_attempt": now.isoformat(),
            "last_error": str(err),
            "size_bytes": prev.get("size_bytes"),
        }
    status[LOCAL_KEY] = entry
    status.setdefault(SINCE_KEY, now.isoformat())
    _save(ws, status)
    return entry


def local_due(ws: Workspace, settings: BackupSettings, now: datetime | None = None) -> bool:
    """Whether the daily local copy should be made now: backups are on, the last local copy is older than
    `every_hours` (or there is none), and the last try is older than `retry_minutes`."""
    if not settings.automatic:
        return False
    now = now or datetime.now(UTC)
    entry = _load(ws).get(LOCAL_KEY, {})
    success, attempt = entry.get("last_success"), entry.get("last_attempt")
    if success and _hours(now, success) < settings.every_hours:
        return False
    return not (attempt and _hours(now, attempt) * 60 < settings.retry_minutes)


def run_local(
    ws: Workspace,
    settings: BackupSettings,
    now: datetime | None = None,
    *,
    only_if: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Make a local copy under the same lock as every other backup. With `only_if`, it is asked once the lock is
    held."""
    with _RUNNING:
        if only_if is not None and not only_if():
            return _load(ws).get(LOCAL_KEY, {})
        return _make_local(ws, settings, now or datetime.now(UTC))


def local_backup_before(ws: Workspace, now: datetime | None = None) -> None:
    """Make a local copy before an update or a migration, even when the daily one already ran today. Raises
    `BackupFirstFailed` with the plain reason when it can't be made, so the caller stops before changing anything."""
    now = now or datetime.now(UTC)
    try:
        settings = _settings_of(ws)
    except BackupFirstFailed as err:
        # Said where Today and the status read it, so the stop is a line the person sees and not only an error message.
        status = _load(ws)
        status[LOCAL_KEY] = {
            **status.get(LOCAL_KEY, {}),
            "last_attempt": now.isoformat(),
            "last_error": err.reason or str(err),
        }
        _save(ws, status)
        raise
    entry = run_local(ws, settings, now)
    if entry.get("last_success") == now.isoformat():
        return
    why = f" {str(entry['last_error']).rstrip('.')}." if entry.get("last_error") else ""
    raise BackupFirstFailed(
        "Nothing was changed, because the copy kept on this computer first couldn't be made."
        + why
        + " Free some space or check the folder for copies in Settings, then try again."
    )


def _stamped(root: str) -> str:
    """The pattern of the dated name of a finished backup of the workspace `root`, `<root>-YYYYMMDD-HHMMSS[-n]`: a
    workspace whose name begins with another's is never taken for it."""
    return re.escape(root) + r"-\d{8}-\d{6}(?:-\d+)?"


def is_copy_of(name: str, root: str) -> bool:
    """Whether a folder's name is a finished backup of the workspace `root`."""
    return re.fullmatch(_stamped(root), name) is not None


def _is_unfinished_copy_of(name: str, root: str) -> bool:
    return re.fullmatch(r"\." + _stamped(root) + r"\.part", name) is not None


def _free_folder(base: Path, name: str) -> Path:
    """The dated folder for a backup: two backups in the same second get -2, -3 … rather than refusing each other."""
    path = base / name
    n = 2
    while path.exists():
        path = base / f"{name}-{n}"
        n += 1
    return path


def _hours(now: datetime, stamp: str) -> float:
    return (now - datetime.fromisoformat(stamp)).total_seconds() / 3600


def _run(ws: Workspace, cfg: Config, now: datetime) -> dict[str, Any]:
    stamp = now.strftime("%Y%m%d-%H%M%S")
    status = _load(ws)
    secret: str | None = None
    if place_asked(ws):
        # Opened somewhere new: whose copies these would join isn't known until the person says. Nothing is written.
        for target in cfg.storage.backups.targets:
            prev = status.get(target.path, {})
            status[target.path] = {
                "last_success": prev.get("last_success"),
                "last_attempt": now.isoformat(),
                "last_error": PLACE_WAITING,
                "label": target.label,
                "size_bytes": prev.get("size_bytes"),
                "last_warning": prev.get("last_warning"),
            }
        _save(ws, status)
        return status
    if key_pending(ws, cfg):
        # The key was made for the person at setup and they haven't said it is saved: a copy now could be one nobody can
        # open later. Every place says so, and nothing is written.
        for target in cfg.storage.backups.targets:
            prev = status.get(target.path, {})
            status[target.path] = {
                "last_success": prev.get("last_success"),
                "last_attempt": now.isoformat(),
                "last_error": KEY_WAITING,
                "label": target.label,
                "size_bytes": prev.get("size_bytes"),
                "last_warning": prev.get("last_warning"),
            }
        _save(ws, status)
        return status
    if cfg.storage.backups.encrypt:
        # With a key set, a backup is never made without it: a key that can't be read fails every target.
        try:
            secret = resolve_secret(cfg.storage.backups.encrypt) or ""
            if not secret.strip():
                raise SecretError("the key for encrypting backups is empty")
        except SecretError as err:
            for target in cfg.storage.backups.targets:
                prev = status.get(target.path, {})
                status[target.path] = {
                    "last_success": prev.get("last_success"),
                    "last_attempt": now.isoformat(),
                    "last_error": f"the key for encrypting backups can't be read: {err}",
                    "label": target.label,
                }
            _save(ws, status)
            return status
    done: set[Path] = set()
    for target in cfg.storage.backups.targets:
        key = target.path
        try:
            base = Path(target.path).expanduser()
            # One folder named twice (two spellings of one place) gets one copy, not one for each.
            if base.resolve() in done:
                continue
            done.add(base.resolve())
            if base.resolve().is_relative_to(ws.root.resolve()):
                raise ValueError("the backup folder is inside the workspace, so it isn't a copy somewhere else")
            if not base.is_dir():
                # Never create it: a drive that isn't connected would otherwise get a folder on this computer's disk.
                raise ValueError(
                    f"'{folder_label(target.path, target.label)}' isn't there; connect the drive or check the folder"
                )
            size = _write_copy(ws, base, stamp, secret, cfg.storage.backups.keep)
            before = status.get(key, {}).get("size_bytes")
            status[key] = {
                "last_success": now.isoformat(),
                "last_attempt": now.isoformat(),
                "last_error": None,
                "label": target.label,
                "size_bytes": size,
                "last_warning": _shrunk(before, size, cfg.storage.backups.shrink_percent),
            }
        except Exception as err:  # any failure of one target is a failed try; the others are still made
            prev = status.get(key, {})
            status[key] = {
                "last_success": prev.get("last_success"),
                "last_attempt": now.isoformat(),
                "last_error": str(err),
                "label": target.label,
                "size_bytes": prev.get("size_bytes"),
                "last_warning": prev.get("last_warning"),
            }
    _save(ws, status)
    return status


def _write_copy(ws: Workspace, base: Path, stamp: str, secret: str | None, keep: int) -> int:
    """Make one dated, verified copy of the workspace in the folder `base`, keep only the newest `keep` of this
    workspace's own copies there, and return the copy's size in bytes. Never made while the person is yet to say
    whether the workspace was moved or copied."""
    if place_asked(ws):
        raise ValueError(PLACE_WAITING)
    _remove_unfinished(base, ws)
    dest = _free_folder(base, f"{ws.root.name}-{stamp}")
    # The copy is made under a name no listing, pruning or restore takes for a backup, and given its dated name
    # only when it is whole: a copy that stops midway is never counted, offered or kept.
    building = base / f".{dest.name}.part"
    building.mkdir(exist_ok=False)
    counted = {name: _file_count(ws.root / name) for name in BACKUP_FOLDERS}
    try:
        owner = workspace_id(ws)
        # Said first, so a copy that stops midway is known to be this workspace's and no other's.
        write_whole(building / ORIGIN, json.dumps({"workspace": owner}) + "\n")
        if secret is None:
            _copy(ws, building)
            _list_files(building, owner)
        else:
            _copy_encrypted(ws, building, secret, owner)
            (building / ORIGIN).unlink()  # a locked copy says it in its manifest; every other file stays sealed
        _verify(ws, building, secret, counted)
        size = _size(building)
        building.rename(dest)
        (ws.private_dir / PLACE_ANSWER_FILE).unlink(missing_ok=True)  # a copy now stands on the answer: it is final
    except BaseException:
        shutil.rmtree(building, ignore_errors=True)
        raise
    _prune(base, ws, keep)
    return size


def _list_files(copy: Path, owner: str) -> None:
    """Write an unlocked copy's note: the workspace that made it and every file it holds."""
    held = sorted(p.relative_to(copy).as_posix() for p in copy.rglob("*") if p.is_file() and p.name != ORIGIN)
    write_whole(copy / ORIGIN, json.dumps({"workspace": owner, "files": held}, indent=1) + "\n")


def _size(folder: Path) -> int:
    """The bytes of every file in a finished copy."""
    return sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())


def _shrunk(before: Any, now_bytes: int, percent: int) -> str | None:
    """Why a new copy is flagged when it is smaller than `percent` of the one before it, else None."""
    if not isinstance(before, int) or before <= 0 or now_bytes * 100 >= before * percent:
        return None
    return f"The newest copy is much smaller than the one before it ({_megabytes(now_bytes)}, was {_megabytes(before)})"


def _megabytes(size: int) -> str:
    return f"{size / 1_000_000:.1f} MB" if size >= 100_000 else f"{size / 1000:.0f} KB"


def _verify(ws: Workspace, copy: Path, secret: str | None, counted: dict[str, int]) -> None:
    """Open a finished copy the way a restore would, so a copy that couldn't be restored fails the backup instead of
    standing as one: the database passes SQLite's own check, an encrypted copy opens with its key (every sealed file
    must authenticate), and every folder the workspace has is in the copy with its files. The app keeps working while
    it is copied, so a folder's count is the fewer of what it held before and after the copy."""
    try:
        if secret is None:
            _same_database(ws.db_path, backup_database(copy))
        else:
            sealer = backup_crypto.open_backup(copy, secret)
            ws.private_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=ws.private_dir, prefix="verify-") as temporary:
                backup_crypto.open_tree(sealer, copy, Path(temporary))
                _same_database(ws.db_path, backup_database(Path(temporary)))
    except (RestoreError, backup_crypto.BackupKeyError, backup_crypto.BackupDamaged) as err:
        raise ValueError(f"the copy was written but doesn't check out, so it was not kept: {err}") from None
    for name in BACKUP_FOLDERS:
        expected = min(counted.get(name, 0), _file_count(ws.root / name))
        if _file_count(copy / name) < expected:
            raise ValueError(f"the copy was written but its {name} folder isn't whole, so it was not kept")


def _same_database(original: Path, copy: Path) -> None:
    """The copy's database passes SQLite's own check and has every table the original has (a workspace with no tables
    yet is copied as it is)."""
    try:
        wanted = sqlite3.connect(original)
        try:
            tables = {row[0] for row in wanted.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            wanted.close()
        conn = _read_only(copy)
        try:
            verdict = [row[0] for row in conn.execute("PRAGMA integrity_check")]
            kept = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            conn.close()
    except sqlite3.Error as err:
        raise RestoreError(f"The backup's database can't be read ({err}).") from None
    if verdict != ["ok"]:
        raise RestoreError(f"The backup's database is damaged ({verdict[0]}).")
    if not tables <= kept:
        raise RestoreError("The backup's database is missing tables the workspace has.")


def _file_count(folder: Path) -> int:
    return sum(1 for p in folder.rglob("*") if p.is_file()) if folder.is_dir() else 0


def _database_copy(ws: Workspace, path: Path) -> None:
    """A consistent copy of the database at `path`, made with SQLite's online backup."""
    src = sqlite3.connect(ws.db_path)
    dst = sqlite3.connect(path)
    try:
        with dst:
            src.backup(dst)
    finally:
        src.close()
        dst.close()


def _copy(ws: Workspace, dest: Path) -> None:
    _database_copy(ws, dest / DB_NAME)
    for name in BACKUP_FOLDERS:
        if (ws.root / name).is_dir():
            shutil.copytree(ws.root / name, dest / name)


def _copy_encrypted(ws: Workspace, dest: Path, secret: str, owner: str) -> None:
    """The same copy with every file sealed. The database is copied to a temporary folder first (inside the workspace's
    private folder, which stays on this computer) and removed as soon as it is sealed. The manifest is written last,
    with the sealed list of every file sealed and the workspace that made the copy."""
    sealer, manifest = backup_crypto.create(secret)
    sealed = [DB_NAME]
    ws.private_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ws.private_dir, prefix="backup-") as temporary:
        plain = Path(temporary) / DB_NAME
        _database_copy(ws, plain)
        sealer.seal(plain, dest / DB_NAME, DB_NAME)
    for name in BACKUP_FOLDERS:
        if (ws.root / name).is_dir():
            sealed += backup_crypto.seal_tree(sealer, ws.root / name, dest / name, name)
    backup_crypto.write_manifest(dest, {**backup_crypto.with_inventory(sealer, manifest, sealed), "workspace": owner})


def _local_state(ws: Workspace, cfg: Config, now: datetime, encrypted: bool) -> BackupState:
    """The state while only the copy kept on this computer exists: quiet, unless the last try failed, the newest copy
    is older than `warn_after_hours`, or no copy has been made `warn_after_hours` after backups were first looked
    after. Not being off the computer yet is the setup line's to say, not a warning."""
    status = _load(ws)
    entry = status.get(LOCAL_KEY, {})
    success = entry.get("last_success")
    own = [(str(local_folder(ws, cfg.storage.backups)), folder_label(str(local_folder(ws, cfg.storage.backups))))]
    error = _plain(entry.get("last_error"), own)
    age = _hours(now, success) if success else None
    newest = round(age, 2) if age is not None else None
    since = status.get(SINCE_KEY)
    warn_after = cfg.storage.backups.warn_after_hours
    if error:
        message, problem = f"The last copy kept on this computer failed: {error}", "failed"
    elif age is not None and age > warn_after:
        message, problem = f"The newest copy kept on this computer is {_ago(age)}. That's overdue.", "overdue"
    elif age is None and since and _hours(now, since) > warn_after:
        message, problem = "No copy has been kept on this computer yet. That's overdue.", "never"
    else:
        message = "Backups: this computer only." + (f" The newest copy is {_ago(age)}." if age is not None else "")
        return BackupState(False, None, None, False, message, None, encrypted, newest_hours=newest, newest_at=success)
    return BackupState(
        False, None, None, True, message, error, encrypted, problem=problem, newest_hours=newest, newest_at=success
    )


def state(ws: Workspace, cfg: Config, now: datetime | None = None) -> BackupState:
    found = _state(ws, cfg, now)
    status = _load(ws)
    local = status.get(LOCAL_KEY, {})
    refused = local.get("last_error")
    newest_good = max(
        (s["last_success"] for t in cfg.storage.backups.targets if (s := status.get(t.path)) and s.get("last_success")),
        default="",
    )
    if (
        cfg.storage.backups.targets
        and settings_unreadable(refused)
        and (not newest_good or str(local.get("last_attempt") or "") > newest_good)
    ):
        # Settings that can't be read stop every copy, whatever a folder's last copy found. Without a folder the
        # local state says it already; a copy made after the refusal, in any folder, clears it, whichever place the
        # state found is about.
        return replace(
            found,
            needs_attention=True,
            message=f"The last copy failed: {refused}",
            last_error=refused,
            problem="failed" if newest_good else "never",
        )
    if place_asked(ws):
        return replace(
            found,
            needs_attention=True,
            message=PLACE_WAITING,
            last_error=PLACE_WAITING,
            place_asked=True,
            problem="failed" if found.last_success else "never",
        )
    if not key_pending(ws, cfg):
        return found
    # The wait is the one thing to say, whatever the last try or the schedule found.
    return replace(
        found,
        needs_attention=True,
        message=KEY_WAITING,
        last_error=KEY_WAITING,
        key_pending=True,
        problem="failed" if found.last_success else "never",
    )


def _state(ws: Workspace, cfg: Config, now: datetime | None = None) -> BackupState:
    now = now or datetime.now(UTC)
    targets = cfg.storage.backups.targets
    encrypted = bool(cfg.storage.backups.encrypt)
    if not targets:
        return _local_state(ws, cfg, now, encrypted)
    status = _load(ws)
    folder = folder_label(targets[0].path, targets[0].label)
    mine = str(local_folder(ws, cfg.storage.backups))
    places = [(t.path, folder_label(t.path, t.label)) for t in targets] + [(mine, folder_label(mine))]
    local_success = status.get(LOCAL_KEY, {}).get("last_success")
    here = f" A copy made {_ago(_hours(now, local_success))} is on this computer." if local_success else ""
    errors = [_plain(s["last_error"], places) for t in targets if (s := status.get(t.path)) and s.get("last_error")]
    successes = [s["last_success"] for t in targets if (s := status.get(t.path)) and s.get("last_success")]
    if not successes:
        missing = next((t for t in targets if not Path(t.path).expanduser().is_dir()), None)
        if missing is not None and errors:
            problem = "folder_missing"
            message = f"Backup folder missing: '{folder_label(missing.path, missing.label)}' not found." + here
        else:
            problem = None
            why = f" The last try failed: {errors[0]}" if errors else ""
            lead = f"The backup to '{folder}' hasn't worked yet." if local_success else "No successful backup yet."
            message = lead + why + here
        return BackupState(
            True,
            None,
            None,
            True,
            message,
            errors[0] if errors else None,
            encrypted,
            place=folder_label(missing.path, missing.label) if problem == "folder_missing" else None,
            problem=problem,
            folder=folder,
            newest_hours=round(_hours(now, local_success), 2) if local_success else None,
            newest_at=local_success,
        )
    newest_at = max([*successes, *([local_success] if local_success else [])])
    newest = round(min(_hours(now, x) for x in [*successes, *([local_success] if local_success else [])]), 2)
    every = cfg.storage.backups.every_hours
    warn_after = cfg.storage.backups.warn_after_hours
    named = len(targets) > 1
    worst: tuple[tuple[float, float], BackupState] | None = None
    for target in targets:
        entry = status.get(target.path, {})
        success, warning = entry.get("last_success"), entry.get("last_warning")
        error = _plain(entry.get("last_error"), places)
        age = (now - datetime.fromisoformat(success)).total_seconds() / 3600 if success else None
        name = folder_label(target.path, target.label)
        place = name if named else None
        gone = bool(error) and not Path(target.path).expanduser().is_dir()
        if age is None:
            if not error:
                continue  # a place added just now, not tried yet: the schedule tries it, and it isn't a failure
            if gone:
                problem, rank = "folder_missing", 4.0
                message = f"Backup folder missing: '{name}' not found.{here}"
            else:
                problem, rank = "never", 4.0
                message = f"{place}: no successful backup yet. The last try failed: {error}"
        elif age > warn_after:
            problem, rank = "overdue", 3.0
            message = f"Backed up {_ago(age)}. That's overdue."
        elif error and age > every:
            if gone:
                problem, rank = "folder_missing", 2.0
                message = f"Backup folder missing: '{name}' not found.{here}"
            else:
                problem, rank = "failed", 2.0
                message = f"The last backup failed ({error}); the one before it was {_ago(age)}."
        elif warning:
            problem, rank = "smaller", 1.0
            message = warning + "."
        else:
            continue
        if place and not message.startswith(place) and problem != "folder_missing":
            message = f"{place}: {message}"
        found = BackupState(
            True,
            success,
            round(age, 2) if age is not None else None,
            True,
            message + (" Encrypted." if encrypted else ""),
            error,
            encrypted,
            place if named or problem == "folder_missing" else None,
            problem,
            folder,
            newest,
            newest_at,
        )
        # The place that has gone longest without a copy is the one the person is told about.
        weight = (rank, age or 0.0)
        if worst is None or weight > worst[0]:
            worst = (weight, found)
    if worst is not None:
        return worst[1]
    last = max(successes)
    age = (now - datetime.fromisoformat(last)).total_seconds() / 3600
    message = f"Backed up {_ago(age)}." + (" Encrypted." if encrypted else "")
    return BackupState(
        True,
        last,
        round(age, 2),
        False,
        message,
        errors[0] if errors else None,
        encrypted,
        folder=folder,
        newest_hours=newest,
        newest_at=newest_at,
    )


@dataclass(frozen=True)
class TargetState:
    """One place backups go: its folder, what the person called it, whether the folder is there now, and how its last
    try went."""

    path: str
    label: str
    reachable: bool
    last_success: str | None
    last_error: str | None


@dataclass(frozen=True)
class Copy:
    """One dated backup found in a target: the folder it is in, when it was made (from its name) and whether it is
    encrypted."""

    target: str
    path: str
    name: str
    made_at: str | None
    encrypted: bool
    #: Kept on this computer rather than in a place the person chose.
    local: bool = False
    #: Made before copies named the workspace that made them, so it is only taken for this workspace's by its name.
    owner_unchecked: bool = False


@dataclass(frozen=True)
class Overview:
    """Everything the Backups page says, read from the settings and the folders themselves: `schedule` is whether
    backups are made on their own now (the setting is on and there is somewhere to put them), `switch` the setting
    itself."""

    state: BackupState
    targets: list[TargetState]
    copies: list[Copy]
    schedule: bool
    switch: bool
    #: The folder this computer keeps its own copies in, and how the last one went.
    local_path: str = ""
    local_last_success: str | None = None
    local_last_error: str | None = None


def _made_at(name: str) -> str | None:
    """When a backup folder named `<workspace>-YYYYMMDD-HHMMSS[-n]` was made, as an ISO time, or None."""
    found = _ANY_STAMP.fullmatch(name)
    try:
        return datetime.strptime(found.group(1), "%Y%m%d-%H%M%S").replace(tzinfo=UTC).isoformat() if found else None
    except ValueError:
        return None


def overview(ws: Workspace, cfg: Config, now: datetime | None = None, limit: int = 10) -> Overview:
    """The state of backups for the Backups page: the targets with how each last went, the newest dated copies found in
    them (at most `limit`), and whether backups run on their own."""
    settings = cfg.storage.backups
    status = _load(ws)
    mine = local_folder(ws, settings)
    places = [(t.path, folder_label(t.path, t.label)) for t in settings.targets] + [
        (str(mine), folder_label(str(mine)))
    ]
    targets, copies, seen = [], [], set()
    for target in settings.targets:
        base = Path(target.path).expanduser()
        entry = status.get(target.path, {})
        targets.append(
            TargetState(
                target.path,
                target.label,
                base.is_dir(),
                entry.get("last_success"),
                _plain(entry.get("last_error"), places),
            )
        )
        if not base.is_dir():
            continue
        own, unchecked = owned_copies(base, ws)
        for folder in reversed(sorted([*own, *unchecked], key=_order)):
            # A copy reached through two of the places (one inside the other, or the same folder twice) is listed once.
            real = folder.resolve()
            if real in seen:
                continue
            seen.add(real)
            copies.append(
                Copy(
                    target.label or target.path,
                    str(folder),
                    folder.name,
                    _made_at(folder.name),
                    backup_crypto.encrypted(folder),
                    owner_unchecked=folder in unchecked,
                )
            )
    if mine.is_dir():
        own, unchecked = owned_copies(mine, ws)
        for folder in sorted([*own, *unchecked], key=_order):
            if folder.resolve() not in seen:
                copies.append(
                    Copy(
                        "",
                        str(folder),
                        folder.name,
                        _made_at(folder.name),
                        backup_crypto.encrypted(folder),
                        True,
                        folder in unchecked,
                    )
                )
    copies.sort(key=lambda c: c.made_at or "", reverse=True)
    own = status.get(LOCAL_KEY, {})
    return Overview(
        state(ws, cfg, now),
        targets,
        copies[: max(0, limit)],
        settings.automatic,
        settings.automatic,
        str(mine),
        own.get("last_success"),
        _plain(own.get("last_error"), places),
    )


def _ago(hours: float) -> str:
    if hours < 1:
        return "less than an hour ago"
    if hours < 48:
        return f"{int(hours)} h ago"
    return f"{int(hours // 24)} days ago"


def _prune(base: Path, ws: Workspace, keep: int) -> None:
    """Remove this workspace's own finished copies (the ones that say it made them) beyond the newest `keep`, and
    nothing else in the folder: a copy whose owner can't be checked is never removed here."""
    mine, _ = owned_copies(base, ws)
    for old in mine[:-keep]:
        shutil.rmtree(old, ignore_errors=True)


def _remove_unfinished(base: Path, ws: Workspace) -> None:
    """Remove the copies that an earlier run left unfinished and that say this workspace made them; one that names no
    owner is left in place."""
    for folder in unfinished_copies(base, ws, owned_only=True):
        shutil.rmtree(folder, ignore_errors=True)


def _load(ws: Workspace) -> dict[str, Any]:
    path = ws.private_dir / STATUS_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(ws: Workspace, status: dict[str, Any]) -> None:
    write_whole(ws.private_dir / STATUS_FILE, json.dumps(status, indent=2, sort_keys=True) + "\n")


# ---- restoring a whole backup ----------------------------------------------------------------------------------------


class RestoreError(Exception):
    """A backup can't be made into a workspace; the message says why and nothing was written."""


class KeyNeeded(RestoreError):
    """The backup is encrypted and no key was given."""


@dataclass(frozen=True)
class Restored:
    workspace: Workspace
    records: int
    ledger: int
    #: Whether the copy listed its files and every one was there. False for a copy made before copies listed them:
    #: it was restored, but nothing could tell whether it was whole, and `note` says so.
    checked: bool = True
    note: str = ""


def restore_backup(source: Path, target: Path, key: str | None = None) -> Restored:
    """Make a new workspace in `target` from one dated backup folder. The backup's database is checked first, the copy
    is made with SQLite's online backup, and the copy must open as a workspace. Locks held by the computer that made
    the backup are dropped, so the restored workspace opens here. An encrypted backup needs `key`, the secret it was
    made with: a missing one raises `KeyNeeded` and a wrong one is refused, before anything is written. Raises
    `RestoreError` and leaves the target as it was when anything fails; the source is only ever read."""
    source = Path(source).expanduser().resolve()
    target = Path(target).expanduser().resolve()
    database = backup_database(source)
    if not database.is_file():
        raise RestoreError(f"{source} isn't a backup of a workspace: it has no database.")
    sealer = _sealer(source, key)
    if target == source or source in target.parents:
        raise RestoreError("The new folder can't be inside the backup. Choose another folder.")
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise RestoreError(f"{target} isn't empty. Choose a new folder to restore into.")
    if sealer is None:
        _check_database(database)
    existed = target.is_dir()
    target.mkdir(parents=True, exist_ok=True)
    try:
        if sealer is None:
            listed = _check_listed_files(source)
            return _restore(source, target, owner_of(source), listed)
        # The opened copy lives in a temporary folder beside the new workspace and is removed whatever happens.
        with tempfile.TemporaryDirectory(dir=target.parent, prefix=".restore-") as temporary:
            opened = Path(temporary)
            try:
                listed = backup_crypto.open_tree(sealer, source, opened)
            except backup_crypto.BackupDamaged as err:
                raise RestoreError(f"The backup can't be restored: {err}.") from None
            _check_database(backup_database(opened))
            return _restore(opened, target, owner_of(source), listed)
    except Exception as err:
        _undo(target, existed)
        if isinstance(err, RestoreError):
            raise
        raise RestoreError(f"The backup couldn't be restored: {err}") from err


def _check_listed_files(source: Path) -> bool:
    """Refuse an unlocked copy that lost a file its own note lists. Returns whether it listed its files."""
    held = _origin(source).get("files")
    if not isinstance(held, list):
        return False
    if lost := sorted(n for n in held if isinstance(n, str) and not (source / n).is_file()):
        more = f" (and {len(lost) - 1} more)" if len(lost) > 1 else ""
        raise RestoreError(f"The backup can't be restored: {lost[0]} is missing from the backup{more}.")
    return True


def _sealer(source: Path, key: str | None) -> backup_crypto.Sealer | None:
    """The key for an encrypted backup folder; None for a backup that isn't encrypted."""
    if not backup_crypto.encrypted(source):
        return None
    if key is None or not key.strip():
        raise KeyNeeded("This backup is encrypted, so restoring it needs the key it was made with.")
    try:
        return backup_crypto.open_backup(source, key)
    except backup_crypto.BackupKeyError:
        raise RestoreError(
            "That key doesn't open this backup. Use the key the backup was made with; nothing was restored."
        ) from None
    except backup_crypto.BackupDamaged as err:
        raise RestoreError(f"The backup can't be restored: {err}.") from None


def _read_only(path: Path) -> sqlite3.Connection:
    """The backup's database, opened so that nothing is created or changed beside it."""
    return sqlite3.connect(f"{path.as_uri()}?immutable=1", uri=True)


def _check_database(path: Path) -> None:
    """Refuse a file that isn't a workspace's database or doesn't pass SQLite's own integrity check."""
    try:
        conn = _read_only(path)
        try:
            verdict = [row[0] for row in conn.execute("PRAGMA integrity_check")]
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            conn.close()
    except sqlite3.Error as err:
        raise RestoreError(f"The backup's database can't be read, so it can't be restored ({err}).") from None
    if verdict != ["ok"]:
        raise RestoreError(f"The backup's database is damaged, so it can't be restored ({verdict[0]}).")
    if not {"records", "ledger"} <= tables:
        raise RestoreError("The backup's database isn't a workspace's, so it can't be restored.")


def _restore(source: Path, target: Path, owner: str | None = None, listed: bool = True) -> Restored:
    from engine.storage import Store
    from engine.storage.export import commit_export, export_data

    src = _read_only(backup_database(source))
    dst = sqlite3.connect(target / DB_NAME)
    try:
        with dst:
            src.backup(dst)
        with dst:
            dst.execute("DELETE FROM leases")  # the old computer's hold on the workspace ends here
    finally:
        src.close()
        dst.close()
    for name in BACKUP_FOLDERS:
        if (source / name).is_dir():
            shutil.copytree(source / name, target / name)
    ws = Workspace(target)
    ws.config_dir.mkdir(exist_ok=True)
    ws.sources_dir.mkdir(exist_ok=True)
    if owner:
        # The restored workspace carries on as the one that made the copy, so its copies stay its own.
        ws.private_dir.mkdir(parents=True, exist_ok=True)
        write_whole(ws.private_dir / ID_FILE, owner + "\n")
    write_whole(target / ".gitignore", WORKSPACE_GITIGNORE)
    cfg = ws.config()  # the workspace's own settings must load, as they do for `thimbleby serve`
    store = Store(ws.db_path, cfg=cfg)
    try:
        records = sum(len(store.read().list(kind)) for kind in store.read().kinds())
        ledger = store.read().sql("SELECT COUNT(*) FROM ledger").fetchone()[0]
        ws.data_dir.mkdir(exist_ok=True)
        export_data(store, ws.data_dir)
    finally:
        store.close()
    if shutil.which("git"):
        try:
            subprocess.run(["git", "init", "-q", str(target)], check=True, capture_output=True)
            commit_export(target, "Restore from backup")
        except (OSError, subprocess.CalledProcessError):
            pass  # the workspace works without a history of its own
    return Restored(ws, records, ledger, listed, "" if listed else UNCHECKED_NOTE)


def _undo(target: Path, existed: bool) -> None:
    """Take away what a failed restore wrote: the folder if it was made here, else what was put in the empty folder."""
    if not existed:
        shutil.rmtree(target, ignore_errors=True)
        return
    for child in target.iterdir():
        if child.is_dir():
            shutil.rmtree(child, ignore_errors=True)
        else:
            child.unlink(missing_ok=True)
