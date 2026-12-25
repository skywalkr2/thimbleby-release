"""S-1110: a folder chosen for backups gets no copy until a key is set. Choosing one with no key makes the key, saves
it with the folder and shows it once; the first copy is made only after the person says they have saved it, and is
locked."""

from __future__ import annotations

from pathlib import Path

from engine import backup_crypto, cloud_folders
from engine.config import load_config
from engine.storage import Store
from tests.test_cloud_folders import a_drive, with_home
from tests.test_first_backup import _watching, make
from tests.test_setup import client


def _fingerprint(c, api) -> str:
    return c.get(f"{api}/settings").json()["fingerprint"]


def _copies(folder: Path) -> list[Path]:
    return [p for p in folder.iterdir() if p.is_dir()]


def _drive_route(tmp_path, monkeypatch):
    home = tmp_path / "home"
    with_home(monkeypatch, home)
    ws, cfg, store = make(tmp_path)
    system = cloud_folders.system_name()
    drive = next(d for d in cfg.storage.backups.cloud_folders if getattr(d, system))
    root = a_drive(home, drive, system)
    c, api = client(ws, cfg, store)
    return ws, cfg, c, api, drive, root


def test_choosing_a_cloud_drive_with_no_key_makes_and_shows_the_key_and_writes_no_copy_yet(tmp_path, monkeypatch):
    ws, cfg, c, api, drive, root = _drive_route(tmp_path, monkeypatch)
    started = _watching(c.app.state.worker)
    done = c.post(f"{api}/setup/backup-folder/cloud", json={"name": drive.name, "fingerprint": _fingerprint(c, api)})
    assert done.status_code == 200, done.text
    made = done.json()["made"]
    assert made and len(made) >= 16
    after = load_config(ws.config_dir, env={}).storage.backups
    # The folder and the key are saved together; the key is on this computer and never in the settings or later answers.
    assert after.targets and after.encrypt
    assert (ws.private_dir / "keys" / "backup-key").read_text(encoding="utf-8").strip() == made
    assert made not in c.get(f"{api}/settings").text and made not in c.get(f"{api}/backup-key").text
    # Nothing is written to the drive until the person has the key.
    folder = Path(after.targets[0].path)
    assert started == [] and _copies(folder) == []


def test_after_the_person_has_saved_the_key_the_first_copy_is_made_and_it_is_locked(tmp_path, monkeypatch):
    ws, cfg, c, api, drive, root = _drive_route(tmp_path, monkeypatch)
    started = _watching(c.app.state.worker)
    c.post(f"{api}/setup/backup-folder/cloud", json={"name": drive.name, "fingerprint": _fingerprint(c, api)})
    folder = Path(load_config(ws.config_dir, env={}).storage.backups.targets[0].path)
    assert c.post(f"{api}/setup/backup-first").status_code == 200
    [thread] = started
    thread.join(timeout=30)
    [copy] = _copies(folder)
    assert backup_crypto.encrypted(copy)
    assert c.get(f"{api}/status").json()["backup"]["encrypted"] is True


