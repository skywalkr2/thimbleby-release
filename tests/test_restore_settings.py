"""A backup's records are never locked behind its settings: a copy whose settings files don't load is restored with
those files kept aside and their settings at the defaults, each named once; a history step that hangs doesn't undo a
restore; and a backup whose settings couldn't be used says so on Today while they can still be corrected."""

from __future__ import annotations

import subprocess
from datetime import timedelta

import pytest

from engine import backup, backup_crypto
from engine.backup import RestoreError, open_files, restore_backup, run_backup, run_everywhere
from engine.cli import main
from engine.storage import Store
from engine.today_queue import queue
from engine.workspace import init_workspace
from tests.conftest import DEMO_A
from tests.test_update_restore import NOW, counts

SECRET = "a long phrase only the person knows"


@pytest.fixture(autouse=True)
def cheap_key_derivation(monkeypatch):
    monkeypatch.setattr(backup_crypto, "KDF", {"n": 2**4, "r": 1, "p": 1})


def copied(tmp_path, *, locked=False, **files):
    """A workspace, one backup of it made with these settings files in its folder, and its settings."""
    ws = init_workspace(tmp_path / "ws", template=DEMO_A, git=False)
    offsite = tmp_path / "offsite"
    offsite.mkdir()
    (ws.root / "texts").mkdir(exist_ok=True)
    (ws.root / "texts" / "note.md").write_text("kept text\n", encoding="utf-8")
    flags: dict = {"storage.backups.targets": [{"path": str(offsite), "label": "test"}]}
    if locked:
        key = tmp_path / "backup.key"
        key.write_text(SECRET + "\n", encoding="utf-8")
        flags["storage.backups.encrypt"] = f"file:{key}"
    cfg = ws.config(env={}, flags=flags)
    for name, body in files.items():
        (ws.config_dir / f"{name}.yaml").write_bytes(body)
    run_everywhere(ws, cfg, NOW)
    (copy,) = [p for p in offsite.iterdir() if p.is_dir()]
    return ws, cfg, copy


@pytest.mark.parametrize("locked", [False, True])
def test_a_copy_with_a_setting_this_version_does_not_know_is_restored_whole_with_that_file_kept_aside(tmp_path, locked):
    body = b"version: 1\nsurprise: 7\n"
    ws, _cfg, copy = copied(tmp_path, locked=locked, ui=body)
    done = restore_backup(copy, tmp_path / "back", SECRET if locked else None)
    assert counts(done.workspace.db_path) == counts(ws.db_path)
    assert (done.workspace.root / "texts" / "note.md").read_text(encoding="utf-8") == "kept text\n"
    assert done.note == (
        "The settings in ui.yaml can't be used (surprise), so they are at their defaults and the file is kept as "
        "ui.yaml.set-aside."
    )
    assert (done.workspace.config_dir / "ui.yaml.set-aside").read_bytes() == body
    assert not (done.workspace.config_dir / "ui.yaml").exists()
    done.workspace.config(env={})  # it opens


def test_every_file_that_cannot_be_used_is_kept_aside_and_the_good_ones_stay(tmp_path):
    ws, _cfg, copy = copied(tmp_path, ui=b"version: 1\nsurprise: 7\n", server=b"\xff\xfe not text", checks=b"a: [\n")
    kept = (ws.config_dir / "workspace.yaml").read_bytes()
    done = restore_backup(copy, tmp_path / "back")
    assert {p.name for p in done.workspace.config_dir.glob("*.set-aside")} == {
        f"{name}.yaml.set-aside" for name in ("ui", "server", "checks")
    }
    assert (done.workspace.config_dir / "workspace.yaml").read_bytes() == kept
    for name in ("ui.yaml", "server.yaml", "checks.yaml"):
        assert done.note.count(f"in {name} ") == 1


