"""After a failed update the work is put back only from the whole copy that update made (S-2887, design 11.7). Until it
is back the app stays closed, in its window and from the command line, and nothing is changed."""

import json
import shutil
import sqlite3

import pytest

from engine import app_update, cli, update_flow, updating
from engine.workspace import init_workspace
from tests.conftest import DEMO_B
from tests.test_update_flow import FakeShell, marker, rolled_back
from tests.test_update_flow import cfg as cfg
from tests.test_update_flow import ws as ws
from tests.test_update_restore import FakeRunner
from tests.test_update_rollback import checkout as checkout


def copy_of(ws):
    return updating._folder(ws) / updating.DATABASE


def another_workspaces(ws):
    other = init_workspace(ws.root.parent / "other", template=DEMO_B, git=False)
    app_update.copy_work(other, "0.1.0")
    return copy_of(other).read_bytes()


def one_page_changed(whole):
    at = len(whole) // 2
    return whole[:at] + bytes(b ^ 0xFF for b in whole[at : at + 64]) + whole[at + 64 :]


SPOILED = {
    "missing": lambda ws, whole: None,
    "empty": lambda ws, whole: b"",
    "cut short": lambda ws, whole: whole[: len(whole) // 2],
    "a few bytes": lambda ws, whole: whole[:97],
    "damaged": lambda ws, whole: one_page_changed(whole),
    "another workspace's": lambda ws, whole: another_workspaces(ws),
}


def spoil(ws, how):
    copy = copy_of(ws)
    whole = copy.read_bytes()
    found = SPOILED[how](ws, whole)
    if found is None:
        copy.unlink()
    else:
        assert found != whole
        copy.write_bytes(found)
    return whole


def files(ws):
    """Every database file the workspace and its update hold, byte for byte."""
    held = [*ws.root.glob("*thimbleby.db*"), *updating._folder(ws).glob("*"), *ws.root.glob(".*restoring")]
    return {p.name: p.read_bytes() for p in held if p.is_file() and not p.name.endswith("-shm")}


@pytest.mark.parametrize("how", SPOILED)
def test_a_copy_that_isnt_whole_keeps_the_app_closed_and_everything_as_it_is_until_a_good_one_is_there(ws, cfg, how):
    rolled_back(ws)
    whole = spoil(ws, how)
    held = files(ws)
    for _ in range(2):  # the next start says the same
        shell = FakeShell(answers=["again", ""])
        assert update_flow.settle(ws, cfg, shell, current="0.1.0") is False
        assert [c[0] for c in shell.calls] == ["unrestored", "unrestored", "quit"]
        assert "missing or damaged" in shell.calls[0][2] and "was put back" not in shell.details
        assert str(copy_of(ws).parent) in shell.details  # where a good copy goes
        assert app_update.restore_needed(ws)["from"] == "0.1.0"
        assert files(ws) == held and marker(ws) == "after the new version ran"
        assert not ws.db_path.with_name(updating.KEPT).exists()

    def put_there():
        copy_of(ws).write_bytes(whole)
        return "again"

    shell = FakeShell(answers=[put_there, "open"])
    assert update_flow.settle(ws, cfg, shell, current="0.1.0") is True
    assert marker(ws) == "before" and app_update.restore_needed(ws) is None
    assert "was put back" in shell.details


def test_a_copy_whose_whole_folder_went_missing_is_never_taken_for_none_needed(ws, cfg):
    rolled_back(ws)
    shutil.rmtree(updating._folder(ws))
    shell = FakeShell()
    assert update_flow.settle(ws, cfg, shell, current="0.1.0") is False
    assert app_update.restore_needed(ws) is not None and marker(ws) == "after the new version ran"


@pytest.mark.parametrize("how", ["empty", "cut short", "a few bytes"])
def test_a_copy_an_earlier_version_made_is_checked_as_a_database(ws, how):
    rolled_back(ws)
    noted = updating._folder(ws) / updating.NOTE
    body = json.loads(noted.read_text(encoding="utf-8"))
    del body["sha256"]
    noted.write_text(json.dumps(body), encoding="utf-8")
    whole = spoil(ws, how)
    with pytest.raises(updating.CopyUnusable):
        updating.restore(ws)
    assert marker(ws) == "after the new version ran"
    copy_of(ws).write_bytes(whole)
    assert updating.restore(ws) is True and marker(ws) == "before"


@pytest.mark.parametrize("stops", ["before the note", "before the copy"])
def test_a_second_copy_that_stops_part_way_leaves_the_first_one_usable(ws, monkeypatch, stops):
    marker(ws, "first")
    app_update.copy_work(ws, "0.1.0")
    marker(ws, "second")

    def stop(*_a, **_k):
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as patch, pytest.raises(updating.UpdateError):
        patch.setattr(updating, "write_whole" if stops == "before the note" else "put_in_place", stop)
        updating.copy_database(ws, "0.1.0")
    assert updating.restore(ws) is True and marker(ws) == "first"


def test_from_the_command_line_a_spoiled_copy_is_refused_and_serve_stays_closed(ws, capsys, monkeypatch):
    marker(ws, "before")
    updating.backup(ws, "0.9.0")
    marker(ws, "after")
    whole = spoil(ws, "cut short")
    held = files(ws)
    where = ["-w", str(ws.root)]
    assert cli.main(["update-step", "restore", *where]) == 1
    said = capsys.readouterr().err
    assert "is damaged" in said and "stays closed" in said and "Nothing has been deleted" in said
    monkeypatch.setattr("engine.handover.open_or_hold", lambda *a, **k: pytest.fail("the workspace was opened"))
    assert cli.main(["serve", *where]) == 1
    assert "is damaged" in capsys.readouterr().err
    assert files(ws) == held and marker(ws) == "after"

    copy_of(ws).write_bytes(whole)
    from engine import handover

    monkeypatch.setattr(handover, "open_or_hold", lambda *a, **k: (_ for _ in ()).throw(handover.Refused("enough")))
    assert cli.main(["serve", *where]) == 1  # it got as far as opening it
    assert "enough" in capsys.readouterr().err
    assert marker(ws) == "before" and app_update.restore_needed(ws) is None


def test_an_update_of_a_checkout_says_the_copy_isnt_back_and_marks_the_workspace(checkout, ws):
    marker(ws, "v1")
    runner = FakeRunner(fail=("uv", "run"))

    def spoiled_then_fail(command, cwd, capture):
        if command[:2] == ["uv", "run"]:
            marker(ws, "half migrated")
            copy_of(ws).write_bytes(b"")
        return runner(command, cwd, capture)

    said: list[str] = []
    assert cli.update_checkout(checkout, spoiled_then_fail, which=lambda n: n, say=said.append, workspaces=[ws]) == 1
    assert any("is damaged" in x and "stays closed" in x for x in said) and not any("Put back" in x for x in said)
    assert marker(ws) == "half migrated" and app_update.restore_needed(ws)["from"] == "aaa1111"


def test_what_the_update_kept_is_still_a_whole_database_after_the_work_is_put_back(ws, cfg):
    rolled_back(ws)
    assert update_flow.settle(ws, cfg, FakeShell(answers=["open"]), current="0.1.0") is True
    kept = sqlite3.connect(ws.db_path.with_name(updating.KEPT))
    try:
        assert kept.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert kept.execute("SELECT v FROM marker").fetchone() == ("after the new version ran",)
    finally:
        kept.close()


def test_only_the_last_copy_made_is_put_back(ws, cfg):
    """An earlier whole copy put in the folder's place is not the one this update made (A18)."""
    marker(ws, "earlier")
    app_update.copy_work(ws, "0.1.0")
    earlier = copy_of(ws).read_bytes()
    rolled_back(ws)
    latest = copy_of(ws).read_bytes()
    copy_of(ws).write_bytes(earlier)
    assert update_flow.settle(ws, cfg, FakeShell(), current="0.1.0") is False
    assert app_update.restore_needed(ws) is not None and marker(ws) == "after the new version ran"
    copy_of(ws).write_bytes(latest)
    assert update_flow.settle(ws, cfg, FakeShell(answers=["open"]), current="0.1.0") is True
    assert marker(ws) == "before"


@pytest.mark.parametrize("lost", ["one note", "both notes"])
def test_an_older_copy_is_not_taken_when_the_note_of_the_newer_one_is_lost(ws, cfg, lost):
    """An older, whole copy in its place is told by the note's twin, and with neither left nothing is put back (A18)."""
    marker(ws, "older")
    app_update.copy_work(ws, "0.1.0")
    older = copy_of(ws).read_bytes()
    rolled_back(ws)
    newer = copy_of(ws).read_bytes()
    copy_of(ws).write_bytes(older)
    folder = updating._folder(ws)
    kept = (folder / updating.NOTE).read_bytes()
    (folder / updating.NOTE).write_text("{", encoding="utf-8")
    if lost == "both notes":
        (folder / updating.SECOND_NOTE).unlink()
    assert not update_flow.settle(ws, cfg, FakeShell(answers=["open"]), current="0.1.0")
    assert app_update.restore_needed(ws) and marker(ws) == "after the new version ran"
    copy_of(ws).write_bytes(newer)
    if lost == "both notes":
        assert not update_flow.settle(ws, cfg, FakeShell(answers=["open"]), current="0.1.0")
        (folder / updating.NOTE).write_bytes(kept)
    assert update_flow.settle(ws, cfg, FakeShell(answers=["open"]), current="0.1.0") and marker(ws) == "before"
