"""Restoring a backup copy over this workspace from the screen (design 5.0).

A restore happens in two steps, so the running app never has its own files replaced under it:

1. Staging. `stage` makes the workspace as it was in the chosen copy with `restore_backup` (the one function that
   reads a backup), into the workspace's private folder (`restore-pending/`), and writes a marker file last. Nothing in
   the workspace changes, and the app asks for a restart, which the person starts.
2. The swap, at the next start, before anything opens the workspace (`swap_pending`). What the workspace holds that a
   restore writes (`REPLACED`) is renamed into `before-restore/<time>/`, then the restored files are renamed into place.
   Only renames, on the same disk, so nothing is copied and nothing is deleted; what `before-restore/` holds goes by
   the rule of copies made before a change (`engine/kept_copies.py`), the newest ones always kept. A step that fails is
   undone, the staged restore stays as it was, and the workspace starts as it was, with a note that Today shows. When
   it can't be undone the folder holds part of a workspace, and nothing opens it (`HalfRestored`) until a later start
   has finished the restore or put everything back. The plan is written before the first rename, so a start after
   the computer stopped midway finishes the same plan rather than making a new one.

`stage_put_back` stages the newest `before-restore/` folder the same way, so the person can go back. A short note in
the private folder (`restore-note.json`) says how the last swap went; Today shows it until the person dismisses it.
"""

from __future__ import annotations

import contextlib
import json
import shutil
import sqlite3
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from engine.backup import (
    ADD_ONS_LEFT_NOTE,
    BACKUP_FOLDERS,
    OVERRIDE_FOLDERS,
    SIGN_INS_NOTE,
    KeyNeeded,
    RestoreError,
    restore_backup,
)
from engine.backup_crypto import encrypted
from engine.folders import remove as remove_folder
from engine.legacy_names import backup_database, db_names, private_dir
from engine.state_file import put_in_place, write_whole
from engine.workspace import HalfRestored, Workspace

PENDING = "restore-pending"
STAGING = "restore-staging"
SETTLED = "restore-settled"
READY = "READY"
KEPT = "before-restore"
NOTE = "restore-note.json"
PLAN = "PLAN.json"
DONE = "DONE"
#: Kinds of staged restore: a backup copy, or the files kept aside by an earlier restore.
BACKUP = "backup"
PUT_BACK = "put_back"
#: The states a note can be in.
RESTORED = "restored"
NOT_RESTORED = "not_restored"
#: Not everything could be put back, so the folder holds part of a workspace. Today never shows it: nothing opens the
#: workspace then.
PART_WAY = "part_way"

#: What `restore_backup` writes into its target and the workspace holds too: the database with its side files, the
#: folders a backup holds, and the readable export it regenerates. All of it is set aside at the swap, so the workspace
#: is the copy's and nothing of the later one is mixed in. A name the copy lacks (a copy made before any file was added)
#: is set aside too: the workspace had none then.
REPLACED = (*db_names(), *BACKUP_FOLDERS, "data")
#: What it writes for the workspace's own history, and the workspace's own add-ons and prompts. These are replaced only
#: when the restored workspace has them (it has no history of its own where git isn't installed, and a copy made before
#: add-ons and prompts were copied has none), so a workspace is never left without what the copy didn't hold.
REPLACED_WHEN_RESTORED = (".gitignore", ".git", *OVERRIDE_FOLDERS)

Move = Callable[[Path, Path], None]
Plan = list[tuple[Path, Path]]


def _move(source: Path, target: Path) -> None:
    put_in_place(source, target)


@dataclass(frozen=True)
class Pending:
    """A staged restore: where it came from, the moment the workspace goes back to, and what it holds."""

    source: str
    made_at: str | None
    staged_at: str
    kind: str
    records: int
    ledger: int
    #: Said when the copy couldn't be checked for completeness (made before copies listed their files).
    note: str = ""
    #: What was made ready, by name: how many files, and how many bytes. None from a version that didn't note it.
    holds: dict[str, list[int]] | None = None


