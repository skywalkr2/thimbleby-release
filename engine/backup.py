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

import contextlib
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from engine import backup_crypto, update_offer, whats_new
from engine.config import Config, ConfigError, load_config
from engine.config.schema import FILES, BackupSettings
from engine.folders import remove as remove_folder
from engine.legacy_names import DB_NAME, backup_database
from engine.route_words import said
from engine.secrets import SecretError, resolve_secret
from engine.state_file import changing, put_in_place, write_whole
from engine.storage import StoreError
from engine.workspace import WORKSPACE_GITIGNORE, Workspace

#: The folders a backup holds beside its database, copied into a restored workspace.
BACKUP_FOLDERS = ("config", "sources", "files", "texts", "plugin-data")
#: The workspace's own overrides, copied too so a restored workspace keeps its private add-ons and prompts. A restore
#: from the screen replaces them only when the copy holds them: a copy made before they were copied never takes away
#: what the workspace has.
OVERRIDE_FOLDERS = ("plugins", "prompts")
COPIED_FOLDERS = (*BACKUP_FOLDERS, *OVERRIDE_FOLDERS)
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
    #: What is wrong with that place: failed, overdue, never, smaller or settings; None when all is well.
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
    #: With `problem` settings: why the settings in the newest copy can't be used as they are, in plain words.
    why: str | None = None


def unlocked(cfg: Config) -> bool:
    """Whether copies go to a folder the person chose and are not locked with a key. A copy kept on this computer
    alone is not a folder chosen, so it never counts."""
    return bool(cfg.storage.backups.targets) and not cfg.storage.backups.encrypt


def run_backup(
    ws: Workspace,
    cfg: Config,
    now: datetime | None = None,
    *,
    only_if: Callable[[], bool] | None = None,
    before: bool = False,
) -> dict[str, Any]:
    """Make a backup. With `only_if`, it is asked once the lock is held, so two callers that both found a backup wanted
    (the scheduled one and the first one made when a folder is chosen) make one copy between them, not two. With
    `before`, the copy is one made before a change, kept in its own small pool beside the daily ones."""
    with _RUNNING:
        if only_if is not None and not only_if():
            return _load(ws)
        return _run(ws, cfg, now or datetime.now(UTC), before=before)


def _unusable(config_dir: Path) -> tuple[Path, list[str]] | None:
    """The first settings file in the folder that doesn't load, with the settings in it that are why (none when the
    file can't be read at all); None when all of them load. A message may put a problem down to a file that isn't the
    one it is in (a setting that moved, named where it is now): then it is the one that doesn't load by itself."""
    try:
        load_config(config_dir, env={})
    except ConfigError as err:
        there = [config_dir / f"{name}.yaml" for name in FILES if (config_dir / f"{name}.yaml").is_file()]
        path = next((p for p in there if p.name == err.file), None) or next((p for p in there if _fails(p)), None)
        if path is None:
            raise
        return path, [key.removeprefix(f"{path.stem}.") for key in err.keys]
    return None


def _fails(path: Path) -> bool:
    """Whether a settings file fails to load with no other beside it."""
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".settings-") as folder:
        shutil.copy2(path, Path(folder) / path.name)
        try:
            load_config(Path(folder), env={})
        except ConfigError:
            return True
    return False


def settings_problem(config_dir: Path) -> str | None:
    """The settings file of a copy that can't be used as it is, with the settings that are why, or None. A restore of
    the copy still brings back the records and files, with that file set aside (`set_aside_unusable`)."""
    try:
        found = _unusable(config_dir)
    except ConfigError as err:
        return err.plain
    if found is None:
        return None
    path, keys = found
    return f"{path.name} ({', '.join(keys)})" if keys else path.name


def set_aside_unusable(config_dir: Path) -> list[str]:
    """Rename each settings file that doesn't load, so the rest load with its settings at their defaults and the file
    is still there to read. Returns one sentence per file, naming it, the settings and the name it is kept under."""
    said_of: list[str] = []
    while (found := _unusable(config_dir)) is not None:
        path, keys = found
        kept, n = path.with_name(f"{path.name}.set-aside"), 2
        while kept.exists():
            kept, n = path.with_name(f"{path.name}.set-aside-{n}"), n + 1
        put_in_place(path, kept)
        key = "routes.restore_settings_kept_aside" if keys else "routes.restore_settings_file_kept_aside"
        said_of.append(said(key, file=path.name, keys=", ".join(keys), kept=kept.name))
    return said_of


