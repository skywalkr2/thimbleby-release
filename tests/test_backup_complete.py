"""S-1127: a restore brings back every file the backup sealed, or fails without touching the live workspace. A new
copy carries an authenticated list of the files it holds; a restore checks each one is there before anything is
promoted; a file named like the manifest, nested in a folder, is a user file; an older copy without the list restores
and says plainly that its completeness can't be checked."""

import base64
import hashlib
import json
import shutil
import sqlite3
from pathlib import Path

import pytest

from engine import backup_crypto, restore_in_app
from engine.backup import BACKUP_FOLDERS, KeyNeeded, RestoreError, restore_backup, run_backup
from engine.legacy_names import DB_NAME
from engine.restore_in_app import stage
from engine.workspace import init_workspace
from tests.conftest import DEMO_A
from tests.test_update_restore import NOW

SECRET = "a long phrase only the person knows"
FILES = {
    "files/normal.txt": b"an attachment\n",
    "files/nested/encryption.json": b'{"a": "user file named like the manifest"}\n',
    "texts/note.md": b"kept text\n",
}


@pytest.fixture(autouse=True)
def cheap_key_derivation(monkeypatch):
    monkeypatch.setattr(backup_crypto, "KDF", {"n": 2**4, "r": 1, "p": 1})


def make(tmp_path, *, locked: bool):
    ws = init_workspace(tmp_path / "ws", template=DEMO_A, git=False)
    for name, body in FILES.items():
        (ws.root / name).parent.mkdir(parents=True, exist_ok=True)
        (ws.root / name).write_bytes(body)
    offsite = tmp_path / "offsite"
    offsite.mkdir()
    flags: dict = {"storage.backups.targets": [{"path": str(offsite), "label": "test"}]}
    if locked:
        key = tmp_path / "keys" / "backup.key"
        key.parent.mkdir()
        key.write_text(SECRET + "\n", encoding="utf-8")
        flags["storage.backups.encrypt"] = f"file:{key}"
    run_backup(ws, ws.config(env={}, flags=flags), NOW)
    (copy,) = [p for p in offsite.iterdir() if p.is_dir()]
    return ws, copy


def user_files(root: Path) -> dict[str, str]:
    """Every file of the backed-up folders by relative path and content."""
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for name in BACKUP_FOLDERS
        if (root / name).is_dir()
        for p in sorted((root / name).rglob("*"))
        if p.is_file()
    }


@pytest.mark.parametrize("locked", [True, False])
def test_an_intact_round_trip_brings_back_every_user_file_by_path_and_content(tmp_path, locked):
    ws, copy = make(tmp_path, locked=locked)
    done = restore_backup(copy, tmp_path / "restored", SECRET if locked else None)
    assert user_files(tmp_path / "restored") == user_files(ws.root)
    assert (tmp_path / "restored" / "files" / "nested" / "encryption.json").read_bytes() == FILES[
        "files/nested/encryption.json"
    ]
    assert done.checked and done.note == ""


def test_a_nested_file_named_like_the_manifest_is_a_user_file_not_the_manifest(tmp_path):
    ws, copy = make(tmp_path, locked=True)
    assert (copy / "files" / "nested" / "encryption.json").read_bytes().startswith(backup_crypto.MAGIC)
    restore_backup(copy, tmp_path / "restored", SECRET)
    assert "files/nested/encryption.json" in user_files(tmp_path / "restored")


def test_a_missing_attachment_refuses_the_restore_and_writes_nothing(tmp_path):
    _, copy = make(tmp_path, locked=True)
    (copy / "files" / "normal.txt").unlink()
    with pytest.raises(RestoreError, match=r"files/normal\.txt is missing"):
        restore_backup(copy, tmp_path / "restored", SECRET)
    assert not (tmp_path / "restored").exists()
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".restore-")]


def test_a_missing_nested_file_named_like_the_manifest_refuses_the_restore(tmp_path):
    _, copy = make(tmp_path, locked=True)
    (copy / "files" / "nested" / "encryption.json").unlink()
    with pytest.raises(RestoreError, match="is missing"):
        restore_backup(copy, tmp_path / "restored", SECRET)
    assert not (tmp_path / "restored").exists()


def test_a_missing_whole_folder_refuses_the_restore(tmp_path):
    _, copy = make(tmp_path, locked=True)
    shutil.rmtree(copy / "files")
    with pytest.raises(RestoreError, match="is missing"):
        restore_backup(copy, tmp_path / "restored", SECRET)
    assert not (tmp_path / "restored").exists()


