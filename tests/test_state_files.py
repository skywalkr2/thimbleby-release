"""The small state files kept in the workspace's private folder are written whole and changed one at a time, so request
threads and the worker's threads never lose each other's changes or read a half-written file. One test per file that
several threads touch, and one for the helper they share."""

import contextlib
import json
import os
import stat
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine import backup, handover, sign_in_sources
from engine.ai import smoke
from engine.ai.catalog import Catalogs
from engine.ai.pauses import Pauses
from engine.ai.task import ModelInfo
from engine.state_file import changing, write_whole
from engine.workspace import Workspace

THREADS = 8


def run_together(work, count: int = THREADS) -> None:
    """Start `count` threads on `work(n)` at the same moment; any error a thread hits is raised here."""
    start = threading.Barrier(count)
    problems: list[BaseException] = []

    def go(n: int) -> None:
        try:
            start.wait()
            work(n)
        except BaseException as err:  # reported by the test thread
            problems.append(err)

    threads = [threading.Thread(target=go, args=(n,)) for n in range(count)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if problems:
        raise problems[0]


def private(tmp_path: Path) -> SimpleNamespace:
    """The part of a workspace these files need: its private folder."""
    return SimpleNamespace(private_dir=tmp_path / ".thimbleby")


# ---- the helper ------------------------------------------------------------------------------------------------------


def test_write_whole_replaces_the_file_in_one_step_and_leaves_nothing_behind(tmp_path):
    target = tmp_path / "folder" / "state.json"
    write_whole(target, "one")
    write_whole(target, "two\n")
    assert target.read_text(encoding="utf-8") == "two\n"
    assert [p.name for p in target.parent.iterdir()] == ["state.json"]
    # A failure while writing leaves the earlier file as it was and no temporary file.
    with pytest.raises(TypeError):
        write_whole(target, 5)  # type: ignore[arg-type]
    assert target.read_text(encoding="utf-8") == "two\n"
    assert [p.name for p in target.parent.iterdir()] == ["state.json"]


@pytest.mark.skipif(os.name == "nt", reason="file modes")
def test_write_whole_with_a_mode_is_never_readable_more_widely(tmp_path):
    target = tmp_path / "secret"
    write_whole(target, "value", mode=0o600)
    write_whole(target, "other", mode=0o600)
    assert stat.S_IMODE(target.stat().st_mode) == 0o600


def test_changing_one_file_runs_one_change_at_a_time_and_is_reentrant(tmp_path):
    path = tmp_path / "counter"
    write_whole(path, "0")

    def add(_n: int) -> None:
        for _ in range(20):
            with changing(path), changing(path):
                write_whole(path, str(int(path.read_text(encoding="utf-8")) + 1))

    run_together(add)
    assert path.read_text(encoding="utf-8") == str(THREADS * 20)


# ---- one test for each file several threads touch --------------------------------------------------------------------


def test_sign_ins_finishing_together_each_stay_recorded_as_started(tmp_path):
    ws = private(tmp_path)
    names = [f"plugin/sign-in-{n}" for n in range(THREADS)]
    run_together(lambda n: sign_in_sources._remember(ws, {names[n]}))
    assert sign_in_sources._started(ws) == set(names)


def test_the_install_id_and_the_token_are_made_once_whoever_asks_first(tmp_path):
    ws = Workspace(tmp_path / "workspace")
    ids: list[str] = []
    tokens: list[str] = []

    def ask(_n: int) -> None:
        ids.append(handover.install_id(ws))
        tokens.append(ws.install_token())

    run_together(ask)
    assert len(set(ids)) == 1 and len(set(tokens)) == 1
    assert (ws.private_dir / "install-id").read_text(encoding="utf-8").strip() == ids[0]
    assert (ws.private_dir / "token").read_text(encoding="utf-8").strip() == tokens[0]


def test_model_catalogs_kept_by_two_readers_of_one_file_both_stay(tmp_path):
    path = tmp_path / ".thimbleby" / "ai-catalog.json"
    both_have_read = threading.Barrier(2)
    one, other = Catalogs(path, 24), Catalogs(path, 24)

    def fetch(info: ModelInfo):
        def read():
            both_have_read.wait(timeout=10)
            return {"model": info}

        return read

    def ask(n: int) -> None:
        (one, other)[n].model(f"provider-{n}", "model", fetch(ModelInfo(context_tokens=n + 1)))

    run_together(ask, 2)
    kept = json.loads(path.read_text(encoding="utf-8"))
    assert sorted(kept) == ["provider-0", "provider-1"]


def test_pauses_made_together_each_stay_and_a_reader_never_finds_half_a_file(tmp_path):
    now = datetime(2026, 1, 1, tzinfo=UTC)
    pauses = Pauses(tmp_path / ".thimbleby" / "ai-pauses.json", lambda: now)
    until = now + timedelta(hours=1)
    run_together(lambda n: pauses.pause(f"account-{n}", until))
    assert sorted(pauses.active()) == [f"account-{n}" for n in range(THREADS)]


def test_two_accounts_held_for_the_lockdown_check_together_are_both_kept(tmp_path, monkeypatch):
    from engine.ai import pauses

    real = pauses._unsafe
    both_read = threading.Barrier(2)

    def read_then_meet(private):
        found = real(private)
        with contextlib.suppress(threading.BrokenBarrierError):
            both_read.wait(timeout=0.3)  # without a lock around read, change and write, both read first
        return found

    monkeypatch.setattr(pauses, "_unsafe", read_then_meet)
    run_together(lambda n: pauses.hold_unsafe(tmp_path, f"account-{n}", "failed"), count=2)
    monkeypatch.setattr(pauses, "_unsafe", real)
    assert sorted(pauses.held_unsafe(tmp_path)) == ["account-0", "account-1"]


def test_two_saves_of_the_same_content_both_succeed(tmp_path, monkeypatch):
    from engine import brand, files, texts

    both_written = threading.Barrier(2)
    real = Path.write_bytes

    def write_then_meet(self, data):
        done = real(self, data)
        with contextlib.suppress(threading.BrokenBarrierError):
            both_written.wait(timeout=0.3)  # both writers have written their temporary file before either renames it
        return done

    store = SimpleNamespace(path=tmp_path / "db" / "workspace.sqlite")
    png = b"\x89PNG\r\n\x1a\n" + b"x" * 20
    for save in (
        lambda: texts.store_text(store, "the same words"),
        lambda: files.store_blob(store, b"the same bytes"),
        lambda: brand.save_logo(tmp_path / "config", png, 64),
    ):
        both_written.reset()
        with monkeypatch.context() as m:
            m.setattr(Path, "write_bytes", write_then_meet)
            run_together(lambda n, save=save: save(), count=2)


def _write_and_read(write, read, text_size: int = 200_000) -> None:
    """A writer replaces the file again and again while readers read it: a reader that ever finds it half written
    (empty, or cut off) fails the test."""
    stop = threading.Event()
    problems: list[BaseException] = []

    def reader() -> None:
        # A short breath between two reads, as any real reader takes: some systems never replace a file that somebody
        # has open at every moment.
        while not stop.wait(0.002):
            try:
                read()
            except BaseException as err:  # reported by the test thread
                problems.append(err)
                return

    readers = [threading.Thread(target=reader) for _ in range(3)]
    for t in readers:
        t.start()
    try:
        for n in range(60):
            write(n, "x" * text_size)
    finally:
        stop.set()
        for t in readers:
            t.join()
    assert not problems


def test_the_last_backup_result_is_never_read_half_written(tmp_path):
    ws = private(tmp_path)
    ws.private_dir.mkdir()

    def write(n: int, filler: str) -> None:
        backup._save(ws, {"target": {"last_success": f"{n}", "last_error": filler}})

    def read() -> None:
        # `due` and `state` read this while a backup is writing it.
        found = backup._load(ws)
        assert found == {} or found["target"]["last_error"].startswith("x")

    # A file that can't be read is reported as nothing kept, never as an error.
    (ws.private_dir / backup.STATUS_FILE).write_text("{cut off", encoding="utf-8")
    assert backup._load(ws) == {}
    _write_and_read(write, read)
    # The reader above only passes for whole files, and a whole file is always valid JSON.
    json.loads((ws.private_dir / backup.STATUS_FILE).read_text(encoding="utf-8"))


def test_the_last_connection_test_is_never_read_half_written(tmp_path):
    ws = SimpleNamespace(private_dir=tmp_path / ".thimbleby", config_dir=tmp_path / "config")
    ws.config_dir.mkdir()

    def write(_n: int, filler: str) -> None:
        smoke.record(ws, [smoke.SmokeResult("main", "account", True, True, filler)])  # type: ignore[arg-type]

    def read() -> None:
        smoke.untested_since_change(ws)  # type: ignore[arg-type]
        found = smoke.last_test(ws)  # type: ignore[arg-type]
        assert found is None or found["passed"] is True

    _write_and_read(write, read)


def test_a_write_that_fails_part_way_leaves_the_old_file_and_no_temporary(tmp_path):
    target = tmp_path / "ledger.jsonl"
    target.write_text("old\n", encoding="utf-8")

    def pieces():
        yield "new\n"
        raise OSError("disk full")

    with pytest.raises(OSError):
        write_whole(target, pieces())
    assert target.read_text(encoding="utf-8") == "old\n"
    assert [p.name for p in tmp_path.iterdir()] == ["ledger.jsonl"]
    write_whole(target, iter(["a\n", "b\n"]))
    assert target.read_text(encoding="utf-8") == "a\nb\n"


def test_every_file_the_app_writes_goes_through_the_whole_file_helper():
    """A file the person keeps (settings, the readable export, saved inputs) is never rewritten in place: a crash or
    a second writer would leave half of it. `write_text` truncates and then writes, so none is used in the app."""
    root = Path(__file__).resolve().parent.parent
    found = []
    for folder in ("engine", "api"):
        for path in (root / folder).rglob("*.py"):
            if path.name == "state_file.py":
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if ".write_text(" in line:
                    found.append(f"{path.relative_to(root)}:{number}")
    assert not found, f"write through engine.state_file.write_whole instead: {found}"


def test_a_replace_the_system_refuses_for_a_moment_is_tried_again_and_the_write_lands(tmp_path, monkeypatch):
    """On Windows a file another thread or a scanner has open cannot be replaced for a moment (a permission error). The
    write waits that out a few times, so a click that saves never fails for it; the old file stays until it lands."""
    target = tmp_path / "state.json"
    target.write_text("old", encoding="utf-8")
    real = os.replace
    refused = {"left": 3}

    def replace(finished, destination):
        if refused["left"]:
            refused["left"] -= 1
            raise PermissionError(13, "The process cannot access the file because it is being used by another process")
        return real(finished, destination)

    monkeypatch.setattr(os, "replace", replace)
    write_whole(target, "new")
    assert target.read_text(encoding="utf-8") == "new"
    assert refused["left"] == 0
    assert sorted(p.name for p in tmp_path.iterdir()) == ["state.json"]


def test_a_replace_that_stays_refused_fails_in_the_end_and_leaves_the_old_file(tmp_path, monkeypatch):
    target = tmp_path / "state.json"
    target.write_text("old", encoding="utf-8")

    def replace(finished, destination):
        raise PermissionError(13, "in use")

    monkeypatch.setattr(os, "replace", replace)
    with pytest.raises(PermissionError):
        write_whole(target, "new")
    assert target.read_text(encoding="utf-8") == "old"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["state.json"]
