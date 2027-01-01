"""Handing a workspace between computers through the synced folder (design 5.0).

The folder's lease (`.cockpit/lease.json`) says which install holds the workspace, on which computer, its last
heartbeat, whether it was released, and how far its history goes. Opening checks it first: a fresh lease held by
another install refuses. Then the histories are compared, entry by entry of the ledger:
- the same: nothing to do;
- the folder's is longer and starts with this computer's: the folder is newer, so this computer's database is backed
  up and the folder's state loaded;
- this computer's is longer and starts with the folder's: this computer is newer, and the next write brings the
  folder up to date;
- neither starts with the other: both computers worked apart. Nothing loads; the person keeps one history and the
  other is saved as a backup.

A running app can be started while the histories are diverged: it works on this computer's own copy, writes nothing to
the folder, and shows the choice. The person's choice is only noted; it is carried out by `settle_chosen` before the
database is opened at the next start, with the same checks as `keep`.

Only files listed in the folder's manifest, with the hash it records, are ever loaded, so a folder still syncing or a
copy a sync service made on a conflict is never read. Storage and server settings stay per computer.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import re
import shutil
import socket
import sqlite3
import tempfile
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from engine import sync_lock
from engine.legacy_names import DB_NAME, OLD_TEMP_SUFFIX
from engine.state_file import changing, put_in_place, write_whole
from engine.sync import (
    INDEX,
    MACHINE,
    MANIFEST,
    TEMP_SUFFIX,
    _write_atomic,
    folder_problem,
    placement_problem,
    still_writing,
)

LEASE = f"{MACHINE}/lease.json"
#: The person's choice between diverged histories, kept on this computer until the next start carries it out.
CHOICE = "handover-choice"
#: In the same note: this computer's copy is kept because the folder's can't be read.
HERE_UNREAD = "here-unread"
#: Config files that describe one computer, never copied between them: where it keeps its copies, how it serves, and
#: where its updates come from and which keys sign them.
PER_COMPUTER = {"storage.yaml", "server.yaml", "updates.yaml"}


def per_computer(name: str) -> bool:
    """Whether a config file named by a folder is one of `PER_COMPUTER` on any system: some take a name in other
    letters, or with dots and spaces after it, for the same file."""
    return name.casefold().rstrip(". ") in PER_COMPUTER


class Refused(Exception):
    """The workspace can't be opened here now; the message says why and what to do."""


class Diverged(Refused):
    """Both computers changed the workspace apart; the person keeps one history."""


class Unreadable(Refused):
    """The folder's history can't be read now (a file that doesn't match its hash, won't unseal, isn't text or holds a
    line that isn't a whole entry); the message says why."""


@dataclass
class FolderLease:
    holder: str
    computer: str
    heartbeat: str
    released: bool = False
    ledger: int = 0  # how many ledger entries the folder's machine copy holds


@dataclass
class Opened:
    action: str  # off, unavailable, same, loaded, newer_here, first, held
    message: str = ""
    held: str = ""  # why a start is held: diverged, or unreadable (the folder's history can't be read)
    problem: str = ""  # for unreadable: the refusal's own words
    conflict_copies: list[str] = field(default_factory=list)
    backup: str | None = None
    kept: tuple[str, str] | None = None  # a start that carried out a choice: (which side, where the other was saved)


def install_id(ws: Any) -> str:
    """This install's own id, made once and kept with the workspace on this computer."""
    path = ws.private_dir / "install-id"
    with changing(path):
        if path.exists():
            return path.read_text(encoding="utf-8").strip()
        value = uuid.uuid4().hex
        write_whole(path, value + "\n")
        return value


def folder_of(cfg: Any) -> Path:
    return Path(cfg.storage.sync.folder).expanduser().resolve()


def read_lease(folder: Path) -> FolderLease | None:
    try:
        data = json.loads((folder / LEASE).read_text(encoding="utf-8"))
        return FolderLease(**{k: data[k] for k in FolderLease.__dataclass_fields__ if k in data})
    except (OSError, ValueError, TypeError, KeyError):
        return None


def write_lease(folder: Path, lease: FolderLease) -> None:
    _write_atomic(folder / LEASE, (json.dumps(asdict(lease), sort_keys=True, indent=1) + "\n").encode())


def take(ws: Any, cfg: Any, *, ledger: int, released: bool = False, now: datetime | None = None) -> None:
    """Write this install's lease into the folder (a heartbeat, or the release when it closes)."""
    stamp = (now or datetime.now(UTC)).isoformat()
    write_lease(folder_of(cfg), FolderLease(install_id(ws), socket.gethostname(), stamp, released, ledger))