def test_the_list_cannot_be_stripped_to_make_a_cut_copy_pass(tmp_path):
    """Taking the list out and calling the copy the older kind is refused, not restored as one that can't be checked."""
    _, copy = make(tmp_path, locked=True)
    manifest = json.loads((copy / backup_crypto.MANIFEST).read_text(encoding="utf-8"))
    manifest.pop("inventory")
    manifest["format"] = 1
    (copy / backup_crypto.MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
    (copy / "files" / "normal.txt").unlink()
    with pytest.raises(RestoreError):
        restore_backup(copy, tmp_path / "restored", SECRET)
    assert not (tmp_path / "restored").exists()


def test_a_damaged_file_and_a_wrong_key_still_refuse(tmp_path):
    _, copy = make(tmp_path, locked=True)
    sealed = (copy / "texts" / "note.md").read_bytes()
    (copy / "texts" / "note.md").write_bytes(sealed[:-2])
    with pytest.raises(RestoreError, match="note.md is damaged"):
        restore_backup(copy, tmp_path / "one", SECRET)
    (copy / "texts" / "note.md").write_bytes(sealed)
    with pytest.raises(RestoreError, match="doesn't open this backup"):
        restore_backup(copy, tmp_path / "two", "some other phrase")
    with pytest.raises(KeyNeeded):
        restore_backup(copy, tmp_path / "three")
    assert not any((tmp_path / n).exists() for n in ("one", "two", "three"))


def test_a_plain_copy_missing_a_file_refuses_the_restore(tmp_path):
    _, copy = make(tmp_path, locked=False)
    (copy / "files" / "normal.txt").unlink()
    with pytest.raises(RestoreError, match=r"files/normal\.txt is missing"):
        restore_backup(copy, tmp_path / "restored")
    assert not (tmp_path / "restored").exists()


def test_the_database_check_stays_its_own_refusal(tmp_path):
    _, copy = make(tmp_path, locked=False)
    (copy / DB_NAME).write_bytes(b"not a database at all, just bytes" * 50)
    with pytest.raises(RestoreError, match="database"):
        restore_backup(copy, tmp_path / "restored")


def test_a_failed_staged_restore_leaves_the_live_workspace_and_an_earlier_good_one_intact(tmp_path):
    ws, copy = make(tmp_path, locked=True)
    staged = stage(ws, copy, SECRET, made_at="then")
    live_before = {
        p.relative_to(ws.root).as_posix(): p.read_bytes()
        for p in ws.root.rglob("*")
        if p.is_file() and ".thimbleby" not in p.parts and ".git" not in p.parts and "-wal" not in p.name
    }
    ready_before = user_files(ws.private_dir / restore_in_app.PENDING)
    (copy / "files" / "normal.txt").unlink()
    with pytest.raises(RestoreError, match="is missing"):
        stage(ws, copy, SECRET, made_at="later")
    assert restore_in_app.pending(ws) == staged
    assert user_files(ws.private_dir / restore_in_app.PENDING) == ready_before
    assert not (ws.private_dir / restore_in_app.STAGING).exists()
    live_after = {
        p.relative_to(ws.root).as_posix(): p.read_bytes()
        for p in ws.root.rglob("*")
        if p.is_file() and ".thimbleby" not in p.parts and ".git" not in p.parts and "-wal" not in p.name
    }
    assert live_after == live_before


# ---- the older kind of copy ------------------------------------------------------------------------------------------


def make_old_locked(tmp_path) -> Path:
    """A copy made before copies listed their files: format 1, the plain check, no list."""
    ws = init_workspace(tmp_path / "ws", template=DEMO_A, git=False)
    for name, body in FILES.items():
        (ws.root / name).parent.mkdir(parents=True, exist_ok=True)
        (ws.root / name).write_bytes(body)
    salt = b"s" * 16
    cost = backup_crypto.KDF
    sealer = backup_crypto.Sealer(backup_crypto._derive(SECRET, salt, cost))
    copy = tmp_path / "old-copy"
    copy.mkdir()
    manifest = {
        "format": 1,
        "method": "scrypt+aes-256-gcm",
        **cost,
        "salt": base64.b64encode(salt).decode(),
        "check": sealer.check_value(),
    }
    backup_crypto.write_manifest(copy, manifest)
    plain = tmp_path / "plain.db"
    src = sqlite3.connect(ws.db_path)
    dst = sqlite3.connect(plain)
    with dst:
        src.backup(dst)
    src.close()
    dst.close()
    sealer.seal(plain, copy / DB_NAME, DB_NAME)
    for name in ("files", "texts"):
        backup_crypto.seal_tree(sealer, ws.root / name, copy / name, name)
    return copy


def test_an_older_copy_without_the_list_restores_and_says_its_completeness_cannot_be_checked(tmp_path):
    copy = make_old_locked(tmp_path)
    done = restore_backup(copy, tmp_path / "restored", SECRET)
    assert done.checked is False
    assert "can't be checked" in done.note
    assert (tmp_path / "restored" / "files" / "normal.txt").read_bytes() == FILES["files/normal.txt"]


def test_an_older_copy_still_restores_a_nested_file_named_like_the_manifest(tmp_path):
    copy = make_old_locked(tmp_path)
    restore_backup(copy, tmp_path / "restored", SECRET)
    assert (tmp_path / "restored" / "files" / "nested" / "encryption.json").is_file()


def test_the_command_says_when_a_copy_can_not_be_checked(tmp_path, capsys, monkeypatch):
    from engine.cli import main

    copy = make_old_locked(tmp_path)
    monkeypatch.setenv("TEST_BACKUP_KEY", SECRET)
    assert main(["restore", "--backup", str(copy), str(tmp_path / "good"), "--key", "env:TEST_BACKUP_KEY"]) == 0
    assert "can't be checked" in capsys.readouterr().out
