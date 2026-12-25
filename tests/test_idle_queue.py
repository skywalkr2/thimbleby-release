"""Today's queue on an idle app (S-1174): the cycle collector is kept out of a read and run after it, what start-up
allocated is frozen, and the reads the queue made once for each source or once for each caller are made once for the
whole read."""

from __future__ import annotations

import gc
import threading
import time
import weakref
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from api.scoped import read_scoped
from engine import gc_policy, watch
from engine.storage import Store, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B
from tests.platforms import set_home

_PM = WriteContext(actor="pm", trust="trusted", op="test")


@pytest.fixture(autouse=True)
def collector_as_found():
    """Each test starts as if a collection had just run, and leaves the collector as it found it and the pause with
    nothing in flight."""
    was = gc.isenabled()
    gc_policy._pause.last_collected = time.monotonic()
    yield
    assert gc_policy._pause.active == 0
    gc.enable() if was else gc.disable()
    gc_policy._pause.owed = False
    gc_policy._pause.suspended = False


class Node:
    """A cycle the reference count alone never frees."""

    def __init__(self) -> None:
        self.me = self


# ---- the collector around a read ----------------------------------------------------------------------------------


def test_the_collector_is_paused_in_a_read_and_the_garbage_is_collected_after_it_with_the_collector_back_on():
    gc.enable()
    gone = []
    with gc_policy.reading():
        assert not gc.isenabled()
        node = Node()
        gone.append(weakref.ref(node))
        del node
        assert gone[0]() is not None  # not collected in the read
    assert not gc.isenabled()  # not turned back on inside the answer, so it cannot start a collection there
    gc_policy._pause.collect_if_idle()
    assert gone[0]() is None and gc.isenabled()


def test_reads_that_overlap_share_one_pause_and_it_ends_with_the_last():
    gc.enable()
    with gc_policy.reading():
        with gc_policy.reading():
            assert not gc.isenabled()
        gc_policy._pause.collect_if_idle()  # one is still reading: nothing is collected, nothing is turned on
        assert not gc.isenabled()
    gc_policy._pause.collect_if_idle()
    assert gc.isenabled()


def test_a_collector_someone_else_turned_off_is_left_off():
    gc.disable()
    with gc_policy.reading():
        pass
    gc_policy._pause.collect_if_idle()
    assert not gc.isenabled()


def test_reads_that_overlap_for_too_long_let_the_collector_run():
    gc.enable()
    with gc_policy.reading():
        assert not gc.isenabled()
        gc_policy._pause.paused_at -= gc_policy.MAX_PAUSE_SECONDS + 1  # the pause has run too long
        with gc_policy.reading():
            assert gc.isenabled()
    gc_policy._pause.collect_if_idle()
    assert gc.isenabled()


def test_reads_that_follow_each_other_with_no_gap_cannot_hold_the_collector_off_for_ever():
    # Reads with no gap between them: the pause has held the collector off, with no collection, for too long.
    gc.disable()
    gc_policy._pause.owed = True
    gc_policy._pause.disabled_since = time.monotonic() - gc_policy.MAX_PAUSE_SECONDS - 1
    with gc_policy.reading():
        assert gc.isenabled()  # this read runs with the collector on
    with gc_policy.reading():
        assert not gc.isenabled()  # and the next is paused again
    gc_policy._pause.collect_if_idle()
    assert gc.isenabled()


def test_the_reads_after_a_quiet_spell_are_paused_however_long_the_spell():
    """Opening a screen after a few quiet seconds: the collector ran in the quiet, so the opening's reads, overlapping,
    are all paused, and one collection follows them."""
    gc.enable()
    gc_policy._pause.last_collected -= 60  # the last collection was in the quiet, long ago
    with gc_policy.reading():
        assert not gc.isenabled()
        with gc_policy.reading():  # another read of the same opening
            assert not gc.isenabled()
    gc_policy._pause.collect_if_idle()
    assert gc.isenabled()