def _held(staged: Path) -> dict[str, list[int]]:
    """What a staged restore holds of what the swap puts in place: files and bytes of each name."""
    held = {}
    for name in (*REPLACED, *REPLACED_WHEN_RESTORED):
        path = staged / name
        if path.exists():
            files = [p for p in path.rglob("*") if p.is_file()] if path.is_dir() else [path]
            held[name] = [len(files), sum(p.stat().st_size for p in files)]
    return held


def _stamp(now: datetime) -> str:
    return now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def blocked(cfg: Any) -> str | None:
    """Why a restore can't be made from the screen now, or None. With a synced folder set up, the next start compares
    this computer's history with the folder's, finds the restored one older, and loads the folder's over it, so the
    restore would be undone without a word."""
    if str(cfg.storage.sync.folder).strip():
        return (
            "This workspace is kept in a synced folder, which would bring back the newer copy at the next start and "
            "undo the restore. Turn the synced folder off first, or restore into a new workspace."
        )
    return None


def pending(ws: Workspace) -> Pending | None:
    """The staged restore waiting for the next start, or None."""
    return _read_ready(ws.private_dir / PENDING / READY)


def _read_ready(path: Path) -> Pending | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return Pending(**{k: data[k] for k in Pending.__dataclass_fields__ if k in data})
    except (OSError, ValueError, TypeError, KeyError):
        return None


def stage(
    ws: Workspace,
    source: Path,
    key: str | None = None,
    *,
    made_at: str | None = None,
    kind: str = BACKUP,
    now: datetime | None = None,
    other_workspace: bool = False,
    database: Path | None = None,
) -> Pending:
    """Make the workspace as it was in `source` (a dated backup folder, or a folder kept aside) ready to be swapped in
    at the next start. Raises `RestoreError` (`KeyNeeded` for a missing key) with the plain reason, and leaves nothing
    behind. An earlier staged restore is replaced only once this one is made. `database` is read in place of the copy's
    own (a set-aside one with its log folded in)."""
    now = now or datetime.now(UTC)
    private = ws.private_dir
    staging, ready = private / STAGING, private / PENDING
    remove_folder(staging, ignore_errors=True)
    try:
        private.mkdir(parents=True, exist_ok=True)
        restored = restore_backup(source, staging, key, database=database)
        notes = [restored.note, SIGN_INS_NOTE if other_workspace else ""]
        if other_workspace and not encrypted(source) and (staging / "plugins").exists():
            # Add-on code runs inside the app. From a copy another workspace made, it comes only when the copy is
            # locked: anyone who can write to an unlocked copy's folder could have changed it.
            remove_folder(staging / "plugins")
            notes.append(ADD_ONS_LEFT_NOTE)
        (ready / READY).unlink(missing_ok=True)  # an earlier one stops being ready before it goes
        if ready.exists():
            remove_folder(ready)
        put_in_place(staging, ready)
        found = Pending(
            str(source),
            made_at,
            now.astimezone(UTC).isoformat(),
            kind,
            restored.records,
            restored.ledger,
            " ".join(x for x in notes if x),
            _held(ready),
        )
        write_whole(ready / READY, json.dumps(asdict(found), indent=2) + "\n")
    except RestoreError:
        remove_folder(staging, ignore_errors=True)
        raise
    except OSError as err:
        remove_folder(staging, ignore_errors=True)
        raise RestoreError(f"The restore couldn't be made ready: {err.strerror or err}.") from None
    _clear_failure(private)
    return found


def cancel(ws: Workspace) -> bool:
    """Remove a staged restore. Returns whether there was one."""
    ready = ws.private_dir / PENDING
    found = ready.exists()
    (ready / READY).unlink(missing_ok=True)
    remove_folder(ready, ignore_errors=True)
    remove_folder(ws.private_dir / STAGING, ignore_errors=True)
    _clear_failure(ws.private_dir)
    return found