def run_everywhere(ws: Workspace, cfg: Config, now: datetime) -> dict[str, Any]:
    """A copy on this computer and one in every folder chosen, under one lock. Returns the status of each place."""
    with _RUNNING:
        _make_local(ws, cfg.storage.backups, now)
        return _run(ws, cfg, now)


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
    status = run_backup(ws, cfg, now, before=True)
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
    from that day. The first call in a process also removes the temporary copies a stopped backup left
    (`sweep_temporary`)."""
    sweep_temporary(ws)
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
#: What a copy made before a change says it is, so it is kept in its own small pool.
BEFORE = "before"
ID_FILE = "workspace-id"
#: A dated folder's name whatever the workspace's folder was called when it was made: `<name>-YYYYMMDD-HHMMSS[-n]`.
_ANY_STAMP = re.compile(r".+-(\d{8}-\d{6})(?:-(\d+))?")
#: Said when a copy doesn't list its files (made before copies did).
#: Said when a copy another workspace made is restored: sign-ins are kept outside a backup, at paths that belong to the
#: computer they were made on.
SIGN_INS_NOTE = "Sign-ins aren't kept in a backup, so enter them again after the restore."
ADD_ONS_LEFT_NOTE = (
    "Add-ons from that copy were left out, because it isn't locked and another workspace made it; add them again in "
    "Settings, Add-ons."
)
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
#: Written when a workspace is restored from a copy carrying the original's id: the copies made at another place may
#: be the original's, which still runs there, so deleting this workspace leaves them.
RESTORED_FILE = "workspace-restored"
#: Said in the status of every place while the question waits, and in the line Today shows.
PLACE_WAITING = (
    "This workspace was opened somewhere new, so nothing is copied until you say whether it was moved or copied."
)


def _here(ws: Workspace) -> str:
    return str(ws.root.resolve())


def place_id(ws: Workspace) -> str:
    """A short hash of where this workspace is, written into every copy it makes so a copy can say it was made at
    another place without the copy holding the path itself (a path has the person's account name in it)."""
    return hashlib.sha256(_here(ws).encode("utf-8")).hexdigest()[:16]


def made_elsewhere(folder: Path, ws: Workspace) -> bool:
    """Whether a finished copy says it was made while this workspace was at another place. A copy that names no place
    (made before copies did) is not said to be."""
    found = _origin(folder).get("place")
    return isinstance(found, str) and bool(found) and found != place_id(ws)


def leaves_copies_made_elsewhere(ws: Workspace) -> bool:
    """Whether deleting this workspace leaves the copies that say they were made at another place: it is yet to say
    whether it was moved or copied, or it was restored from a copy beside the original (answered Moved or not), so
    those copies may be the original's."""
    return place_asked(ws) or (ws.private_dir / RESTORED_FILE).is_file()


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


def other_copies(base: Path, ws: Workspace) -> list[Path]:
    """The finished copies in `base` that another workspace made, oldest first: the ones naming an owner that isn't
    this workspace, and the ones naming none whose dated name isn't this workspace's folder's (made before copies named
    their owner, so who made them is only a guess). They are listed so they can be restored from, never counted,
    pruned or deleted from here."""
    mine_id = workspace_id(ws)
    found = []
    for folder in sorted((p for p in base.iterdir() if p.is_dir()), key=_order):
        if not _ANY_STAMP.fullmatch(folder.name) or not backup_database(folder).is_file():
            continue
        owner = owner_of(folder)
        if (owner is not None and owner != mine_id) or (owner is None and not is_copy_of(folder.name, ws.root.name)):
            found.append(folder)
    return found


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


def used_earlier(ws: Workspace, settings: BackupSettings) -> list[Path]:
    """The folders a backup of this workspace succeeded in that the settings no longer name: the ones the status file
    still holds, and the folder beside the workspace once another keeps this computer's copies."""
    now = {t.path for t in settings.targets} | {LOCAL_KEY, SINCE_KEY}
    status = _load(ws)
    found = [Path(k).expanduser() for k, v in status.items() if k not in now and v.get("last_success")]
    beside = ws.root.with_name(f"{ws.root.name}-backups")
    if settings.local_folder.strip() and beside.is_dir():
        found.append(beside)
    return found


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


def _make_local(ws: Workspace, settings: BackupSettings, now: datetime, *, before: bool = False) -> dict[str, Any]:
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
        size, unusable = _write_copy(
            ws,
            base,
            now.strftime("%Y%m%d-%H%M%S"),
            secret,
            settings.local_keep,
            before=before,
            before_keep=settings.before_keep,
            needed=prev.get("size_bytes"),
        )
        entry = {
            "last_success": now.isoformat(),
            "last_attempt": now.isoformat(),
            "last_error": None,
            "size_bytes": size,
            "settings_problem": unusable,
            **_held(base, ws),
        }
        from engine import kept_copies

        with contextlib.suppress(OSError):  # the copy is made whatever becomes of the ones set aside
            kept_copies.prune(ws, settings, now)
    except Exception as err:  # any failure of one target is a failed try; the others are still made
        entry = {
            "last_success": prev.get("last_success"),
            "last_attempt": now.isoformat(),
            "last_error": str(err),
            "size_bytes": prev.get("size_bytes"),
            **{k: prev[k] for k in HELD_KEYS if k in prev},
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
    before: bool = False,
) -> dict[str, Any]:
    """Make a local copy under the same lock as every other backup. With `only_if`, it is asked once the lock is
    held. With `before`, it is a copy made before a change, kept in its own small pool."""
    with _RUNNING:
        if only_if is not None and not only_if():
            return _load(ws).get(LOCAL_KEY, {})
        return _make_local(ws, settings, now or datetime.now(UTC), before=before)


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
    entry = run_local(ws, settings, now, before=True)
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


def made_before_a_change(copy: Path) -> bool:
    """Whether a finished copy is one made before a change, which has its own share beside the daily ones."""
    return _origin(copy).get("kind") == BEFORE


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


def _run(ws: Workspace, cfg: Config, now: datetime, *, before: bool = False) -> dict[str, Any]:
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
            earlier = status.get(key, {}).get("size_bytes")
            size, unusable = _write_copy(
                ws,
                base,
                stamp,
                secret,
                cfg.storage.backups.keep,
                before=before,
                before_keep=cfg.storage.backups.before_keep,
                needed=earlier,
            )
            status[key] = {
                "last_success": now.isoformat(),
                "last_attempt": now.isoformat(),
                "last_error": None,
                "label": target.label,
                "size_bytes": size,
                "last_warning": _shrunk(earlier, size, cfg.storage.backups.shrink_percent),
                "settings_problem": unusable,
                **_held(base, ws),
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
                **{k: prev[k] for k in HELD_KEYS if k in prev},
            }
    _save(ws, status)
    return status


#: What a place's entry in the status file says about the copies it holds now: how many, and their bytes together.
HELD_KEYS = ("held_copies", "held_bytes")


def _held(base: Path, ws: Workspace) -> dict[str, int]:
    """How many of this workspace's own finished copies a folder holds and how much space they take."""
    mine, _ = owned_copies(base, ws)
    return {"held_copies": len(mine), "held_bytes": sum(_size(c) for c in mine)}


def _free_bytes(path: Path) -> int | None:
    """The free space of the disk a folder is on; None when it can't be told."""
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return None


def _make_room(base: Path, ws: Workspace, needed: int | None) -> None:
    """When the disk has less free space than the last copy took, remove this workspace's own oldest copies in the
    folder one at a time until there is room, always keeping the newest one."""
    if not needed:
        return
    mine, _ = owned_copies(base, ws)
    while len(mine) > 1 and (free := _free_bytes(base)) is not None and free < needed:
        remove_folder(mine.pop(0), ignore_errors=True)


def _write_copy(
    ws: Workspace,
    base: Path,
    stamp: str,
    secret: str | None,
    keep: int,
    *,
    before: bool = False,
    before_keep: int = 3,
    needed: int | None = None,
) -> tuple[int, str | None]:
    """Make one dated, verified copy of the workspace in the folder `base`, keep only the newest `keep` of this
    workspace's own daily copies there and the newest `before_keep` of the ones made before a change, and return the
    copy's size in bytes and why its settings can't be used as they are (`_verify`), or None. With less free space than
    the last copy (`needed`) took, the oldest copies go first. Never made while the person is yet to say whether the
    workspace was moved or copied."""
    if place_asked(ws):
        raise ValueError(PLACE_WAITING)
    _remove_unfinished(base, ws)
    _make_room(base, ws, needed)
    dest = _free_folder(base, f"{ws.root.name}-{stamp}")
    # The copy is made under a name no listing, pruning or restore takes for a backup, and given its dated name
    # only when it is whole: a copy that stops midway is never counted, offered or kept.
    building = base / f".{dest.name}.part"
    building.mkdir(exist_ok=False)
    counted = {name: _file_count(ws.root / name) for name in COPIED_FOLDERS}
    try:
        owner = workspace_id(ws)
        # Said first, so a copy that stops midway is known to be this workspace's and no other's.
        kind = {"kind": BEFORE} if before else {}
        if seen := whats_new.last_seen(ws):
            kind["seen"] = seen  # so a restored workspace doesn't open with news the person has read
        write_whole(building / ORIGIN, json.dumps({"workspace": owner, "place": place_id(ws), **kind}) + "\n")
        if secret is None:
            _copy(ws, building)
            _list_files(building, owner, place_id(ws), kind)
        else:
            _copy_encrypted(ws, building, secret, owner, place_id(ws), kind)
            (building / ORIGIN).unlink()  # a locked copy says it in its manifest; every other file stays sealed
        unusable = _verify(ws, building, secret, counted)
        size = _size(building)
        put_in_place(building, dest)
        (ws.private_dir / PLACE_ANSWER_FILE).unlink(missing_ok=True)  # a copy now stands on the answer: it is final
    except BaseException:
        remove_folder(building, ignore_errors=True)
        raise
    _prune(base, ws, keep, before_keep)
    return size, unusable


def _list_files(copy: Path, owner: str, place: str, kind: dict[str, str]) -> None:
    """Write an unlocked copy's note: the workspace that made it and every file it holds."""
    held = sorted(p.relative_to(copy).as_posix() for p in copy.rglob("*") if p.is_file() and p.name != ORIGIN)
    write_whole(copy / ORIGIN, json.dumps({"workspace": owner, "place": place, **kind, "files": held}, indent=1) + "\n")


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


def _verify(ws: Workspace, copy: Path, secret: str | None, counted: dict[str, int]) -> str | None:
    """Open a finished copy the way a restore would, so a copy that couldn't be restored fails the backup instead of
    standing as one: the database passes SQLite's own check, an encrypted copy opens with its key (every sealed file
    must authenticate), and every folder the workspace has is in the copy with its files. The app keeps working while
    it is copied, so a folder's count is the fewer of what it held before and after the copy. Returns why the copy's
    settings can't be used as they are, or None: the copy is kept, and Today says so."""
    try:
        if secret is None:
            _same_database(ws.db_path, backup_database(copy))
            unusable = settings_problem(copy / "config")
        else:
            sealer = backup_crypto.open_backup(copy, secret)
            ws.private_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=ws.private_dir, prefix="verify-") as temporary:
                backup_crypto.open_tree(sealer, copy, Path(temporary))
                _same_database(ws.db_path, backup_database(Path(temporary)))
                unusable = settings_problem(Path(temporary) / "config")
    except (RestoreError, backup_crypto.BackupKeyError, backup_crypto.BackupDamaged) as err:
        raise ValueError(f"the copy was written but doesn't check out, so it was not kept: {err}") from None
    for name in COPIED_FOLDERS:
        expected = min(counted.get(name, 0), _file_count(ws.root / name))
        if _file_count(copy / name) < expected:
            raise ValueError(f"the copy was written but its {name} folder isn't whole, so it was not kept")
    return unusable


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