def test_a_history_step_that_hangs_does_not_undo_the_restore(tmp_path, monkeypatch):
    ws, _cfg, copy = copied(tmp_path)
    real = subprocess.run

    def slow(args, *more, **options):
        if args[:1] == ["git"] and "init" not in args:
            (tmp_path / "back" / ".git" / "index.lock").touch()  # what a git ended in the middle leaves
            raise subprocess.TimeoutExpired(args, 60)
        return real(args, *more, **options)

    monkeypatch.setattr(subprocess, "run", slow)
    done = restore_backup(copy, tmp_path / "back")
    assert counts(done.workspace.db_path) == counts(ws.db_path)
    assert not (tmp_path / "back" / ".git" / "index.lock").exists()


@pytest.mark.parametrize("locked", [False, True])
def test_a_backup_whose_settings_cannot_be_used_is_kept_and_today_says_so_until_a_good_one(tmp_path, locked):
    ws, cfg, _copy = copied(tmp_path, locked=locked, ui=b"version: 1\nsurprise: 7\n")

    def line():
        store = Store(ws.db_path, cfg=cfg)
        try:
            return [
                (x.state, x.text) for x in queue(ws, store, cfg, NOW) if x.kind == "backup" and x.state != "unlocked"
            ]
        finally:
            store.close()

    [(state, why)] = line()
    assert state == "settings" and why == "ui.yaml (surprise)"
    assert backup.state(ws, cfg, NOW).problem == "settings"
    (ws.config_dir / "ui.yaml").write_text("version: 1\n", encoding="utf-8")
    run_everywhere(ws, cfg, NOW + timedelta(minutes=5))
    assert line() == []


def test_an_encrypted_copys_files_can_be_opened_without_making_a_workspace_of_them(tmp_path, monkeypatch, capsys):
    _ws, _cfg, copy = copied(tmp_path, locked=True)
    monkeypatch.setenv("BACKUP_KEY", SECRET)
    into = tmp_path / "opened"
    assert main(["restore", "--backup", str(copy), str(into), "--key", "env:BACKUP_KEY", "--files-only"]) == 0
    assert "Opened" in capsys.readouterr().out
    assert (into / "texts" / "note.md").read_text(encoding="utf-8") == "kept text\n" and (
        into / "thimbleby.db"
    ).is_file()
    before = sorted(p.name for p in into.iterdir())
    with pytest.raises(RestoreError, match="isn't empty"):
        open_files(copy, into, SECRET)
    with pytest.raises(RestoreError):
        open_files(copy, tmp_path / "other", "not the key at all, but long enough")
    assert sorted(p.name for p in into.iterdir()) == before and not (tmp_path / "other").exists()


def test_opening_the_files_of_a_copy_that_is_not_encrypted_says_they_can_be_read_where_they_are(tmp_path):
    _ws, _cfg, copy = copied(tmp_path)
    with pytest.raises(RestoreError, match="can be read where they are"):
        open_files(copy, tmp_path / "opened")


def test_a_restore_carries_older_records_forward_without_making_a_backup_of_itself_first(tmp_path, monkeypatch):
    from engine.storage import migrations
    from tests.test_record_migrations import earlier_workspace, rename_display_name

    earlier = earlier_workspace(tmp_path / "old")
    offsite = tmp_path / "offsite"
    offsite.mkdir()
    cfg = earlier.config(env={}, flags={"storage.backups.targets": [{"path": str(offsite)}]})
    run_backup(earlier, cfg, NOW)
    (copy,) = offsite.iterdir()
    monkeypatch.setattr(
        migrations, "MIGRATIONS", [migrations.Migration("person", "rename-display-name", 2, rename_display_name)]
    )
    made = []
    monkeypatch.setattr(backup, "local_backup_before", lambda ws, *a, **k: made.append(ws.root))
    done = restore_backup(copy, tmp_path / "back")
    assert made == [] and done.records > 0
    assert not (tmp_path / "back-backups").exists()