def kept_folders(ws: Workspace) -> list[Path]:
    """The folders of files set aside by earlier restores whose swap finished, oldest first."""
    base = ws.private_dir / KEPT
    return sorted(p for p in base.glob("*") if (p / DONE).is_file()) if base.is_dir() else []


def stage_put_back(ws: Workspace, now: datetime | None = None) -> Pending:
    """Stage the newest set-aside folder as the next restore, so the workspace goes back to how it was before the last
    one. Raises `RestoreError` when nothing was set aside."""
    kept = kept_folders(ws)
    if not kept:
        raise RestoreError("Nothing was set aside by an earlier restore, so there is nothing to put back.")
    newest = kept[-1]
    at = json.loads((newest / DONE).read_text(encoding="utf-8")).get("at")
    settled = ws.private_dir / SETTLED
    remove_folder(settled, ignore_errors=True)
    try:
        database = _settled(backup_database(newest), settled)
        return stage(ws, newest, made_at=at, kind=PUT_BACK, now=now, database=database)
    finally:
        remove_folder(settled, ignore_errors=True)


NOT_SETTLED = (
    "What was there before couldn't be read whole, so nothing was put back and nothing was changed. If another program "
    "has those files open, close it, then try again."
)


def _settled(database: Path, into: Path) -> Path:
    """A copy, in the folder `into`, of a set-aside database with its write-ahead log folded in, so the restore, which
    reads the database file alone, has everything. The set-aside folder is only read. Raises `RestoreError` when the
    copy can't be shown to be whole: a file changed while it was read, or the log wasn't folded in completely."""
    log = Path(f"{database}-wal")

    def state() -> list[tuple[int, int] | None]:
        found = [p.stat() if p.exists() else None for p in (database, log)]
        return [(s.st_size, s.st_mtime_ns) if s else None for s in found]

    try:
        into.mkdir(parents=True)
        copy, copied_log = into / database.name, into / log.name
        before = state()
        shutil.copyfile(database, copy)
        if before[1] is not None:
            shutil.copyfile(log, copied_log)
        if state() != before:
            raise RestoreError(NOT_SETTLED)
        conn = sqlite3.connect(copy)
        try:
            busy, _, _ = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        finally:
            conn.close()
        if busy or (copied_log.exists() and copied_log.stat().st_size):
            raise RestoreError(NOT_SETTLED)
    except (OSError, sqlite3.Error) as err:
        raise RestoreError(f"{NOT_SETTLED} ({getattr(err, 'strerror', None) or err})") from None
    return copy


# ---- the swap, at the start ------------------------------------------------------------------------------------------


def swap_pending(root: Path, now: datetime | None = None, move: Move = _move) -> str | None:
    """Before anything opens the workspace at `root`: put a staged restore in place. Returns None when none is staged,
    `RESTORED` when it was swapped in, `NOT_RESTORED` when a step failed (everything is back as it was, the staged
    restore stays, and the note says why), and `PART_WAY` when a step failed and not everything could be put back: what
    is in the folder is then only part of a workspace, which nothing may open, and the next start tries again. Never
    raises."""
    private = private_dir(root)
    staged = private / PENDING
    ready = staged / READY
    now = now or datetime.now(UTC)
    kept: Path | None = None
    plan: Plan = []
    found = _read_ready(ready)
    made_at = found.made_at if found else None
    try:
        kept, plan = _unfinished(root)
        if kept is None and not ready.is_file():
            return None
        if (done := _finished_as(root, found)) is not None:
            kept = done  # the computer stopped after the last rename: only the tidying up is left
        else:
            if kept is None:
                if found is None or not backup_database(staged).is_file():
                    raise RestoreError("The restored copy is incomplete.")
                if found.holds is not None and _held(staged) != found.holds:
                    raise RestoreError("Part of the restored copy is missing or changed since it was made ready.")
                kept, plan = _plan(root, staged, now)
            _carry_out(plan, kept, move)
            _keep_this_computers(root, kept)
            _write_done(kept, now, found)
    except Exception as err:
        if not isinstance(err, _PlanUnreadable) and _undo(plan, kept, move):
            _note(private, NOT_RESTORED, made_at, reason=_reason(err))
            return NOT_RESTORED
        stranded = err.folder if isinstance(err, _PlanUnreadable) else kept
        _note(private, PART_WAY, made_at, kept=str(stranded), reason=_reason(err, stranded))
        return PART_WAY
    # The note first and the marker after it, so a stop between them is tidied up at the next start, by `DONE`.
    _note(private, RESTORED, made_at, kept=str(kept), kind=found.kind if found else None)
    with contextlib.suppress(OSError):
        ready.unlink(missing_ok=True)
        remove_folder(staged, ignore_errors=True)
    return RESTORED


