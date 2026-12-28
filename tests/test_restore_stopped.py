"""A restore that stops part way (design 5.0): a computer that went off finishes it at the next start, wherever it
stopped, and one whose files can't be put back leaves a workspace nothing opens until it is whole again. Putting back
what a restore replaced brings back all of it, or says it can't."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
from pathlib import Path

import pytest

from engine import cli, folders, restore_in_app
from engine.backup import RestoreError
from engine.restore_in_app import (
    KEPT,
    NOT_RESTORED,
    PART_WAY,
    PENDING,
    PLAN,
    READY,
    RESTORED,
    kept_folders,
    note,
    stage,
    stage_put_back,
    swap_pending,
)
from engine.workspace import HalfRestored, Workspace, WorkspaceError, init_workspace, resolve
from tests.test_restore_in_app import add_person, counts, snapshot
from tests.test_restore_in_app import made as made


class PowerCut(BaseException):
    """The computer went off: nothing after it runs."""


def cut(at: int, after: bool):
    """A rename that is the last thing the computer did (`after`), or that it never got to."""
    calls = []

    def move(source: Path, target: Path) -> None:
        calls.append(source)
        if len(calls) == at and not after:
            raise PowerCut
        source.rename(target)
        if len(calls) == at:
            raise PowerCut

    return move, calls


def renames(ws, tmp_path) -> int:
    """How many renames the staged restore takes, counted on a copy of the workspace."""
    beside = tmp_path / "counted"
    shutil.copytree(ws.root, beside)
    calls = []
    assert swap_pending(beside, move=lambda a, b: calls.append(a) or a.rename(b)) == RESTORED
    folders.remove(beside)
    return len(calls)


def whole_after(ws, before: dict, before_counts, at_copy) -> None:
    """The workspace is the copy's, and one folder holds what was there before, whole."""
    assert counts(ws.db_path) == at_copy
    assert (ws.root / "texts" / "note.md").read_text(encoding="utf-8") == "as it was\n"
    assert not (ws.root / "texts" / "later.md").exists()
    (kept,) = kept_folders(ws)
    assert counts(kept / "thimbleby.db") == before_counts
    held = snapshot(kept)
    # The settings of this computer are in both; everything else that was replaced is in the kept folder as it was.
    replaced = {k: v for k, v in before.items() if k.split("/")[0] in {p.name for p in kept.iterdir()}}
    assert {k: v for k, v in held.items() if k in replaced and "thimbleby.db" not in k} == {
        k: v for k, v in replaced.items() if "thimbleby.db" not in k
    }
    assert note(ws).state == RESTORED and restore_in_app.pending(ws) is None
    assert swap_pending(ws.root) is None


def test_a_computer_that_stops_before_or_after_any_step_finishes_the_restore_at_the_next_start(made, tmp_path):
    ws, _, copy, at_copy = made
    stage(ws, copy)
    before, before_counts = snapshot(ws.root), counts(ws.db_path)
    steps = renames(ws, tmp_path)
    assert steps > 8
    for at in range(1, steps + 1):
        for after in (False, True):
            each = tmp_path / f"stopped-{at}-{after}"
            shutil.copytree(ws.root, each)
            move, _ = cut(at, after)
            with pytest.raises(PowerCut):
                swap_pending(each, move=move)
            assert swap_pending(each) == RESTORED, (at, after)
            whole_after(Workspace(each), before, before_counts, at_copy)
            folders.remove(each)


@pytest.mark.parametrize("stop_in", ["_keep_this_computers", "_write_done", "_note", "remove_folder"])
def test_a_computer_that_stops_after_the_last_rename_finishes_too(made, monkeypatch, stop_in):
    ws, _, copy, at_copy = made
    stage(ws, copy)
    before, before_counts = snapshot(ws.root), counts(ws.db_path)

    def off(*_args, **_kwargs):
        raise PowerCut

    with monkeypatch.context() as patch, pytest.raises(PowerCut):
        patch.setattr(restore_in_app, stop_in, off)
        swap_pending(ws.root)
    # Its marker still there, the start finishes it; with the marker gone, everything was finished already.
    assert swap_pending(ws.root) == (None if stop_in == "remove_folder" else RESTORED)
    whole_after(ws, before, before_counts, at_copy)


