"""The pool of helper processes that build what the assistant is shown (S-1177, batch 3; design 6.7).

Jobs that say something about the helper itself are in `tests/packet_helper_jobs.py`; the packet's own build is proven
on the fixtures' requests, in a helper and in the app, and the two are equal."""

from __future__ import annotations

import os
import select
import sqlite3
import subprocess
import sys
import textwrap
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from engine import packet, person_look
from engine.config.schema import StewardFile
from engine.packet import PacketRefused
from engine.packet_helpers import PacketPool, build_packet, settings_stamp
from engine.storage import Store
from engine.storage.db import connect
from engine.storage.lease import process_running
from tests.conftest import DEMO_B
from tests.test_packet_movable import TODAY, _env, _requests

JOBS = "tests.packet_helper_jobs"


def never() -> None:
    raise AssertionError("this should have run in a helper")


@pytest.fixture
def pool(tmp_path):
    made = []

    def make(size=1, timeout=60, root=None):
        pool = PacketPool(root or tmp_path, size, timeout)
        made.append(pool)
        return pool

    yield make
    for pool in made:
        pool.close()


# ---- the packet itself ---------------------------------------------------------------------------


@pytest.fixture
def env(tmp_path):
    ws, cfg, store = _env(tmp_path, DEMO_B)
    yield ws, cfg, store
    person_look.use_lines(None)  # `_requests` sets lines that stand in for the read ones, for the whole process
    store.close()


def test_a_helper_builds_the_same_packet_and_reads_as_the_app_does(env, pool):
    ws, cfg, store = env
    made = _requests(env)
    ids = [rid for key, rid in made.items() if key in ("notes", "ask", "monday-goals", "follow-on")]
    assert len(ids) >= 3, sorted(made)
    here = pool(0, root=ws.root)
    helper = pool(1, root=ws.root)
    for request_id in dict.fromkeys(ids):
        local = lambda rid=request_id: build_packet(ws, store, cfg, rid, TODAY)  # noqa: E731
        direct = here.build(request_id, TODAY, None, local)
        assert direct == local()  # size 0 is the build as it is made now
        assert direct[0] == packet.build(ws, store, cfg, request_id, TODAY)
        via = helper.build(request_id, TODAY, None, never)
        assert via == direct
    assert helper.fallbacks == 0


def test_a_refusal_comes_back_as_itself_not_as_a_crash(tmp_path, pool):
    p = pool(1)
    with pytest.raises(PacketRefused, match="not for this one"):
        p.run(f"{JOBS}:refuse", (), "s", never)
    assert p.fallbacks == 0 and p.rebuilds == 0


# ---- size, crashes, time -------------------------------------------------------------------------


def test_with_no_helpers_a_job_runs_in_the_app_and_starts_nothing(pool):
    p = pool(0)
    assert p.run(f"{JOBS}:who", (), "s", lambda: "here") == "here"
    assert p.pids() == []


def test_a_helper_that_crashes_is_replaced_once_and_the_job_runs_in_the_app(pool):
    p = pool(1)
    before = p.run(f"{JOBS}:who", (), "s", never)[0]
    assert p.run(f"{JOBS}:die", (), "s", lambda: "here") == "here"
    assert (p.fallbacks, p.rebuilds) == (1, 1)
    after = p.run(f"{JOBS}:who", (), "s", never)[0]  # the next job has a new helper
    assert after != before
    assert p.fallbacks == 1


def test_a_helper_that_ends_while_it_starts_is_never_waited_on(pool, monkeypatch):
    """On Windows its end of the pipe is then still held by the app, so nothing sent to it ever fails: a long job would
    be sent for ever."""
    made = pool()
    pipe, held = made._ctx.Pipe, []

    def kept_open():
        ours, theirs = pipe()
        held.append(theirs)
        return ours, SimpleNamespace(close=lambda: None)

    ended = SimpleNamespace(
        pid=0, start=lambda: None, is_alive=lambda: False, kill=lambda: None, join=lambda _s: None, close=lambda: None
    )
    monkeypatch.setattr(made._ctx, "Pipe", kept_open)
    monkeypatch.setattr(made._ctx, "Process", lambda **_: ended)
    done: list = []
    run = threading.Thread(
        target=lambda: done.append(made.run(f"{JOBS}:echo", ("x" * 5_000_000,), "s", lambda: "in the app")), daemon=True
    )
    run.start()
    run.join(20)
    assert done == ["in the app"] and made.fallbacks == 1


def test_a_helper_that_hangs_past_the_time_is_killed_and_the_job_runs_in_the_app(pool):
    p = pool(1, timeout=1)
    p.start()
    (pid,) = p.pids()
    assert p.run(f"{JOBS}:hang", (), "s", lambda: "here") == "here"
    assert (p.fallbacks, p.rebuilds) == (1, 1)
    assert pid not in p.pids()
    assert process_running(pid) is False  # killed, and collected (not left as a process of this one)


def test_the_same_job_failing_in_the_helper_and_in_the_app_raises(pool):
    p = pool(1)

    def here():
        raise ValueError("fails here too")

    with pytest.raises(ValueError, match="fails here too"):
        p.run(f"{JOBS}:die", (), "s", here)
    with pytest.raises(ValueError, match="fails here too"):
        p.run(f"{JOBS}:fail", (), "s", here)  # a job that raises is a failure of the helper's job, tried here once


