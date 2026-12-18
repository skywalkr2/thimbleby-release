"""Every press that starts or approves work answers at once while a long reading of a source is under way (S-0677):
nothing waits on the reading's lock, and nothing runs the reading's own work inside the request. "At once" is proven by
order: each press answers while the reading still holds its lock, which a press that waited behind it never could, and
a press still waiting after a few seconds is reported as waiting. The work each handler does on its own thread, measured
inside the request as that thread's processor time, stays under a second, so no press does the reading's work itself;
neither a busy machine's other programs nor the work a press hands to the worker count."""

from __future__ import annotations

import threading
import time

import pytest

from engine import watch
from tests.test_handled import app, get, row  # noqa: F401  (the fixture)

ANSWER_WITHIN = 1.0
#: A guard against a hang, never a pass condition: every wait below ends the moment the event it is for happens, and
#: only a press or thread that never gets there is reported once this long has passed.
HANG_GUARD = 60.0


#: The threads the presses ran on, so the fixture's end can wait for each before the workspace goes away.
PRESSES: list[threading.Thread] = []


def press(client, path, body=None):
    """Make the press on a thread of its own, so a press that waits behind the reading is reported, not hung on."""
    out: dict = {}

    def run():
        began = time.monotonic()
        out["response"] = client.post(path, json=body) if body is not None else client.post(path)
        out["seconds"] = time.monotonic() - began
        # The reading's lock is still held (the flag is cleared just before the lock is let go), so the answer came
        # without waiting for it, and the lock was not let go by the guard running out.
        out["during_reading"] = client.reading_holds.is_set() and not client.release_reading.is_set()

    thread = threading.Thread(target=run, daemon=True)
    PRESSES.append(thread)
    thread.start()
    thread.join(HANG_GUARD)
    return out


@pytest.fixture
def reading(app):  # noqa: F811
    """A long reading of the source: its read lock is held by another thread until the test ends."""
    ws, cfg, store, client, base = app
    held, release = threading.Event(), threading.Event()
    #: Set while the lock is really held, cleared just before it is let go; `ran_out` records that the hang guard, not
    #: the test, ended the hold.
    holds, ran_out = threading.Event(), threading.Event()

    def long_read():
        with watch._read_lock(ws, "m"):
            held.set()
            holds.set()
            if not release.wait(HANG_GUARD):
                ran_out.set()
            holds.clear()

    thread = threading.Thread(target=long_read, daemon=True)
    thread.start()
    assert held.wait(HANG_GUARD)
    # The worker's jobs loop is running, as it is for a person (the app is built without starting the worker).
    worker = client.app.state.worker
    loop = threading.Thread(target=release.wait, args=(HANG_GUARD,), daemon=True)
    loop.start()
    worker._jobs = loop
    client.release_reading = release
    client.reading_holds = holds
    yield app
    release.set()
    # Nothing outlives the test: the reading, the presses and the threads the worker took apart end before the
    # workspace is removed (a thread still using the store when its folder goes is what could end a worker's process).
    thread.join(HANG_GUARD)
    loop.join(HANG_GUARD)
    for t in list(PRESSES) + list(worker._asks_apart):
        t.join(HANG_GUARD)
    running = [t for t in [thread, loop, *PRESSES, *worker._asks_apart] if t.is_alive()]
    PRESSES.clear()
    worker._jobs = None
    # Fail, before the store is closed under them, if the hang guard ended the hold or a thread is still going.
    assert not ran_out.is_set(), "the reading's lock was let go by the hang guard while a press was under test"
    assert not running, f"{len(running)} thread(s) of the reading, a press or the worker had not ended"


#: The processor time each handler's own thread spent on its request, newest last (see `handler_work`).
WORK: list[float] = []


@pytest.fixture(autouse=True)
def handler_work(monkeypatch):
    """Time the work each route's handler does on its own thread: the processor time of the thread that runs it, which
    neither other programs on a busy computer nor the work the press hands to the worker's own threads lengthen. A
    garbage collection that happens to run in that thread is left out: in a test process that has run thousands of tests
    it sweeps everything they left, which is not the handler's work."""
    import gc

    import fastapi.routing

    real = fastapi.routing.run_in_threadpool
    swept = threading.local()

    def sweep(phase: str, info: dict) -> None:
        if phase == "start":
            swept.began = time.thread_time()
        elif getattr(swept, "began", None) is not None:
            swept.total = getattr(swept, "total", 0.0) + time.thread_time() - swept.began
            swept.began = None

    def timed(fn, /, *args, **kwargs):
        swept.total = 0.0
        began = time.thread_time()
        try:
            return fn(*args, **kwargs)
        finally:
            WORK.append(time.thread_time() - began - swept.total)

    async def run(fn, /, *args, **kwargs):
        return await real(timed, fn, *args, **kwargs)

    WORK.clear()
    monkeypatch.setattr(fastapi.routing, "run_in_threadpool", run)
    gc.callbacks.append(sweep)
    yield
    gc.callbacks.remove(sweep)


