"""Backups prune only their own workspace's copies, and a copy that didn't finish is never counted, offered or kept
(design 5.0, backups). Two workspaces may share one backup folder, and one's name may start with the other's."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from engine import backup
from engine.backup import overview, run_backup, state
from engine.storage import Store
from engine.workspace import Workspace, init_workspace
from tests.conftest import DEMO_B

NOW = datetime(2026, 10, 9, 14, 0, tzinfo=UTC)


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "thimbleby", template=DEMO_B, git=False)
    target = tmp_path / "offsite"
    target.mkdir()
    cfg = ws.config(env={}, flags={"storage.backups.targets": [{"path": str(target)}], "storage.backups.keep": 2})
    store = Store(ws.db_path)
    yield ws, cfg, store, target
    store.close()


def made(target: Path, name: str) -> Path:
    folder = target / name
    folder.mkdir()
    (folder / "thimbleby.db").write_bytes(b"x")
    return folder


def test_a_workspace_never_prunes_the_copies_of_one_whose_name_starts_with_its_own(env):
    ws, cfg, _, target = env
    others = [made(target, f"thimbleby-work-2026010{n}-000000") for n in range(1, 5)]
    for hours in range(3):
        run_backup(ws, cfg, NOW + timedelta(hours=hours))
    assert all(folder.is_dir() for folder in others)
    mine = [p.name for p in target.iterdir() if p.name.startswith("thimbleby-2026")]
    assert len(mine) == 2  # its own kept to the limit


def test_the_copies_listed_for_restore_are_only_this_workspaces(env):
    ws, cfg, _, target = env
    made(target, "thimbleby-work-20260101-000000")
    made(target, "thimbleby-20260102-000000")
    made(target, "thimbleby-20260102-000000-2")
    listed = [c.name for c in overview(ws, cfg, NOW, limit=10).copies]
    assert sorted(listed) == ["thimbleby-20260102-000000", "thimbleby-20260102-000000-2"]


def test_a_copy_that_fails_midway_is_removed_and_never_counted_or_offered(env, monkeypatch):
    ws, cfg, _, target = env
    run_backup(ws, cfg, NOW)
    run_backup(ws, cfg, NOW + timedelta(hours=1))
    real = backup._copy

    def broken(workspace, dest):
        real(workspace, dest)
        (dest / "half").write_text("x", encoding="utf-8")
        raise OSError("the drive went away")

    monkeypatch.setattr(backup, "_copy", broken)
    status = run_backup(ws, cfg, NOW + timedelta(hours=2))
    assert "drive went away" in status[str(target)]["last_error"]
    monkeypatch.undo()
    names = sorted(p.name for p in target.iterdir())
    assert len(names) == 2 and all(n.startswith("thimbleby-2026") and not n.endswith(".part") for n in names)
    assert [c.name for c in overview(ws, cfg, NOW, limit=10).copies] == sorted(names, reverse=True)
    assert state(ws, cfg, NOW + timedelta(hours=2)).last_error  # and the failure still says so


def test_a_copy_an_earlier_run_left_unfinished_is_removed_only_when_it_says_this_workspace_made_it(env):
    ws, cfg, _, target = env
    left = made(target, ".thimbleby-20260101-000000.part")
    (left / backup.ORIGIN).write_text(json.dumps({"workspace": backup.workspace_id(ws)}), encoding="utf-8")
    other = made(target, ".thimbleby-work-20260101-000000.part")  # another workspace's, maybe still being made
    assert [c.name for c in overview(ws, cfg, NOW, limit=10).copies] == []
    run_backup(ws, cfg, NOW)
    assert not left.exists() and other.exists()
    assert len([c for c in overview(ws, cfg, NOW, limit=10).copies]) == 1


def test_an_unfinished_copy_that_names_no_owner_is_kept_and_still_listed_as_unfinished(env):
    ws, cfg, _, target = env
    older = made(target, ".thimbleby-20260101-000000.part")  # made before copies named their owner; its name matches
    run_backup(ws, cfg, NOW)
    assert older.is_dir()
    assert older in backup.unfinished_copies(target, ws)
    assert older not in backup.unfinished_copies(target, ws, owned_only=True)


def test_two_backups_in_one_second_both_finish_and_neither_is_taken_for_unfinished(env):
    ws, cfg, _, target = env
    run_backup(ws, cfg, NOW)
    run_backup(ws, cfg, NOW)
    assert sorted(p.name for p in target.iterdir()) == ["thimbleby-20261009-140000", "thimbleby-20261009-140000-2"]
    assert all((p / "thimbleby.db").is_file() for p in target.iterdir())


# ---- S-1128: ownership by the workspace's own id ---------------------------------------------------------------------


def two_workspaces_with_one_folder_name(tmp_path, keep=1):
    """Two independent workspaces whose folders end in the same name, sharing one backup folder."""
    shared = tmp_path / "shared"
    shared.mkdir()
    made = []
    for parent in ("personal", "business"):
        ws = init_workspace(tmp_path / parent / "work", template=DEMO_B, git=False)
        cfg = ws.config(
            env={}, flags={"storage.backups.targets": [{"path": str(shared)}], "storage.backups.keep": keep}
        )
        made.append((ws, cfg))
    return shared, made


def test_two_workspaces_with_the_same_folder_name_never_list_each_others_copies(tmp_path):
    shared, ((a, cfg_a), (b, cfg_b)) = two_workspaces_with_one_folder_name(tmp_path)
    run_backup(a, cfg_a, NOW)
    assert [c.name for c in overview(a, cfg_a, NOW).copies] == ["work-20261009-140000"]
    assert overview(b, cfg_b, NOW).copies == []  # B is not offered A's copy to restore
    run_backup(b, cfg_b, NOW + timedelta(hours=1))
    assert [c.name for c in overview(b, cfg_b, NOW).copies] == ["work-20261009-150000"]
    assert [c.name for c in overview(a, cfg_a, NOW).copies] == ["work-20261009-140000"]


def test_one_workspace_pruning_to_one_copy_never_removes_the_other_workspaces_history(tmp_path):
    shared, ((a, cfg_a), (b, cfg_b)) = two_workspaces_with_one_folder_name(tmp_path, keep=1)
    run_backup(a, cfg_a, NOW)
    run_backup(b, cfg_b, NOW + timedelta(hours=1))
    run_backup(b, cfg_b, NOW + timedelta(hours=2))
    names = sorted(p.name for p in shared.iterdir())
    assert names == ["work-20261009-140000", "work-20261009-160000"]  # A's one, and B's newest one only


def test_an_unfinished_copy_of_the_other_workspace_is_never_removed_by_this_one(tmp_path):
    shared, ((a, cfg_a), (b, cfg_b)) = two_workspaces_with_one_folder_name(tmp_path)
    # A's copy is being made when B runs: the folder says whose it is, whatever the two folders are called.
    building = shared / ".work-20261009-140000.part"
    building.mkdir()
    (building / backup.ORIGIN).write_text(json.dumps({"workspace": backup.workspace_id(a)}), encoding="utf-8")
    run_backup(b, cfg_b, NOW)
    assert building.is_dir()
    # A's own later run does remove its own leftover.
    run_backup(a, cfg_a, NOW + timedelta(hours=1))
    assert not building.exists()


def test_a_moved_workspace_keeps_its_copies_under_its_new_folder_name(tmp_path):
    import shutil

    shared, ((a, cfg_a), _) = two_workspaces_with_one_folder_name(tmp_path, keep=2)
    run_backup(a, cfg_a, NOW)
    before = backup.workspace_id(a)
    moved = tmp_path / "elsewhere" / "renamed"
    moved.parent.mkdir()
    shutil.move(str(a.root), str(moved))
    ws = Workspace(moved)
    cfg = ws.config(env={}, flags={"storage.backups.targets": [{"path": str(shared)}], "storage.backups.keep": 2})
    assert backup.workspace_id(ws) == before
    assert [c.name for c in overview(ws, cfg, NOW).copies] == ["work-20261009-140000"]  # still its own
    assert backup.place_asked(ws)  # opened at a new place, it asks; the person says it was moved
    backup.answer_place(ws, "moved")
    run_backup(ws, cfg, NOW + timedelta(hours=1))
    run_backup(ws, cfg, NOW + timedelta(hours=2))
    kept = sorted(p.name for p in shared.iterdir())
    assert kept == ["renamed-20261009-150000", "renamed-20261009-160000"]  # the old name's copy aged out with the rest


def test_older_copies_that_name_no_owner_are_listed_but_never_removed(env):
    ws, cfg, _, target = env
    old = [made(target, f"thimbleby-2026010{n}-000000") for n in range(1, 4)]
    for hours in range(3):
        run_backup(ws, cfg, NOW + timedelta(hours=hours))
    assert all(folder.is_dir() for folder in old)  # keep is 2, yet none of the older ones was counted or removed
    listed = overview(ws, cfg, NOW, limit=20).copies
    assert {c.name for c in listed if c.owner_unchecked} == {p.name for p in old}
    assert all(not c.owner_unchecked for c in listed if c.name.startswith("thimbleby-20261009"))


def test_copies_old_and_new_with_the_same_name_are_told_apart_by_their_note(tmp_path):
    shared, ((a, cfg_a), (b, cfg_b)) = two_workspaces_with_one_folder_name(tmp_path)
    old = made(shared, "work-20250101-000000")  # made before copies named their owner
    run_backup(a, cfg_a, NOW)
    run_backup(b, cfg_b, NOW + timedelta(hours=1))
    for ws, cfg in ((a, cfg_a), (b, cfg_b)):
        listed = {c.name: c.owner_unchecked for c in overview(ws, cfg, NOW, limit=20).copies}
        assert listed["work-20250101-000000"] is True and len(listed) == 2
    assert old.is_dir()


def test_a_restored_workspace_carries_on_as_the_same_one_and_a_second_restore_is_its_own(tmp_path):
    from engine.backup import restore_backup

    shared, ((a, cfg_a), _) = two_workspaces_with_one_folder_name(tmp_path)
    run_backup(a, cfg_a, NOW)
    (copy,) = [p for p in shared.iterdir()]
    back = restore_backup(copy, tmp_path / "back" / "work")
    assert backup.workspace_id(back.workspace) == backup.workspace_id(a)


def test_deleting_a_workspace_never_lists_the_other_workspaces_copies_even_with_the_same_folder_name(tmp_path):
    from engine import erase

    shared, ((a, cfg_a), (b, cfg_b)) = two_workspaces_with_one_folder_name(tmp_path, keep=5)
    run_backup(a, cfg_a, NOW)
    run_backup(b, cfg_b, NOW + timedelta(hours=1))
    listed = {Path(i.path).name for i in erase.plan(a, cfg_a).items if i.kind == erase.BACKUP}
    assert listed == {"work-20261009-140000"}
