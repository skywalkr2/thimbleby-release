"""Locking the synced folder's mail and history with the backup key (design 5.0, 12.1), and refusing file names that
leave the place they belong in.

What is locked: every file under `.cockpit/` that holds content (the export, the config, the plugin data, the bytes of
files and sources) and every readable copy of a source. What stays readable: the control files (names, hashes and ids
only) and every other readable file, which the person and add-ons open in other programs: projects, notes, people's
names and the records themselves. A record's readable file leaves out a source's own words (`LOCKED_WORDS`: a mail's
sentence quoted as evidence, the words a date was read from); they are kept in the locked copy only.

The key is the backup secret. The folder's `.cockpit/encryption.json` holds what is needed to derive it again and a
small sealed check value, never the secret, so a different key is told apart from a damaged folder. Each locked file is
sealed with its path in the folder as its bound name, so a file moved or swapped fails to open.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from engine import backup_crypto
from engine.backup_crypto import BackupDamaged, BackupKeyError, Sealer
from engine.secrets import SecretError, resolve_secret
from engine.state_file import write_whole

MACHINE = ".cockpit"
ENCRYPTION = f"{MACHINE}/encryption.json"
#: Files in `.cockpit/` that hold names, hashes and ids only, so they stay readable.
CONTROL = frozenset(
    f"{MACHINE}/{name}" for name in ("manifest.json", "index.json", "lease.json", "outside.json", "encryption.json")
)
#: What this computer remembers about what it sealed, in the workspace's private folder.
KNOWN = "sync-locked.json"

NO_KEY = "the synced folder is locked with your backup key; set one first (Settings, Backups)"
OTHER_KEY = "the synced folder is locked with another backup key (the other computer uses a different one)"
UNREADABLE = "the synced folder's encryption notes can't be read"

_SOURCE_NAME = re.compile(r"[0-9a-f]+\.txt")
_FILE_NAME = re.compile(r"[0-9a-f]{64}")
#: (the folder's encryption notes, the secret) -> the key made from them, so the key is derived once per run.
_OPENED: dict[tuple[str, str], Sealer] = {}


class LockError(ValueError):
    """The folder can't be locked or opened now; the message says why in plain words and holds no secret."""


class UnsafeName(ValueError):
    """A file name from the folder that would leave the place it belongs in."""


#: Keys whose values are a source's own words, at any depth of a record's fields (a quote kept as evidence or with news,
#: the words a due date was read from, the words a mail called an entry off with). A readable file never holds them.
LOCKED_WORDS = frozenset({"quote", "due_words", "called_off_why"})


def without_locked_words(value: Any) -> Any:
    """A field's value as a readable file shows it: every key in `LOCKED_WORDS` left out, at any depth."""
    if isinstance(value, dict):
        return {k: without_locked_words(v) for k, v in value.items() if k not in LOCKED_WORDS}
    if isinstance(value, list):
        return [without_locked_words(v) for v in value]
    return value


def readable_value(name: str, value: Any) -> Any:
    """What a record's readable file shows for field `name`: nothing for a field that is a source's words itself."""
    return None if name in LOCKED_WORDS else without_locked_words(value)


def is_locked(rel: str, part: str | None) -> bool:
    """Whether the file at `rel` in the folder holds content that is kept sealed. `part` is what the readable file
    holds (`Entry.part`), if it is one."""
    if rel in CONTROL:
        return False
    return rel.startswith(MACHINE + "/") or part == "source"


def secret_for(cfg: Any) -> str:
    """The backup secret, or a `LockError` saying there is none or it can't be read."""
    ref = cfg.storage.backups.encrypt
    if not ref:
        raise LockError(NO_KEY)
    try:
        secret = resolve_secret(ref) or ""
    except SecretError as err:
        raise LockError(f"the key for locking the synced folder can't be read: {err}") from None
    if not secret.strip():
        raise LockError("the key for locking the synced folder is empty")
    return secret