def swap_before_open(ws: Workspace) -> tuple[str | None, Note | None]:
    """The one call every start makes before it opens the workspace (the command line's `serve`, the installed app's
    start, and each restart of the installed app): swap in a staged restore. Returns what `swap_pending` returned and,
    when a swap was tried, the note saying how it went. Raises `HalfRestored` when the folder is left with part of its
    files: nothing may open it, and the next start tries again."""
    swapped = swap_pending(ws.root)
    told = note(ws) if swapped else None
    if swapped == PART_WAY:
        raise half_restored(ws.root) or HalfRestored(told.reason if told and told.reason else HALF, ws.private_dir)
    return swapped, told


HALF = (
    "A restore of this workspace stopped part way, so nothing opens it until it is finished. Nothing was deleted. "
    "Start Thimbleby to finish the restore."
)


def half_restored(root: Path) -> HalfRestored | None:
    """The refusal for a workspace whose restore stopped part way, or None: some of its files are set aside
    and the copy's aren't all in. Reads the folder only."""
    try:
        kept, _ = _unfinished(root, tidy=False)
    except _PlanUnreadable as err:
        kept = err.folder
    if kept is None:
        return None
    told = note(Workspace(root))
    said = told.reason if told is not None and told.state == PART_WAY and told.reason else HALF
    return HalfRestored(said, kept)


def _keep_this_computers(root: Path, kept: Path) -> None:
    """The settings that belong to this computer (where its backups go, how it serves, its updates) stay as they were:
    the restored copy's own are replaced by the ones set aside, as the synced folder's handover keeps them
    (`handover.PER_COMPUTER`). The set-aside folder keeps its copy."""
    from engine.handover import PER_COMPUTER

    for name in sorted(PER_COMPUTER):
        mine = kept / "config" / name
        if mine.is_file() and (root / "config").is_dir():
            write_whole(root / "config" / name, mine.read_text(encoding="utf-8"))  # small settings files, rewritten


def _write_done(kept: Path, now: datetime, found: Pending | None) -> None:
    """Mark the swap finished, naming the staged restore it was, so a start after this never swaps it in again."""
    done = {
        "at": now.astimezone(UTC).isoformat(),
        "made_at": found.made_at if found else None,
        "staged_at": found.staged_at if found else None,
    }
    write_whole(kept / DONE, json.dumps(done) + "\n")


def _finished_as(root: Path, found: Pending | None) -> Path | None:
    """The folder the staged restore `found` set the workspace's files aside in, when its swap was finished already."""
    if found is None:
        return None
    for folder in reversed(kept_folders(Workspace(root))):
        with contextlib.suppress(ValueError, AttributeError):
            if json.loads((folder / DONE).read_text(encoding="utf-8")).get("staged_at") == found.staged_at:
                return folder
    return None


def _drop_plan(kept: Path) -> None:
    """After every rename was taken back: remove the plan, and the folder when it holds nothing else. Anything else in
    it is the person's and stays."""
    (kept / PLAN).unlink(missing_ok=True)
    if not any(kept.iterdir()):
        kept.rmdir()


