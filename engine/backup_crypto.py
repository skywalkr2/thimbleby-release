"""Encrypting a backup copy (design 4.15, 12.1): every file in a dated backup folder is sealed with a key made from the
secret the person keeps, so a backup that leaves their control can't be read without it.

- The key is derived once per backup from the secret with scrypt and a random salt. The folder's `encryption.json`
  holds what is needed to derive it again (the method, its cost and the salt) and a small sealed check value, so a wrong
  secret is told apart from a damaged file before anything is decrypted. It holds no secret.
- Each file is sealed in chunks with AES-GCM. A chunk's nonce is a random per-file prefix and a counter, and what each
  chunk is bound to (the file's path in the backup, its place and whether it is the last) is authenticated, so a file
  that is cut short, reordered, moved or changed fails to open.
- File names and folders are not hidden; the files' contents are.
- A copy's manifest also holds the list of the files it was made with, sealed with the same key (format 2), so a file
  lost from the copy later is told apart from one that was never there. A format 1 copy has no list: it opens, but its
  completeness can't be checked. The check value of a format 2 copy is bound to that format, so the list can't be
  taken out by calling the copy format 1.
"""

from __future__ import annotations

import base64
import io
import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from engine.legacy_names import check_texts
from engine.startup_recovery import SYSTEM_FILES
from engine.state_file import write_whole

#: The file in a backup folder that says it is encrypted and how to derive its key.
MANIFEST = "encryption.json"
FORMAT = 2
#: The format before copies listed their files.
LEGACY_FORMAT = 1
MAGIC = b"CKBK1\n"
CHUNK = 1024 * 1024
TAG = 16
PREFIX = 8
#: The scrypt cost used for new backups; a backup records its own, and a larger one than this limit is refused.
KDF = {"n": 2**15, "r": 8, "p": 1}
MAX_COST_N = 2**20
_CHECK = b"thimbleby backup key check"
_CHECK_BOUND = {LEGACY_FORMAT: b"check", FORMAT: b"check/2"}


class BackupKeyError(Exception):
    """The key doesn't open this backup."""


class BackupDamaged(Exception):
    """A file in an encrypted backup is cut short, changed or isn't one this backup made."""


def encrypted(folder: Path) -> bool:
    return (Path(folder) / MANIFEST).is_file()