def _kept(path: Path, root: Path) -> bool:
    """Whether a file of a folder is copied: what a program makes again by itself (compiled caches) is not."""
    return "__pycache__" not in path.relative_to(root).parts and path.suffix != ".pyc"


def _skipped(path: Path, root: Path) -> bool:
    return not _kept(path, root)


def _file_count(folder: Path) -> int:
    return sum(1 for p in folder.rglob("*") if p.is_file() and _kept(p, folder)) if folder.is_dir() else 0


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
    for name in COPIED_FOLDERS:
        if (ws.root / name).is_dir():
            shutil.copytree(ws.root / name, dest / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def _copy_encrypted(ws: Workspace, dest: Path, secret: str, owner: str, place: str, kind: dict[str, str]) -> None:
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
    for name in COPIED_FOLDERS:
        if (ws.root / name).is_dir():
            sealed += backup_crypto.seal_tree(sealer, ws.root / name, dest / name, name, skip=_skipped)
    backup_crypto.write_manifest(
        dest, {**backup_crypto.with_inventory(sealer, manifest, sealed), "workspace": owner, "place": place, **kind}
    )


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
    found = _stated(ws, cfg, now)
    if found.needs_attention:
        return found
    # The newest copy is good, but holds settings a restore would have to set aside.
    entries = [e for e in _load(ws).values() if isinstance(e, dict) and e.get("last_success")]
    newest = max(entries, key=lambda e: str(e["last_success"]), default={})
    if why := newest.get("settings_problem"):
        message = f"{found.message} It holds settings that can't be used: {why}."
        return replace(found, needs_attention=True, message=message, problem="settings", why=str(why))
    return found


def _stated(ws: Workspace, cfg: Config, now: datetime | None = None) -> BackupState:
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
    #: How many of the workspace's copies the place held when its last copy was made, and their bytes together.
    held_copies: int | None = None
    held_bytes: int | None = None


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
    #: Dated copies in the chosen folders that another workspace made (a workspace on an earlier computer, say), newest
    #: first. They can be restored from; they are never this workspace's own.
    others: list[Copy] = field(default_factory=list)
    #: How many copies this computer holds of its own and their bytes together, as of the last one made.
    local_held_copies: int | None = None
    local_held_bytes: int | None = None


def made_at(name: str) -> str | None:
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
                entry.get("held_copies"),
                entry.get("held_bytes"),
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
                    made_at(folder.name),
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
                        made_at(folder.name),
                        backup_crypto.encrypted(folder),
                        True,
                        folder in unchecked,
                    )
                )
    copies.sort(key=lambda c: c.made_at or "", reverse=True)
    others: list[Copy] = []
    for target in settings.targets:
        base = Path(target.path).expanduser()
        if not base.is_dir():
            continue
        for folder in other_copies(base, ws):
            real = folder.resolve()
            if real in seen:
                continue
            seen.add(real)
            others.append(
                Copy(
                    target.label or target.path,
                    str(folder),
                    folder.name,
                    made_at(folder.name),
                    backup_crypto.encrypted(folder),
                    owner_unchecked=owner_of(folder) is None,
                )
            )
    others.sort(key=lambda c: c.made_at or "", reverse=True)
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
        others[: max(0, limit)],
        own.get("held_copies"),
        own.get("held_bytes"),
    )