class _PlanUnreadable(RestoreError):
    """The plan of a swap that was begun can't be read, so nothing says what was moved."""

    def __init__(self, folder: Path, why: str) -> None:
        super().__init__(f"its plan can't be read ({why})")
        self.folder = folder


def _unfinished(root: Path, tidy: bool = True) -> tuple[Path | None, Plan]:
    """The plan of a swap that moved files and didn't finish, with its folder, or None. It is carried on rather than
    planned again. A plan that moved nothing (yet) is no swap: `tidy` removes it. A folder that can't be looked into may
    hold one, and one that holds a workspace's files with no plan that names them held one, so neither is taken for
    none: it raises `_PlanUnreadable`."""
    looked_at = private_dir(root) / KEPT
    try:
        folders = sorted(looked_at.iterdir()) if _here(looked_at) else []
        for looked_at in folders:  # noqa: B020 - names the folder a refusal is about
            if _here(looked_at / DONE):
                continue
            plan: Plan = []
            if _here(looked_at / PLAN):
                named = json.loads((looked_at / PLAN).read_text(encoding="utf-8"))
                plan = [(root / a, root / b) for a, b in named]
            aside = {looked_at / n for n in (*REPLACED, *REPLACED_WHEN_RESTORED) if _here(looked_at / n)}
            if aside - {target for _, target in plan}:
                raise ValueError  # files of the workspace are in it, and nothing says how they came there
            if not _here(looked_at / PLAN):
                continue
            if _moved(plan, looked_at):
                return looked_at, plan
            if tidy:
                _drop_plan(looked_at)
    except (OSError, ValueError, TypeError) as err:
        raise _PlanUnreadable(looked_at, getattr(err, "strerror", None) or "damaged") from None
    return None, []


def _plan(root: Path, staged: Path, now: datetime) -> tuple[Path, Plan]:
    """The renames of one swap, in order: what the workspace holds aside first, then the restored files in. The plan is
    written before the first one is made, by names inside the workspace folder, so it holds when the folder is moved."""
    base = private_dir(root) / KEPT
    kept = base / _stamp(now)
    n = 2
    while kept.exists():
        kept = base / f"{_stamp(now)}-{n}"
        n += 1
    names = [n for n in REPLACED if _here(root / n)]
    names += [n for n in REPLACED_WHEN_RESTORED if (staged / n).exists() and (root / n).exists()]
    plan = [(root / n, kept / n) for n in names]
    plan += [(staged / n, root / n) for n in (*REPLACED, *REPLACED_WHEN_RESTORED) if (staged / n).exists()]
    kept.mkdir(parents=True)
    listed = [[a.relative_to(root).as_posix(), b.relative_to(root).as_posix()] for a, b in plan]
    write_whole(kept / PLAN, json.dumps(listed, indent=1) + "\n")
    return kept, plan


def _here(path: Path) -> bool:
    """Whether something is there, a link included. What can't be looked at raises, and is never taken for missing."""
    try:
        path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    return True


def _split(plan: Plan, kept: Path) -> tuple[Plan, Plan]:
    """The plan's two halves: what is set aside, and what comes in."""
    return [s for s in plan if s[1].parent == kept], [s for s in plan if s[1].parent != kept]


def _carry_out(plan: Plan, kept: Path, move: Move) -> None:
    """Every rename of the plan that isn't made yet, wherever an earlier try stopped. A name is told by where its files
    are: once the restored one has left the staging folder, the one in the workspace is the restored one, not a file in
    the way. Two files that both want one place are a conflict nothing may be moved over."""
    asides, incoming = _split(plan, kept)
    arrived = {target for source, target in incoming if not _here(source) and _here(target)}
    for source, target in asides:
        if not _here(target):
            if _here(source):
                move(source, target)
        elif _here(source) and source not in arrived:
            raise RestoreError(f"{source.name} is already in the way.")
    for source, target in incoming:
        if not _here(source):
            if not _here(target):
                raise RestoreError(f"{target.name} is missing from the restored copy.")
        elif _here(target):
            raise RestoreError(f"{target.name} is already in the way.")
        else:
            move(source, target)