class Sealer:
    """A key for one backup: seals files into it and opens them again."""

    def __init__(self, key: bytes):
        self._aes = AESGCM(key)
        #: The relative paths the copy was made with; None for a copy made before they were listed.
        self.inventory: list[str] | None = None

    def seal(self, source: Path, target: Path, name: str) -> None:
        """Write `source` sealed to `target`; `name` is its path in the backup, which the seal is bound to."""
        target.parent.mkdir(parents=True, exist_ok=True)
        with source.open("rb") as reading, target.open("wb") as writing:
            self._seal_stream(reading, writing, name)

    def open(self, source: Path, target: Path, name: str) -> None:
        """Write the sealed file `source` opened to `target`. Raises `BackupDamaged` when it doesn't open."""
        target.parent.mkdir(parents=True, exist_ok=True)
        with source.open("rb") as reading, target.open("wb") as writing:
            self._open_stream(reading, writing, name)

    def seal_bytes(self, data: bytes, name: str) -> bytes:
        """`data` sealed, bound to `name` like a file's path."""
        out = io.BytesIO()
        self._seal_stream(io.BytesIO(data), out, name)
        return out.getvalue()

    def open_bytes(self, data: bytes, name: str) -> bytes:
        """What `seal_bytes` sealed. Raises `BackupDamaged` when it doesn't open under this key and name."""
        out = io.BytesIO()
        self._open_stream(io.BytesIO(data), out, name)
        return out.getvalue()

    def _seal_stream(self, reading: Any, writing: Any, name: str) -> None:
        prefix = os.urandom(PREFIX)
        writing.write(MAGIC + prefix)
        chunk, number = reading.read(CHUNK), 0
        while True:
            following = reading.read(CHUNK)
            writing.write(self._aes.encrypt(_nonce(prefix, number), chunk, _bound(name, number, not following)))
            if not following:
                break
            chunk, number = following, number + 1

    def _open_stream(self, reading: Any, writing: Any, name: str) -> None:
        header = reading.read(len(MAGIC) + PREFIX)
        if len(header) != len(MAGIC) + PREFIX or not header.startswith(MAGIC):
            raise BackupDamaged(f"{name} isn't a file this backup made")
        prefix = header[len(MAGIC) :]
        block, number = reading.read(CHUNK + TAG), 0
        if not block:
            raise BackupDamaged(f"{name} is cut short")
        while block:
            following = reading.read(CHUNK + TAG)
            try:
                writing.write(self._aes.decrypt(_nonce(prefix, number), block, _bound(name, number, not following)))
            except InvalidTag:
                raise BackupDamaged(f"{name} is damaged, cut short or changed") from None
            block, number = following, number + 1

    def check_value(self, bound: bytes = b"check") -> str:
        nonce = os.urandom(12)
        return base64.b64encode(nonce + self._aes.encrypt(nonce, _CHECK, bound)).decode()

    def accepts(self, value: str, bound: bytes = b"check") -> bool:
        try:
            raw = base64.b64decode(value)
            return self._aes.decrypt(raw[:12], raw[12:], bound) in check_texts(_CHECK)
        except (InvalidTag, ValueError):
            return False

    def seal_inventory(self, names: list[str]) -> str:
        """The list of the files a copy holds, sealed so it can't be changed without the key."""
        nonce = os.urandom(12)
        body = json.dumps(sorted(names)).encode("utf-8")
        return base64.b64encode(nonce + self._aes.encrypt(nonce, body, b"inventory")).decode()

    def read_inventory(self, value: str) -> list[str]:
        """The list `seal_inventory` made. Raises `BackupDamaged` when it doesn't open."""
        try:
            raw = base64.b64decode(value)
            names = json.loads(self._aes.decrypt(raw[:12], raw[12:], b"inventory"))
            if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
                raise ValueError("not a list")
            return names
        except (InvalidTag, ValueError):
            raise BackupDamaged("the list of the backup's files can't be read") from None


def _nonce(prefix: bytes, number: int) -> bytes:
    return prefix + number.to_bytes(4, "big")


def _bound(name: str, number: int, last: bool) -> bytes:
    return name.encode("utf-8") + b"\0" + number.to_bytes(4, "big") + (b"\1" if last else b"\0")


def _derive(secret: str, salt: bytes, cost: dict[str, int]) -> bytes:
    return Scrypt(salt=salt, length=32, n=cost["n"], r=cost["r"], p=cost["p"]).derive(secret.encode("utf-8"))


def create(secret: str) -> tuple[Sealer, dict[str, Any]]:
    """A key for a new backup from the person's secret, and the manifest to keep in the backup's folder."""
    salt = os.urandom(16)
    sealer = Sealer(_derive(secret, salt, KDF))
    manifest = {
        "format": FORMAT,
        "method": "scrypt+aes-256-gcm",
        **KDF,
        "salt": base64.b64encode(salt).decode(),
        "check": sealer.check_value(_CHECK_BOUND[FORMAT]),
    }
    return sealer, manifest


def with_inventory(sealer: Sealer, manifest: dict[str, Any], names: list[str]) -> dict[str, Any]:
    """The manifest with the list of the files the copy was made with, once they are all sealed."""
    return {**manifest, "inventory": sealer.seal_inventory(names)}


def write_manifest(folder: Path, manifest: dict[str, Any]) -> None:
    write_whole(Path(folder) / MANIFEST, json.dumps(manifest, indent=2, sort_keys=True) + "\n")


