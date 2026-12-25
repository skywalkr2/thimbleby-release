"""S-1600: a file a file manager or a sync client added to an encrypted copy's folder never makes the copy refused as
damaged. With the sealed list, exactly the listed files open and the rest are counted; without one, system files and
files without the seal header are skipped."""

import pytest

from engine import backup_crypto
from engine.backup import restore_backup
from tests.test_backup_complete import SECRET, make


@pytest.fixture(autouse=True)
def cheap_key_derivation(monkeypatch):
    monkeypatch.setattr(backup_crypto, "KDF", {"n": 2**4, "r": 1, "p": 1})


def test_an_encrypted_copy_with_added_files_restores_and_counts_them(tmp_path):
    ws, copy = make(tmp_path, locked=True)
    (copy / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1")
    (copy / "config" / "desktop.ini").write_text("[.ShellClassInfo]\n", encoding="utf-8")
    (copy / "texts" / "note (conflicted copy).md").write_text("plain text from a sync client\n", encoding="utf-8")
    restored = restore_backup(copy, tmp_path / "restored", SECRET)
    assert (tmp_path / "restored" / "texts" / "note.md").read_text(encoding="utf-8") == "kept text\n"
    assert not (tmp_path / "restored" / "texts" / "note (conflicted copy).md").exists()
    assert "3 files were in the backup's folder but not part of it" in restored.note
    assert restored.checked  # the sealed list was there, so the copy is still known to be whole


def test_a_copy_with_no_added_files_says_nothing_about_ignored_ones(tmp_path):
    ws, copy = make(tmp_path, locked=True)
    assert restore_backup(copy, tmp_path / "restored", SECRET).note == ""


def test_a_copy_without_a_list_skips_system_files_and_files_without_the_seal_header(tmp_path):
    ws, copy = make(tmp_path, locked=True)
    sealer = backup_crypto.open_backup(copy, SECRET)
    sealer.inventory = None  # as a copy made before the sealed list
    (copy / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1")
    (copy / "._note.md").write_bytes(b"resource fork")
    (copy / "texts" / "stray.txt").write_text("no seal header here\n", encoding="utf-8")
    opened = backup_crypto.open_tree(sealer, copy, tmp_path / "opened")
    assert (opened.listed, opened.ignored) == (False, 3)
    assert (tmp_path / "opened" / "texts" / "note.md").read_text(encoding="utf-8") == "kept text\n"
    assert not (tmp_path / "opened" / ".DS_Store").exists()


def test_a_sealed_file_that_is_damaged_is_still_refused(tmp_path):
    ws, copy = make(tmp_path, locked=True)
    sealed = (copy / "texts" / "note.md").read_bytes()
    (copy / "texts" / "note.md").write_bytes(sealed[:-2])
    (copy / ".DS_Store").write_bytes(b"x")
    with pytest.raises(Exception, match="note.md is damaged"):
        restore_backup(copy, tmp_path / "restored", SECRET)
