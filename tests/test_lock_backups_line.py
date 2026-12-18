"""S-1120: a workspace whose backups already go to a folder with no key is asked once to lock them. One Today line,
"Lock your backups", until a key is set or the person says Not now; backups keep running meanwhile; a copy kept on this
computer alone is not asked about."""

from engine import suggestions
from engine.config.schema import BackupTarget
from tests.test_follow_up_lines import backing_up, env  # noqa: F401  (the promise lines' workspace fixture)
from tests.test_promise_lines import NOW, lines


def _lock_lines(env):  # noqa: F811
    return [x for x in lines(env) if x.kind == "backup" and x.state == "unlocked"]


def test_a_folder_with_no_key_shows_the_one_line_and_a_key_removes_it(env):  # noqa: F811
    ws, cfg, _ = env
    backing_up(env, target=True, locked=False, last_success=NOW.isoformat())
    (line,) = _lock_lines(env)
    assert (line.key, line.group, line.subject) == ("backup_lock", "setup", "drive")
    cfg.storage.backups.encrypt = "backup-key"
    assert _lock_lines(env) == []


def test_a_local_copy_alone_is_not_asked_about(env):  # noqa: F811
    backing_up(env, target=False)
    assert _lock_lines(env) == []


def test_not_now_keeps_the_line_off_for_good_and_taking_it_back_shows_it(env):  # noqa: F811
    ws, cfg, store = env
    backing_up(env, target=True, locked=False, last_success=NOW.isoformat())
    (line,) = _lock_lines(env)
    signal = suggestions.put_off(store, cfg, line, NOW)
    assert _lock_lines(env) == []
    # Even a long time later, and with another folder in the list, it does not come back.
    cfg.storage.backups.targets = [*cfg.storage.backups.targets, BackupTarget(path="/backups/other", label="other")]
    assert _lock_lines(env) == []
    assert suggestions.take_back(store, signal)
    assert len(_lock_lines(env)) == 1


def test_backups_keep_running_while_the_line_waits(env, tmp_path):  # noqa: F811
    """A due scheduled copy is made to the unlocked folder while the line is still open, and the line stays."""
    from datetime import UTC, datetime, timedelta

    from engine import backup
    from engine.worker import Events, Worker

    ws, cfg, store = env
    folder = tmp_path / "drive"
    folder.mkdir()
    cfg.storage.backups.targets = [BackupTarget(path=str(folder), label="drive")]
    cfg.storage.backups.encrypt = ""
    old = datetime.now(UTC) - timedelta(hours=cfg.storage.backups.every_hours + 1)
    backup._save(ws, {str(folder): {"last_success": old.isoformat()}})
    assert _lock_lines(env) and [p for p in folder.iterdir()] == []
    worker = Worker(ws, store, cfg, Events())
    assert worker.backup_if_due() is True
    made = [p for p in folder.iterdir() if p.is_dir()]
    assert len(made) == 1 and (made[0] / "thimbleby.db").is_file()
    after = backup._load(ws)[str(folder)]
    assert datetime.fromisoformat(after["last_success"]) > old and not after.get("last_error")
    assert len(_lock_lines(env)) == 1
    assert [x for x in lines(env) if x.kind == "backup" and x.state in ("failed", "overdue")] == []


def test_not_now_on_the_line_is_accepted_by_the_route_and_gives_no_day_it_comes_back(env):  # noqa: F811
    from tests.test_setup import client

    ws, cfg, store = env
    backing_up(env, target=True, locked=False, last_success=NOW.isoformat())
    c, api = client(ws, cfg, store)
    assert any(x["state"] == "unlocked" for x in c.get(f"{api}/today/queue").json())
    done = c.post(f"{api}/suggestions/not-now", json={"key": "backup_lock"})
    assert done.status_code == 200, done.text
    assert done.json()["until"] is None
    assert not any(x["state"] == "unlocked" for x in c.get(f"{api}/today/queue").json())
