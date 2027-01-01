"""The folder chooser and where backups go (X97, X100, X58): a folder the computer keeps for itself is never browsed or
accepted, the way down is a trail the screen shows as a breadcrumb, a new folder is made through the app, choosing a
backup place replaces the old one, and a place can be taken out."""

import os
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace

import pytest

from engine import cloud_folders, folder_rules
from engine.backup import overview, run_backup
from engine.config import load_config
from engine.storage import Store
from engine.workspace import init_workspace
from tests.platforms import WINDOWS
from tests.test_cloud_folders import with_home
from tests.test_setup import client

#: Folders this computer keeps for itself: the top of its own drive, then ones that are there and ones inside them.
if WINDOWS:
    TOP, KEPT = f"{os.environ['SYSTEMDRIVE']}\\", [os.environ["SYSTEMROOT"], os.environ["PROGRAMFILES"]]
    KEPT_INSIDE = [rf"{KEPT[0]}\System32"]
else:
    TOP, KEPT, KEPT_INSIDE = "/", ["/etc", "/usr"], ["/usr/share", "/proc/1"]

drives_are_folders = pytest.mark.skipif(WINDOWS, reason="a drive on Windows is a letter, never a folder under a place")


def make(tmp_path):
    ws = init_workspace(tmp_path / "ws", git=False)
    cfg = load_config(ws.config_dir, env={})
    return ws, cfg, Store(ws.db_path, cfg=cfg)


def test_the_computer_s_own_folders_are_named_by_one_rule_and_a_home_folder_is_never_one(tmp_path, monkeypatch):
    with_home(monkeypatch, tmp_path / "home")
    for system in (TOP, *KEPT, *KEPT_INSIDE):
        assert folder_rules.is_system_folder(Path(system)), system
        assert folder_rules.system_folder_problem(Path(system))
    assert not folder_rules.is_system_folder((tmp_path / "home").resolve())
    assert not folder_rules.is_system_folder((tmp_path / "home" / "etc").resolve())
    assert not folder_rules.is_system_folder(Path("/mnt/drive"))


def test_the_chooser_starts_at_home_refuses_system_folders_and_gives_a_trail(tmp_path, monkeypatch):
    home = tmp_path / "home"
    with_home(monkeypatch, home)
    (home / "Documents" / "Backups").mkdir(parents=True)
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    start = c.get(f"{api}/setup/folders").json()
    assert start["home"] is True and start["path"] == str(home.resolve())
    deep = c.get(f"{api}/setup/folders", params={"path": str(home / "Documents" / "Backups")}).json()
    assert [(s["name"], s["home"]) for s in deep["trail"]] == [
        (home.name, True),
        ("Documents", False),
        ("Backups", False),
    ]
    assert deep["parent"] == str((home / "Documents").resolve())
    # Up from home is never the computer's own folders: no parent folder, only the top level (the home folder and the
    # other drives, S-1800).
    assert start["parent"] is None and start["top"] is False
    for system in (TOP, *KEPT):
        refused = c.get(f"{api}/setup/folders", params={"path": system})
        assert refused.status_code == 400 and "belongs to the computer" in refused.json()["detail"], system


def test_a_macs_app_is_not_offered_as_a_folder(tmp_path, monkeypatch):
    """S-3116: an app is a folder on the disk and no place for copies; a folder that only has such a name is still
    offered."""
    home = tmp_path / "home"
    with_home(monkeypatch, home)
    (home / "Example Tool.app" / "Contents").mkdir(parents=True)
    for folder in ("Documents", "Notes on the new.app"):
        (home / folder).mkdir()
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    assert c.get(f"{api}/setup/folders").json()["folders"] == ["Documents", "Notes on the new.app"]


def test_a_backup_folder_in_a_system_folder_is_refused_with_a_plain_reason(tmp_path, monkeypatch):
    with_home(monkeypatch, tmp_path / "home")
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    for system in (*KEPT, KEPT_INSIDE[0]):
        check = c.get(f"{api}/setup/folder-check", params={"path": system}).json()
        assert check["ok"] is False and "belongs to the computer" in check["problem"], system
        fingerprint = c.get(f"{api}/settings").json()["fingerprint"]
        refused = c.post(f"{api}/setup/backup-folder", json={"path": system, "label": "", "fingerprint": fingerprint})
        assert refused.status_code == 400


