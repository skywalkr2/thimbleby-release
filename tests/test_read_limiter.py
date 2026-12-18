"""One heavy read at a time, a light read never held, a first-screen read first in line (S-1180, S-1217)."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.routing import APIRoute, _IncludedRouter

from api.first_screen import FIRST_SCREEN_PATHS
from engine.read_limiter import HEAVY_SECONDS, ReadLimiter


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _run(coro):
    return asyncio.run(coro)


async def _measured(limiter: ReadLimiter, clock: Clock, kind: str, seconds: float) -> None:
    async with limiter.read(kind):
        clock.now += seconds


def test_a_kind_not_measured_yet_is_heavy_and_a_quick_one_stops_being_heavy():
    clock = Clock()
    limiter = ReadLimiter(clock)
    assert limiter.heavy("a")
    _run(_measured(limiter, clock, "a", HEAVY_SECONDS / 10))
    assert not limiter.heavy("a")
    _run(_measured(limiter, clock, "b", HEAVY_SECONDS * 3))
    assert limiter.heavy("b")
    # A slow answer after quick ones counts in the average, not at once.
    for _ in range(5):
        _run(_measured(limiter, clock, "a", HEAVY_SECONDS / 10))
    _run(_measured(limiter, clock, "a", HEAVY_SECONDS * 2))
    assert limiter.average("a") is not None and limiter.average("a") < HEAVY_SECONDS * 2


def test_heavy_reads_run_one_at_a_time_in_the_order_they_came():
    async def go() -> tuple[list[str], int]:
        limiter = ReadLimiter()
        running = 0
        most = 0
        order: list[str] = []

        async def one(name: str) -> None:
            nonlocal running, most
            async with limiter.read("heavy"):
                running += 1
                most = max(most, running)
                order.append(name)
                await asyncio.sleep(0.01)
                running -= 1

        await asyncio.gather(*(one(str(i)) for i in range(6)))
        return order, most

    order, most = _run(go())
    assert most == 1
    assert order == [str(i) for i in range(6)]


def test_a_light_read_is_never_held_and_a_first_screen_read_goes_ahead_of_the_heavy_reads_in_line():
    async def go() -> list[str]:
        limiter = ReadLimiter()
        # The light kind is measured quick, the heavy kind is not measured.
        async with limiter.read("light"):
            pass
        assert not limiter.heavy("light")
        done: list[str] = []
        release = asyncio.Event()

        async def heavy() -> None:
            async with limiter.read("heavy"):
                await release.wait()
                done.append("heavy")

        async def other_heavy() -> None:
            async with limiter.read("also-heavy"):
                done.append("also-heavy")

        async def light() -> None:
            async with limiter.read("light"):
                done.append("light")

        async def first() -> None:
            async with limiter.read("first-heavy", first_screen=True):
                done.append("first")

        a = asyncio.create_task(heavy())
        await asyncio.sleep(0)
        b = asyncio.create_task(other_heavy())
        await asyncio.sleep(0)
        assert limiter.waiting() == 1  # the second heavy read is in line
        c = asyncio.create_task(first())
        await asyncio.sleep(0)
        assert limiter.waiting() == 2  # the first-screen read waits for the slot too, never beside the running one
        await light()
        assert done == ["light"]  # the light read did not wait
        release.set()
        await asyncio.gather(a, b, c)
        return done

    # The first-screen read came after the other heavy read, and went before it.
    assert _run(go()) == ["light", "heavy", "first", "also-heavy"]


def test_a_read_called_off_while_waiting_leaves_the_line_and_one_called_off_while_running_frees_the_slot():
    async def go() -> None:
        limiter = ReadLimiter()
        release = asyncio.Event()

        async def hold() -> None:
            async with limiter.read("heavy"):
                await release.wait()

        async def wait_in_line() -> None:
            async with limiter.read("heavy"):
                pass

        first = asyncio.create_task(hold())
        await asyncio.sleep(0)
        second = asyncio.create_task(wait_in_line())
        third = asyncio.create_task(wait_in_line())
        await asyncio.sleep(0)
        assert limiter.waiting() == 2
        second.cancel()
        with pytest.raises(asyncio.CancelledError):
            await second
        assert limiter.waiting() == 1
        first.cancel()  # the running read is called off: the next in line takes the slot
        with pytest.raises(asyncio.CancelledError):
            await first
        await asyncio.wait_for(third, 2)
        # The slot is free again for a new read.
        await asyncio.wait_for(wait_in_line(), 2)

    _run(go())


def test_a_read_that_fails_frees_the_slot():
    async def go() -> None:
        limiter = ReadLimiter()

        async def fails() -> None:
            async with limiter.read("heavy"):
                raise ValueError("no")

        with pytest.raises(ValueError):
            await fails()
        async with limiter.read("heavy"):
            pass

    _run(go())


def _get_paths(routes):
    for route in routes:
        if isinstance(route, APIRoute):
            if "GET" in route.methods:
                yield route.path_format
        elif isinstance(route, _IncludedRouter):
            yield from _get_paths(route.original_router.routes)


def test_every_first_screen_path_is_a_get_route_of_the_app(tmp_path):
    from api.app import create_app
    from engine.workspace import Workspace, init_workspace

    root = tmp_path / "ws"
    init_workspace(root)
    ws = Workspace(root)
    cfg = ws.config(env={}, flags={"server.base_path": "/"})
    app = create_app(ws, cfg, "t", ui_dist=root / "no-ui")
    try:
        found = set(_get_paths(app.routes))
        assert found >= FIRST_SCREEN_PATHS, sorted(FIRST_SCREEN_PATHS - found)
    finally:
        app.state.store.close()


def test_the_routes_use_it_and_heavy_reads_never_overlap_first_screen_reads_included(tmp_path, monkeypatch):
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor

    from fastapi.testclient import TestClient

    import api.scoped as scoped
    from api.app import create_app
    from engine.storage import Store
    from engine.workspace import Workspace, init_workspace

    root = tmp_path / "ws"
    init_workspace(root)
    ws = Workspace(root)
    cfg = ws.config(env={}, flags={"server.base_path": "/"})
    app = create_app(ws, cfg, "t", ui_dist=root / "no-ui")
    app.state.sessions.pin("t")
    monkeypatch.setattr(scoped, "limiter", ReadLimiter())
    real = Store.read_scope
    inside = {"now": 0, "most": 0}
    lock = threading.Lock()
    depth = threading.local()

    def slow_scope(self):
        outer = real(self)

        class Scope:
            def __enter__(inner):
                depth.n = getattr(depth, "n", 0) + 1
                if depth.n == 1:  # a scope opened inside another on the same thread is the same read
                    with lock:
                        inside["now"] += 1
                        inside["most"] = max(inside["most"], inside["now"])
                    time.sleep(HEAVY_SECONDS * 1.5)  # slow enough to stay heavy
                return outer.__enter__()

            def __exit__(inner, *exc):
                try:
                    return outer.__exit__(*exc)
                finally:
                    depth.n -= 1
                    if depth.n == 0:
                        with lock:
                            inside["now"] -= 1

        return Scope()

    monkeypatch.setattr(Store, "read_scope", slow_scope)
    try:
        with TestClient(
            app, base_url=f"http://127.0.0.1:{cfg.server.port}", headers={"Authorization": "Bearer t"}
        ) as c:

            def together(path: str) -> int:
                inside.update(now=0, most=0)
                with ThreadPoolExecutor(max_workers=4) as pool:
                    assert all(r.status_code == 200 for r in pool.map(lambda _: c.get(path), range(4)))
                return inside["most"]

            assert together("/api/projects") == 1
            assert together("/api/status") == 1  # a heavy first-screen read takes the slot too: they never crowd
    finally:
        app.state.store.close()