def _moved(plan: Plan, kept: Path) -> bool:
    """Whether any of the plan's renames is made and not taken back."""
    asides, incoming = _split(plan, kept)
    own = {source for source, _ in asides}
    return any(_here(t) for _, t in asides) or any(_here(t) and not _here(s) and t not in own for s, t in incoming)


def _undo(plan: Plan, kept: Path | None, move: Move) -> bool:
    """Take the renames made so far back, last first. Returns whether every one went back, with the plan gone. When a
    restored file won't leave, what was set aside stays there, whole, and none of it joins the restored files."""
    if kept is None:
        return True
    asides, incoming = _split(plan, kept)
    with contextlib.suppress(OSError):
        for source, target in [*reversed(incoming), *reversed(asides)]:
            if _here(target) and not _here(source):
                move(target, source)
    try:
        if _moved(plan, kept):
            return False
    except OSError:
        return False  # it can't be seen, so nothing says that all of it went back
    with contextlib.suppress(OSError):  # a plan that stays and moved nothing is tidied up at the next start
        _drop_plan(kept)
    return True


def _reason(err: Exception, stranded: Path | None = None) -> str:
    what = (err.strerror if isinstance(err, OSError) and err.strerror else str(err)).rstrip(".")
    what = what[:1].lower() + what[1:]
    if stranded is None:
        return f"The restore didn't happen, and your workspace is as it was: {what}."
    return (
        f"The restore stopped part way ({what}), and some files couldn't be put back. Thimbleby stays closed, so you "
        "don't go on with only part of your work. Nothing was deleted: what the restore replaces is kept in "
        f"{stranded}. Close other programs that may be using these files, then start Thimbleby again: it "
        "finishes the restore, or puts everything back."
    )


# ---- the note Today shows -------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Note:
    state: str
    made_at: str | None
    kept: str | None
    reason: str | None
    kind: str | None


def _note(
    private: Path,
    state: str,
    made_at: str | None,
    *,
    kept: str | None = None,
    reason: str | None = None,
    kind: str | None = None,
) -> None:
    body: dict[str, Any] = {"state": state, "made_at": made_at, "kept": kept, "reason": reason, "kind": kind}
    with contextlib.suppress(OSError):  # a missing note never undoes a swap
        write_whole(private / NOTE, json.dumps(body, indent=2) + "\n")


def note(ws: Workspace) -> Note | None:
    """How the last start's swap went, until the person dismisses it."""
    try:
        data = json.loads((ws.private_dir / NOTE).read_text(encoding="utf-8"))
        state = data["state"]
    except (OSError, ValueError, TypeError, KeyError):
        return None
    if state not in (RESTORED, NOT_RESTORED, PART_WAY):
        return None
    return Note(state, data.get("made_at"), data.get("kept"), data.get("reason"), data.get("kind"))


def dismiss(ws: Workspace) -> None:
    (ws.private_dir / NOTE).unlink(missing_ok=True)


def _clear_failure(private: Path) -> None:
    """A failed swap's note goes when the person stages another restore or cancels the one that failed."""
    try:
        if json.loads((private / NOTE).read_text(encoding="utf-8")).get("state") in (NOT_RESTORED, PART_WAY):
            (private / NOTE).unlink(missing_ok=True)
    except (OSError, ValueError, AttributeError):
        pass


__all__ = [
    "KeyNeeded",
    "RestoreError",
    "Pending",
    "Note",
    "stage",
    "stage_put_back",
    "cancel",
    "pending",
    "note",
    "dismiss",
    "swap_pending",
    "swap_before_open",
    "half_restored",
    "kept_folders",
]
