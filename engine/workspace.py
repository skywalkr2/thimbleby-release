"""A workspace: one deployment's folder of config, data, sources and the database.

Real workspaces live outside this repository, each in its own git repository. The path comes from `--workspace` or the
`THIMBLEBY_WORKSPACE` environment variable (the earlier name is still read).
"""

from __future__ import annotations

import contextlib
import logging
import os
import secrets
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from engine import whats_new
from engine.config import FILES, Config, load_config, render_default_file
from engine.folders import remove as remove_folder
from engine.legacy_names import (
    DB_NAME,
    ENV_WORKSPACE,
    HELD_FILES,
    PRIVATE_DIR,
    addon_entry_points,
    db_file,
    holds_work,
    private_dir,
    workspace_from_env,
)
from engine.rules import seed_rules
from engine.state_file import changing, write_whole
from engine.storage import Store
from engine.storage.export import GIT_TIMEOUT_SECONDS, commit_export, export_data, import_data

#: The folder of a template that holds its history: a full export (`data/`, ledger included) and the texts of the
#: inputs in it (`sources/`).
HISTORY = "history"
WORKSPACE_GITIGNORE = f"{DB_NAME}\n{DB_NAME}-*\n{PRIVATE_DIR}/\nsources/\ntexts/\n"

log = logging.getLogger(__name__)


class WorkspaceError(Exception):
    """The workspace can't be found or used."""


class HalfRestored(WorkspaceError):
    """A restore stopped part way and `folder` holds what it set aside: only part of a workspace is in
    its place, so nothing opens it until a start has finished the restore or put everything back."""

    def __init__(self, said: str, folder: Path) -> None:
        super().__init__(said)
        self.folder = folder


def refuse_half_restored(root: Path) -> None:
    from engine import restore_in_app

    if (half := restore_in_app.half_restored(root)) is not None:
        raise half


@dataclass(frozen=True)
class Workspace:
    root: Path

    @property
    def config_dir(self) -> Path:
        return self.root / "config"

    @property
    def data_dir(self) -> Path:
        return self.root / "data"

    @property
    def sources_dir(self) -> Path:
        return self.root / "sources"

    @property
    def db_path(self) -> Path:
        return db_file(self.root)

    @property
    def private_dir(self) -> Path:
        """Files that never leave this computer (the install token)."""
        return private_dir(self.root)

    def config(self, *, env: dict[str, str] | None = None, flags: dict[str, object] | None = None) -> Config:
        return load_config(self.config_dir, env=env, flags=flags)

    def install_token(self) -> str:
        """The token the browser presents in local mode, created on first use and readable only by this user."""
        path = self.private_dir / "token"
        with changing(path):
            if path.exists():
                return path.read_text(encoding="utf-8").strip()
            token = secrets.token_urlsafe(32)
            write_whole(path, token + "\n", mode=0o600)
            return token

    def new_install_token(self) -> str:
        """A new install token, which replaces the last: made at each start of the app, so a link from an earlier run
        opens nothing. It is kept readable only by this user, for `thimbleby open`."""
        path = self.private_dir / "token"
        with changing(path):
            token = secrets.token_urlsafe(32)
            write_whole(path, token + "\n", mode=0o600)
            return token


def resolve(path: str | os.PathLike[str] | None) -> Workspace:
    """Find the workspace from an explicit path or the environment."""
    chosen = path or workspace_from_env()
    if not chosen:
        raise WorkspaceError(f"No workspace given. Pass --workspace PATH or set {ENV_WORKSPACE}.")
    root = Path(chosen).expanduser().resolve()
    refuse_half_restored(root)
    if not (root / "config").is_dir():
        raise WorkspaceError(f"{root} isn't a workspace (it has no config folder). Create one with `thimbleby init`.")
    return Workspace(root)