def test_memory_levels_off_over_many_reads():
    """Each read makes cyclic garbage; with a collection after each, the number of objects the collector tracks is the
    same after two hundred reads as after the first."""
    gc.enable()

    def one_read() -> int:
        with gc_policy.reading():
            nodes = [Node() for _ in range(2_000)]
            del nodes
        gc_policy._pause.collect_if_idle()
        return len(gc.get_objects())

    # What the tests before this one left alive is set aside: each collection would scan all of it again.
    gc.collect()
    gc.freeze()
    try:
        one_read()
        after_first = one_read()
        for _ in range(200):
            last = one_read()
    finally:
        gc.unfreeze()
    assert last <= after_first + 200


def test_the_collection_after_a_read_runs_on_its_own_thread_not_the_reads():
    gc.enable()
    with gc_policy.reading():
        pass
    thread = gc_policy._pause.thread
    assert thread is not None and thread.daemon and thread is not threading.current_thread()


def test_settle_freezes_what_is_alive_and_a_second_start_lets_the_first_go():
    try:
        gc_policy.settle()
        first = gc.get_freeze_count()
        assert first > 0
        gc_policy.settle()
        assert gc.get_freeze_count() >= first - 1000  # the same app again, not an ever longer list
    finally:
        gc.unfreeze()


def test_the_real_starts_settle_and_a_test_app_does_not(tmp_path, monkeypatch):
    from engine import desktop
    from tests.test_desktop import Shell, env_for

    seen: list[str] = []
    monkeypatch.setattr(gc_policy, "settle", lambda: seen.append("settled"))
    set_home(monkeypatch, str(tmp_path / "home"))
    root = tmp_path / "share" / "thimbleby" / desktop.WORKSPACE_FOLDER

    def launch(factory, port, folder, **options):
        assert seen == []  # nothing settled before the app is built
        with TestClient(factory()):
            pass
        options["quit_requested"].set()

    desktop.start(root, Shell(), launch=launch, environ=env_for(tmp_path))
    assert seen == ["settled"]


@contextmanager
def _routes(reads: list[bool]):
    store = SimpleNamespace(read_scope=lambda: _no_scope())
    router = APIRouter(route_class=read_scoped(store))

    @router.get("/sync")
    def sync() -> dict[str, bool]:
        reads.append(gc.isenabled())
        return {"ok": True}

    @router.post("/write")
    def write() -> dict[str, bool]:
        reads.append(gc.isenabled())
        return {"ok": True}

    @router.get("/async")
    async def not_threaded() -> dict[str, bool]:
        reads.append(gc.isenabled())
        return {"ok": True}

    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        yield client


@contextmanager
def _no_scope():
    yield


def test_a_get_route_answers_with_the_collector_paused_and_a_write_or_an_async_route_does_not():
    gc.enable()
    reads: list[bool] = []
    with _routes(reads) as client:
        assert client.get("/sync").status_code == 200
        gc_policy._pause.collect_if_idle()
        assert reads == [False]
        assert gc.isenabled()
        assert client.post("/write").status_code == 200
        assert client.get("/async").status_code == 200
    assert reads == [False, True, True]


# ---- the reads the queue made for each source or each caller ---------------------------------------------------------


@pytest.fixture
def store(tmp_path: Path) -> Store:
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    opened = Store(ws.db_path)
    yield opened
    opened.close()


def _statements(store: Store, call) -> list[str]:
    seen: list[str] = []
    store._conn.set_trace_callback(seen.append)
    try:
        call()
    finally:
        store._conn.set_trace_callback(None)
    return [s for s in seen if s.lstrip().upper().startswith(("SELECT", "WITH"))]