def test_a_job_that_raises_leaves_its_helper_in_place(pool):
    p = pool(1)
    first = p.run(f"{JOBS}:who", (), "s", never)[0]
    assert p.run(f"{JOBS}:fail", (), "s", lambda: "here") == "here"
    assert (p.fallbacks, p.rebuilds) == (1, 0)
    assert p.run(f"{JOBS}:who", (), "s", never)[0] == first


# ---- settings ------------------------------------------------------------------------------------


def test_a_different_stamp_makes_the_helper_load_its_settings_again(pool):
    p = pool(1)
    assert p.run(f"{JOBS}:who", (), "one", never)[1:] == (0, "one")
    assert p.run(f"{JOBS}:who", (), "one", never)[1:] == (0, "one")
    assert p.run(f"{JOBS}:who", (), "two", never)[1:] == (1, "two")


def test_rebuild_replaces_every_helper(pool):
    p = pool(2)
    p.start()
    old = set(p.pids())
    p.rebuild()
    p.start()
    assert len(p.pids()) == 2 and not old & set(p.pids())


def test_a_changed_size_replaces_the_helpers_and_a_changed_time_does_not(pool):
    p = pool(1)
    p.start()
    pids = p.pids()
    p.configure(1, 30)
    assert p.pids() == pids and p.timeout == 30
    p.configure(2, 30)
    p.start()
    assert len(p.pids()) == 2 and not set(pids) & set(p.pids())


def test_the_stamp_follows_the_settings_files(env):
    ws, cfg, store = env
    before = settings_stamp(ws.root)
    assert settings_stamp(ws.root) == before
    steward = ws.config_dir / "steward.yaml"
    steward.write_text(
        steward.read_text(encoding="utf-8").replace("packet_helpers: 1", "packet_helpers: 2"), encoding="utf-8"
    )
    assert settings_stamp(ws.root) != before


def test_the_two_settings_have_defaults_and_ranges():
    assert StewardFile().packet_helpers == 1
    assert StewardFile().packet_helper_timeout_seconds == 120
    for ok in (0, 8):
        assert StewardFile(packet_helpers=ok).packet_helpers == ok
    for bad in (-1, 9):
        with pytest.raises(ValidationError):
            StewardFile(packet_helpers=bad)
    for ok in (10, 600):
        assert StewardFile(packet_helper_timeout_seconds=ok).packet_helper_timeout_seconds == ok
    for bad in (9, 601):
        with pytest.raises(ValidationError):
            StewardFile(packet_helper_timeout_seconds=bad)


# ---- a helper does not outlive the app -----------------------------------------------------------

PARENT = textwrap.dedent(
    """
    import os, sys
    from pathlib import Path
    from engine.packet_helpers import PacketPool

    if __name__ == "__main__":
        pool = PacketPool(Path(sys.argv[1]), 1, 60)
        pool.run("tests.packet_helper_jobs:who", (), "s", lambda: None)
        print(pool.pids()[0], flush=True)
        os._exit(0)  # the app ends without closing anything
    """
)


@pytest.mark.skipif(not hasattr(os, "pidfd_open"), reason="waits on a process handle, which this platform lacks")
def test_a_helper_ends_when_the_process_that_started_it_ends(tmp_path):
    script = tmp_path / "parent.py"
    script.write_text(PARENT, encoding="utf-8")
    root = Path(__file__).resolve().parent.parent
    out = subprocess.run(
        [sys.executable, str(script), str(tmp_path)],
        capture_output=True,
        text=True,
        cwd=root,
        env={**os.environ, "PYTHONPATH": str(root)},
        timeout=120,
    )
    assert out.returncode == 0, out.stderr
    pid = int(out.stdout.strip().splitlines()[-1])
    try:
        handle = os.pidfd_open(pid)
    except ProcessLookupError:
        return  # already gone
    try:
        ready, _, _ = select.select([handle], [], [], 30)  # the handle is readable once the process has ended
        assert ready, "the helper was still running 30 seconds after its parent ended"
    finally:
        os.close(handle)


# ---- a read-only open writes nothing -------------------------------------------------------------


def test_a_query_only_open_takes_no_write_lock_and_writes_nothing(tmp_path):
    path = tmp_path / "w.db"
    connect(path).close()
    before = {p.name: p.stat().st_mtime_ns for p in tmp_path.iterdir()}
    holder = sqlite3.connect(path, isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")  # another connection holds the write lock for the whole open
    opened: list[sqlite3.Connection] = []
    failed: list[BaseException] = []

    def open_it():
        try:
            opened.append(connect(path, query_only=True))
        except BaseException as err:  # noqa: BLE001
            failed.append(err)

    thread = threading.Thread(target=open_it)
    thread.start()
    thread.join(10)
    try:
        assert not thread.is_alive(), "the open waited for the write lock"
        assert not failed and opened
        assert opened[0].execute("SELECT COUNT(*) FROM records").fetchone()[0] == 0
    finally:
        holder.execute("ROLLBACK")
        holder.close()
        for conn in opened:
            conn.close()
    assert {p.name: p.stat().st_mtime_ns for p in tmp_path.iterdir() if p.name in before} == before


def test_a_query_only_open_of_a_database_that_was_never_set_up_is_refused_and_makes_nothing(tmp_path):
    with pytest.raises(RuntimeError, match="not been set up"):
        connect(tmp_path / "none.db", query_only=True)
    assert list(tmp_path.iterdir()) == []


def test_a_query_only_store_still_opens_a_workspace(env):
    ws, cfg, store = env
    only = Store(ws.db_path, cfg=cfg, query_only=True)
    only.close()