def open_backup(folder: Path, secret: str) -> Sealer:
    """The key for an encrypted backup folder. Raises `BackupKeyError` when the secret isn't the one it was made with
    and `BackupDamaged` when the folder's manifest can't be read."""
    try:
        manifest = json.loads((Path(folder) / MANIFEST).read_text(encoding="utf-8"))
        cost = {k: int(manifest[k]) for k in ("n", "r", "p")}
        salt = base64.b64decode(manifest["salt"])
        check = str(manifest["check"])
        version = manifest.get("format")
        if version not in _CHECK_BOUND or cost["n"] > MAX_COST_N or cost["n"] < 2 or cost["r"] < 1 or cost["p"] < 1:
            raise ValueError("unknown format")
        sealer = Sealer(_derive(secret, salt, cost))
        listed = str(manifest["inventory"]) if version == FORMAT else None
    except (OSError, ValueError, KeyError, TypeError):
        raise BackupDamaged("the backup's encryption notes can't be read") from None
    if not sealer.accepts(check, _CHECK_BOUND[version]):
        raise BackupKeyError("that key doesn't open this backup")
    if listed is not None:
        sealer.inventory = sealer.read_inventory(listed)
    return sealer


def seal_tree(
    sealer: Sealer, root: Path, target: Path, prefix: str, skip: Callable[[Path, Path], bool] | None = None
) -> list[str]:
    """Seal every file under `root` into `target`, each at the same relative path. `prefix` is the folder's name in the
    backup, so a file keeps its place in what the seal is bound to. `skip` is asked with a file and `root` and leaves
    out the files it says yes to. Returns the files' paths in the backup."""
    sealed = []
    for path in sorted(root.rglob("*")):
        if path.is_file() and not (skip and skip(path, root)):
            relative = f"{prefix}/{path.relative_to(root).as_posix()}"
            sealer.seal(path, target / path.relative_to(root), relative)
            sealed.append(relative)
    return sealed


@dataclass(frozen=True)
class Opened:
    """What opening a backup folder found: whether the copy listed its files, and how many files in the folder were not
    part of it (a file manager's or a sync client's) and were left alone."""

    listed: bool
    ignored: int = 0


def _sealed(path: Path) -> bool:
    """Whether a file starts with the seal header, so it is one this backup's sealing could have made."""
    try:
        with path.open("rb") as reading:
            return reading.read(len(MAGIC)) == MAGIC
    except OSError:
        return False


def open_tree(sealer: Sealer, folder: Path, target: Path) -> Opened:
    """Open the sealed files of a backup folder into `target` at the same relative paths, and check the copy holds every
    file it was made with. A copy with a sealed list of its files opens exactly those, and anything else in the folder
    is left alone and counted. A copy without a list opens every file but the manifest at the folder's top, leaving out
    the system's own files and any file that doesn't carry the seal header (counted). Raises `BackupDamaged` for a file
    that doesn't open or one the copy lost."""
    folder = Path(folder)
    opened: set[str] = set()
    ignored = 0
    found = sorted(p for p in folder.rglob("*") if p.is_file())
    if sealer.inventory is not None:
        wanted = set(sealer.inventory)
        for path in found:
            relative = path.relative_to(folder).as_posix()
            if relative in wanted:
                sealer.open(path, target / relative, relative)
                opened.add(relative)
            elif relative != MANIFEST:
                ignored += 1
        if lost := sorted(wanted - opened):
            more = f" (and {len(lost) - 1} more)" if len(lost) > 1 else ""
            raise BackupDamaged(f"{lost[0]} is missing from the backup{more}")
        return Opened(True, ignored)
    for path in found:
        relative = path.relative_to(folder).as_posix()
        if relative == MANIFEST:
            continue
        if path.name in SYSTEM_FILES or path.name.startswith("._") or not _sealed(path):
            ignored += 1
            continue
        sealer.open(path, target / relative, relative)
    return Opened(False, ignored)
