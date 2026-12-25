"""A workspace is made whole or not at all, whatever git does on the computer (S-1505)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

import pytest

from engine import workspace as workspace_module
from engine.config import load_config
from engine.storage import Store
from engine.storage.export import commit_export
from engine.workspace import init_workspace


def _failing_git(folder) -> None:
    """A `git` on PATH that fails as a system stub does when no developer tools are installed."""
    folder.mkdir()
    if sys.platform == "win32":
        # A started program is looked for as an .exe only, so a script would be passed over for the real git.
        (folder / "git.exe").write_text("not a program\n", encoding="utf-8")
    else:
        script = folder / "git"
        script.write_text("#!/bin/sh\necho 'no developer tools' >&2\nexit 1\n", encoding="utf-8")
        script.chmod(0o755)


def test_a_git_that_cant_run_makes_a_whole_workspace_with_history_off(tmp_path, monkeypatch):
    _failing_git(tmp_path / "bin")
    monkeypatch.setenv("PATH", str(tmp_path / "bin") + os.pathsep + os.environ.get("PATH", ""))
    ws = init_workspace(tmp_path / "ws", git=True)
    assert not (ws.root / ".git").exists()
    personal = load_config(ws.config_dir, env={}).workspace.project.personal
    store = Store(ws.db_path)
    try:
        assert personal and store.read().get("project", personal) is not None
    finally:
        store.close()


def test_a_first_run_that_fails_part_way_leaves_nothing_a_retry_would_mistake_for_a_workspace(tmp_path, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("the add-ons couldn't be turned on")

    monkeypatch.setattr(workspace_module, "start_addons", broken)
    root = tmp_path / "ws"
    with pytest.raises(RuntimeError):
        init_workspace(root, git=False)
    assert not root.exists() or not any(root.iterdir())
    monkeypatch.undo()
    ws = init_workspace(root, git=False)
    assert (ws.root / "config").is_dir()


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_the_apps_own_commit_ignores_the_computers_signing_and_hooks(tmp_path):
    root = tmp_path / "ws"
    (root / "config").mkdir(parents=True)
    (root / "config" / "a.yaml").write_text("a: 1\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "config", "commit.gpgsign", "true"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "gpg.program", str(tmp_path / "no-such-signer")], check=True)
    hooks = root / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    (hooks / "pre-commit").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    (hooks / "pre-commit").chmod(0o755)
    assert commit_export(root, "Create workspace") is True