def release(ws: Any, cfg: Any) -> None:
    """Mark this install's lease released, for commands that open the workspace only briefly."""
    take(ws, cfg, ledger=len(_local_ledger(ws)), released=True)


def held_elsewhere(ws: Any, cfg: Any, now: datetime | None = None) -> FolderLease | None:
    """The folder's lease when another install holds it and it is fresh, else None."""
    lease = read_lease(folder_of(cfg))
    if lease is None or lease.holder == install_id(ws) or lease.released:
        return None
    try:
        beat = datetime.fromisoformat(lease.heartbeat)
    except ValueError:
        return None
    stale = timedelta(minutes=cfg.storage.sync.lease_stale_after_minutes)
    return lease if (now or datetime.now(UTC)) - beat < stale else None


def conflict_copies(folder: Path) -> list[str]:
    """Files a sync service seems to have made on a conflict: in the machine copy, anything the manifest doesn't list;
    elsewhere, an unlisted file named like a listed one with something added ("name (1).md", "name-PC.md")."""
    manifest = _manifest(folder)
    listed = set(manifest) | {MANIFEST, LEASE, INDEX, f"{MACHINE}/outside.json", sync_lock.ENCRYPTION}
    stems: dict[str, set[str]] = {}
    for rel in manifest:
        head, _, name = rel.rpartition("/")
        stems.setdefault(head, set()).add(name.rsplit(".", 1)[0].casefold())
    found = []
    for path in sorted(folder.rglob("*")):
        if not path.is_file() or path.name.endswith((TEMP_SUFFIX, OLD_TEMP_SUFFIX)):
            continue
        rel = path.relative_to(folder).as_posix()
        if rel in listed:
            continue
        if rel.startswith(MACHINE + "/"):
            found.append(rel)
            continue
        head, _, name = rel.rpartition("/")
        stem = name.rsplit(".", 1)[0].casefold()
        added = any(stem != s and stem.startswith(s) and stem[len(s)] in " -_" for s in stems.get(head, ()))
        if added or "conflict" in stem:
            found.append(rel)
    return found


def _manifest(folder: Path) -> dict[str, str]:
    from engine.sync import read_manifest

    return read_manifest(folder)


STILL_COMING = "The synced folder is still bringing in changes from the other computer. Try again in a minute."
NOT_READABLE = (
    "The history file in the synced folder can't be read ({why}). Check that you may open that folder's files."
)
NEWER_THERE = (
    "The synced folder has changes from the other computer, so this copy wrote nothing to it. Quit Thimbleby here and "
    "open it again in a minute to load them."
)
COME = (
    "The other computer's changes have come to the synced folder, and this copy wrote nothing to it since. Restart "
    "Thimbleby to load them."
)
NOT_SET_ASIDE = (
    "What is in the synced folder couldn't be set aside ({why}), so nothing in it was replaced. Check that you may "
    "open that folder's files."
)
APART = (
    "This computer and the synced folder both have changes the other lacks, made while they couldn't sync. Nothing was "
    "loaded. Choose which to keep with `thimbleby sync keep --here` or `thimbleby sync keep --folder`; the other is "
    "saved as a backup."
)


def _listed(folder: Path, manifest: dict[str, str], prefix: str) -> dict[str, str]:
    """{path under prefix: hash} for every file there the folder's list names. Raises Refused for a name that would lead
    outside its place."""
    names = {}
    for rel, digest in manifest.items():
        if not rel.startswith(prefix):
            continue
        try:
            sync_lock.confined(folder, rel)
            name = rel[len(prefix) :]
            if prefix == f"{MACHINE}/sources/":
                sync_lock.check_source_name(name)
            elif prefix == f"{MACHINE}/files/":
                sync_lock.check_file_name(name)
        except sync_lock.UnsafeName as err:
            raise Refused(f"{err}. Nothing was loaded.") from None
        names[name] = digest
    return names


def _verified(folder: Path, prefix: str, wanted: str) -> bytes | None:
    """The bytes of the file `wanted` under prefix, None when the folder's list doesn't name it, once every file the
    list names there is what it says. Each file is read once, so what is given is what was checked. Raises Refused when
    one isn't: the folder is still bringing in changes."""
    found = None
    for name, digest in _listed(folder, _manifest(folder), prefix).items():
        try:
            raw = (folder / f"{prefix}{name}").read_bytes()
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
            raise Refused(STILL_COMING) from None
        except OSError as err:
            raise Refused(NOT_READABLE.format(why=err.strerror or type(err).__name__)) from None
        if hashlib.sha256(raw).hexdigest() != digest:
            raise Refused(STILL_COMING)
        if name == wanted:
            found = raw
    return found