def test_a_new_folder_is_made_inside_the_one_shown_and_only_there(tmp_path, monkeypatch):
    home = tmp_path / "home"
    with_home(monkeypatch, home)
    (home / "Documents").mkdir()
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    made = c.post(f"{api}/setup/folders/new", json={"inside": str(home / "Documents"), "name": "My backups"})
    assert made.status_code == 200 and (home / "Documents" / "My backups").is_dir()
    assert made.json()["path"] == str((home / "Documents" / "My backups").resolve())
    again = c.post(f"{api}/setup/folders/new", json={"inside": str(home / "Documents"), "name": "My backups"})
    assert again.status_code == 400 and "already" in again.json()["detail"]
    for bad in ("", "  ", "..", "a/b", ".hidden", "x" * 101):
        refused = c.post(f"{api}/setup/folders/new", json={"inside": str(home / "Documents"), "name": bad})
        assert refused.status_code == 400, bad
    system = c.post(f"{api}/setup/folders/new", json={"inside": "/etc", "name": "mine"})
    assert system.status_code == 400 and not Path("/etc/mine").exists()


def test_choosing_a_backup_folder_replaces_the_old_one_and_a_place_can_be_removed(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()

    def choose(folder):
        fingerprint = c.get(f"{api}/settings").json()["fingerprint"]
        return c.post(f"{api}/setup/backup-folder", json={"path": str(folder), "label": "", "fingerprint": fingerprint})

    def places():
        return [t["path"] for t in c.get(f"{api}/backups").json()["targets"]]

    assert choose(first).status_code == 200
    assert choose(second).status_code == 200
    assert places() == [str(second.resolve())]
    # Choosing the same place again changes nothing and is not an error.
    assert choose(second).status_code == 200 and places() == [str(second.resolve())]
    fingerprint = c.get(f"{api}/settings").json()["fingerprint"]
    gone = c.request(
        "DELETE", f"{api}/setup/backup-folder", json={"path": str(second.resolve()), "fingerprint": fingerprint}
    )
    assert gone.status_code == 200 and places() == []
    fingerprint = c.get(f"{api}/settings").json()["fingerprint"]
    missing = c.request("DELETE", f"{api}/setup/backup-folder", json={"path": str(second), "fingerprint": fingerprint})
    assert missing.status_code == 404


def test_a_copy_reached_through_two_places_is_listed_once(tmp_path):
    ws, cfg, store = make(tmp_path)
    outer = tmp_path / "outer"
    inner = outer / "inner"
    inner.mkdir(parents=True)
    from engine.config.yaml_edit import set_key

    path = ws.config_dir / "storage.yaml"
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    targets = [{"path": str(inner), "label": "one"}, {"path": str(inner / "."), "label": "two"}]
    path.write_text(
        set_key(text, ["backups", "targets"], targets) if text else f"backups:\n  targets: {targets}\n",
        encoding="utf-8",
    )
    cfg = load_config(ws.config_dir, env={})
    run_backup(ws, cfg)
    found = overview(ws, cfg)
    assert len(found.copies) == len({c.path for c in found.copies}) == 1
    assert len([p for p in inner.iterdir() if p.is_dir()]) == 1


def test_a_typed_backup_key_has_a_most_as_well_as_a_least(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    most = cfg.storage.backups.key_max_chars
    fingerprint = c.get(f"{api}/settings").json()["fingerprint"]
    long = c.post(f"{api}/backup-key", json={"value": "k" * (most + 1), "fingerprint": fingerprint})
    assert long.status_code == 400 and f"at most {most} characters" in long.json()["detail"]
    fingerprint = c.get(f"{api}/settings").json()["fingerprint"]
    assert c.post(f"{api}/backup-key", json={"value": "k" * most, "fingerprint": fingerprint}).status_code == 200


@drives_are_folders
def test_above_home_is_the_top_level_with_the_other_drives_and_they_can_be_opened_and_chosen_s1800(
    tmp_path, monkeypatch
):
    """The reviewer's path: no cloud drive, a USB drive plugged in. Up from home is the top level, which lists the home
    folder and the drive; the drive opens, and a folder on it can take backups. The computer's own folders are never
    listed there, even under a place drives are put."""
    home = tmp_path / "home"
    with_home(monkeypatch, home)
    media = tmp_path / "media"
    (media / "USB STICK" / "Backups").mkdir(parents=True)
    (media / ".hidden").mkdir()
    user = folder_rules._user() or "someone"
    monkeypatch.setattr(folder_rules, "_user", lambda: user)
    (media / user / "Second disk").mkdir(parents=True)
    monkeypatch.setattr(folder_rules, "MOUNT_ROOTS", (str(media), str(tmp_path / "not-there")))
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    top = c.get(f"{api}/setup/folders", params={"top": "true"}).json()
    assert top["top"] is True and top["path"] == "" and top["parent"] is None and top["folders"] == []
    assert top["places"][0]["name"] == home.name and top["places"][0]["home"] is True
    assert sorted((p["name"], p["home"]) for p in top["places"][1:]) == [("Second disk", False), ("USB STICK", False)]
    usb = next(p["path"] for p in top["places"] if p["name"] == "USB STICK")
    opened = c.get(f"{api}/setup/folders", params={"path": usb}).json()
    assert opened["folders"] == ["Backups"] and opened["trail"][0]["name"] == "USB STICK"
    check = c.get(f"{api}/setup/folder-check", params={"path": str(Path(usb) / "Backups")}).json()
    assert check["ok"] is True


def test_on_windows_the_other_drives_are_letters_and_the_computer_s_own_is_not_offered(monkeypatch):
    kept = {"SYSTEMDRIVE": "C:", "SystemRoot": r"C:\Windows", "ProgramFiles": r"C:\Program Files"}
    monkeypatch.setattr(folder_rules, "os", SimpleNamespace(name="nt", environ=kept))
    monkeypatch.setattr(folder_rules, "Path", PureWindowsPath)
    monkeypatch.setattr(folder_rules, "_home", lambda: PureWindowsPath(r"C:\Users\someone"))
    monkeypatch.setattr(folder_rules, "_there", lambda top: str(top) in ("C:\\", "E:\\"))
    assert folder_rules.other_drives() == [("E:", "E:\\")]
    for system in ("C:\\", r"C:\Windows", r"c:\windows\System32", r"C:\Program Files\Program"):
        assert folder_rules.is_system_folder(PureWindowsPath(system)), system
    for own in ("E:\\", r"E:\Backups", r"C:\Users\someone\Documents"):
        assert not folder_rules.is_system_folder(PureWindowsPath(own)), own
    # The way down starts at the drive, named as the top level names it.
    assert [name for name, _, _ in folder_rules.trail(PureWindowsPath(r"E:\Backups\Work"))] == ["E:", "Backups", "Work"]


@drives_are_folders
def test_a_drive_under_a_part_the_computer_keeps_is_the_person_s_but_the_part_itself_is_not(tmp_path, monkeypatch):
    with_home(monkeypatch, tmp_path / "home")
    monkeypatch.setattr(folder_rules, "MOUNT_ROOTS", ("/run/media",))
    assert not folder_rules.is_system_folder(Path("/run/media/someone/USB"))
    assert folder_rules.is_system_folder(Path("/run/media"))
    assert folder_rules.is_system_folder(Path("/run/user"))


def test_a_backup_folder_on_the_same_disk_as_the_work_is_said_so_and_one_on_another_is_not_s1800(tmp_path, monkeypatch):
    home = tmp_path / "home"
    with_home(monkeypatch, home)
    (home / "Documents").mkdir(parents=True)
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    check = c.get(f"{api}/setup/folder-check", params={"path": str(home / "Documents")}).json()
    assert check["ok"] is True and check["same_disk"] is True
    monkeypatch.setattr(folder_rules, "same_disk", lambda folder, other: False)
    other = c.get(f"{api}/setup/folder-check", params={"path": str(home / "Documents")}).json()
    assert other["ok"] is True and other["same_disk"] is False


def test_a_folder_inside_a_cloud_drive_the_step_knows_is_never_called_a_copy_on_the_same_disk_s1968(
    tmp_path, monkeypatch
):
    home = tmp_path / "home"
    with_home(monkeypatch, home)
    ws, cfg, store = make(tmp_path)
    place = next(p for d in cfg.storage.backups.cloud_folders for p in getattr(d, cloud_folders.system_name()))
    drive = home / place.replace("*", "")
    (drive / "Backups").mkdir(parents=True)
    # A folder beside the drive whose name only starts as the drive's does is on this computer's disk alone.
    beside = drive.with_name(f"{drive.name} old")
    beside.mkdir()
    (home / "Documents").mkdir()
    link = home / "Shortcut"
    link.symlink_to(drive / "Backups", target_is_directory=True)
    c, api = client(ws, cfg, store)

    def same_disk(folder: Path) -> bool:
        check = c.get(f"{api}/setup/folder-check", params={"path": str(folder)}).json()
        assert check["ok"] is True, check
        return check["same_disk"]

    assert folder_rules.same_disk(drive, ws.root)  # the disk is the same: only the drive's service makes the difference
    assert not same_disk(drive / "Backups")
    assert not same_disk(drive)
    assert not same_disk(link)
    assert same_disk(home / "Documents")
    assert same_disk(beside)