def _ago(hours: float) -> str:
    if hours < 1:
        return "less than an hour ago"
    if hours < 48:
        return f"{int(hours)} h ago"
    return f"{int(hours // 24)} days ago"


def _prune(base: Path, ws: Workspace, keep: int, before_keep: int = 3) -> None:
    """Remove this workspace's own finished copies (the ones that say it made them) beyond the newest `keep` daily ones
    and the newest `before_keep` made before a change, each kind counted on its own so one never pushes the other out,
    and nothing else in the folder: a copy whose owner can't be checked is never removed here."""
    mine, _ = owned_copies(base, ws)
    before = [c for c in mine if made_before_a_change(c)]
    daily = [c for c in mine if c not in before]
    for old in [*daily[:-keep], *before[:-before_keep]]:
        remove_folder(old, ignore_errors=True)


#: The folders a copy in the making keeps in the workspace's private folder, in the clear: the database being sealed and
#: the opened copy being checked.
TEMPORARY_PREFIXES = ("verify-", "backup-")
_SWEPT: set[str] = set()


def sweep_temporary(ws: Workspace, *, once: bool = True) -> int:
    """Remove the temporary copies a backup that was stopped midway left in the private folder (a plain copy of the
    database, an opened copy under check). Done once per process for a workspace, under the backup lock, so one being
    made now is never taken. Returns how many were removed."""
    key = str(ws.root.resolve())
    if once and key in _SWEPT:
        return 0
    removed = 0
    with _RUNNING:
        _SWEPT.add(key)
        try:
            found = [p for p in ws.private_dir.iterdir() if p.is_dir() and p.name.startswith(TEMPORARY_PREFIXES)]
        except OSError:
            return 0
        for folder in found:
            remove_folder(folder, ignore_errors=True)
            removed += 0 if folder.exists() else 1
    return removed


