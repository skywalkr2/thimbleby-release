"""The worker's steps wait while a screen is being answered (S-1175), and the wait always ends."""

from __future__ import annotations

import threading
from datetime import UTC, datetime

from engine import screen_priority
from engine.storage import Store
from engine.worker import Events, Worker
from engine.workspace import init_workspace
from tests.conftest import DEMO_B

NOW = datetime(2026, 6, 1, 9, 0, tzinfo=UTC)


def test_a_step_waits_for_a_request_in_flight_and_starts_once_it_ends():
    started = threading.Event()
    release = threading.Event()
    waited: list[float] = []

    def request() -> None:
        with screen_priority.answering():
            started.set()
            release.wait(10)

    t = threading.Thread(target=request)
    t.start()
    assert started.wait(5)
    assert screen_priority.in_flight() == 1
    step = threading.Thread(target=lambda: waited.append(screen_priority.wait_for_screens(30)))
    step.start()
    step.join(0.3)
    assert step.is_alive()  # the step has not started while the request is open
    release.set()
    step.join(5)
    t.join(5)
    assert not step.is_alive() and len(waited) == 1  # it started once the request ended, long before the cap
    assert waited[0] < 5
    assert screen_priority.in_flight() == 0


def test_the_cap_lets_a_step_start_while_a_request_stays_open():
    clock = {"t": 0.0}

    def monotonic() -> float:
        clock["t"] += 0.5  # each look at the clock is half a second later: no real waiting
        return clock["t"]

    with screen_priority.answering():
        waited = screen_priority.wait_for_screens(3, monotonic=monotonic)
        assert screen_priority.in_flight() == 1  # still open: the step goes ahead anyway
    assert 3 <= waited < 5


def test_no_request_no_wait_and_zero_turns_it_off():
    assert screen_priority.wait_for_screens(30) < 0.5
    with screen_priority.answering():
        assert screen_priority.wait_for_screens(0) == 0.0
        assert screen_priority.wait_for_screens(30, stopped=lambda: True) < 0.5


def test_the_worker_skips_nothing_when_a_request_stays_open(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={"THIMBLEBY__STEWARD__SCREEN_WAIT_SECONDS": "1"}, flags={})
    store = Store(ws.db_path, cfg=cfg)
    try:
        worker = Worker(ws, store, cfg, Events(), now=lambda: NOW)
        assert cfg.steward.screen_wait_seconds == 1
        steps = []
        real = screen_priority.wait_for_screens

        def spy(cap, stopped=lambda: False, **kw):
            steps.append(cap)
            return real(cap, stopped, **kw)

        import engine.worker as w

        w.screen_priority.wait_for_screens, old = spy, real
        try:
            with screen_priority.answering():
                assert worker.run_pending() == 0  # nothing queued: the pass ends after its wait, never stuck
                read = worker.run_due_watches()  # every due source is still read, after its wait
                worker.run_due_jobs()
        finally:
            w.screen_priority.wait_for_screens = old
        assert read >= 1 and len(steps) >= 1 + read and all(c == 1 for c in steps)
    finally:
        store.close()


class _Clock:
    """A clock the test moves by hand; each wait step of the code under test moves it a quarter second."""

    def __init__(self, t: float = 1000.0):
        self.t = t

    def __call__(self) -> float:
        self.t += 0.25
        return self.t


def test_a_step_waits_out_the_quiet_window_after_a_request_ended_and_then_starts():
    clock = _Clock()
    with screen_priority.answering(monotonic=clock):
        pass
    assert screen_priority.in_flight() == 0
    waited = screen_priority.wait_for_screens(30, monotonic=clock, quiet_seconds=2)
    assert 1.5 <= waited <= 2.5  # it waited for the window, not for the cap
    # the window has passed now: a second step starts at once
    again = screen_priority.wait_for_screens(30, monotonic=clock, quiet_seconds=2)
    assert again <= 0.5


def test_a_quiet_window_of_zero_waits_only_while_a_request_is_in_flight():
    clock = _Clock()
    with screen_priority.answering(monotonic=clock):
        pass
    assert screen_priority.wait_for_screens(30, monotonic=clock, quiet_seconds=0) <= 0.5


def test_the_cap_ends_a_wait_that_a_stream_of_requests_keeps_renewing():
    clock = _Clock()

    def renewing() -> float:
        with screen_priority.answering(monotonic=clock):  # a request ends at each look at the clock
            pass
        return clock()

    waited = screen_priority.wait_for_screens(3, monotonic=renewing, quiet_seconds=2)
    assert 3 <= waited < 6


def test_the_quiet_setting_has_a_default_and_a_range():
    import pytest
    from pydantic import ValidationError

    from engine.config.schema import StewardFile

    assert StewardFile().screen_quiet_seconds == 2
    assert StewardFile(screen_quiet_seconds=0).screen_quiet_seconds == 0
    for bad in (-1, 31):
        with pytest.raises(ValidationError):
            StewardFile(screen_quiet_seconds=bad)


class _StubStore:
    """A store that only counts its read scopes, for a route class under test."""

    def __init__(self) -> None:
        self.scopes = 0

    def read_scope(self):
        from contextlib import contextmanager

        @contextmanager
        def scope():
            self.scopes += 1
            yield

        return scope()


