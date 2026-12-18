"""S-1140: leaving out backups in setup never leaves a cloud folder copying. The reviewer's path: a fresh workspace, a
cloud drive on the computer, backups left out, some data added, and time for the schedule to run: no folder is
chosen, none is made in the drive, no copy goes off the computer, and the drive is only ever a suggestion."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from engine import cloud_folders
from engine.config import load_config
from engine.storage import WriteContext
from engine.worker import Events, Worker
from tests.test_cloud_folders import a_drive, with_home
from tests.test_first_backup import make
from tests.test_setup import client

_PM = WriteContext("pm", "trusted", "test.skipped")


def _everything_under(folder: Path) -> list[str]:
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*"))


def test_backups_left_out_in_setup_leave_no_folder_chosen_made_or_copied_to(tmp_path, monkeypatch):
    home = tmp_path / "home"
    with_home(monkeypatch, home)
    ws, cfg, store = make(tmp_path)
    system = cloud_folders.system_name()
    drive = next(d for d in cfg.storage.backups.cloud_folders if getattr(d, system))
    root = a_drive(home, drive, system)
    c, api = client(ws, cfg, store)
    before = _everything_under(root)

    assert c.post(f"{api}/setup/backup/skip").status_code == 200
    # Some data is added after the step was left out.
    fresh = open_store(ws)
    with fresh.transaction() as tx:
        tx.create("person", {"full_name": "Added After Skipping"}, _PM)
    # The schedule has every chance to run, a day and more later.
    worker = Worker(ws, fresh, load_config(ws.config_dir, env={}), Events())
    for days in (0, 1, 2):
        worker.now = lambda days=days: datetime(2026, 12, 14, 9, 0, tzinfo=UTC) + timedelta(days=days)
        worker.backup_if_due()

    after = load_config(ws.config_dir, env={}).storage.backups
    assert after.targets == [] and after.encrypt == ""
    assert _everything_under(root) == before  # nothing made in the drive, no copy in it
    shown = c.get(f"{api}/status").json()["backup"]
    assert shown["configured"] is False and shown["folder"] == ""
    # The drive is a suggestion the person can still take, never the destination.
    offered = c.get(f"{api}/setup/backup-folders").json()["folders"]
    assert offered and offered[0]["recommended"] is True
    assert c.get(f"{api}/backups").json()["targets"] == []


def open_store(ws):
    from engine.storage import Store

    return Store(ws.db_path, cfg=ws.config())