def _remove_unfinished(base: Path, ws: Workspace) -> None:
    """Remove the copies that an earlier run left unfinished and that say this workspace made them; one that names no
    owner is left in place."""
    for folder in unfinished_copies(base, ws, owned_only=True):
        remove_folder(folder, ignore_errors=True)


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


def restore_backup(source: Path, target: Path, key: str | None = None, *, database: Path | None = None) -> Restored:
    """Make a new workspace in `target` from one dated backup folder. The backup's database is checked first, the copy
    is made with SQLite's online backup, and the copy must open as a workspace. Locks held by the computer that made
    the backup are dropped, so the restored workspace opens here. An encrypted backup needs `key`, the secret it was
    made with: a missing one raises `KeyNeeded` and a wrong one is refused, before anything is written. Raises
    `RestoreError` and leaves the target as it was when anything fails; the source is only ever read. `database` is read
    in place of an unencrypted source's own."""
    source = Path(source).expanduser().resolve()
    target = Path(target).expanduser().resolve()
    database = database or backup_database(source)
    if not database.is_file():
        raise RestoreError(f"{source} isn't a backup of a workspace: it has no database.")
    sealer = _sealer(source, key)
    _check_target(source, target)
    if sealer is None:
        check_database(database)
    existed = target.is_dir()
    target.mkdir(parents=True, exist_ok=True)
    try:
        if sealer is None:
            listed = _check_listed_files(source)
            return _restore(source, target, owner_of(source), listed, from_copy=source, database=database)
        # The opened copy lives in a temporary folder beside the new workspace and is removed whatever happens.
        with tempfile.TemporaryDirectory(dir=target.parent, prefix=".restore-") as temporary:
            opened = Path(temporary)
            try:
                found = backup_crypto.open_tree(sealer, source, opened)
            except backup_crypto.BackupDamaged as err:
                raise RestoreError(f"The backup can't be restored: {err}.") from None
            check_database(backup_database(opened))
            done = _restore(opened, target, owner_of(source), found.listed, from_copy=source)
            return replace(done, note=" ".join(x for x in (done.note, _ignored_note(found.ignored)) if x))
    except Exception as err:
        _undo(target, existed)
        if isinstance(err, RestoreError):
            raise
        raise RestoreError(f"The backup couldn't be restored: {err}") from err