def test_another_folder_with_no_key_is_locked_from_the_first_copy_too(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    started = _watching(c.app.state.worker)
    folder = tmp_path / "usb"
    folder.mkdir()
    done = c.post(
        f"{api}/setup/backup-folder", json={"path": str(folder), "label": "", "fingerprint": _fingerprint(c, api)}
    )
    assert done.status_code == 200, done.text
    assert done.json()["made"] and started == [] and _copies(folder) == []
    c.post(f"{api}/setup/backup-first")
    started[0].join(timeout=30)
    [copy] = _copies(folder)
    assert backup_crypto.encrypted(copy)


def test_a_key_already_set_is_used_and_not_shown_and_the_first_copy_is_made_at_once(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    started = _watching(c.app.state.worker)
    kept = c.post(f"{api}/backup-key", json={"make": True, "fingerprint": _fingerprint(c, api)})
    assert kept.status_code == 200 and kept.json()["made"]
    folder = tmp_path / "usb"
    folder.mkdir()
    done = c.post(
        f"{api}/setup/backup-folder", json={"path": str(folder), "label": "", "fingerprint": _fingerprint(c, api)}
    )
    assert done.status_code == 200 and done.json()["made"] is None
    started[0].join(timeout=30)
    [copy] = _copies(folder)
    assert backup_crypto.encrypted(copy)


def test_leaving_the_step_without_saying_the_key_is_saved_writes_no_copy_at_all(tmp_path):
    """S-1130 (was: the scheduled backup is locked, never plain): a key waiting to be saved holds every copy, the
    scheduled one and the manual one, so nothing is ever written that the person could not open later."""
    from engine.backup import run_backup

    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    folder = tmp_path / "usb"
    folder.mkdir()
    c.post(f"{api}/setup/backup-folder", json={"path": str(folder), "label": "", "fingerprint": _fingerprint(c, api)})
    run_backup(ws, load_config(ws.config_dir, env={}))
    assert _copies(folder) == []
    assert c.post(f"{api}/backup").status_code == 200
    assert _copies(folder) == []


def _restart(ws):
    """A new app on the same workspace, reading its settings fresh, as after closing and opening it again."""
    cfg = load_config(ws.config_dir, env={})
    return client(ws, cfg, Store(ws.db_path, cfg=cfg)) + (cfg,)


def test_a_key_made_at_setup_and_never_confirmed_still_waits_after_a_restart_and_nothing_is_copied(tmp_path):
    from engine.worker import Events, Worker

    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    folder = tmp_path / "usb"
    folder.mkdir()
    done = c.post(
        f"{api}/setup/backup-folder", json={"path": str(folder), "label": "", "fingerprint": _fingerprint(c, api)}
    )
    assert done.json()["made"]
    # The person closes the app here, before saying the key is saved. A new app starts on the same files.
    c2, api2, cfg2 = _restart(ws)
    worker = Worker(ws, Store(ws.db_path, cfg=cfg2), cfg2, Events())
    worker.backup_if_due()
    assert _copies(folder) == []
    assert c2.post(f"{api2}/backup").status_code == 200
    assert _copies(folder) == []
    shown = c2.get(f"{api2}/status").json()["backup"]
    assert shown["needs_attention"] is True and shown["key_pending"] is True
    assert "key" in (shown["last_error"] or "").lower()
    # Today says it, in one line, with its own state.
    line = next(x for x in c2.get(f"{api2}/today/queue").json() if x["kind"] == "backup")
    assert line["state"] == "key_pending"
    # Saying the key is saved is what lets the first copy be made, and it is locked.
    started = _watching(c2.app.state.worker)
    assert c2.post(f"{api2}/setup/backup-first").status_code == 200
    started[0].join(timeout=30)
    [copy] = _copies(folder)
    assert backup_crypto.encrypted(copy)
    assert c2.get(f"{api2}/status").json()["backup"]["key_pending"] is False


def test_after_a_restart_the_person_can_see_the_waiting_key_again_before_saying_it_is_saved(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    folder = tmp_path / "usb"
    folder.mkdir()
    made = c.post(
        f"{api}/setup/backup-folder", json={"path": str(folder), "label": "", "fingerprint": _fingerprint(c, api)}
    ).json()["made"]
    c2, api2, _ = _restart(ws)
    again = c2.post(f"{api2}/setup/backup-key/show")
    assert again.status_code == 200 and again.json()["made"] == made
    # Once it is confirmed it is never shown again.
    c2.post(f"{api2}/setup/backup-first")
    assert c2.post(f"{api2}/setup/backup-key/show").status_code == 409
    assert made not in c2.get(f"{api2}/settings").text


def test_after_a_restart_the_person_can_replace_the_waiting_key_and_the_new_one_is_what_locks_the_copies(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    folder = tmp_path / "usb"
    folder.mkdir()
    first = c.post(
        f"{api}/setup/backup-folder", json={"path": str(folder), "label": "", "fingerprint": _fingerprint(c, api)}
    ).json()["made"]
    c2, api2, _ = _restart(ws)
    done = c2.post(f"{api2}/setup/backup-key/replace", json={"fingerprint": _fingerprint(c2, api2)})
    assert done.status_code == 200, done.text
    second = done.json()["made"]
    assert second and second != first
    assert _copies(folder) == []  # replacing it is not saying it is saved: still waiting
    assert c2.get(f"{api2}/status").json()["backup"]["key_pending"] is True
    started = _watching(c2.app.state.worker)
    c2.post(f"{api2}/setup/backup-first")
    started[0].join(timeout=30)
    [copy] = _copies(folder)
    assert backup_crypto.encrypted(copy)
    from engine.backup import restore_backup

    restore_backup(copy, tmp_path / "back", second)  # the new key opens it; the first would not


def test_a_key_the_person_gave_themselves_never_waits(tmp_path):
    from engine import backup

    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    kept = c.post(f"{api}/backup-key", json={"make": True, "fingerprint": _fingerprint(c, api)})
    assert kept.status_code == 200
    folder = tmp_path / "usb"
    folder.mkdir()
    c.post(f"{api}/setup/backup-folder", json={"path": str(folder), "label": "", "fingerprint": _fingerprint(c, api)})
    assert backup.key_pending(ws, load_config(ws.config_dir, env={})) is False
    assert c.get(f"{api}/status").json()["backup"]["key_pending"] is False


def test_giving_another_key_while_one_waits_ends_the_wait(tmp_path):
    from engine import backup

    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    folder = tmp_path / "usb"
    folder.mkdir()
    c.post(f"{api}/setup/backup-folder", json={"path": str(folder), "label": "", "fingerprint": _fingerprint(c, api)})
    assert backup.key_pending(ws, load_config(ws.config_dir, env={})) is True
    c.post(f"{api}/backup-key", json={"make": True, "fingerprint": _fingerprint(c, api)})
    assert backup.key_pending(ws, load_config(ws.config_dir, env={})) is False


def test_a_refused_folder_makes_no_key(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    refused = c.post(
        f"{api}/setup/backup-folder",
        json={"path": str(tmp_path / "no-such-folder"), "label": "", "fingerprint": _fingerprint(c, api)},
    )
    assert refused.status_code == 400
    assert not (ws.private_dir / "keys").exists() or not list((ws.private_dir / "keys").glob("backup-key*"))
    assert load_config(ws.config_dir, env={}).storage.backups.encrypt in (None, "")