def test_a_computer_that_stops_twice_still_finishes(made):
    ws, _, copy, at_copy = made
    stage(ws, copy)
    before, before_counts = snapshot(ws.root), counts(ws.db_path)
    for at, after in ((3, True), (6, False), (2, True)):
        with pytest.raises(PowerCut):
            swap_pending(ws.root, move=cut(at, after)[0])
    assert swap_pending(ws.root) == RESTORED
    whole_after(ws, before, before_counts, at_copy)


def test_a_restore_stopped_with_the_settings_moved_is_finished_by_serve_and_by_the_installed_app(made, monkeypatch):
    ws, _, copy, at_copy = made
    stage(ws, copy)

    def stop(source: Path, target: Path) -> None:
        source.rename(target)
        if source == ws.root / "config":
            raise PowerCut

    with pytest.raises(PowerCut):
        swap_pending(ws.root, move=stop)
    assert not ws.config_dir.exists()
    assert cli._is_workspace(ws.root)  # so `thimbleby` on its own never makes another in its place
    other = ws.root.parent / "other"
    shutil.copytree(ws.root, other)

    from engine import handover

    refuse = handover.Refused("far enough")
    monkeypatch.setattr(handover, "open_or_hold", lambda *a, **k: (_ for _ in ()).throw(refuse))
    assert cli.main(["serve", "-w", str(ws.root)]) == 1
    assert counts(ws.db_path) == at_copy and ws.config_dir.is_dir()

    from engine import desktop

    class Reached(Exception):
        pass

    def launch(build, *_a, **_k):
        raise Reached

    with pytest.raises(Reached):
        desktop.start(other, Window(), launch=launch, environ={})
    assert counts(Workspace(other).db_path) == at_copy


# ---- files that can't be put back ------------------------------------------------------------------------------------


def stuck(ws):
    """After the restored database is in place, neither the next restored file nor that database moves any more: two
    refusals in a row, as from a program that holds both."""
    state = {"in": False}

    def move(source: Path, target: Path) -> None:
        if state["in"] and (source == ws.db_path or source.parent == ws.private_dir / PENDING):
            raise PermissionError(13, "Permission denied", str(source))
        source.rename(target)
        state["in"] = state["in"] or target == ws.db_path

    return move


@pytest.fixture
def stranded(made, monkeypatch):
    ws, cfg, copy, at_copy = made
    before = counts(ws.db_path)
    stage(ws, copy, made_at="2026-10-09T14:00:00+00:00")
    with monkeypatch.context() as patch:
        patch.setattr(restore_in_app, "_move", stuck(ws))
        assert swap_pending(ws.root, move=restore_in_app._move) == PART_WAY
    return ws, cfg, before, at_copy


class Window:
    """The installed app's window, as far as a start uses it."""

    def __init__(self) -> None:
        import threading

        self.words: dict[str, str] = {}
        self.quit_event = threading.Event()
        self.problems: list[tuple[str, str, dict]] = []

    def on(self, *_a) -> None: ...
    def show_starting(self) -> None: ...
    def step(self, *_a) -> None: ...

    def problem(self, kind, details, facts=None) -> bool:
        self.problems.append((kind, details, dict(facts or {})))
        return False


def test_files_that_cant_be_put_back_are_told_apart_from_a_restore_that_was_taken_back(stranded):
    ws, _, before, at_copy = stranded
    told = note(ws)
    (kept,) = (ws.private_dir / KEPT).iterdir()
    assert told.state == PART_WAY and told.kept == str(kept)
    assert "stopped part way" in told.reason and str(kept) in told.reason and "Nothing was deleted" in told.reason
    assert "as it was" not in told.reason
    # The restored database wouldn't leave, so none of the newer files went back beside it: all of them are kept.
    assert counts(ws.db_path) == at_copy and not (ws.root / "texts").exists()
    assert counts(kept / "thimbleby.db") == before and (kept / "texts" / "later.md").is_file()


