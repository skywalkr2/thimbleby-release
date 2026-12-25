"""S-1129: when the backup settings can't be read, no copy is made and the reason is said, never a copy with the
defaults (which have no key). Before an update and between the update's two copies."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from engine import app_update, backup, backup_crypto, updating
from engine.backup import BackupFirstFailed
from engine.config.yaml_edit import set_key
from engine.workspace import init_workspace

NOW = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
SQLITE_HEADER = b"SQLite format 3\x00"


@pytest.fixture(autouse=True)
def cheap_key_derivation(monkeypatch):
    monkeypatch.setattr(backup_crypto, "KDF", {"n": 2**4, "r": 1, "p": 1})


@pytest.fixture
def locked(tmp_path):
    """A workspace whose local copies are locked with a key it holds, and one locked copy already made."""
    ws = init_workspace(tmp_path / "ws", git=False)
    key = tmp_path / "keys" / "backup.key"
    key.parent.mkdir()
    key.write_text("a long phrase only the person knows\n", encoding="utf-8")
    path = ws.config_dir / "storage.yaml"
    path.write_text(set_key(path.read_text(encoding="utf-8"), ["backups", "encrypt"], f"file:{key}"), encoding="utf-8")
    updating.backup(ws, "abc1234", NOW)
    return ws


def dated(ws) -> list[Path]:
    folder = ws.root.with_name(f"{ws.root.name}-backups")  # where the default puts them, whatever the files say now
    return sorted(p for p in folder.iterdir() if p.is_dir()) if folder.is_dir() else []


def break_an_unrelated_file(ws) -> None:
    (ws.config_dir / "ai.yaml").write_text("tiers: [this is: not valid\n", encoding="utf-8")


def test_an_update_copy_with_settings_that_cant_be_read_stops_and_makes_no_unlocked_copy(locked):
    before = dated(locked)
    assert len(before) == 1 and backup_crypto.encrypted(before[0])
    break_an_unrelated_file(locked)
    with pytest.raises(updating.UpdateError, match="settings can't be read"):
        updating.backup(locked, "def5678", datetime(2026, 12, 14, 10, 0, tzinfo=UTC))
    assert dated(locked) == before
    for path in dated(locked)[0].rglob("*"):
        if path.is_file() and path.name != backup_crypto.MANIFEST:
            assert not path.read_bytes().startswith(SQLITE_HEADER)


def test_the_reason_is_a_line_the_person_sees_not_only_an_error(locked):
    break_an_unrelated_file(locked)
    with pytest.raises(BackupFirstFailed):
        backup.local_backup_before(locked, datetime(2026, 12, 14, 10, 0, tzinfo=UTC))
    assert "settings can't be read" in (backup._load(locked)[backup.LOCAL_KEY]["last_error"] or "")


def test_settings_broken_between_the_two_copies_of_an_update_stop_the_second(locked):
    copies = {"n": 0}
    real = updating.backup

    def second_after_a_break(ws, version, now=None):
        copies["n"] += 1
        if copies["n"] == 2:
            break_an_unrelated_file(ws)
        return real(ws, version, datetime(2026, 12, 14, 10, copies["n"], tzinfo=UTC))

    app_update.copy_work(locked, "0.1.0", second_after_a_break)
    with pytest.raises(app_update.UpdateFailed, match="settings can't be read"):
        app_update.copy_work(locked, "0.1.0", second_after_a_break)
    assert all(backup_crypto.encrypted(p) for p in dated(locked))


def test_a_scheduled_local_copy_is_unaffected_by_a_settings_error_it_was_given_good_settings_for(locked):
    """The worker passes the settings it loaded; only the copy that reads the files itself needs them readable."""
    settings = locked.config().storage.backups
    break_an_unrelated_file(locked)
    entry = backup.run_local(locked, settings, datetime(2026, 12, 14, 11, 0, tzinfo=UTC))
    assert entry["last_error"] is None
    assert all(backup_crypto.encrypted(p) for p in dated(locked))


def test_the_reason_reaches_the_line_on_today_through_the_queue(locked):
    from engine import today_queue
    from engine.storage import Store

    cfg = locked.config(env={})
    break_an_unrelated_file(locked)
    now = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
    with pytest.raises(BackupFirstFailed):
        backup.local_backup_before(locked, now)
    store = Store(locked.db_path, cfg=cfg)
    [line] = [x for x in today_queue.queue(locked, store, cfg, now) if x.kind == "backup"]
    assert line.state == "failed"
    assert line.text and "settings can't be read" in line.text
    # The screen gets the plain reason: no file name and no parser text.
    assert ".yaml" not in line.text and "YAML" not in line.text


def test_the_reason_reaches_today_while_a_folder_for_backups_is_healthy(locked, tmp_path):
    """A refused copy is said on Today even when a folder for backups holds a good copy: the folder's health says
    nothing about copies that can't be made with the settings as they are."""
    from engine import today_queue
    from engine.storage import Store

    folder = tmp_path / "offsite"
    folder.mkdir()
    path = locked.config_dir / "storage.yaml"
    path.write_text(
        set_key(path.read_text(encoding="utf-8"), ["backups", "targets"], [{"path": str(folder), "label": ""}]),
        encoding="utf-8",
    )
    cfg = locked.config(env={})
    made = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
    backup.run_backup(locked, cfg, made)
    assert backup.state(locked, cfg, made).last_error is None  # the folder's copy is healthy
    break_an_unrelated_file(locked)
    now = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
    with pytest.raises(BackupFirstFailed):
        backup.local_backup_before(locked, now)
    store = Store(locked.db_path, cfg=cfg)
    [line] = [x for x in today_queue.queue(locked, store, cfg, now) if x.kind == "backup"]
    assert line.text and "settings can't be read" in line.text
    assert ".yaml" not in line.text and "YAML" not in line.text