def open_files(source: Path, target: Path, key: str | None = None) -> int:
    """Open an encrypted copy's files into a new or empty folder and make no workspace of them, for a copy this version
    can't restore. The source is only read. Returns how many files were opened; raises `RestoreError` (`KeyNeeded`)
    and leaves the target as it was when anything fails."""
    source, target = Path(source).expanduser().resolve(), Path(target).expanduser().resolve()
    sealer = _sealer(source, key)
    if sealer is None:
        raise RestoreError(f"{source} isn't an encrypted backup, so its files can be read where they are.")
    _check_target(source, target)
    existed = target.is_dir()
    try:
        target.mkdir(parents=True, exist_ok=True)
        backup_crypto.open_tree(sealer, source, target)
    except Exception as err:
        _undo(target, existed)
        raise RestoreError(f"The backup couldn't be opened: {err}.") from None
    return sum(1 for p in target.rglob("*") if p.is_file())


def _check_target(source: Path, target: Path) -> None:
    """Refuse a folder inside the copy, or one that holds anything."""
    if target == source or source in target.parents:
        raise RestoreError("The new folder can't be inside the backup. Choose another folder.")
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise RestoreError(f"{target} isn't empty. Choose a new folder to restore into.")


def _ignored_note(count: int) -> str:
    """What a restore says when it left files alone that the copy's folder held but the copy never made."""
    if not count:
        return ""
    return f"{count} file{' was' if count == 1 else 's were'} in the backup's folder but not part of it, so left out."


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