def test_nothing_opens_or_changes_it_from_the_command_line(stranded, monkeypatch, capsys):
    ws, _, _, _ = stranded
    held = snapshot(ws.root)
    monkeypatch.setattr(restore_in_app.swap_pending, "__defaults__", (None, stuck_now(ws)))
    monkeypatch.setattr("engine.handover.open_or_hold", lambda *a, **k: pytest.fail("it was opened"))
    monkeypatch.setenv("THIMBLEBY_WORKSPACE", str(ws.root))
    monkeypatch.setattr(cli, "Store", lambda *a, **k: pytest.fail("it was opened"))
    for command in (["serve"], ["serve"], ["start"], ["backup"], ["export"], ["erase"], ["update-step", "backup"]):
        assert cli.main(command) == 1, command
        assert "stopped part way" in capsys.readouterr().err, command
    with pytest.raises(HalfRestored):
        resolve(ws.root)
    with pytest.raises(WorkspaceError, match="stopped part way"):
        init_workspace(ws.root)
    assert snapshot(ws.root) == held


def stuck_now(ws):
    """Nothing of the workspace moves at all: the program still holds its files."""

    def move(source: Path, target: Path) -> None:
        raise PermissionError(13, "Permission denied", str(source))

    return move


def test_the_installed_app_says_so_at_every_start_and_opens_nothing(stranded, monkeypatch, tmp_path):
    from engine import desktop
    from engine.sides import words_sheet

    ws, _, _, _ = stranded
    held = snapshot(ws.root)
    monkeypatch.setattr(restore_in_app.swap_pending, "__defaults__", (None, stuck_now(ws)))
    (kept,) = (ws.private_dir / KEPT).iterdir()
    for _ in range(2):
        window = Window()
        assert (
            desktop.run(ws.root, tmp_path / "logs", window, environ={}, launch=lambda *a, **k: pytest.fail("opened"))
            == 1
        )
        ((kind, details, facts),) = window.problems
        assert kind == "half_restored" and facts == {"folder": str(kept)} and "stopped part way" in details
        said = str(words_sheet()[f"desktop.problem.{kind}.text"]).format(**facts)
        assert str(kept) in said and "Nothing was deleted" in said
    assert snapshot(ws.root) == held


def test_a_later_start_brings_back_one_whole_workspace(stranded):
    ws, _, before, at_copy = stranded
    assert swap_pending(ws.root) == RESTORED
    assert counts(ws.db_path) == at_copy and not (ws.root / "texts" / "later.md").exists()
    (kept,) = kept_folders(ws)
    assert counts(kept / "thimbleby.db") == before and (kept / "texts" / "later.md").is_file()
    assert resolve(ws.root).root == ws.root


def test_a_later_start_that_cant_finish_puts_everything_back(stranded):
    ws, _, before, _ = stranded

    def only_back(source: Path, target: Path) -> None:
        if source.parent == ws.private_dir / PENDING:
            raise PermissionError(13, "Permission denied", str(source))
        source.rename(target)

    assert swap_pending(ws.root, move=only_back) == NOT_RESTORED
    assert counts(ws.db_path) == before and (ws.root / "texts" / "later.md").is_file()
    assert "your workspace is as it was" in note(ws).reason and not any((ws.private_dir / KEPT).iterdir())
    assert resolve(ws.root).root == ws.root
    assert swap_pending(ws.root) == RESTORED  # the staged restore was kept, whole


def test_a_plan_that_cant_be_read_moves_nothing_and_opens_nothing(stranded):
    ws, _, _, _ = stranded
    (kept,) = (ws.private_dir / KEPT).iterdir()
    good = (kept / PLAN).read_text(encoding="utf-8")
    (kept / PLAN).write_text("[", encoding="utf-8")
    held = snapshot(ws.root)
    assert swap_pending(ws.root, move=lambda *a: pytest.fail("moved")) == PART_WAY
    assert snapshot(ws.root) == held
    with pytest.raises(HalfRestored):
        resolve(ws.root)
    (kept / PLAN).write_text(good, encoding="utf-8")
    assert swap_pending(ws.root) == RESTORED


