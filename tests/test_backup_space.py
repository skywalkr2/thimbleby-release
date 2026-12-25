"""S-1590: backups don't fill the disk. Fewer whole copies by default, each place's size shown, the oldest copies go
first when free space is below the last copy's size (one is always kept), copies made before a change have their own
small pool so they never push the daily ones out, and leftover temporary copies are swept."""

from datetime import timedelta

import pytest

from engine import backup
from engine.backup import overview, run_backup, run_local, sweep_temporary
from engine.config.schema import BackupSettings
from engine.workspace import init_workspace
from tests.conftest import DEMO_B
from tests.test_update_restore import NOW


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "thimbleby", template=DEMO_B, git=False)
    folder = tmp_path / "offsite"
    folder.mkdir()
    flags = {
        "storage.backups.targets": [{"path": str(folder)}],
        "storage.backups.local_folder": str(tmp_path / "mine"),
        # the defaults, whatever the made-up workspace sets
        "storage.backups.keep": 7,
        "storage.backups.local_keep": 3,
        "storage.backups.before_keep": 3,
    }
    return ws, ws.config(env={}, flags=flags), folder


def dated(folder):
    return sorted(p.name for p in folder.iterdir() if p.is_dir() and not p.name.startswith("."))


def test_the_defaults_keep_seven_per_folder_three_on_the_computer_and_three_before_changes():
    settings = BackupSettings()
    assert (settings.keep, settings.local_keep, settings.before_keep) == (7, 3, 3)


def test_copies_made_before_changes_have_their_own_pool_and_never_push_the_daily_ones_out(env):
    ws, cfg, folder = env
    for day in range(7):
        run_backup(ws, cfg, NOW + timedelta(days=day))
    daily = dated(folder)
    assert len(daily) == 7
    for press in range(14):  # fourteen Release all presses in a day
        run_backup(ws, cfg, NOW + timedelta(days=7, minutes=press), before=True)
    after = dated(folder)
    assert set(daily) <= set(after)  # every daily copy is still there
    assert len(after) == 7 + 3  # and the changes' own pool holds three


def test_daily_copies_are_still_pruned_to_keep_and_the_local_pool_follows_the_same_rule(env):
    ws, cfg, folder = env
    for day in range(10):
        run_backup(ws, cfg, NOW + timedelta(days=day))
    assert len(dated(folder)) == cfg.storage.backups.keep == 7
    mine = backup.local_folder(ws, cfg.storage.backups)
    for day in range(5):
        run_local(ws, cfg.storage.backups, NOW + timedelta(days=day))
    run_local(ws, cfg.storage.backups, NOW + timedelta(days=6), before=True)
    run_local(ws, cfg.storage.backups, NOW + timedelta(days=7), before=True)
    assert len(dated(mine)) == 3 + 2


def test_below_the_last_copys_size_free_space_removes_the_oldest_first_and_keeps_one(env, monkeypatch):
    ws, cfg, folder = env
    for day in range(4):
        run_backup(ws, cfg, NOW + timedelta(days=day))
    first_four = dated(folder)
    size = backup._load(ws)[str(folder)]["size_bytes"]
    monkeypatch.setattr(backup, "_free_bytes", lambda path: size // 2)  # never enough room
    run_backup(ws, cfg, NOW + timedelta(days=4))
    left = dated(folder)
    assert len(left) == 2  # all but the newest were removed to make room, then the new copy was made
    assert left[0] == first_four[-1]  # the newest of the earlier ones stayed: one is always kept


def test_with_room_nothing_is_removed_early(env, monkeypatch):
    ws, cfg, folder = env
    for day in range(3):
        run_backup(ws, cfg, NOW + timedelta(days=day))
    monkeypatch.setattr(backup, "_free_bytes", lambda path: 10**15)
    run_backup(ws, cfg, NOW + timedelta(days=3))
    assert len(dated(folder)) == 4


def test_the_page_shows_each_places_copies_and_their_size(env):
    ws, cfg, folder = env
    run_backup(ws, cfg, NOW)
    run_backup(ws, cfg, NOW + timedelta(days=1))
    run_local(ws, cfg.storage.backups, NOW)
    found = overview(ws, cfg, NOW + timedelta(days=1))
    (target,) = found.targets
    assert target.held_copies == 2 and target.held_bytes and target.held_bytes > 0
    assert found.local_held_copies == 1 and found.local_held_bytes


def test_leftover_temporary_copies_are_swept_once_and_nothing_else_in_the_private_folder(env):
    ws, cfg, folder = env
    ws.private_dir.mkdir(parents=True, exist_ok=True)
    for name in ("verify-abc", "backup-xyz"):
        (ws.private_dir / name).mkdir()
        (ws.private_dir / name / "thimbleby.db").write_bytes(b"plain copy")
    (ws.private_dir / "backup-key-pending.json").write_text("{}", encoding="utf-8")
    (ws.private_dir / "workspace-id").write_text("kept\n", encoding="utf-8")
    assert sweep_temporary(ws) == 2
    assert [p.name for p in ws.private_dir.iterdir() if p.name.startswith(("verify-", "backup-"))] == [
        "backup-key-pending.json"
    ]
    assert (ws.private_dir / "workspace-id").is_file()
    assert sweep_temporary(ws) == 0  # once per process
