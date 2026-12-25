"""S-1599: a fresh workspace pointed at a folder that holds another workspace's copies lists them (on the Backups page
and so on first run), asks for the key of an encrypted one, stages the restore through the one restore path, and says
sign-ins must be entered again. A full copy carries the workspace's own add-ons and prompts."""

import pytest

from engine import backup_crypto, restore_in_app
from engine.backup import ADD_ONS_LEFT_NOTE, SIGN_INS_NOTE, overview, run_backup, workspace_id
from engine.workspace import init_workspace
from tests.conftest import DEMO_A, DEMO_B
from tests.test_backup_encryption import SECRET
from tests.test_restore_in_app import app
from tests.test_update_restore import NOW


@pytest.fixture(autouse=True)
def cheap_key_derivation(monkeypatch):
    monkeypatch.setattr(backup_crypto, "KDF", {"n": 2**4, "r": 1, "p": 1})


def old_computer(tmp_path, key_reference=None):
    """The workspace on the computer that died, with a copy of it in the cloud folder."""
    old = init_workspace(tmp_path / "old", template=DEMO_A, git=False)
    (old.root / "texts").mkdir(exist_ok=True)
    (old.root / "texts" / "note.md").write_text("from the old computer\n", encoding="utf-8")
    (old.root / "plugins" / "own").mkdir(parents=True, exist_ok=True)
    (old.root / "plugins" / "own" / "plugin.yaml").write_text("name: own\n", encoding="utf-8")
    (old.root / "plugins" / "own" / "__pycache__").mkdir()
    (old.root / "plugins" / "own" / "__pycache__" / "x.pyc").write_bytes(b"cache")
    (old.root / "prompts").mkdir(exist_ok=True)
    (old.root / "prompts" / "mine.md").write_text("my prompt\n", encoding="utf-8")
    folder = tmp_path / "drive"
    folder.mkdir()
    flags = {"storage.backups.targets": [{"path": str(folder), "label": "drive"}]}
    if key_reference:
        flags["storage.backups.encrypt"] = key_reference
    run_backup(old, old.config(env={}, flags=flags), NOW)
    return old, folder, flags


def new_computer(tmp_path, flags):
    new = init_workspace(tmp_path / "new", template=DEMO_B, git=False)
    return new, new.config(env={}, flags=flags)


def test_a_fresh_workspace_lists_the_copy_another_workspace_made_and_does_not_count_it_as_its_own(tmp_path):
    old, folder, flags = old_computer(tmp_path)
    new, cfg = new_computer(tmp_path, flags)
    assert workspace_id(new) != workspace_id(old)
    found = overview(new, cfg, NOW)
    assert found.copies == []  # none of its own, as before
    (listed,) = found.others
    assert listed.path.startswith(str(folder)) and listed.made_at and not listed.encrypted


def test_the_page_lists_it_and_the_route_stages_the_restore_and_says_sign_ins_are_entered_again(tmp_path):
    old, folder, flags = old_computer(tmp_path)
    new, cfg = new_computer(tmp_path, flags)
    c, api, worker = app(new, cfg)
    body = c.get(f"{api}/backups").json()
    assert body["copies"] == [] and len(body["other_copies"]) == 1
    response = c.post(f"{api}/backups/restore", json={"path": body["other_copies"][0]["path"]})
    assert response.status_code == 200, response.text
    assert SIGN_INS_NOTE in response.json()["pending"]["note"]
    assert worker.restart_for == ["restore"]
    staged = new.private_dir / restore_in_app.PENDING
    assert (staged / "texts" / "note.md").read_text(encoding="utf-8") == "from the old computer\n"
    # its prompts came with the copy; its add-on code did not, since anyone who can write to an unlocked copy's folder
    # could have changed it, and the note says so
    assert (staged / "prompts" / "mine.md").is_file() and not (staged / "plugins").exists()
    assert ADD_ONS_LEFT_NOTE in response.json()["pending"]["note"]
    assert workspace_id(new) != workspace_id(old)  # the new computer's workspace keeps its own id


def test_an_encrypted_copy_of_another_workspace_asks_for_the_key_and_refuses_a_wrong_one(tmp_path):
    key = tmp_path / "keys" / "backup.key"
    key.parent.mkdir()
    key.write_text(SECRET + "\n", encoding="utf-8")
    old, folder, flags = old_computer(tmp_path, f"file:{key}")
    new, cfg = new_computer(tmp_path, {k: v for k, v in flags.items() if k != "storage.backups.encrypt"})
    c, api, worker = app(new, cfg)
    (listed,) = c.get(f"{api}/backups").json()["other_copies"]
    assert listed["encrypted"] is True
    path = listed["path"]
    assert c.post(f"{api}/backups/restore", json={"path": path}).headers["X-Cockpit-Needs"] == "key"
    wrong = c.post(f"{api}/backups/restore", json={"path": path, "key": "a wrong key that is long enough"})
    assert wrong.status_code == 409 and not worker.restart_for
    done = c.post(f"{api}/backups/restore", json={"path": path, "key": SECRET})
    assert done.status_code == 200
    # a locked copy brings the workspace's own add-ons; compiled caches never come
    staged = new.private_dir / restore_in_app.PENDING
    assert (staged / "plugins" / "own" / "plugin.yaml").is_file() and not list(staged.rglob("*.pyc"))
    assert ADD_ONS_LEFT_NOTE not in done.json()["pending"]["note"]


def test_a_try_out_is_never_offered_a_copy_it_could_remove_nor_its_own_copies_as_other(tmp_path):
    old, folder, flags = old_computer(tmp_path)
    cfg = old.config(env={}, flags=flags)
    assert overview(old, cfg, NOW).others == [] and len(overview(old, cfg, NOW).copies) == 1


def test_a_path_that_is_not_listed_is_still_refused(tmp_path):
    old, folder, flags = old_computer(tmp_path)
    new, cfg = new_computer(tmp_path, flags)
    c, api, worker = app(new, cfg)
    assert c.post(f"{api}/backups/restore", json={"path": str(tmp_path / "elsewhere")}).status_code == 404
    assert not worker.restart_for


def test_an_older_copy_without_add_ons_never_takes_away_the_workspaces_own(tmp_path):
    """The swap replaces the add-on and prompt folders only when the copy holds them."""
    assert {"plugins", "prompts"} <= set(restore_in_app.REPLACED_WHEN_RESTORED)
    assert not {"plugins", "prompts"} & set(restore_in_app.REPLACED)