def _route_app():
    from fastapi import APIRouter, FastAPI
    from fastapi.testclient import TestClient

    from api.scoped import read_scoped

    store = _StubStore()
    seen: dict[str, int] = {}
    router = APIRouter(route_class=read_scoped(store))

    @router.post("/save")
    def save() -> dict:
        seen["post"] = screen_priority.in_flight()
        return {"ok": True}

    @router.delete("/gone")
    def gone() -> dict:
        seen["delete"] = screen_priority.in_flight()
        return {"ok": True}

    @router.get("/read")
    def read() -> dict:
        seen["get"] = screen_priority.in_flight()
        return {"ok": True}

    @router.post("/async-save")
    async def async_save() -> dict:
        seen["async"] = screen_priority.in_flight()
        return {"ok": True}

    app = FastAPI()
    app.include_router(router)
    return TestClient(app), store, seen


def test_a_save_counts_as_screen_activity_and_opens_no_read_scope():
    client, store, seen = _route_app()
    assert client.post("/save").status_code == 200
    assert client.delete("/gone").status_code == 200
    assert seen == {"post": 1, "delete": 1}  # a step asking for its turn would wait during either
    assert store.scopes == 0  # a write opens no read snapshot
    assert screen_priority.in_flight() == 0
    assert client.get("/read").status_code == 200
    assert seen["get"] == 1 and store.scopes == 1  # a read is as it was


def test_a_step_waits_out_the_quiet_window_after_a_save_and_then_starts():
    client, _, _ = _route_app()
    assert client.post("/save").status_code == 200
    end = screen_priority._last_end  # the save's end, on the real monotonic clock
    assert end is not None
    moved = {"t": end}

    def monotonic() -> float:
        moved["t"] += 0.5  # no real waiting: each look at the clock is half a second later
        return moved["t"]

    waited = screen_priority.wait_for_screens(30, monotonic=monotonic, quiet_seconds=2)
    assert 1.0 <= waited <= 3.0  # it waited for the window after the save, not for the cap


def test_an_async_save_is_left_as_it_was():
    client, store, seen = _route_app()
    assert client.post("/async-save").status_code == 200
    assert seen["async"] == 0 and store.scopes == 0


def _marked_app():
    """The route app plus a read that reports the worker-facing state while it runs, with a spy for the read limiter."""
    from fastapi import APIRouter, FastAPI
    from fastapi.testclient import TestClient

    import api.scoped as scoped
    from api.scoped import read_scoped

    store = _StubStore()
    seen: dict[str, int] = {}
    turns: list[str] = []
    router = APIRouter(route_class=read_scoped(store))

    @router.get("/read")
    def read() -> dict:
        seen["in_flight"] = screen_priority.in_flight()
        return {"ok": True}

    class _Spy:
        def read(self, kind, first_screen=False):
            from contextlib import asynccontextmanager

            @asynccontextmanager
            async def turn():
                turns.append(kind)
                yield

            return turn()

    app = FastAPI()
    app.include_router(router)
    return TestClient(app), seen, turns, scoped, _Spy()


def test_a_read_the_page_marked_as_background_is_not_screen_activity(monkeypatch):
    client, seen, _, scoped, spy = _marked_app()
    monkeypatch.setattr(scoped, "limiter", spy)
    monkeypatch.setattr(screen_priority, "_last_end", None)
    assert client.get("/read", headers={"X-Thimbleby-Read": "background"}).status_code == 200
    assert seen["in_flight"] == 0  # no step was told to wait during it
    assert screen_priority._last_end is None  # and it opened no quiet window after it


def test_an_unmarked_read_and_any_other_mark_still_count(monkeypatch):
    client, seen, _, scoped, spy = _marked_app()
    monkeypatch.setattr(scoped, "limiter", spy)
    for headers in ({}, {"X-Thimbleby-Read": "Background"}, {"X-Thimbleby-Read": "screen"}, {"X-Thimbleby-Read": ""}):
        monkeypatch.setattr(screen_priority, "_last_end", None)
        seen.clear()
        assert client.get("/read", headers=headers).status_code == 200
        assert seen["in_flight"] == 1, headers
        assert screen_priority._last_end is not None, headers  # the quiet window opened


def test_a_save_counts_even_when_it_carries_the_mark():
    client, _, seen = _route_app()
    assert client.post("/save", headers={"X-Thimbleby-Read": "background"}).status_code == 200
    assert seen["post"] == 1


def test_a_marked_read_still_takes_its_read_limiter_turn(monkeypatch):
    client, _, turns, scoped, spy = _marked_app()
    monkeypatch.setattr(scoped, "limiter", spy)
    assert client.get("/read", headers={"X-Thimbleby-Read": "background"}).status_code == 200
    assert client.get("/read").status_code == 200
    assert len(turns) == 2  # both took a turn, marked or not


def test_each_scheduled_check_waits_for_a_screen_being_answered(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={"THIMBLEBY__STEWARD__SCREEN_WAIT_SECONDS": "1"}, flags={})
    store = Store(ws.db_path, cfg=cfg)
    try:
        worker = Worker(ws, store, cfg, Events(), now=lambda: NOW)
        seen: list[str] = []
        checks = ("read_costs_if_due", "look_at_the_person_if_due", "read_areas_if_due", "notify_if_due")
        for name in checks:
            real_check = getattr(worker, name)
            setattr(worker, name, lambda real_check=real_check, name=name: seen.append(name) or real_check())
        import engine.worker as w

        real = screen_priority.wait_for_screens

        def spy(cap, stopped=lambda: False, **kw):
            seen.append("wait")  # the wait itself is tested above; here only where it is called
            return 0.0

        w.screen_priority.wait_for_screens, old = spy, real
        try:
            worker._jobs_pass()  # every check still runs, each after its wait
            worker.act_run.stop()  # its thread reads the store, which is closed below
            worker.act_run.wait(10)
        finally:
            w.screen_priority.wait_for_screens = old
        assert [n for n in seen if n != "wait"] == list(checks)
        assert all(seen[seen.index(name) - 1] == "wait" for name in checks)
    finally:
        store.close()
