"""A folder is removed whole on every system: some refuse to delete a file marked read-only, which a workspace's own
history is full of."""

import ast
import os
import stat
from pathlib import Path

import pytest

from engine.folders import remove

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def refuses_read_only(monkeypatch):
    """A system that refuses to delete a file marked read-only, as Windows does."""
    real = os.unlink

    def unlink(path, *, dir_fd=None):
        if not os.stat(path, dir_fd=dir_fd, follow_symlinks=False).st_mode & stat.S_IWRITE:
            raise PermissionError(13, "Access is denied", str(path))
        real(path, dir_fd=dir_fd)

    monkeypatch.setattr(os, "unlink", unlink)


def copy_with_history(folder: Path) -> Path:
    (folder / "objects").mkdir(parents=True)
    kept = folder / "objects" / "a1"
    kept.write_text("history", encoding="utf-8")
    kept.chmod(0o444)
    (folder / "plain.md").write_text("words", encoding="utf-8")
    return folder


@pytest.mark.parametrize("quietly", [True, False])
def test_a_folder_holding_read_only_files_is_removed_whole(tmp_path, refuses_read_only, quietly):
    folder = copy_with_history(tmp_path / "copy")
    remove(folder, ignore_errors=quietly)
    assert not folder.exists()


def test_what_really_cannot_be_removed_is_raised_told_or_left_as_asked(tmp_path, monkeypatch):
    folder = copy_with_history(tmp_path / "copy")
    held = OSError(16, "in use")

    def unlink(path, *, dir_fd=None):
        raise held

    monkeypatch.setattr(os, "unlink", unlink)
    with pytest.raises(OSError, match="in use"):
        remove(folder)
    told = []
    remove(folder, onexc=lambda function, name, error: told.append(error))
    assert held in told
    remove(folder, ignore_errors=True)
    assert folder.exists()


def test_a_missing_folder_is_only_a_fault_when_asked(tmp_path):
    remove(tmp_path / "gone", ignore_errors=True)
    with pytest.raises(FileNotFoundError):
        remove(tmp_path / "gone")


def calls(folder: str):
    for path in sorted((ROOT / folder).rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                yield path.relative_to(ROOT).as_posix(), node


def test_the_app_removes_folders_only_through_the_one_place():
    around = [
        f"{path}:{node.lineno}"
        for path, node in calls("engine")
        if node.func.attr == "rmtree" and path != "engine/folders.py" and not path.startswith("engine/selfcheck/")
    ]
    assert around == []


def test_the_app_puts_files_in_place_only_through_the_one_place_that_waits_for_a_reader():
    """`put_in_place` in `engine/state_file.py`; a workspace folder's own rename says what to do when it is refused."""
    around = []
    for path, node in [*calls("engine"), *calls("api")]:
        by_system = isinstance(node.func.value, ast.Name) and node.func.value.id == "os"
        if node.func.attr in ("replace", "rename") and (by_system or (len(node.args) == 1 and not node.keywords)):
            around.append(path)
    assert set(around) <= {"engine/state_file.py", "engine/folder_rename.py"}


@pytest.mark.parametrize("folder", ["engine", "api", "plugins", "deploy", "tests"])
def test_every_file_read_or_written_as_text_names_its_encoding(folder):
    """Left out, it is the computer's own, which on Windows is not the one these files are in."""
    unnamed = []
    for path, node in calls(folder):
        given = {"read_text": 1, "write_text": 2}.get(node.func.attr)
        if given and len(node.args) < given and not any(k.arg in ("encoding", None) for k in node.keywords):
            unnamed.append(f"{path}:{node.lineno}")
    assert unnamed == []
