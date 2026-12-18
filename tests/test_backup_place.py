"""A workspace opened at a new place asks whether it was moved or copied before anything is copied from there
(design 5.0, backups). A folder copied whole carries the original's backup id; Copy gives it its own."""

import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from engine import backup
from engine.backup import answer_place, overview, place_asked, run_backup, state, undo_place_answer, workspace_id
from engine.storage import StoreError
from engine.workspace import Workspace, init_workspace
from tests.conftest import DEMO_B

NOW = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "thimbleby", template=DEMO_B, git=False)
    target = tmp_path / "offsite"
    target.mkdir()
    flags = {"storage.backups.targets": [{"path": str(target)}], "storage.backups.keep": 2}
    run_backup(ws, ws.config(env={}, flags=flags), NOW)  # the original opens at its place and makes a copy
    return ws, flags, target, tmp_path


def elsewhere(ws: Workspace, tmp_path: Path, name: str) -> Workspace:
    """The folder copied whole to a new place, as a person's file manager would."""
    shutil.copytree(ws.root, tmp_path / name)
    return Workspace(tmp_path / name)


def copies(target: Path) -> list[str]:
    return sorted(p.name for p in target.iterdir() if p.is_dir() and not p.name.startswith("."))


def test_a_workspace_is_not_asked_where_it_was_made_nor_where_a_fixture_copy_was_made(env):
    ws, _, _, _ = env
    assert not place_asked(ws)
    assert (ws.private_dir / backup.PLACE_FILE).is_file()


def test_a_folder_copied_whole_asks_and_makes_no_copy_until_answered(env):
    ws, flags, target, tmp_path = env
    clone = elsewhere(ws, tmp_path, "clone")
    before = copies(target)
    status = run_backup(clone, clone.config(env={}, flags=flags), NOW + timedelta(hours=1))
    assert copies(target) == before
    assert status[str(target)]["last_error"] == backup.PLACE_WAITING
    found = state(clone, clone.config(env={}, flags=flags), NOW + timedelta(hours=1))
    assert found.place_asked and found.needs_attention
    # the local copy is held too
    entry = backup.run_local(clone, clone.config(env={}, flags=flags).storage.backups, NOW + timedelta(hours=1))
    assert entry["last_error"] == backup.PLACE_WAITING


def test_a_moved_folder_answered_moved_keeps_its_id_and_its_copies(env):
    ws, flags, target, tmp_path = env
    original_id = workspace_id(ws)
    moved = elsewhere(ws, tmp_path, "moved")
    shutil.rmtree(ws.root)
    assert place_asked(moved)
    answer_place(moved, "moved")
    assert not place_asked(moved)
    assert workspace_id(moved) == original_id
    cfg = moved.config(env={}, flags=flags)
    listed = [c.name for c in overview(moved, cfg, NOW, limit=10).copies]
    assert listed == copies(target)
    run_backup(moved, cfg, NOW + timedelta(hours=1))
    assert len(copies(target)) == 2


def test_a_copy_answered_copy_lists_none_of_the_originals_and_never_prunes_them(env):
    ws, flags, target, tmp_path = env
    run_backup(ws, ws.config(env={}, flags=flags), NOW + timedelta(hours=1))
    originals = copies(target)
    assert len(originals) == 2
    clone = elsewhere(ws, tmp_path, "clone")
    answer_place(clone, "copy")
    assert workspace_id(clone) != workspace_id(ws)
    cfg = clone.config(env={}, flags=flags)
    assert overview(clone, cfg, NOW, limit=10).copies == []
    for hours in (2, 3, 4):
        run_backup(clone, cfg, NOW + timedelta(hours=hours))
    left = copies(target)
    assert all(name in left for name in originals)  # the original's two (its keep) stand
    assert len(left) == 4  # the clone's own two beside them
    # and the original still lists only its own
    assert sorted(c.name for c in overview(ws, ws.config(env={}, flags=flags), NOW, limit=10).copies) == originals


def test_the_answer_can_be_taken_back_until_the_next_copy_is_made(env):
    ws, flags, target, tmp_path = env
    clone = elsewhere(ws, tmp_path, "clone")
    answer_place(clone, "copy")
    assert backup.place_answer_undoable(clone)
    undo_place_answer(clone)
    assert place_asked(clone)
    assert workspace_id(clone) == workspace_id(ws)
    answer_place(clone, "copy")
    run_backup(clone, clone.config(env={}, flags=flags), NOW + timedelta(hours=1))
    assert not backup.place_answer_undoable(clone)
    with pytest.raises(StoreError):
        undo_place_answer(clone)


def test_answering_with_nothing_waiting_or_a_wrong_word_is_refused(env):
    ws, _, _, _ = env
    with pytest.raises(StoreError):
        answer_place(ws, "moved")
    clone = elsewhere(ws, ws.root.parent, "clone")
    with pytest.raises(StoreError):
        answer_place(clone, "maybe")
    assert place_asked(clone)


def test_today_asks_once_with_one_line_and_the_answer_and_its_undo_go_through_the_app(env):
    from engine.storage import Store
    from tests.test_setup import client

    ws, flags, target, tmp_path = env
    clone = elsewhere(ws, tmp_path, "clone")
    cfg = clone.config(env={}, flags=flags)
    c, api = client(clone, cfg, Store(clone.db_path, cfg=cfg))
    assert c.get(f"{api}/status").json()["backup"]["place_asked"] is True
    lines = [x for x in c.get(f"{api}/today/queue").json() if x["key"] == "backup"]
    assert [x["state"] for x in lines] == ["place_asked"]
    before = copies(target)
    assert c.post(f"{api}/backup").status_code == 200
    assert copies(target) == before
    assert c.post(f"{api}/backup/place/maybe").status_code == 409
    assert c.post(f"{api}/backup/place/copy").status_code == 200
    assert c.get(f"{api}/status").json()["backup"]["place_asked"] is False
    assert c.post(f"{api}/backup/place/moved").status_code == 409  # nothing is waiting now
    assert c.post(f"{api}/backup/place-undo").status_code == 200
    assert c.get(f"{api}/status").json()["backup"]["place_asked"] is True
