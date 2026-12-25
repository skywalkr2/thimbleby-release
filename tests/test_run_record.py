"""Each run of the app leaves a trace a report can be read by (S-1839): one kept start line naming the build and the
computer, an error nothing caught written with its traceback, the server's own errors in the app's log, and a run that
ended without quitting noted at the next start and offered on Today as Report a problem."""

from __future__ import annotations

import logging
import platform
import threading

import pytest

from engine import app_log, build_info, run_record
from engine.storage import Store
from engine.workspace import init_workspace


@pytest.fixture
def ws_cfg(tmp_path):
    ws = init_workspace(tmp_path / "ws", git=False)
    cfg = ws.config(env={}, flags={"storage.backups.automatic": False, "server.base_path": "/"})
    return ws, cfg


def _flush() -> None:
    for handler in logging.getLogger().handlers:
        handler.flush()


def _log_text(ws) -> str:
    _flush()
    return app_log.log_path(ws).read_text(encoding="utf-8")


def test_every_start_writes_one_kept_line_naming_the_build_the_computer_and_the_workspaces_size(ws_cfg, monkeypatch):
    ws, cfg = ws_cfg
    monkeypatch.setattr(build_info, "stamp", lambda catalog=None: (412, "6fb3249a1c2d"))
    store = Store(ws.db_path)
    handler = app_log.install(ws, cfg, store)
    try:
        assert cfg.server.log_level == "warning"  # the default level still keeps it
        line = run_record.write_start_line(cfg, store)
        text = _log_text(ws)
    finally:
        app_log.remove(handler)
        store.close()
    kept = [x for x in text.splitlines() if "Started: " in x]
    assert len(kept) == 1 and line in kept[0]
    for fact in (
        "build 412",
        "6fb3249a1c2d",
        "run from source",
        platform.machine(),
        f"Python {platform.python_version()}",
        "add-ons:",
        "records ",
        "ledger ",
        "log level warning",
    ):
        assert fact in kept[0], (fact, kept[0])
    assert "<secret>" not in kept[0]


@pytest.mark.parametrize(
    ("system", "expected"),
    [("Darwin", "macOS 15.2 arm64"), ("Windows", "Windows 11 10.0.26100 arm64"), ("Linux", "Linux 6.8.0 arm64")],
)
def test_the_system_names_its_real_version_and_processor(monkeypatch, system, expected):
    monkeypatch.setattr(platform, "system", lambda: system)
    monkeypatch.setattr(platform, "machine", lambda: "arm64")
    monkeypatch.setattr(platform, "mac_ver", lambda: ("15.2", ("", "", ""), "arm64"))
    monkeypatch.setattr(platform, "release", lambda: "11" if system == "Windows" else "6.8.0")
    monkeypatch.setattr(platform, "version", lambda: "10.0.26100")
    assert run_record.system_text() == expected


def test_an_error_nothing_caught_in_a_thread_is_written_with_its_traceback(ws_cfg):
    ws, cfg = ws_cfg
    store = Store(ws.db_path)
    handler = app_log.install(ws, cfg, store)
    earlier = threading.excepthook
    try:
        run_record.install_hooks()
        # pytest puts its own hook in place for each test; the app's wraps whatever hook is there when it starts.
        run_record._hooks_installed = False
        run_record.install_hooks()

        def fail() -> None:
            raise LookupError("nothing here")

        worker = threading.Thread(target=fail, name="side-work")
        worker.start()
        worker.join()
        text = _log_text(ws)
    finally:
        threading.excepthook = earlier
        app_log.remove(handler)
        store.close()
    assert "An error nothing caught ended the thread side-work" in text
    assert "Traceback (most recent call last)" in text and "in fail" in text
    assert "LookupError: nothing here" in text


def test_the_servers_own_errors_reach_the_apps_log(ws_cfg):
    """A start that fails inside the server's own start-up step is written to the app's log, not only to a stream
    nobody reads in the installed app. (Why the add-on step failed is kept by desktop-installers#1, not here.)"""
    import socket

    from engine.launcher import LocalServer

    ws, cfg = ws_cfg
    store = Store(ws.db_path)
    handler = app_log.install(ws, cfg, store)

    class Refuses:
        async def __call__(self, scope, receive, send):
            if scope["type"] == "lifespan":
                await receive()
                raise RuntimeError("the start-up step refused")

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = LocalServer(Refuses, port, shutdown_timeout=3)
    try:
        server.start()
        server.thread.join(15)
        text = _log_text(ws)
    finally:
        server.stop()
        app_log.remove(handler)
        store.close()
    # Before, the server's logger kept its lines to itself and none of them reached the app's log.
    assert "ERROR uvicorn.error: Application startup failed" in text