def test_a_good_copy_in_the_folder_after_the_settings_read_again_clears_the_reason(locked, tmp_path):
    folder = tmp_path / "offsite"
    folder.mkdir()
    path = locked.config_dir / "storage.yaml"
    path.write_text(
        set_key(path.read_text(encoding="utf-8"), ["backups", "targets"], [{"path": str(folder), "label": ""}]),
        encoding="utf-8",
    )
    good = (locked.config_dir / "ai.yaml").read_text(encoding="utf-8")
    break_an_unrelated_file(locked)
    with pytest.raises(BackupFirstFailed):
        backup.local_backup_before(locked, datetime(2026, 12, 14, 10, 0, tzinfo=UTC))
    (locked.config_dir / "ai.yaml").write_text(good, encoding="utf-8")
    cfg = locked.config(env={})
    assert backup.settings_unreadable(backup.state(locked, cfg, datetime(2026, 12, 14, 10, 5, tzinfo=UTC)).last_error)
    later = datetime(2026, 12, 14, 11, 0, tzinfo=UTC)
    backup.run_backup(locked, cfg, later)
    assert not backup.settings_unreadable(backup.state(locked, cfg, later).last_error)


@pytest.mark.parametrize("gone", ["One", "Two"])
def test_with_two_places_a_newer_good_copy_at_either_clears_the_reason_and_the_other_places_own_warning_stays(
    locked, tmp_path, gone
):
    """The refusal is about the settings, not about one place: it is compared with the newest good copy anywhere, not
    with the last copy of the place the state happens to be about."""
    import shutil

    one, two = tmp_path / "one", tmp_path / "two"
    one.mkdir()
    two.mkdir()
    path = locked.config_dir / "storage.yaml"
    path.write_text(
        set_key(
            path.read_text(encoding="utf-8"),
            ["backups", "targets"],
            [{"path": str(one), "label": "One"}, {"path": str(two), "label": "Two"}],
        ),
        encoding="utf-8",
    )
    cfg = locked.config(env={})
    backup.run_backup(locked, cfg, datetime(2026, 12, 10, 9, 0, tzinfo=UTC))
    good = (locked.config_dir / "ai.yaml").read_text(encoding="utf-8")
    break_an_unrelated_file(locked)
    with pytest.raises(BackupFirstFailed):
        backup.local_backup_before(locked, datetime(2026, 12, 14, 10, 0, tzinfo=UTC))
    (locked.config_dir / "ai.yaml").write_text(good, encoding="utf-8")
    assert backup.settings_unreadable(backup.state(locked, cfg, datetime(2026, 12, 14, 10, 5, tzinfo=UTC)).last_error)
    # One place goes away, so only the other gets the newer good copy and the missing one keeps its older last copy.
    shutil.rmtree({"One": one, "Two": two}[gone])
    later = datetime(2026, 12, 14, 11, 0, tzinfo=UTC)
    backup.run_backup(locked, cfg, later)
    found = backup.state(locked, cfg, later)
    assert not backup.settings_unreadable(found.last_error), found.message
    assert found.needs_attention and found.place == gone, found.message  # its own warning still shows
