"""The keys and sign-ins kept on this computer follow the workspace when its folder is renamed, moved by hand or
brought into the installed app as a copy (design 4.0, 12.3). A setting holds the whole path a key had when kept."""

from __future__ import annotations

from engine import earlier_workspace, folder_names, folder_rename, kept_secrets, setup
from engine.ai.checked import CHECKED_FILE
from engine.ai.pauses import held_unsafe, hold_unsafe
from engine.secrets import resolve_secret
from engine.storage import Store
from engine.storage.lease import Lease
from engine.workspace import Workspace, init_workspace
from tests.platforms import private_mode

KEY = "a-made-up-key-for-the-account"
READ_TOKEN = "a-made-up-read-token"
BACKUP_KEY = "a-made-up-backup-key"


def with_kept_keys(root):
    """A workspace whose settings name three keys it keeps, by the whole path they were kept under."""
    ws = init_workspace(root, git=False, you="Example Person")
    ws.install_token()
    auth = setup.keep_key(ws, "example", KEY)
    token = setup.keep_secret(ws, "read-token", READ_TOKEN)
    lock = setup.keep_secret(ws, "backup", BACKUP_KEY, forever=True)
    sign_in = ws.private_dir / "keys" / "example-addon" / "sign-in.json"
    sign_in.parent.mkdir(parents=True)
    sign_in.write_text('{"refresh": "made-up"}', encoding="utf-8")
    adapter = next(e["adapter"] for e in setup.known_endpoints() if e["needs_key"])
    (ws.config_dir / "ai.yaml").write_text(
        f"providers:\n  example:\n    adapter: {adapter}\n    base_url: http://localhost:9/v1\n"
        f"    auth: {auth}\n    models: {{default: example-model}}\n",
        encoding="utf-8",
    )
    (ws.config_dir / "workspace.yaml").write_text(
        f"plugins:\n  catalog:\n    release_tokens:\n      code.example.com: {token}\n", encoding="utf-8"
    )
    (ws.config_dir / "storage.yaml").write_text(f"backups:\n  encrypt: {lock}\n", encoding="utf-8")
    return ws


def references(cfg):
    tokens = cfg.workspace.plugins.catalog.release_tokens
    return [cfg.ai.providers["example"].auth, tokens["code.example.com"], cfg.storage.backups.encrypt]


def reads_its_own(ws):
    """Every key the settings name is read from this workspace's own folder."""
    cfg = ws.config(env={})
    found = references(cfg)
    assert [resolve_secret(ref) for ref in found] == [KEY, READ_TOKEN, BACKUP_KEY]
    assert all(setup.kept_here(ws, ref) for ref in found)
    assert kept_secrets.referenced(ws, cfg) == {"example", "read-token", "backup"}
    return cfg


def test_a_workspace_that_is_brought_in_has_its_keys_and_sign_ins_and_nothing_that_belongs_to_the_original(tmp_path):
    earlier = with_kept_keys(tmp_path / "earlier")
    hold_unsafe(earlier.private_dir, "agent", "It was able to run commands")
    (earlier.private_dir / CHECKED_FILE).write_text("{}", encoding="utf-8")
    store = Store(earlier.db_path)
    Lease(store).acquire()  # the earlier version is still open on it
    token = (earlier.private_dir / "token").read_text(encoding="utf-8")

    earlier_workspace.bring_in(earlier.root, tmp_path / "app" / "workspace")
    ws = Workspace(tmp_path / "app" / "workspace")
    reads_its_own(ws)
    assert (ws.private_dir / "keys" / "example-addon" / "sign-in.json").is_file()
    assert private_mode(ws.private_dir / "keys" / "example")
    assert held_unsafe(ws.private_dir) == {"agent": "It was able to run commands"}, "a held account is still held"
    # What belongs to the copy it was made in stays there: the browser's sign-in, and the hold of the running app.
    assert not (ws.private_dir / "token").exists() and ws.install_token() != token.strip()
    brought = Store(ws.db_path)
    assert Lease(brought).current() is None and Lease(store).current() is not None
    # The original is read from its own folder still, and losing it takes nothing from the copy.
    assert setup.kept_here(earlier, references(earlier.config(env={}))[0])
    (earlier.private_dir / "keys" / "example").unlink()
    reads_its_own(ws)
    brought.close()
    store.close()


def test_every_kept_key_is_read_after_the_folder_is_renamed_by_the_app_or_by_hand(tmp_path, monkeypatch):
    monkeypatch.delenv("THIMBLEBY_WORKSPACE", raising=False)
    ws = with_kept_keys(tmp_path / folder_names.FORMER_FOLDER)
    folder_rename.agree(ws.private_dir)
    renamed = folder_rename.apply_agreed(ws.root, tmp_path)
    assert renamed != ws.root and not ws.root.exists()
    reads_its_own(Workspace(renamed))
    by_hand = tmp_path / "Another name"
    renamed.rename(by_hand)
    reads_its_own(Workspace(by_hand))
    # Undo of a change made before the rename puts the old path back: it still names the same key.
    old = str(tmp_path / folder_names.FORMER_FOLDER / ".thimbleby" / "keys" / "example")
    assert setup.kept_here(Workspace(by_hand), f"file:{old}")


def test_a_key_the_app_did_not_keep_is_read_from_where_the_setting_says(tmp_path):
    from engine.secrets import own_kept

    ws = with_kept_keys(tmp_path / "workspace")
    mine = tmp_path / "keys" / "example"  # a file of the person's own, in a folder that only looks alike
    mine.parent.mkdir()
    mine.write_text("mine", encoding="utf-8")
    for ref in (f"file:{mine}", "env:EXAMPLE", "file:", f"file:{tmp_path / 'gone' / '.thimbleby' / 'keys' / 'other'}"):
        assert own_kept(ref, ws.private_dir) == ref