def test_the_held_removals_of_every_source_are_read_with_the_same_few_statements_however_many_sources(store):
    held = {"keys": ["a", "b"], "known": 3, "since": "2030-03-04T10:00:00+00:00", "answered": "wait"}
    with store.transaction() as tx:
        for n in range(60):
            source = f"s{n}"
            tx.create("watch_run", {"source": source, "started_at": "2030-03-04T09:00:00+00:00", "outcome": "ok"}, _PM)
            if n == 7:  # the held read, then a later failure that read nothing
                tx.create(
                    "watch_run",
                    {
                        "source": source,
                        "started_at": "2030-03-04T10:00:00+00:00",
                        "outcome": "ok",
                        "removal_hold": held,
                    },
                    _PM,
                )
                tx.create(
                    "watch_run", {"source": source, "started_at": "2030-03-04T11:00:00+00:00", "outcome": "failed"}, _PM
                )

    def holds(count: int) -> tuple[list, list[str]]:
        sources = [SimpleNamespace(id=f"s{n}", enabled=True) for n in range(count)]
        found = []
        with store.read_scope():
            view = store.read()
            statements = _statements(store, lambda: found.extend(watch.removal_hold(view, s) for s in sources))
        return found, statements

    few, few_statements = holds(5)
    many, many_statements = holds(60)
    assert few == [None] * 5
    assert [h for h in many if h is not None] == [
        watch.RemovalHold(2, 3, "2030-03-04T10:00:00+00:00", True, many[7].run)
    ]
    assert many[7] is not None and many.index(many[7]) == 7
    assert len(many_statements) <= len(few_statements) + 2 and len(many_statements) < 10


def test_the_same_narrow_read_asked_twice_in_one_read_is_answered_once_with_a_list_for_each_caller(store):
    with store.transaction() as tx:
        for n in range(6):
            tx.create(
                "action",
                {"text": f"Task {n}", "owners": [{"person": "PER-1"}], "status": "open" if n % 2 else "held"},
                _PM,
            )
    with store.read_scope():
        view = store.read()
        first = view.shared_valued("action", "status", ("open", "held"))
        having = view.shared_having("action", ("status",))
        statements = _statements(
            store,
            lambda: (
                view.shared_valued("action", "status", ("open", "held")),
                view.shared_having("action", ("status",)),
            ),
        )
        second = view.shared_valued("action", "status", ("open", "held"))
        assert statements == []
        assert first is not second and first == second and all(a is b for a, b in zip(first, second, strict=True))
        second.clear()  # one caller's list is its own
        assert len(view.shared_valued("action", "status", ("open", "held"))) == len(first)
        assert view.shared_having("action", ("status",)) == having
        # A different question is a different answer.
        assert len(view.shared_valued("action", "status", ("held",))) < len(first)
    # A write ends the scope's memo: the next read sees it.
    with store.read_scope():
        before = len(store.read().shared_valued("action", "status", ("open",)))
        with store.transaction() as tx:
            tx.create("action", {"text": "Another", "owners": [{"person": "PER-1"}], "status": "open"}, _PM)
        assert len(store.read().shared_valued("action", "status", ("open",))) == before + 1


def test_the_runs_of_every_failing_source_are_read_with_the_same_few_statements_however_many_sources(tmp_path):
    """A computer that is offline: every source's latest read failed. Whether each source has been failing too long is
    worked out from runs read once for all of them, and gives what reading each source's own runs gives."""
    from datetime import UTC, datetime

    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    opened = Store(ws.db_path)
    try:
        with opened.transaction() as tx:
            for n in range(60):
                for hour, outcome in ((9, "ok"), (10, "failed"), (11, "failed")):
                    tx.create(
                        "watch_run",
                        {"source": f"s{n}", "started_at": f"2030-03-04T{hour:02d}:00:00+00:00", "outcome": outcome},
                        _PM,
                    )
        now = datetime(2030, 3, 6, 9, 0, tzinfo=UTC)

        def unread(count: int, batched: bool) -> tuple[list, list[str]]:
            sources = [SimpleNamespace(id=f"s{n}", enabled=True, every_minutes=15) for n in range(count)]
            found: list = []
            with opened.read_scope():
                view = opened.read()

                def each() -> None:
                    runs_of = watch.failing_runs(view) if batched else None
                    found.extend(watch.unread(opened, cfg, s, now, runs_of=runs_of) for s in sources)

                statements = _statements(opened, each)
            return found, statements

        few, few_statements = unread(5, batched=True)
        many, many_statements = unread(60, batched=True)
        one_by_one, _ = unread(60, batched=False)
        assert many == one_by_one and all(u is not None for u in many)
        assert len(many_statements) <= len(few_statements) + 2 and len(many_statements) < 10
    finally:
        opened.close()
