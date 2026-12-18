"""The store's connections end with their threads (Batch 1A): the server's worker threads come and go, and a connection
left by every retired thread kept the database and its WAL file open for the life of the app (build 79: 314 of each)."""

from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest

from engine.storage import Store, WriteContext
from engine.workspace import init_workspace

_CTX = WriteContext("engine", "trusted", "test")


@pytest.fixture
def store(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=None, git=False)
    found = Store(ws.db_path)
    yield found
    found.close()


def database_files(path: Path) -> int | None:
    """How many of this process's open files are the workspace's database or its WAL file; None without /proc."""
    folder = Path("/proc/self/fd")
    if not folder.is_dir():
        return None
    names = {str(path), f"{path}-wal"}
    count = 0
    for fd in os.listdir(folder):
        try:
            if os.readlink(folder / fd) in names:
                count += 1
        except OSError:
            continue
    return count


def in_threads(n: int, work) -> list[BaseException]:
    """Run `work(i)` in `n` short-lived threads at once, wait for all of them, and return what any of them raised."""
    failures: list[BaseException] = []

    def run(i: int) -> None:
        try:
            work(i)
        except BaseException as err:  # noqa: BLE001 - every failure is reported by the test
            failures.append(err)

    threads = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return failures


def test_connections_of_ended_threads_are_closed_and_the_open_files_stay_bounded_across_rounds(store):
    """Twenty rounds of eight threads, half writing and half reading at the same time, each round's threads ending
    before the next: every write is kept, nothing fails, and the open connections and database files never grow past
    one round's worth (they grew by every thread before)."""

    def work(i: int) -> None:
        if i % 2:
            with store.transaction() as tx:
                tx.create("note", {"text": f"note {i}"}, _CTX)
        else:
            assert store.read().list("note") is not None

    counts = []
    for _ in range(20):
        assert in_threads(8, work) == []
        store.read()  # the main thread's own connection, already open
        counts.append(len(store._all))
    assert len(store.read().list("note")) == 20 * 4
    # A round's threads have ended by the next round; the main thread's connection stays.
    assert max(counts) <= 1 + 8
    files = database_files(store.path)
    if files is not None:
        assert files <= 2 * (1 + 8)


def test_a_living_threads_connection_is_never_closed_while_others_come_and_go(store):
    """A thread holding a snapshot open keeps reading through it while many short-lived threads open and end theirs."""
    ready, finish = threading.Event(), threading.Event()
    seen: list[int] = []
    problems: list[BaseException] = []

    def holder() -> None:
        try:
            with store.snapshot() as view:
                ready.set()
                finish.wait(timeout=30)
                seen.append(len(view.list("note")))
        except BaseException as err:  # noqa: BLE001
            problems.append(err)

    long = threading.Thread(target=holder)
    long.start()
    assert ready.wait(timeout=30)
    for _ in range(5):
        assert in_threads(4, lambda i: store.read().list("note")) == []
    finish.set()
    long.join()
    assert problems == [] and seen == [0]


def test_closing_the_store_closes_every_connection_and_a_reopened_store_reads_what_was_written(store):
    path = store.path
    assert in_threads(4, lambda i: store.read().list("note")) == []
    with store.transaction() as tx:
        tx.create("note", {"text": "kept"}, _CTX)
    store.close()
    assert store._all == [] and store._owned == []
    if (files := database_files(path)) is not None:
        assert files == 0
    again = Store(path)
    try:
        assert [n.data["text"] for n in again.read().list("note")] == ["kept"]
    finally:
        again.close()
