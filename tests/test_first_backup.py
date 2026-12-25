"""The first backup (design 7.8): choosing a backup folder makes the first backup at once, in the background, so the
person isn't asked to back up right after choosing where; and what a backup holds never includes a pasted key."""

from engine.backup import run_backup, state
from engine.config import load_config
from engine.config.yaml_edit import set_key
from engine.setup import keep_key
from engine.storage import Store
from engine.workspace import init_workspace
from tests.test_setup import client


def make(tmp_path):
    """A new workspace started with no template, as a person's is: nothing backed up and no folder chosen."""
    ws = init_workspace(tmp_path / "ws", git=False)
    cfg = load_config(ws.config_dir, env={})
    return ws, cfg, Store(ws.db_path, cfg=cfg)


def _choose(c, api, folder):
    fingerprint = c.get(f"{api}/settings").json()["fingerprint"]
    return c.post(f"{api}/setup/backup-folder", json={"path": str(folder), "label": "", "fingerprint": fingerprint})


def _watching(worker) -> list:
    """What each request to start a first backup came back with (a thread, or None), so a test can join the thread
    rather than wait for it."""
    started = []
    original = worker.first_backup_soon
    worker.first_backup_soon = lambda: started.append(original()) or started[-1]
    return started


def test_choosing_a_backup_folder_makes_the_first_backup(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    started = _watching(c.app.state.worker)
    folder = tmp_path / "drive"
    second = tmp_path / "second"
    folder.mkdir()
    second.mkdir()
    assert c.get(f"{api}/status").json()["backup"]["configured"] is False
    # A key is set first (with none, choosing makes one: tests/test_backup_key_at_setup.py).
    fingerprint = c.get(f"{api}/settings").json()["fingerprint"]
    assert c.post(f"{api}/backup-key", json={"make": True, "fingerprint": fingerprint}).status_code == 200
    assert _choose(c, api, folder).status_code == 200
    # The backup is made without any further request, and the app no longer asks for one.
    [thread] = started
    thread.join(timeout=15)
    backup = c.get(f"{api}/status").json()["backup"]
    assert backup["last_success"] is not None
    assert backup["configured"] is True and backup["needs_attention"] is False and backup["last_error"] is None
    copies = [p for p in folder.iterdir() if p.is_dir()]
    assert len(copies) == 1 and (copies[0] / "thimbleby.db").is_file() and (copies[0] / "config").is_dir()
    # A folder chosen after that replaces the first (backups go to one place), and the new place gets its first copy.
    assert _choose(c, api, second).status_code == 200
    [_, again] = started
    again.join(timeout=15)
    assert [t["path"] for t in c.get(f"{api}/backups").json()["targets"]] == [str(second)]
    assert len([p for p in second.iterdir() if p.is_dir()]) == 1
    assert len([p for p in folder.iterdir() if p.is_dir()]) == 1


def test_the_first_backup_records_a_failure_when_the_folder_is_gone(tmp_path):
    from engine.worker import Events, Worker

    ws, cfg, store = make(tmp_path)
    folder = tmp_path / "unplugged"
    folder.mkdir()
    worker = Worker(ws, store, cfg, Events())
    # Settings that name a folder which then goes away, as a drive that was disconnected does.
    path = ws.config_dir / "storage.yaml"
    path.write_text(
        set_key(path.read_text(encoding="utf-8"), ["backups", "targets"], [{"path": str(folder), "label": ""}]),
        encoding="utf-8",
    )
    folder.rmdir()
    thread = worker.first_backup_soon()
    assert thread is not None
    thread.join(timeout=15)
    state_now = state(ws, load_config(ws.config_dir, env={}))
    assert state_now.last_success is None and state_now.last_error and "isn't there" in state_now.last_error
    assert state_now.needs_attention is True
    store.close()


def test_two_backups_in_the_same_second_each_get_a_folder(tmp_path):
    from datetime import UTC, datetime

    ws, cfg, store = make(tmp_path)
    folder = tmp_path / "drive"
    folder.mkdir()
    cfg = ws.config(env={}, flags={"storage.backups.targets": [{"path": str(folder), "label": ""}]})
    now = datetime(2026, 10, 12, 10, 0, 0, tzinfo=UTC)
    run_backup(ws, cfg, now)
    status = run_backup(ws, cfg, now)
    assert status[str(folder)]["last_error"] is None
    assert len([p for p in folder.iterdir() if p.is_dir()]) == 2


def test_a_pasted_key_is_never_in_a_backup(tmp_path):
    ws, cfg, store = make(tmp_path)
    key = "sk-made-up-key-for-this-test"
    keep_key(ws, "my-account", key)
    folder = tmp_path / "drive"
    folder.mkdir()
    flags = {"storage.backups.targets": [{"path": str(folder), "label": ""}]}
    run_backup(ws, ws.config(env={}, flags=flags))
    copies = [p for p in folder.iterdir() if p.is_dir()]
    assert len(copies) == 1
    holders = [p for p in copies[0].rglob("*") if p.is_file() and key.encode() in p.read_bytes()]
    assert holders == []
    assert not any(part in (".thimbleby", ".cockpit") for p in copies[0].rglob("*") for part in p.parts)
    # The key is where the screen says it is: on this computer, in the workspace's private folder.
    assert (ws.private_dir / "keys" / "my-account").read_text(encoding="utf-8").strip() == key


def test_the_scheduled_backup_and_the_first_one_make_one_copy_between_them(tmp_path):
    """S-0339: choosing a folder starts the first backup, and the scheduled pass may find the same backup due a moment
    later; both asked, so the second finds the first made and makes nothing."""
    from engine.worker import Events, Worker

    ws, cfg, store = make(tmp_path)
    folder = tmp_path / "drive"
    folder.mkdir()
    worker = Worker(ws, store, cfg, Events())
    path = ws.config_dir / "storage.yaml"
    path.write_text(
        set_key(path.read_text(encoding="utf-8"), ["backups", "targets"], [{"path": str(folder), "label": ""}]),
        encoding="utf-8",
    )
    worker.cfg = load_config(ws.config_dir, env={})
    # The scheduled pass found a backup due, then the first backup (the folder just chosen) ran before it got the lock.
    assert worker.first_backup_soon().join(timeout=15) is None
    assert len([p for p in folder.iterdir() if p.is_dir()]) == 1
    from engine import backup

    assert backup.due(ws, worker.cfg) is False
    ran = worker.backup_if_due()
    assert ran is False
    # Even when the scheduled pass's own first look said "due", asked again under the lock it makes nothing.
    status = backup.run_backup(ws, worker.cfg, only_if=lambda: backup.due(ws, worker.cfg))
    assert status[str(folder)]["last_success"] is not None
    assert len([p for p in folder.iterdir() if p.is_dir()]) == 1
    store.close()