def init_workspace(
    path: Path,
    *,
    template: Path | None = None,
    git: bool = True,
    you: str | None = None,
    name: str | None = None,
    assistant: str | None = None,
    history: bool = False,
    personal: bool = True,
    addons: tuple[str, ...] = (),
    leave_out_unloaded: bool = False,
) -> Workspace:
    """Create a workspace folder and its database. With a template, copy its config and data and load the data (with
    `history`, and a template that has one, its history instead of its starting records alone, for made-up data);
    otherwise write default config files. Without a template, `you` (the PM's full name) becomes the first person and
    the workspace's user, `name` and `assistant` set the display names, and the Personal project is made unless
    `personal` is off (a computer joining a synced folder takes the folder's own). The new workspace is committed to its
    own git repository. `addons` names installed add-ons the caller (the installed app) wants on in a workspace
    made with no template, besides those `server.new_workspace_addons` names."""
    if template is not None and (you or name or assistant):
        raise WorkspaceError("Your name and the workspace's names come from the template; leave them out with --from.")
    root = path.expanduser().resolve()
    refuse_half_restored(root)
    if root.exists() and holds_work(root):
        raise WorkspaceError(f"{root} isn't empty. Choose a new folder for the workspace.")
    made = not root.exists()
    root.mkdir(parents=True, exist_ok=True)
    try:
        return _make(root, template, history, git, personal, you, name, assistant, addons, leave_out_unloaded)
    except BaseException:
        # A workspace is made whole or not at all: what this call put in the folder (empty before it) is removed, so
        # a later try never mistakes a half-made one for a finished workspace. The lock of the app that is making it
        # stays: without it a second copy could start in the same folder.
        private = private_dir(root)
        for child in list(root.iterdir()):
            if child == private and child.is_dir():
                for inner in [p for p in child.iterdir() if p.name not in HELD_FILES]:
                    if inner.is_dir() and not inner.is_symlink():
                        remove_folder(inner, ignore_errors=True)
                    else:
                        inner.unlink(missing_ok=True)
                with contextlib.suppress(OSError):
                    child.rmdir()
            elif child.is_dir() and not child.is_symlink():
                remove_folder(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
        if made:
            with contextlib.suppress(OSError):
                root.rmdir()
        raise


def _make(
    root: Path,
    template: Path | None,
    history: bool,
    git: bool,
    personal: bool,
    you: str | None,
    name: str | None,
    assistant: str | None,
    addons: tuple[str, ...],
    leave_out_unloaded: bool,
) -> Workspace:
    ws = Workspace(root)
    if template is not None:
        for folder in ("config", "data", "prompts", "docs", "plugins", "evals", "inbox"):
            src = template / folder
            if src.is_dir():
                shutil.copytree(src, root / folder)
    if template is not None and history and (template / HISTORY).is_dir():
        # The template's own history (a full export made by the app, and the texts of the inputs in it) is what made-up
        # data opens on, in place of the starting records alone.
        remove_folder(root / "data", ignore_errors=True)
        for folder in ("data", "sources"):
            if (template / HISTORY / folder).is_dir():
                shutil.copytree(template / HISTORY / folder, root / folder)
    ws.config_dir.mkdir(exist_ok=True)
    for file_name in FILES:
        target = ws.config_dir / f"{file_name}.yaml"
        if not target.exists():
            write_whole(target, render_default_file(file_name))
    ws.data_dir.mkdir(exist_ok=True)
    ws.sources_dir.mkdir(exist_ok=True)
    write_whole(root / ".gitignore", WORKSPACE_GITIGNORE)
    if git and shutil.which("git"):
        try:
            subprocess.run(
                ["git", "init", "-q", str(root)], check=True, capture_output=True, timeout=GIT_TIMEOUT_SECONDS
            )
        except (OSError, subprocess.SubprocessError):
            # A git that can't run (a system stub that offers to install developer tools, say) means no history.
            log.warning("history is off for %s: git couldn't make a repository there", root)
            remove_folder(root / ".git", ignore_errors=True)

    store = Store(ws.db_path)
    try:
        imported = any(ws.data_dir.glob("*.json"))
        if imported:
            import_data(store, ws.data_dir, leave_out_unloaded=leave_out_unloaded)
            if template is not None and history:
                from engine import held_lapse

                held_lapse.count_from(store)  # its questions are new to whoever opens it
        if seed_rules(store) or imported:
            export_data(store, ws.data_dir)
        if template is None and (personal or you or name or assistant):
            _set_identity(ws, store, you, name, assistant, personal=personal)
            export_data(store, ws.data_dir)
        if template is None:
            start_addons(ws, extra=addons)
    finally:
        store.close()
    whats_new.start_new(ws)
    try:
        commit_export(root, "Create workspace")
    except (OSError, subprocess.SubprocessError):
        log.warning("the workspace at %s was made, but its first history entry couldn't be written", root)
    return ws


def start_addons(ws: Workspace, *, env: dict[str, str] | None = None, extra: tuple[str, ...] = ()) -> list[str]:
    """Turn on, in a new workspace, the installed add-ons `server.new_workspace_addons` names, so the first start shows
    them ready to set up with no Add-ons screen and no restart. A name that isn't installed on this computer is skipped,
    and a workspace that already exists is never changed (this runs only when one is made). `extra` is added to the
    setting's names. Returns the names turned on.
    """

    from engine import addons
    from engine.config.yaml_edit import set_key
    from engine.plugin_host import BUNDLED
    from engine.yaml_load import load_yaml

    cfg = ws.config(env=env)
    wanted = list(dict.fromkeys([*cfg.server.new_workspace_addons, *extra]))
    if not wanted:
        return []
    addons.activate(cfg.server.addons_dir)
    here = {p.parent.name for p in BUNDLED.glob("*/plugin.yaml")} | {ep.name for ep in addon_entry_points()}
    names = [n for n in wanted if n in here]
    if names:
        path = ws.config_dir / "workspace.yaml"
        text = path.read_text(encoding="utf-8")
        enabled = list(((load_yaml(text) or {}).get("plugins") or {}).get("enabled") or [])
        write_whole(path, set_key(text, ["plugins", "enabled"], [*enabled, *[n for n in names if n not in enabled]]))
    return names


def _set_identity(
    ws: Workspace, store: Store, you: str | None, name: str | None, assistant: str | None, *, personal: bool = True
) -> None:
    """For a workspace with no template: make the person's own project (Personal, design 6.32) unless `personal` is
    off, the PM the first person when named, and write the workspace's names and the personal project into
    config/workspace.yaml."""
    from engine.config.schema import UserSettings, WorkspaceFile
    from engine.sides import make_personal
    from engine.storage import WriteContext

    settings = WorkspaceFile()
    if you:
        with store.transaction() as tx:
            person = tx.create(
                "person",
                {"full_name": you.strip(), "name_verified": True},
                WriteContext(actor="pm", trust="trusted", op="init"),
            )
        settings.user = UserSettings(person=person.id)
    if name:
        settings.name = name.strip()
    if assistant:
        settings.assistant_name = assistant.strip()
    if personal:
        settings.project.personal = make_personal(store)
    write_whole(ws.config_dir / "workspace.yaml", render_default_file("workspace", settings))
