"""The running app's hold on its workspace, from its start to its end: every save goes through the one opened database,
a copy that lost the workspace stops saving and says so, and deleting the workspace first ends the work and closes
every file of it."""

from __future__ import annotations

import logging
import subprocess
import sys
import threading

import pytest
from fastapi.testclient import TestClient

from engine import app_log, erase
from engine.cli import make_app
from engine.handover import open_or_hold
from engine.launcher import InstanceLock
from engine.storage import Store
from engine.storage.lease import Lease, LeaseLost
from engine.workspace import init_workspace

TOKEN = "t" * 32


@pytest.fixture
def ws_cfg(tmp_path):
    ws = init_workspace(tmp_path / "ws", git=False)
    cfg = ws.config(env={}, flags={"storage.backups.automatic": False, "server.base_path": "/"})
    erase.plan(ws, cfg)  # gives the workspace its id, as its first run does, so the list stays as it is
    return ws, cfg


@pytest.fixture
def started(ws_cfg):
    """The app as both its starts make it (`make_app`), with what it was told when it ended."""
    ws, cfg = ws_cfg
    told: dict[str, list] = {"erased": [], "lost": []}
    app, shut_down = make_app(
        ws,
        cfg,
        TOKEN,
        open_or_hold(ws, cfg),
        on_restart=lambda: None,
        on_erased=told["erased"].append,
        on_lost=lambda: told["lost"].append(True),
    )
    yield ws, app, told
    shut_down()


def client_of(app):
    return TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"})


def add(client, text):
    return client.post("/api/people", json={"full_name": text})