def _start(ws, cfg):
    from engine.cli import make_app
    from engine.handover import open_or_hold

    return make_app(ws, cfg, "t" * 32, open_or_hold(ws, cfg), on_restart=lambda: None, on_erased=lambda paths: None)


_KILLED_RUN = """
import os, signal, sys
from engine.cli import make_app
from engine.handover import open_or_hold
from engine.workspace import resolve
ws = resolve(sys.argv[1])
cfg = ws.config(env={}, flags={"storage.backups.automatic": False, "server.base_path": "/"})
make_app(ws, cfg, "t" * 32, open_or_hold(ws, cfg), on_restart=lambda: None, on_erased=lambda paths: None)
os.kill(os.getpid(), getattr(signal, "SIGKILL", signal.SIGTERM))
"""


def test_a_run_that_ended_without_quitting_is_logged_at_the_next_start_and_offered_on_today(ws_cfg):
    import subprocess
    import sys

    from fastapi.testclient import TestClient

    from engine.storage.lease import Lease

    ws, cfg = ws_cfg
    _app, shut_down = _start(ws, cfg)
    shut_down()
    assert run_record.ended_unexpectedly(ws) is None  # a clean quit leaves no mark

    # A run killed while it works: nothing it holds is given back.
    subprocess.run([sys.executable, "-c", _KILLED_RUN, str(ws.root)], timeout=120, check=False)
    probe = Store(ws.db_path)
    try:
        held = Lease(probe).current()
    finally:
        probe.close()
    assert held is not None

    app, shut_down = _start(ws, cfg)
    try:
        text = _log_text(ws)
        assert "The last run ended without quitting" in text and held.heartbeat in text
        ended = run_record.ended_unexpectedly(ws)
        assert ended is not None and ended["last_seen"] == held.heartbeat
        with TestClient(app, headers={"Authorization": "Bearer " + "t" * 32}) as client:
            today = [*client.get("/api/today/queue").json(), *_all_lines(client.get("/api/today/held").json())]
            found = [x for x in _all_lines(today) if x.get("kind") == "ended"]
            assert len(found) == 1 and _at(found[0]["waiting_since"]) == _at(held.heartbeat)
            assert client.post("/api/report/ended/seen").status_code == 200
            again = [*client.get("/api/today/queue").json(), *_all_lines(client.get("/api/today/held").json())]
            assert not [x for x in _all_lines(again) if x.get("kind") == "ended"]
    finally:
        shut_down()


def _at(text: str):
    from datetime import datetime

    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _all_lines(found) -> list[dict]:
    """Every line in Today's answer, wherever it is listed."""
    out: list[dict] = []

    def walk(node) -> None:
        if isinstance(node, dict):
            if "kind" in node and "key" in node:
                out.append(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(found)
    return out


def test_a_report_carries_the_build_and_the_real_system(ws_cfg, monkeypatch):
    from engine import report_send

    monkeypatch.setattr(build_info, "stamp", lambda catalog=None: (412, "6fb3249a1c2d"))
    assert run_record.build_text().endswith("build 412 (6fb3249a1c2d)")
    assert platform.machine() in report_send.system_text()


def test_a_run_that_quit_is_never_taken_for_one_that_ended_and_the_apps_own_running_note_is_kept(ws_cfg):
    """The running mark is a file of its own: the app's note that it is running (kept for the gaps it slept through)
    neither looks like a mark left behind nor is removed when a run quits."""
    from datetime import UTC, datetime, timedelta

    from engine import running

    ws, _cfg = ws_cfg
    now = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
    assert run_record.mark_running(ws, now=now) is None
    running.note(ws, now, timedelta(minutes=10))
    run_record.mark_quit(ws)
    assert run_record.mark_running(ws, now=now + timedelta(hours=1)) is None
    assert run_record.ended_unexpectedly(ws) is None
    assert (ws.private_dir / running.STATE_FILE).exists()