def _copies(folder: Path, prefix: str, listed: dict[str, str], target: Path) -> dict[str, Path]:
    """{path under prefix: a copy of the file under `target`}, each copy matching its recorded hash. Raises Refused when
    one doesn't: the folder is still bringing in changes."""
    from engine.sync import copy_listed

    for name, digest in listed.items():
        if not copy_listed(folder / f"{prefix}{name}", target / name, digest):
            raise Refused(STILL_COMING)
    return {name: target / name for name in listed}


def _folder_ledger(folder: Path, cfg: Any) -> list[str] | None:
    raw = _verified(folder, f"{MACHINE}/export/", "ledger.jsonl")
    if raw is None:
        return None
    try:
        sealer = sync_lock.sealer_for(folder, cfg)
        if sealer is not None:
            raw = sealer.open_bytes(raw, f"{MACHINE}/export/ledger.jsonl")
    except (sync_lock.LockError, sync_lock.BackupDamaged) as err:
        raise Refused(f"The synced folder's history can't be opened: {err}. Nothing was loaded.") from None
    return _entries(raw)


def _entries(raw: bytes) -> list[str]:
    """The history's lines, each a whole entry. Raises Refused when they can't be read."""
    from engine.storage.store import json_lines

    try:
        lines = json_lines(raw.decode("utf-8"))
    except UnicodeDecodeError:
        raise Refused("The synced folder's history can't be read: it isn't text. Nothing was loaded.") from None
    for number, line in enumerate(lines, 1):
        try:
            json.loads(line)
        except ValueError:
            raise Refused(
                f"The synced folder's history can't be read: entry {number} isn't whole. Nothing was loaded."
            ) from None
    return lines


