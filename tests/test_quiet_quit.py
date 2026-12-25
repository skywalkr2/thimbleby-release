"""Quitting while mail is being read or a request runs is a quiet quit (S-1548): the worker's stop waits for its threads
within one overall time, shorter than the local server waits for the app to stop, and a server that is still finishing
after the person chose Quit ends the run as a quit, never as a start-up problem."""

from __future__ import annotations

import threading
import time

import pytest

from engine import launcher
from engine.config import load_config
from engine.launcher import InstanceLock, LocalServer
from engine.storage import Store
from engine.worker import Events, Worker
from engine.workspace import init_workspace
from tests.conftest import DEMO_B
from tests.test_launcher import FakeShell, Server


class _Waited(threading.Thread):
    """A thread that keeps how long it was waited for: the time asked for, which a slow computer doesn't stretch."""

    asked: list[float]

    def join(self, timeout: float | None = None) -> None:
        self.asked.append(float("inf") if timeout is None else timeout)
        super().join(timeout)


def test_a_worker_stop_with_a_running_request_and_a_mailbox_read_in_flight_ends_inside_one_overall_budget(
    tmp_path, monkeypatch
):
    assert LocalServer(lambda: None, 8123).shutdown_timeout > Worker.STOP_SECONDS, "below the server's own wait"
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = load_config(ws.config_dir, env={})
    store = Store(ws.db_path, cfg=cfg)
    worker = Worker(ws, store, cfg, Events())
    monkeypatch.setattr(Worker, "STOP_SECONDS", 0.5)
    stuck = threading.Event()

    def busy() -> None:  # an AI call or a mailbox read that nothing can cut short
        stuck.wait(5)

    waits: list[float] = []
    request, jobs, mailbox = (_Waited(target=busy, daemon=True) for _ in range(3))
    for thread in (request, jobs, mailbox):
        thread.asked = waits
        thread.start()
    worker._thread, worker._jobs, worker._account_reads = request, jobs, [mailbox]
    try:
        worker.stop()
    finally:
        stuck.set()
        store.close()
    assert len(waits) == 3, "each thread is waited for"
    assert sum(waits) < 0.5 + 0.4, f"the stop waits {waits} s: one budget for all its threads, not one each"


def test_a_stop_while_the_synced_folder_is_still_being_written_neither_waits_on_it_nor_marks_the_folder_released(
    tmp_path, monkeypatch
):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = load_config(ws.config_dir, env={})
    store = Store(ws.db_path, cfg=cfg)
    worker = Worker(ws, store, cfg, Events())
    monkeypatch.setattr(Worker, "STOP_SECONDS", 0.5)
    released: list[str] = []
    monkeypatch.setattr(Worker, "release_folder", lambda self: released.append("released"))
    writing = threading.Event()
    sync = _Waited(target=lambda: writing.wait(5), daemon=True)  # a folder write still going on
    sync.asked = []
    sync.start()
    worker._sync = sync
    try:
        worker.stop()
        waits = list(sync.asked)
    finally:
        writing.set()
        sync.join()
        store.close()
    assert waits and sum(waits) < 0.5 + 0.4, f"the stop waits {waits} s on the folder write"
    assert released == [], "the lease is left to run out, never marked released while the folder is being written"


def test_a_stop_that_times_out_after_quit_is_set_shows_no_problem_page(monkeypatch, tmp_path):
    class StillFinishing(Server):
        def stop(self):
            self.calls.append("stop")
            raise RuntimeError("Server did not stop; refusing to start a duplicate")

    monkeypatch.setattr(StillFinishing, "instances", [])
    monkeypatch.setattr(launcher, "LocalServer", StillFinishing)
    monkeypatch.setattr(launcher, "wait_ready", lambda *args, **kwargs: True)
    shell = FakeShell()  # the person chooses Quit once the app is shown
    launcher.launch(lambda: object(), 8123, tmp_path, shell=shell, open_path="/")
    assert shell.quit_event.is_set() and StillFinishing.instances[0].calls == ["start", "stop"]
    lock = InstanceLock(tmp_path)
    for _ in range(200):  # the lock is let go once the server's thread ends (here there is none)
        if lock.acquire():
            break
        time.sleep(0.01)
    else:
        pytest.fail("the lock was kept after the quit")
    lock.release()


def test_a_stop_that_hangs_when_the_person_did_not_quit_still_says_so(monkeypatch, tmp_path):
    class Hung(Server):
        def stop(self):
            self.calls.append("stop")
            raise RuntimeError("Server did not stop; refusing to start a duplicate")

    monkeypatch.setattr(Hung, "instances", [])
    monkeypatch.setattr(launcher, "LocalServer", Hung)
    monkeypatch.setattr(launcher, "wait_ready", lambda *args, **kwargs: False)
    with pytest.raises(RuntimeError, match="did not stop"):
        launcher.launch(lambda: object(), 8123, tmp_path, shell=FakeShell(), open_path="/")