def test_a_stopped_restore_is_finished_after_the_workspace_folder_was_renamed(made):
    ws, _, copy, at_copy = made
    stage(ws, copy)
    with pytest.raises(PowerCut):
        swap_pending(ws.root, move=cut(5, True)[0])
    moved = ws.root.with_name("renamed")
    ws.root.rename(moved)
    assert swap_pending(moved) == RESTORED and counts(Workspace(moved).db_path) == at_copy


def test_a_plan_an_earlier_version_wrote_is_still_finished(made):
    ws, _, copy, at_copy = made
    stage(ws, copy)
    with pytest.raises(PowerCut):
        swap_pending(ws.root, move=cut(5, True)[0])
    (kept,) = (ws.private_dir / KEPT).iterdir()
    named = json.loads((kept / PLAN).read_text(encoding="utf-8"))
    whole = [[str(ws.root / a), str(ws.root / b)] for a, b in named]  # whole paths, as it wrote them
    (kept / PLAN).write_text(json.dumps(whole), encoding="utf-8")
    assert swap_pending(ws.root) == RESTORED and counts(ws.db_path) == at_copy


def test_a_restore_whose_staged_files_went_missing_puts_everything_back(made):
    ws, _, copy, _ = made
    before = counts(ws.db_path)
    stage(ws, copy)
    with pytest.raises(PowerCut):
        swap_pending(ws.root, move=cut(3, True)[0])
    folders.remove(ws.private_dir / PENDING)
    assert swap_pending(ws.root) == NOT_RESTORED
    assert counts(ws.db_path) == before and (ws.root / "texts" / "later.md").is_file()


# ---- putting back all of it ------------------------------------------------------------------------------------------


@pytest.fixture
def replaced(made):
    """A restore was swapped in, and another program holds the set-aside database with a change only in its log."""
    ws, _, copy, _ = made
    stage(ws, copy)
    assert swap_pending(ws.root) == RESTORED
    (kept,) = kept_folders(ws)
    holder = sqlite3.connect(kept / "thimbleby.db")
    holder.execute("PRAGMA wal_autocheckpoint=0")
    holder.execute("BEGIN")
    first = holder.execute("SELECT COUNT(*) FROM records").fetchone()[0]
    add_person(Workspace(kept), "Only In The Log")
    assert Path(f"{kept / 'thimbleby.db'}-wal").stat().st_size > 0
    yield ws, kept, first + 1
    holder.close()


def held_bytes(kept: Path) -> dict:
    return {p.name: p.read_bytes() for p in kept.iterdir() if p.is_file()}


def test_putting_back_brings_what_only_the_log_holds_while_another_program_has_it_open(replaced):
    ws, kept, expected = replaced
    before = held_bytes(kept), snapshot(kept)
    stage_put_back(ws)
    staged = ws.private_dir / PENDING / "thimbleby.db"
    with sqlite3.connect(staged) as reading:
        assert reading.execute("SELECT COUNT(*) FROM records").fetchone()[0] == expected
    assert (held_bytes(kept), snapshot(kept)) == before  # only read
    assert not (ws.private_dir / restore_in_app.SETTLED).exists()


def test_putting_back_is_refused_when_the_files_change_while_they_are_read_and_can_be_tried_again(
    replaced, monkeypatch
):
    ws, kept, expected = replaced
    real = shutil.copyfile

    def changing(source, target, **kw):
        real(source, target, **kw)
        if Path(source) == kept / "thimbleby.db":
            add_person(Workspace(kept), "Written Meanwhile")

    with monkeypatch.context() as patch:
        patch.setattr(restore_in_app.shutil, "copyfile", changing)
        with pytest.raises(RestoreError, match="couldn't be read whole.*nothing was changed.*try again"):
            stage_put_back(ws)
    assert not (ws.private_dir / PENDING / READY).exists() and kept.is_dir()
    stage_put_back(ws)
    with sqlite3.connect(ws.private_dir / PENDING / "thimbleby.db") as reading:
        assert reading.execute("SELECT COUNT(*) FROM records").fetchone()[0] == expected + 1


