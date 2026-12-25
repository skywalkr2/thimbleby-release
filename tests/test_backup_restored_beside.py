"""S-1598: a workspace restored beside the original carries the original's id, so it asks moved-or-copied before any
copy is made or pruned, and never counts the original's copies as its own. The erase list says when listed copies were
made at another place."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from engine import backup, erase
from engine.backup import answer_place, place_asked, restore_backup, run_backup, workspace_id
from engine.workspace import Workspace, init_workspace
from tests.conftest import DEMO_B

NOW = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "thimbleby", template=DEMO_B, git=False)
    target = tmp_path / "offsite"
    target.mkdir()
    flags = {"storage.backups.targets": [{"path": str(target)}], "storage.backups.keep": 3}
    cfg = ws.config(env={}, flags=flags)
    for day in range(3):
        run_backup(ws, cfg, NOW + timedelta(days=day))
    return ws, flags, target, tmp_path


def dated(target):
    return sorted(p.name for p in target.iterdir() if p.is_dir() and not p.name.startswith("."))


def test_a_restored_workspace_asks_before_it_makes_or_prunes_any_copy(env):
    ws, flags, target, tmp_path = env
    originals = dated(target)
    restored = restore_backup(target / originals[-1], tmp_path / "tryout").workspace
    assert workspace_id(restored) == workspace_id(ws)  # it carries on as the same workspace until told otherwise
    assert place_asked(restored)
    cfg = restored.config(env={}, flags=flags)
    for day in range(3, 6):  # three scheduled backups with keep=3 would have removed every one of the original's
        status = run_backup(restored, cfg, NOW + timedelta(days=day))
        assert status[str(target)]["last_error"] == backup.PLACE_WAITING
    assert dated(target) == originals


def test_answering_copy_gives_the_try_out_its_own_id_and_it_leaves_the_originals_copies(env):
    ws, flags, target, tmp_path = env
    originals = dated(target)
    restored = restore_backup(target / originals[-1], tmp_path / "tryout").workspace
    answer_place(restored, "copy")
    assert workspace_id(restored) != workspace_id(ws)
    cfg = restored.config(env={}, flags=flags)
    for day in range(3, 7):
        run_backup(restored, cfg, NOW + timedelta(days=day))
    assert set(originals) <= set(dated(target))  # none of the original's copies was pruned
    assert len(dated(target)) == len(originals) + 3


def test_the_erase_list_says_when_listed_copies_were_made_at_another_place(env):
    ws, flags, target, tmp_path = env
    restored = restore_backup(target / dated(target)[-1], tmp_path / "tryout").workspace
    answer_place(restored, "moved")  # the same workspace, now here: its id's older copies were made elsewhere
    cfg = restored.config(env={}, flags=flags)
    run_backup(restored, cfg, NOW + timedelta(days=9))
    listed = erase.plan(restored, cfg)
    found = [i for i in [*listed.items, *listed.stays] if i.kind == erase.BACKUP]
    assert len(found) == 3
    assert sorted(i.elsewhere for i in found) == [False, True, True]  # the one just made is here; the others were not
    # a restored try-out leaves the ones made elsewhere: they may be the original's (S-1678 item 2)
    assert [i.elsewhere for i in listed.stays] == [True, True]
    # the original, listing its own copies, is told that the one made by the moved workspace is elsewhere
    original_view = {
        i.name: i.elsewhere for i in erase.plan(ws, ws.config(env={}, flags=flags)).items if i.kind == erase.BACKUP
    }
    assert list(original_view.values()).count(True) == 1


def test_a_copy_that_names_no_place_is_not_said_to_be_elsewhere(env):
    ws, flags, target, tmp_path = env
    (copy,) = [p for p in target.iterdir() if p.name == dated(target)[0]]
    note = json.loads((copy / backup.ORIGIN).read_text(encoding="utf-8"))
    note.pop("place")
    (copy / backup.ORIGIN).write_text(json.dumps(note), encoding="utf-8")
    assert not backup.made_elsewhere(copy, Workspace(ws.root))


@pytest.mark.parametrize("answer", ["unanswered", "moved", "moved, then a copy made"])
def test_deleting_the_restored_try_out_leaves_the_originals_copies(env, answer):
    """S-1678 item 2: restore beside, look, delete the try-out. The copies made at the original's place stay, listed
    with why, whether the moved-or-copied question is unanswered or answered Moved; the original is untouched."""
    ws, flags, target, tmp_path = env
    restored = restore_backup(target / dated(target)[-1], tmp_path / "tryout").workspace
    cfg = restored.config(env={}, flags=flags)
    if answer != "unanswered":
        answer_place(restored, "moved")
    if answer == "moved, then a copy made":
        run_backup(restored, cfg, NOW + timedelta(days=9))
    theirs = [name for name in dated(target) if backup.made_elsewhere(target / name, restored)]
    assert theirs, "the folder holds copies made at the original's place"
    found = erase.plan(restored, cfg)
    assert not [i.name for i in found.items if i.name in theirs], "none of the original's copies is in what goes"
    assert sorted(i.name for i in found.stays if i.kind == erase.BACKUP) == theirs
    assert all(i.elsewhere for i in found.stays if i.kind == erase.BACKUP)
    result = erase.erase(restored, cfg, found.token)
    assert not result.failed and not restored.root.exists()
    assert set(theirs) <= set(dated(target)), "the original's copies are still in the folder"
    assert ws.root.is_dir()


def test_deleting_the_original_still_deletes_every_copy_it_made(env):
    ws, flags, target, _ = env
    cfg = ws.config(env={}, flags=flags)
    found = erase.plan(ws, cfg)
    assert len([i for i in found.items if i.kind == erase.BACKUP]) == 3 and not found.stays
    erase.erase(ws, cfg, found.token)
    assert dated(target) == []