def _local_ledger(ws: Any) -> list[str]:
    from engine.storage.store import _ledger_row, dumps

    if not ws.db_path.exists():
        return []
    conn = sqlite3.connect(ws.db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute("SELECT * FROM ledger ORDER BY seq").fetchall()
    except sqlite3.OperationalError:
        rows = []
    finally:
        conn.close()
    return [dumps(_ledger_row(r)) for r in rows]


def _file_hashes(db_path: Path) -> dict[str, str]:
    """{file id: the hash of its bytes} for every file record in a database, removed ones included."""
    if not db_path.exists():
        return {}
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute("SELECT id, data FROM records WHERE kind = 'file'").fetchall()
    except sqlite3.OperationalError:
        return {}
    finally:
        conn.close()
    return {record_id: json.loads(data).get("sha256", "") for record_id, data in rows}


def _held_texts(db_path: Path) -> Any:
    """The saved texts and long texts the records of a database hold, removed records included: a forget that
    changed a record leaves the old text unheld, and the computer that loads it deletes that text."""
    from engine.forget_reach import Hashes, held_hashes

    if not db_path.exists():
        return Hashes(frozenset(), frozenset(), frozenset())
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute(
            "SELECT kind, data FROM records WHERE kind IN ('snapshot', 'source', 'text_version')"
        ).fetchall()
    except sqlite3.OperationalError:
        rows = []
    finally:
        conn.close()
    return held_hashes((kind, json.loads(data)) for kind, data in rows)


def _forgotten_plans(ws: Any, cfg: Any, loading: Path) -> list[Any]:
    """For each person the loaded history forgot that this computer still holds, what held them here (their names, and
    their mail's ids), read from this computer's own database before it is replaced. The loading computer removes its
    own private evaluation cases that way: the loaded database no longer holds their names."""
    from engine.forget_reach import plan_of
    from engine.storage import Store

    if not ws.db_path.exists() or not loading.exists():
        return []
    conn = sqlite3.connect(loading)
    try:
        rows = conn.execute("SELECT id, data FROM records WHERE kind = 'person'").fetchall()
    except sqlite3.OperationalError:
        return []
    finally:
        conn.close()
    forgotten = [record_id for record_id, data in rows if json.loads(data).get("forgotten_on")]
    if not forgotten:
        return []
    store = Store(ws.db_path, cfg=cfg)
    try:
        view = store.read()
        return [
            plan_of(view, person_id, ws.root)
            for person_id in forgotten
            if (held := view.get("person", person_id)) is not None and not held.data.get("forgotten_on")
        ]
    finally:
        store.close()


def _forget_replayed(ws: Any, before: dict[str, str]) -> None:
    """Delete the stored bytes of files this computer held that the loaded history forgot (a file whose record now has
    no hash), unless a record still holds the same bytes."""
    from engine.files import blob_path_in

    after = _file_hashes(ws.db_path)
    held = set(after.values())
    for record_id, digest in before.items():
        if digest and digest not in held and after.get(record_id) == "":
            path = blob_path_in(ws.root, digest)
            path.unlink(missing_ok=True)
            with contextlib.suppress(OSError):
                path.parent.rmdir()


def _redacted_records(*histories: list[str]) -> dict[tuple[str, str], list[str]]:
    """{(kind, record id): fields} for every record a redacting op (a confirmed set-aside, a forgotten file) removed,
    found in any of the histories."""
    from engine.redactions import redacted_fields

    found: dict[tuple[str, str], list[str]] = {}
    for history in histories:
        for line in history:
            entry = json.loads(line)
            fields = redacted_fields(entry)
            if fields is not None:
                found[(entry["kind"], entry["record_id"])] = fields
    return found


def apply_redactions(local: list[str], folder: list[str]) -> tuple[list[str], list[str]]:
    """Both histories with every redaction found in either applied to both, the way the store blanks the
    earlier values of a deleted item's fields, so a redacted entry matches its original and the comparison doesn't
    read a deletion made on one computer as a divergence. A person's forget lists what it gave up in its own ledger
    entry; both computers read that list, never the names."""
    from engine.forget_reach import REACH_FIELD, reached_in, redact_entry
    from engine.redactions import PASSING
    from engine.storage.store import dumps

    def passes(entry: dict[str, Any]) -> bool:
        return entry.get("field") in PASSING.get(str(entry.get("kind")), ())

    targets = _redacted_records(local, folder)
    entries = [json.loads(line) for history in (local, folder) for line in history if REACH_FIELD in line]
    reached = reached_in(entries)
    passing = any(
        passes(json.loads(line)) for history in (local, folder) for line in history if _PASSING_NAMES.search(line)
    )
    if not targets and not any(reached) and not passing:
        return local, folder

    def redact(history: list[str]) -> list[str]:
        out = []
        for line in history:
            entry = json.loads(line)
            fields = targets.get((entry.get("kind"), entry.get("record_id")), ())
            changed = redact_entry(entry, reached)
            if entry.get("field") in fields or passes(entry):
                changed = {**changed, **{key: None for key in ("before", "after") if entry.get(key) is not None}}
            out.append(dumps(changed) if changed != entry else line)
        return out

    return redact(local), redact(folder)


_PASSING_NAMES = re.compile("held_answer|stopped_answer")


def compare(local: list[str], folder: list[str]) -> str:
    """same, folder_newer, newer_here or diverged. Redactions in either history count in both."""
    local, folder = apply_redactions(local, folder)
    if local == folder:
        return "same"
    if folder[: len(local)] == local:
        return "folder_newer"
    if local[: len(folder)] == folder:
        return "newer_here"
    return "diverged"


def _holds_another_copy(ws: Any, folder: Path) -> bool:
    """Whether another computer keeps this workspace in the folder, though its list isn't there or names no history:
    files of its copy are there, or its lease says how much it holds. A copy this computer was still writing is its own
    to write again. Any other files without their list are a newer copy still coming, even while the lease there is
    this computer's own (that file can come last too) and wherever the folder was moved to."""
    there = any(path.is_file() for path in (folder / MACHINE / "export").rglob("*"))
    lease = read_lease(folder)
    if lease is not None and lease.holder == install_id(ws):
        return there and not still_writing(ws, folder)
    return there or (lease is not None and lease.ledger > 0)


def _own_unfinished(ws: Any, cfg: Any, folder: Path, mine: list[str]) -> list[str] | None:
    """The folder's history, whatever its list says, when what doesn't fit the list is a write this computer was cut
    off in: it noted that it was writing, the lease is its own, each file that differs is one it was writing, and its
    own history goes on from the one there. The next write finishes it. None otherwise: the folder is waited for."""
    from engine.sync import LEDGER, left_by_own_write

    lease = read_lease(folder)
    if lease is None or lease.holder != install_id(ws) or not still_writing(ws, folder):
        return None
    try:
        sealer = sync_lock.sealer_for(folder, cfg)
        if not left_by_own_write(ws, folder, sealer, _manifest(folder)):
            return None
        raw = (folder / LEDGER).read_bytes()
        found = _entries(sealer.open_bytes(raw, LEDGER) if sealer is not None else raw)
    except (OSError, Refused, sync_lock.LockError, sync_lock.BackupDamaged):
        return None
    return found if compare(mine, found) in ("same", "newer_here") else None


def more_is_coming(ws: Any, folder: Path, known: Callable[[], int]) -> bool:
    """Whether another computer's lease says the folder holds more history than the entries `known` counts: its lease
    came first, and the rest is still on its way."""
    lease = read_lease(folder)
    return lease is not None and lease.holder != install_id(ws) and lease.ledger > known()


def opened_since(ws: Any, folder: Path, mine: str | None) -> bool:
    """Whether another computer took the folder's lease after this one last held it (`mine`, its own last heartbeat):
    what it wrote may still be on its way, even when nothing but its lease says so."""
    lease = read_lease(folder)
    if lease is None or mine is None or lease.holder == install_id(ws):
        return False
    try:
        return datetime.fromisoformat(lease.heartbeat) > datetime.fromisoformat(mine)
    except (ValueError, TypeError):
        return False


def open_workspace(ws: Any, cfg: Any, *, now: datetime | None = None) -> Opened:
    """Check the folder before the workspace opens here: refuse, load the folder's newer state, or go ahead. Takes the
    lease when it goes ahead. Raises Refused (or Diverged) with what to do."""
    if not cfg.storage.sync.folder.strip():
        return Opened("off")
    placed = placement_problem(ws, cfg)
    if placed:
        raise Refused(f"Can't open: {placed}.")
    problem = folder_problem(ws, cfg)
    if problem:
        return Opened("unavailable", f"Working on this computer only: {problem}.")
    folder = folder_of(cfg)
    other = held_elsewhere(ws, cfg, now)
    if other is not None:
        minutes = cfg.storage.sync.lease_stale_after_minutes
        raise Refused(
            f"This workspace is open on {other.computer} (last seen {other.heartbeat}). Close it there first. If that "
            f"computer is off or asleep, it can be opened here {minutes} minutes after it was last seen."
        )
    copies = conflict_copies(folder)
    mine = _local_ledger(ws)
    try:
        theirs = _folder_ledger(folder, cfg)
    except Refused as err:
        left = _own_unfinished(ws, cfg, folder, mine)
        if left is None:
            raise Unreadable(str(err)) from None
        theirs = left
    if theirs is None:
        if _holds_another_copy(ws, folder):  # its list comes last: never taken for a new folder, and never written over
            raise Unreadable(STILL_COMING)
        take(ws, cfg, ledger=len(mine), now=now)
        return Opened("first", conflict_copies=copies)
    if more_is_coming(ws, folder, lambda: len(theirs)):
        raise Unreadable(STILL_COMING)
    verdict = compare(mine, theirs)
    if verdict == "diverged":
        raise Diverged(APART)
    opened = Opened(verdict if verdict != "folder_newer" else "loaded", conflict_copies=copies)
    if verdict == "folder_newer":
        opened.backup = load_from_folder(ws, cfg, mine)
        mine = _local_ledger(ws)  # what came, which may be more than was compared
    # The lease says what the folder holds: what this computer has beyond it is counted once it is written.
    take(ws, cfg, ledger=len(theirs) if verdict == "newer_here" else len(mine), now=now)
    return opened


def backup_local(ws: Any, label: str) -> Path | None:
    """A consistent copy of this computer's database, kept with the workspace. Returns where, or None if it has none."""
    if not ws.db_path.exists():
        return None
    folder = ws.private_dir / "handover-backups"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    target = folder / f"{stamp}-{label}.db"
    source = sqlite3.connect(ws.db_path)
    dest = sqlite3.connect(target)
    try:
        source.backup(dest)
    finally:
        dest.close()
        source.close()
    return target


def load_from_folder(ws: Any, cfg: Any, mine: list[str] | None = None) -> str | None:
    """Replace this computer's database, config (this computer's own settings, `PER_COMPUTER`, aside) and plugin data
    with the folder's. `mine`, this computer's own history, has to go on in the one that is loaded: a sync may have put
    another version there since the two were compared (Diverged when it did). None when the person chose the folder's.
    The database is backed up first and the new one is built beside it, so a failure leaves everything as it was.
    Returns where the backup went."""
    from engine.config import load_config
    from engine.storage import Store, StoreError
    from engine.storage.export import LEDGER_FILE, import_data, names_records

    folder = folder_of(cfg)
    manifest = _manifest(folder)  # one version of the folder: what is loaded is what this list names
    listed = {
        part: _listed(folder, manifest, f"{MACHINE}/{part}/")
        for part in ("export", "config", "plugin-data", "files", "sources")
    }
    if not names_records(listed["export"]):  # no list, or one without records: nothing here is replaced by nothing
        raise Refused(STILL_COMING)
    try:
        sealer = sync_lock.sealer_for(folder, cfg)
    except sync_lock.LockError as err:
        raise Refused(f"{err}. Nothing was loaded.") from None
    try:  # every name is checked before anything is written
        plugin_targets = {rel: sync_lock.confined(ws.root / "plugin-data", rel) for rel in listed["plugin-data"]}
        for rel in listed["config"]:
            sync_lock.confined(ws.config_dir, rel)
    except sync_lock.UnsafeName as err:
        raise Refused(f"{err}. Nothing was loaded.") from None
    from engine import backup

    ws.private_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="thimbleby-load-", dir=ws.private_dir) as tmp:
        kept = {
            part: _copies(folder, f"{MACHINE}/{part}/", names, Path(tmp) / "kept" / part)
            for part, names in listed.items()
        }
        # Replacing this computer's copy is hard to take back, so a backup comes first; without one nothing is replaced.
        backup.backup_before(ws, backup.live(ws, cfg))
        # A locked folder's files are opened first, here and nowhere else; one that doesn't open stops the load.
        try:
            opened = {
                part: sync_lock.open_all(sealer, f"{MACHINE}/{part}/", files, Path(tmp) / f"opened-{part}")
                for part, files in kept.items()
            }
        except (sync_lock.LockError, sync_lock.UnsafeName) as err:
            raise Refused(f"{err}.") from None
        export, config, plugin_data = opened["export"], opened["config"], opened["plugin-data"]
        if mine is not None:
            coming = _entries(export[LEDGER_FILE].read_bytes()) if LEDGER_FILE in export else []
            verdict = compare(mine, coming)
            if verdict == "diverged":
                raise Diverged(APART)
            if verdict != "folder_newer":
                raise Refused(STILL_COMING)
        blobs, texts = opened["files"], opened["sources"]
        data_dir, config_dir = Path(tmp) / "export", Path(tmp) / "config"
        shutil.copytree(ws.config_dir, config_dir)
        for rel, path in config.items():
            if not per_computer(rel):
                target = sync_lock.confined(config_dir, rel)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target)
        for rel, path in export.items():
            target = sync_lock.confined(data_dir, rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
        loading = ws.root / f"{DB_NAME}-loading"
        for stale in (loading, Path(f"{loading}-wal"), Path(f"{loading}-shm")):
            stale.unlink(missing_ok=True)
        store = Store(loading, cfg=load_config(config_dir))
        try:
            import_data(store, data_dir)
        except BaseException as err:
            store.close()
            loading.unlink(missing_ok=True)
            if isinstance(err, StoreError):
                raise Refused(f"The synced folder can't be loaded: {err}.") from err
            raise
        store.close()
        from engine.sync import restore_bytes

        # Named by hash, so adding them first changes nothing if a later step fails.
        restore_bytes(ws.root, blobs, texts)
        backup = backup_local(ws, "before-loading-the-synced-folder")
        for rel in config:
            if not per_computer(rel):
                target = sync_lock.confined(ws.config_dir, rel)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(config_dir / rel, target)
        for rel, path in plugin_data.items():
            target = plugin_targets[rel]
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
    for old in (Path(f"{ws.db_path}-wal"), Path(f"{ws.db_path}-shm")):
        old.unlink(missing_ok=True)
    held_before = _file_hashes(ws.db_path)
    texts_before = _held_texts(ws.db_path)
    forgotten = _forgotten_plans(ws, cfg, loading)
    put_in_place(loading, ws.db_path)
    for leftover in (Path(f"{loading}-wal"), Path(f"{loading}-shm")):
        leftover.unlink(missing_ok=True)
    _forget_replayed(ws, held_before)
    from engine.forget_reach import drop_gone, forget_evals

    drop_gone(ws.root, texts_before, _held_texts(ws.db_path), files=False)
    for plan in forgotten:
        forget_evals(ws.root, plan)
    return str(backup) if backup else None


def keep(ws: Any, cfg: Any, which: str, *, now: datetime | None = None) -> str:
    """Settle diverged histories: keep this computer's ("here") or the folder's ("folder"). The other is saved as a
    backup. Returns where the backup went."""
    if held_elsewhere(ws, cfg, now) is not None:
        raise Refused("The workspace is open on the other computer. Close it there first.")
    folder = folder_of(cfg)
    if which == "folder":
        backup = load_from_folder(ws, cfg)
        take(ws, cfg, ledger=len(_local_ledger(ws)), released=True, now=now)
        return backup or ""
    if which != "here":
        raise ValueError('keep "here" or "folder"')
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    target = ws.private_dir / "handover-backups" / f"{stamp}-synced-folder"
    source = folder / MACHINE
    if source.is_dir():
        shutil.copytree(
            source, target, ignore=shutil.ignore_patterns("lease.json", f"*{TEMP_SUFFIX}", f"*{OLD_TEMP_SUFFIX}")
        )
    from engine.storage import Store
    from engine.sync import write_folder

    store = Store(ws.db_path, cfg=cfg)
    try:
        write_folder(store, ws, cfg, replace_theirs=True)  # the person chose this computer's copy
    finally:
        store.close()
    take(ws, cfg, ledger=len(_local_ledger(ws)), released=True, now=now)
    return str(target)


# ---- showing the situation, and choosing from a screen -----------------------------------------------------


@dataclass
class Side:
    """What one side has that the other lacks: how many changes, the time of the latest, and the computer."""

    computer: str
    changes: int
    latest: str | None
    recent: list[str] = field(default_factory=list)


@dataclass
class Situation:
    """What stands in the way of using the synced folder, described without changing anything.
    `diverged`: both sides changed apart (`here` and `folder` say what each has). `elsewhere`: another computer holds
    the workspace now (`computer`, `last_seen`, and `minutes_left` until it can be opened here without it closing)."""

    kind: str
    here: Side | None = None
    folder: Side | None = None
    computer: str = ""
    last_seen: str | None = None
    minutes_left: int = 0


#: How many of a side's changes are described in words.
RECENT = 5
#: Records the app keeps for its own bookkeeping: a change to one is never a change the person made.
BOOKKEEPING = ("request", "changeset")


def _words_of(rows: list[dict[str, Any]]) -> str:
    """The changes to one record in a few plain words ("Added 'Harbor visit'"), never an id."""
    from engine.id_words import TITLE_FIELDS, kind_words

    kind = str(rows[0].get("kind") or "")
    ops = {str(r.get("op") or "") for r in rows}
    verb = (
        "Added"
        if any(o.endswith(".add") for o in ops)
        else "Removed"
        if any(o.endswith((".delete", ".remove")) for o in ops)
        else "Changed"
    )
    titles = [r["after"] for r in rows if r.get("field") == TITLE_FIELDS.get(kind) and isinstance(r.get("after"), str)]
    title = " ".join(titles[-1].split()) if titles else ""
    if title:
        return f"{verb} '{title[:60]}'"
    return f"{verb} {kind_words(kind)}"


def _side(entries: list[str], computer: str) -> Side:
    latest = None
    rows = [json.loads(line) for line in entries]
    for row in rows:
        stamp = row.get("at")
        if stamp and (latest is None or stamp > latest):
            latest = stamp
    # The newest records touched first, one line for each.
    by_record: dict[tuple[Any, Any], list[dict[str, Any]]] = {}
    for row in rows:
        if row.get("kind") not in BOOKKEEPING:
            by_record.setdefault((row.get("kind"), row.get("record_id")), []).append(row)
    newest = sorted(by_record.values(), key=lambda group: max(r.get("seq") or 0 for r in group), reverse=True)
    return Side(computer, len(entries), latest, [_words_of(group) for group in newest[:RECENT]])


def other_computer(cfg: Any) -> str:
    """The computer the folder's lease names, or an empty string."""
    lease = read_lease(folder_of(cfg))
    return lease.computer if lease else ""


def situation(ws: Any, cfg: Any, now: datetime | None = None) -> Situation | None:
    """Why the folder can't be used right now, or None. Only reads."""
    if not cfg.storage.sync.folder.strip() or folder_problem(ws, cfg):
        return None
    folder = folder_of(cfg)
    when = now or datetime.now(UTC)
    other = held_elsewhere(ws, cfg, when)
    if other is not None:
        beat = datetime.fromisoformat(other.heartbeat)
        stale = timedelta(minutes=cfg.storage.sync.lease_stale_after_minutes)
        left = max(1, math.ceil((stale - (when - beat)).total_seconds() / 60))
        return Situation("elsewhere", computer=other.computer, last_seen=other.heartbeat, minutes_left=left)
    try:
        theirs = _folder_ledger(folder, cfg)
    except Refused:
        return None
    if theirs is None:
        return None
    mine = _local_ledger(ws)
    if compare(mine, theirs) != "diverged":
        return None
    local, remote = apply_redactions(mine, theirs)
    common = 0
    while common < min(len(local), len(remote)) and local[common] == remote[common]:
        common += 1
    return Situation(
        "diverged",
        here=_side(local[common:], socket.gethostname()),
        folder=_side(remote[common:], other_computer(cfg)),
    )


def come_whole(ws: Any, cfg: Any) -> bool:
    """Whether the folder holds changes of another computer that this one lacks, all of them there, and nobody has the
    workspace open: what a start would load, or ask about when this computer changed too. Only reads."""
    folder = folder_of(cfg)
    if held_elsewhere(ws, cfg) is not None:
        return False
    try:
        theirs = _folder_ledger(folder, cfg)
    except Refused:
        return False
    if theirs is None or more_is_coming(ws, folder, lambda: len(theirs)):
        return False
    return compare(_local_ledger(ws), theirs) in ("folder_newer", "diverged")


def chosen_unread(ws: Any) -> bool:
    """Whether the person chose to keep this computer's copy although the folder's can't be read, for the next start."""
    try:
        return (ws.private_dir / CHOICE).read_text(encoding="utf-8").strip() == HERE_UNREAD
    except OSError:
        return False


def choose_unread(ws: Any, cfg: Any, which: str, *, now: datetime | None = None) -> None:
    """Note that this computer's copy is kept and what is in the folder, which can't be read, is set aside and replaced
    at the next start, if it still can't be read then. The folder's own copy can't be chosen."""
    if which != "here":
        raise Refused("The synced folder's copy can't be read, so it can't be kept.")
    if held_elsewhere(ws, cfg, now) is not None:
        raise Refused("The workspace is open on the other computer. Close it there first.")
    write_whole(ws.private_dir / CHOICE, HERE_UNREAD + "\n")


def chosen(ws: Any) -> str | None:
    """The side the person chose to keep ("here" or "folder"), waiting for the next start, or None."""
    try:
        value = (ws.private_dir / CHOICE).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return value if value in ("here", "folder") else None


def clear_choice(ws: Any) -> None:
    (ws.private_dir / CHOICE).unlink(missing_ok=True)


def choose(ws: Any, cfg: Any, which: str, *, now: datetime | None = None) -> None:
    """Note which side to keep, to be carried out at the next start. Refused while the other computer has the workspace
    open, and when the histories aren't diverged."""
    if which not in ("here", "folder"):
        raise ValueError('keep "here" or "folder"')
    if held_elsewhere(ws, cfg, now) is not None:
        raise Refused("The workspace is open on the other computer. Close it there first.")
    found = situation(ws, cfg, now)
    if found is None or found.kind != "diverged":
        raise Refused("There is nothing to choose between: the two copies agree, or the folder can't be read now.")
    write_whole(ws.private_dir / CHOICE, which + "\n")


def settle_chosen(ws: Any, cfg: Any, *, now: datetime | None = None) -> tuple[str, str] | None:
    """Carry out the choice noted from the screen, before the database is opened: (which, where the other side was
    saved), or None when no choice is waiting. The note is removed first, so a refusal is never retried unasked; the
    choice goes through `keep`, with all its checks."""
    which = chosen(ws)
    if which is None:
        return None
    clear_choice(ws)
    return which, keep(ws, cfg, which, now=now)


HELD_NOTE = (
    "Both this computer and the synced folder changed while they couldn't sync. The app opens on this computer's own "
    "copy and writes nothing to the folder until you choose which copy to keep on the screen."
)


UNREADABLE_NOTE = (
    "The app opens on this computer's own copy, loads nothing from the synced folder and writes nothing to it. Put a "
    "good copy of the folder back, or turn the synced folder off in Settings; the next start reads the folder again. "
    "If the folder's copy is lost for good, keep this computer's with `thimbleby sync keep --here`: what is in the "
    "folder is saved as a backup first."
)


def open_or_hold(ws: Any, cfg: Any, *, now: datetime | None = None) -> Opened:
    """`open_workspace` for starting the app: histories that diverged, and a folder history that can't be read, don't
    stop it. For diverged histories a choice noted from the screen is carried out first (through `keep`, so every check
    holds). With none, or with a history that can't be read, nothing loads and nothing is written to the folder, the
    lease isn't taken, and the app opens on this computer's copy (action "held", with why in `held`). Every other
    refusal still raises. A choice to replace a copy that can't be read (`choose_unread`) is carried out while that is
    still so. A start that doesn't carry a choice out drops it."""
    try:
        opened = open_workspace(ws, cfg, now=now)
        clear_choice(ws)  # there was nothing to settle, so a choice noted before is never carried out at a later start
        return opened
    except Diverged:
        settled = settle_chosen(ws, cfg, now=now)
        if settled is None:
            clear_choice(ws)
            return Opened("held", HELD_NOTE, held="diverged")
        opened = open_workspace(ws, cfg, now=now)
        opened.kept = settled
        return opened
    except Unreadable as err:
        # A choice between two copies was made against what can't be read now; it is dropped as on any refusal. The
        # choice to replace a copy that can't be read stands while that is still so.
        replace, problem = chosen_unread(ws), str(err)
        clear_choice(ws)
        if replace:
            try:
                kept = keep(ws, cfg, "here", now=now)
            except (OSError, sync_lock.LockError) as failed:
                problem = NOT_SET_ASIDE.format(why=getattr(failed, "strerror", None) or str(failed))
            else:
                opened = open_workspace(ws, cfg, now=now)
                opened.kept = ("here", kept)
                return opened
        return Opened("held", f"{problem} {UNREADABLE_NOTE}", held="unreadable", problem=problem)
    except Refused:
        # A start that is refused drops the noted choice: what it was chosen against may have changed.
        clear_choice(ws)
        raise