def answered(out):
    assert "seconds" in out, "the press was still waiting behind the reading"
    assert out["during_reading"], "the press answered only once the reading had ended"
    assert out["response"].headers.get("server-timing", "").startswith("app;dur="), "the handler's time is sent back"
    assert WORK and max(WORK) < ANSWER_WITHIN, (
        f"the press did slow work inside the request ({max(WORK, default=0):.2f}s)"
    )
    WORK.clear()
    return out["response"]


def test_read_now_and_check_now_answer_at_once_during_a_reading(reading):
    ws, cfg, store, client, base = reading
    assert answered(press(client, f"{base}/watch/m/read")).status_code == 200
    assert answered(press(client, f"{base}/today/arrived/check")).status_code == 200


def test_hand_in_recent_answers_at_once_during_a_reading(reading):
    ws, cfg, store, client, base = reading
    assert answered(press(client, f"{base}/watch/m/recent")).status_code == 200


def test_treat_as_work_on_mail_read_with_nothing_to_do_answers_at_once_during_a_reading(reading):
    ws, cfg, store, client, base = reading
    item = row(get(client, base, tab="read"), "Lunch is moved")
    out = press(client, f"{base}/handled/{item['id']}/work", {"read_version": item["version"]})
    assert answered(out).status_code == 200


def test_treat_as_work_on_set_aside_mail_answers_at_once_during_a_reading(reading):
    ws, cfg, store, client, base = reading
    item = row(get(client, base, tab="set_aside"), "Sale sale-a")
    out = press(client, f"{base}/handled/{item['id']}/work", {"read_version": item["version"]})
    assert answered(out).status_code == 200


GOS = [
    ("/watch/m/intake/go", None),
    ("/runs/first-go", None),
    ("/setup/first-promises/go", None),
    ("/knowledge/catch-up/go", None),
    ("/watch/m/full-read", {"days": 30}),
    ("/watch/m/look-back", {"days": 30}),
    ("/watch/m/older-read/continue", None),
    ("/week-ahead/read", None),
]


@pytest.mark.parametrize(("path", "body"), GOS)
def test_each_start_or_go_answers_during_a_reading_with_under_a_second_of_its_own_work(reading, path, body):
    """What it proves: the press answers while the reading still holds its lock (never waiting behind it), and its
    handler does under a second of processor work on its own thread (never the reading's work). It doesn't prove the
    answer is fast in time: a press that waited on another lock, or slept, would pass (the #66 re-check, M-13). The
    answer may be that there is nothing to start; it is never a failure of the server."""
    ws, cfg, store, client, base = reading
    response = answered(press(client, f"{base}{path}", body))
    assert response.status_code < 500, response.text


def test_a_go_on_a_held_request_answers_within_a_second_during_a_reading(reading):
    ws, cfg, store, client, base = reading
    with store.transaction() as tx:
        made = tx.create(
            "request",
            {
                "task": "ask",
                "state": "needs_you",
                "approval": "required",
                "waiting": "w",
                "origin": "pm",
                "created_at": store.clock(),
            },
            watch._WATCHER,
        )
    version = store.read().get("request", made.id).version
    response = answered(press(client, f"{base}/requests/{made.id}/go", {"read_version": version}))
    assert response.status_code in (200, 409), response.text
    assert answered(press(client, f"{base}/requests/{made.id}/retry")).status_code in (200, 409)


def test_the_recent_past_is_handed_in_once_the_reading_ends(reading, monkeypatch):
    """The press only recorded the word: the worker's thread waited for the reading and then did the hand-in."""
    ws, cfg, store, client, base = reading
    worker = client.app.state.worker
    handed: list[bool] = []
    done = threading.Event()
    real = watch.hand_in_recent

    def hand_in(*args, **kwargs):
        result = real(*args, **kwargs)
        handed.append(client.release_reading.is_set())  # when the hand-in finished: after the reading, or during it
        done.set()
        return result

    monkeypatch.setattr(watch, "hand_in_recent", hand_in)
    answered(press(client, f"{base}/watch/m/recent"))
    (asked,) = [t for t in worker._asks_apart if t.is_alive()]
    assert handed == [], "nothing was handed in while the reading held the source"
    client.release_reading.set()
    assert done.wait(HANG_GUARD), "the hand-in never ran after the reading ended"
    asked.join(HANG_GUARD)
    assert not asked.is_alive()
    assert handed == [True], "the recent past was handed in once, after the reading ended"


def test_check_the_synced_folder_now_answers_at_once_while_a_write_of_it_runs(reading, tmp_path):
    """The folder's pass waits for the pass that is writing; the press doesn't (nothing else is held but its lock)."""
    ws, cfg, store, client, base = reading
    worker = client.app.state.worker
    cfg.storage.sync.folder = str(tmp_path / "synced")
    asked = threading.Event()
    real = worker.sync_if_changed
    worker.sync_if_changed = lambda: (asked.set(), real())[1]
    with worker._sync_lock:
        assert answered(press(client, f"{base}/sync/check")).status_code == 200
        assert asked.wait(HANG_GUARD), "the pass was asked for"