def test_putting_back_is_refused_when_the_log_cant_be_read(replaced, monkeypatch):
    ws, kept, _ = replaced
    real = shutil.copyfile

    def locked(source, target, **kw):
        if str(source).endswith("-wal"):
            raise PermissionError(13, "Permission denied", str(source))
        return real(source, target, **kw)

    monkeypatch.setattr(restore_in_app.shutil, "copyfile", locked)
    with pytest.raises(RestoreError, match="couldn't be read whole"):
        stage_put_back(ws)
    assert not (ws.private_dir / PENDING).exists() and kept.is_dir()


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs a folder its own reader is kept out of")
@pytest.mark.parametrize("hidden", ["every set-aside folder", "this restore's folder", "the private folder"])
def test_a_folder_that_cant_be_looked_into_is_never_taken_for_no_restore(made, hidden):
    """Part of the files are in and the plan can't be seen: nothing opens the workspace, and once it can be seen again
    the restore is finished (A06)."""
    ws, _, copy, at_copy = made
    stage(ws, copy)
    before, before_counts = snapshot(ws.root), counts(ws.db_path)

    def stop(source: Path, target: Path) -> None:
        source.rename(target)
        if target == ws.root / "config":
            raise PowerCut

    with pytest.raises(PowerCut):
        swap_pending(ws.root, move=stop)
    base = ws.private_dir / KEPT
    folder = {"every set-aside folder": base, "the private folder": ws.private_dir}.get(hidden) or next(base.iterdir())
    mode = folder.stat().st_mode
    held = {p for p in ws.root.rglob("*")}
    folder.chmod(0)
    try:
        for _ in range(2):
            assert swap_pending(ws.root) == PART_WAY
            with pytest.raises(HalfRestored):
                resolve(ws.root)
    finally:
        folder.chmod(mode)
    assert held <= {p for p in ws.root.rglob("*")}
    assert swap_pending(ws.root) == RESTORED
    whole_after(ws, before, before_counts, at_copy)


@pytest.mark.parametrize("damage", ["gone", "empty"])
def test_a_restore_whose_plan_was_lost_part_way_is_never_taken_for_none(made, damage):
    """The set-aside files are there and nothing says how they came there: the workspace stays closed until the plan is
    back (A06)."""
    ws, _, copy, at_copy = made
    stage(ws, copy)
    before, before_counts = snapshot(ws.root), counts(ws.db_path)

    def stop(source: Path, target: Path) -> None:
        source.rename(target)
        if target == ws.root / "config":
            raise PowerCut

    with pytest.raises(PowerCut):
        swap_pending(ws.root, move=stop)
    (folder,) = (ws.private_dir / KEPT).iterdir()
    whole = (folder / PLAN).read_bytes()
    (folder / PLAN).unlink() if damage == "gone" else (folder / PLAN).write_text("[]", encoding="utf-8")
    for _ in range(2):
        assert swap_pending(ws.root) == PART_WAY
        with pytest.raises(HalfRestored):
            resolve(ws.root)
    (folder / PLAN).write_bytes(whole)
    assert swap_pending(ws.root) == RESTORED
    whole_after(ws, before, before_counts, at_copy)


def test_a_restore_that_lost_a_part_before_the_restart_changes_nothing(made):
    """What was made ready is told by name, files and size, so a part that went since is noticed (A27)."""
    ws, _, copy, at_copy = made
    stage(ws, copy)
    now, texts = counts(ws.db_path), ws.private_dir / PENDING / "texts"
    away = ws.root / "elsewhere"
    texts.rename(away)
    assert swap_pending(ws.root) == NOT_RESTORED and "missing or changed" in note(ws).reason
    assert counts(ws.db_path) == now != at_copy and (ws.root / "texts" / "later.md").is_file()
    away.rename(texts)
    assert swap_pending(ws.root) == RESTORED and counts(ws.db_path) == at_copy