def _notes(folder: Path) -> str | None:
    try:
        return (folder / ENCRYPTION).read_text(encoding="utf-8")
    except OSError:
        return None


def locked_folder(folder: Path) -> bool:
    return (folder / ENCRYPTION).is_file()


def sealer_for(folder: Path, cfg: Any, *, create: bool = False) -> Sealer | None:
    """The key for the folder. With no encryption notes yet: None, or (`create`) new notes written and their key.
    Raises `LockError` for no key, a different key or notes that can't be read."""
    secret = secret_for(cfg)
    notes = _notes(folder)
    if notes is None:
        if not create:
            return None
        sealer, manifest = backup_crypto.create(secret)
        (folder / MACHINE).mkdir(parents=True, exist_ok=True)
        backup_crypto.write_manifest(folder / MACHINE, backup_crypto.with_inventory(sealer, manifest, []))
        return sealer
    cached = _OPENED.get((notes, secret))
    if cached is not None:
        return cached
    try:
        sealer = backup_crypto.open_backup(folder / MACHINE, secret)
    except BackupKeyError:
        raise LockError(OTHER_KEY) from None
    except BackupDamaged:
        raise LockError(UNREADABLE) from None
    _OPENED[(notes, secret)] = sealer
    return sealer


def salt_of(folder: Path) -> str:
    try:
        return str(json.loads((folder / ENCRYPTION).read_text(encoding="utf-8")).get("salt", ""))
    except (OSError, ValueError, AttributeError):
        return ""


def read_known(private: Path, salt: str) -> dict[str, str]:
    """{path: digest of what this computer sealed there}, only when it was sealed with this folder's key."""
    try:
        raw = json.loads((private / KNOWN).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict) or raw.get("salt") != salt or not isinstance(raw.get("files"), dict):
        return {}
    return {str(k): str(v) for k, v in raw["files"].items()}


def write_known(private: Path, salt: str, files: dict[str, str]) -> None:
    private.mkdir(parents=True, exist_ok=True)
    write_whole(private / KNOWN, json.dumps({"salt": salt, "files": files}, sort_keys=True, indent=1) + "\n")


def open_all(sealer: Sealer | None, prefix: str, files: dict[str, Path], target: Path) -> dict[str, Path]:
    """{name under prefix: file} with every file opened into `target` when the folder is locked (a file that doesn't
    open raises `LockError`, naming the file), and as it is for a folder that was never locked."""
    if sealer is None:
        return files
    opened = {}
    for name, path in files.items():
        _confined(target, name)
        try:
            sealer.open(path, target / name, prefix + name)
        except BackupDamaged as err:
            raise LockError(f"{err}; nothing was loaded") from None
        opened[name] = target / name
    return opened


# ---- names from the folder ---------------------------------------------------------------------------------------


def check_name(name: object) -> str:
    """A relative file name made of plain parts, or `UnsafeName`."""
    if (
        not isinstance(name, str)
        or not name
        or name.startswith(("/", "\\"))
        or "\\" in name
        or "\x00" in name
        or re.match(r"^[A-Za-z]:", name)
        or any(part in ("", ".", "..") for part in name.split("/"))
    ):
        raise UnsafeName("the synced folder names a file that would be put outside the place it belongs in")
    return name


def _confined(base: Path, name: object) -> Path:
    """`base / name`, when the name is plain and what it resolves to is inside `base`."""
    path = base / check_name(name)
    if not path.resolve().is_relative_to(base.resolve()):
        raise UnsafeName("the synced folder names a file that would be put outside the place it belongs in")
    return path


def confined(base: Path, name: object) -> Path:
    return _confined(base, name)


def check_source_name(name: object) -> str:
    if not isinstance(name, str) or not _SOURCE_NAME.fullmatch(name):
        raise UnsafeName("the synced folder names a source text that isn't a text this app keeps")
    return name


def check_file_name(name: object) -> str:
    if not isinstance(name, str) or not _FILE_NAME.fullmatch(name):
        raise UnsafeName("the synced folder names a file that isn't a file this app keeps")
    return name