def test_the_app_saves_nothing_once_another_copy_took_the_workspace_and_says_so(started):
    """Two processes on one workspace: the command takes it over while the app runs."""
    ws, app, _told = started
    with client_of(app) as client:
        before = add(client, "Dana Lark")
        assert before.status_code == 200, before.text
        taken = subprocess.run(
            [sys.executable, "-m", "engine.cli", "takeover", "--force", "-w", str(ws.root)],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert taken.returncode == 0, taken.stderr
        probe = Store(ws.db_path)  # the copy that has it now works on
        held = Lease(probe, holder="the-other-copy")
        held.acquire(force=True)
        try:
            app.state.store.lease.heartbeat()  # the next renewal, without waiting for it
            with pytest.raises(LeaseLost), app.state.store.transaction():
                pass
            refused = add(client, "Robin Vale")
            assert refused.status_code == 409 and "took over" in refused.json()["detail"]
            [line] = [x for x in client.get("/api/today/queue").json() if x["kind"] == "handover"]
            assert line["state"] == "taken"
        finally:
            held.release()
            probe.close()


def test_the_apps_worker_and_routes_save_through_the_database_the_hold_guards(started):
    _ws, app, _told = started
    assert app.state.worker.store is app.state.store
    assert app.state.store.write_guard is not None and app.state.store.lease is not None


def test_a_start_that_fails_gives_the_workspace_back(ws_cfg, monkeypatch):
    import api.app

    ws, cfg = ws_cfg

    def broken(*_a, **_k):
        raise RuntimeError("no start")

    monkeypatch.setattr(api.app, "create_app", broken)
    with pytest.raises(RuntimeError, match="no start"):
        make_app(ws, cfg, TOKEN, open_or_hold(ws, cfg), on_restart=lambda: None, on_erased=lambda paths: None)
    probe = Store(ws.db_path)
    try:
        assert Lease(probe).current() is None
    finally:
        probe.close()


# ---- the renewal ---------------------------------------------------------------------------------------------------


def renewals(lease, answers):
    """Run the lease's renewal on this thread's answers: each is what one renewal does. Returns what was lost."""
    lost: list[bool] = []
    left = iter(answers)
    done = threading.Event()

    def heartbeat():
        try:
            answer = next(left)
        except StopIteration:
            lease._stop.set()
            done.set()
            return True
        if isinstance(answer, Exception):
            raise answer
        return answer

    lease.heartbeat = heartbeat
    lease.keep_alive(on_lost=lambda: (lost.append(True), done.set()))
    assert done.wait(30)
    lease._thread.join(30)
    return lost


def test_a_renewal_that_fails_is_tried_again_and_nobody_is_told_the_workspace_was_taken(store):
    lease = Lease(store, holder="first", ttl_seconds=0.03)
    lease.acquire()
    assert renewals(lease, [True, OSError("the disk is away"), RuntimeError("busy"), True]) == []


def test_a_renewal_that_finds_another_copy_ends_and_says_so_once(store):
    lease = Lease(store, holder="first", ttl_seconds=0.03)
    lease.acquire()
    assert renewals(lease, [True, False]) == [True]


def test_giving_the_workspace_back_while_a_renewal_waits_is_not_taken_for_a_loss(store):
    lease = Lease(store, holder="first", ttl_seconds=0.03)
    lease.acquire()
    lost, seen = [], threading.Event()

    def heartbeat():
        lease._stop.set()  # released while this renewal waited its turn, so it finds its row gone
        seen.set()
        return False

    lease.heartbeat = heartbeat
    lease.keep_alive(on_lost=lambda: lost.append(True))
    assert seen.wait(30)
    lease._thread.join(30)
    assert lost == []


# ---- deleting the workspace ----------------------------------------------------------------------------------------


def test_deleting_the_workspace_first_ends_the_work_and_closes_its_database_and_its_log(started, monkeypatch):
    ws, app, told = started
    seen = {}
    real = erase._remove

    def remove(path, held=None):
        if not seen:
            worker = app.state.worker
            seen["threads"] = worker._own_threads()
            seen["connections"] = len(app.state.store._all)
            files = [getattr(h, "baseFilename", "") for h in logging.getLogger().handlers]
            seen["logs"] = [name for name in files if str(ws.root) in name]
        return real(path, held)

    monkeypatch.setattr(erase, "_remove", remove)
    assert app_log.log_path(ws).exists()
    with client_of(app) as client:
        token = client.get("/api/erase").json()["token"]
        done = client.post("/api/erase", json={"token": token})
        assert done.status_code == 200, done.text
        assert done.json()["failed"] == []
    assert seen == {"threads": [], "connections": 0, "logs": []}
    assert not ws.root.exists() and len(told["erased"]) == 1


def test_nothing_is_deleted_while_something_is_still_being_finished_and_the_work_goes_on(started, monkeypatch):
    ws, app, told = started
    worker = app.state.worker
    monkeypatch.setattr(worker, "FINISH_SECONDS", 0.05)
    go = threading.Event()
    with client_of(app) as client:
        token = client.get("/api/erase").json()["token"]
        busy = threading.Thread(target=go.wait, daemon=True)
        busy.start()
        worker._first_backup = busy
        try:
            refused = client.post("/api/erase", json={"token": token})
            assert refused.status_code == 409
            assert refused.json()["detail"].startswith("The assistant is still finishing something")
            assert ws.db_path.is_file() and told["erased"] == []
            assert not worker._stop.is_set()
            assert add(client, "Dana Lark").status_code == 200
        finally:
            go.set()
            busy.join(5)


def test_the_file_the_app_keeps_open_is_not_said_to_have_stayed_and_goes_once_the_app_let_go(ws_cfg, monkeypatch):
    """On some systems an open file isn't deleted: the lock of the running app is refused here as it is there."""
    import os

    ws, cfg = ws_cfg
    lock = InstanceLock(ws.private_dir)
    assert lock.acquire()
    real = os.unlink

    def unlink(path, *a, **k):
        if str(path).endswith(lock.path.name) and lock.file is not None:
            raise PermissionError(13, "in use", str(path))
        return real(path, *a, **k)

    monkeypatch.setattr(os, "unlink", unlink)
    result = erase.erase(ws, cfg, erase.plan(ws, cfg).token, held=lock.path)
    assert result.failed == [] and lock.path.exists()
    gone = [*result.removed, *(p for p, _ in result.failed)]

    # What a last answer wrote back goes too, once the app has stopped.
    (ws.root / "config").mkdir()
    (ws.root / "config" / "ui.yaml").write_text("version: 1\n", encoding="utf-8")
    assert erase.sweep(ws.root, gone, lock.path) == []
    assert not (ws.root / "config").exists() and lock.path.exists()
    lock.release()
    lock.file = None
    erase.sweep_held(ws.root, lock.path)
    assert not ws.root.exists()


def test_a_file_that_stays_after_the_app_stopped_is_named(ws_cfg, monkeypatch):
    ws, cfg = ws_cfg
    found = erase.plan(ws, cfg)
    result = erase.erase(ws, cfg, found.token)
    (ws.root / "config").mkdir(parents=True)
    monkeypatch.setattr(erase, "_remove", lambda path, held=None: "in use" if path.exists() else None)
    assert erase.sweep(ws.root, result.removed) == [str(ws.root / "config")]


def test_the_last_sweep_never_touches_a_workspace_made_there_meanwhile(ws_cfg):
    ws, cfg = ws_cfg
    held = InstanceLock(ws.private_dir).path
    erase.erase(ws, cfg, erase.plan(ws, cfg).token)
    again = init_workspace(ws.root, git=False)
    erase.sweep_held(again.root, held)
    assert again.db_path.is_file() and (again.root / "config").is_dir()