def check_database(path: Path) -> None:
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


def _restore(
    source: Path,
    target: Path,
    owner: str | None = None,
    listed: bool = True,
    from_copy: Path | None = None,
    database: Path | None = None,
) -> Restored:
    from engine.storage import Store
    from engine.storage.export import GIT_TIMEOUT_SECONDS, commit_export, export_data

    src = _read_only(database or backup_database(source))
    dst = sqlite3.connect(target / DB_NAME)
    try:
        with dst:
            src.backup(dst)
        with dst:
            dst.execute("DELETE FROM leases")  # the old computer's hold on the workspace ends here
    finally:
        src.close()
        dst.close()
    for name in COPIED_FOLDERS:
        if (source / name).is_dir():
            shutil.copytree(source / name, target / name)
    ws = Workspace(target)
    ws.config_dir.mkdir(exist_ok=True)
    ws.sources_dir.mkdir(exist_ok=True)
    # Whoever can write to a copy never chooses the program this computer updates to.
    update_offer.leave_out_deciding_keys(ws.config_dir)
    if owner:
        # The restored workspace carries on as the one that made the copy, so its copies stay its own.
        ws.private_dir.mkdir(parents=True, exist_ok=True)
        write_whole(ws.private_dir / ID_FILE, owner + "\n")
        # It carries the original's id, so until the person says whether this is the same workspace moved or a copy of
        # it, it counts as opened at a new place: nothing is copied or pruned, so it never takes the original's copies
        # for its own.
        write_whole(ws.private_dir / PLACE_FILE, f"restored from {from_copy or source}\n")
        write_whole(ws.private_dir / RESTORED_FILE, f"restored from {from_copy or source}\n")
    whats_new.carry_over(ws, _origin(from_copy or source).get("seen"))
    write_whole(target / ".gitignore", WORKSPACE_GITIGNORE)
    # The records are never locked behind a settings file: one that doesn't load is kept aside and said.
    aside = set_aside_unusable(ws.config_dir)
    with _restoring(target):
        store = Store(ws.db_path, cfg=ws.config())
    try:
        records = sum(len(store.read().list(kind)) for kind in store.read().kinds())
        ledger = store.read().sql("SELECT COUNT(*) FROM ledger").fetchone()[0]
        ws.data_dir.mkdir(exist_ok=True)
        export_data(store, ws.data_dir)
    finally:
        store.close()
    if shutil.which("git"):
        try:
            subprocess.run(
                ["git", "init", "-q", str(target)], check=True, capture_output=True, timeout=GIT_TIMEOUT_SECONDS
            )
            commit_export(target, "Restore from backup")
        except (OSError, subprocess.SubprocessError):
            # The workspace works without a history of its own; the next export's commit adds what this one didn't.
            (target / ".git" / "index.lock").unlink(missing_ok=True)
    return Restored(ws, records, ledger, listed, " ".join([*([] if listed else [UNCHECKED_NOTE]), *aside]))


#: The folders a restore is making now.
_BEING_RESTORED: set[Path] = set()


@contextlib.contextmanager
def _restoring(target: Path) -> Iterator[None]:
    _BEING_RESTORED.add(target)
    try:
        yield
    finally:
        _BEING_RESTORED.discard(target)


def being_restored(root: Path) -> bool:
    """Whether a restore is making this workspace now: the backup it comes from is its copy, so none is made first."""
    return Path(root) in _BEING_RESTORED


def _undo(target: Path, existed: bool) -> None:
    """Take away what a failed restore wrote: the folder if it was made here, else what was put in the empty folder."""
    if not existed:
        remove_folder(target, ignore_errors=True)
        return
    for child in target.iterdir():
        if child.is_dir():
            remove_folder(child, ignore_errors=True)
        else:
            child.unlink(missing_ok=True)
