# ruff: noqa: F811
"""A helper that fails is seen, an add-on's state is the app's, and the screens' turn comes where the work competes
(S-1177, batch 4b; design 6.7). Names and ids come from the fixtures."""

from __future__ import annotations

import logging
import threading
import time
from datetime import date

import pytest
import yaml

import engine.dispatcher as dispatcher
from engine import helper_health
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.config import load_config
from engine.packet import PacketRefused
from engine.packet_helpers import STOP_AFTER_FAILURES, HelperFailed, PacketPool
from engine.storage import Store
from engine.workspace import init_workspace
from tests import test_plugin_tasks as tasks
from tests.conftest import DEMO_B
from tests.test_silent_stops import ANSWER, Scripted, data, env, hand, worker_of  # noqa: F401

#: This module is about the helper processes, so the suite's default of no helpers does not apply to it.
WITH_HELPERS = True

JOBS = "tests.packet_helper_jobs"
TODAY = date(2026, 10, 14)
FAILING = tasks.FIXTURE.replace(
    "def packet(target, view, settings, note):\n",
    "def packet(target, view, settings, note):\n"
    '    if "BOOM" in target.data["text"]:\n        raise RuntimeError("it broke")\n',
)
assert FAILING != tasks.FIXTURE


def never() -> None:
    raise AssertionError("this should have run in a helper")


@pytest.fixture
def pools():
    made = []

    def make(root, size=1, timeout=60):
        pool = PacketPool(root, size, timeout)
        made.append(pool)
        return pool

    yield make
    for pool in made:
        pool.close()


@pytest.fixture
def pack(tmp_path):
    """A workspace with the fixture add-on `p05`, whose packet function fails on a chapter that holds a marker."""
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    plugin = ws.root / "plugins" / "p05"
    (plugin / "prompts").mkdir(parents=True)
    (plugin / "guidance").mkdir()
    (plugin / "prompts" / "review.md").write_text("You review one chapter for {{assistant_name}}'s writer.")
    (plugin / "guidance" / "review.md").write_text("Point to the exact passage for every finding.")
    manifest = {
        "name": "p05",
        "version": "0.1.0",
        "plugin_api": ">=0.3,<0.4",
        "description": "Plugin task kinds fixture",
        "entry": "fixture:register",
        "config_schema": "fixture:Config",
        "provides": {
            "record_types": ["p05/chapter", "p05/finding"],
            "ops": ["p05/add-chapter", "p05/add-finding"],
            "ai_task_kinds": ["p05/review", "p05/revise"],
        },
    }
    (plugin / "plugin.yaml").write_text(yaml.safe_dump(manifest))
    (plugin / "fixture.py").write_text(FAILING)
    settings = yaml.safe_load((ws.config_dir / "workspace.yaml").read_text())
    settings["plugins"]["enabled"] = [*settings["plugins"]["enabled"], "p05"]
    (ws.config_dir / "workspace.yaml").write_text(yaml.safe_dump(settings))
    cfg = load_config(ws.config_dir, env={})
    store = Store(ws.db_path, cfg=cfg)
    assert store.plugins.active("p05"), store.plugins.status["p05"].reason
    yield ws, cfg, store
    store.close()
    set_responder(None)


# ---- point 1: a failing helper is seen -------------------------------------------------------------------------------


def test_each_fallback_is_logged_with_its_reason_and_never_with_the_jobs_content(pools, tmp_path, caplog):
    pool = pools(tmp_path)
    with caplog.at_level(logging.WARNING, logger="engine.packet_helpers"):
        assert pool.run(f"{JOBS}:fail", (), "s", lambda: "here") == "here"
        assert pool.run(f"{JOBS}:die", (), "s", lambda: "here") == "here"
    lines = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(lines) == 2 and all(JOBS in line for line in lines)
    assert "raised ValueError" in lines[0] and "still there" in lines[0] and "1 in a row" in lines[0]
    assert "this job fails" not in caplog.text, "the error's own text can carry what the job was working on"
    assert "ended without an answer" in lines[1] and "replaced" in lines[1] and "2 in a row" in lines[1]


def test_after_three_failures_in_a_row_the_pool_stops_using_helpers_and_waits_for_none(pools, tmp_path, caplog):
    pool = pools(tmp_path, timeout=10)
    for _ in range(STOP_AFTER_FAILURES):
        assert not pool.stopped
        assert pool.run(f"{JOBS}:fail", (), "s", lambda: "here") == "here"
    assert pool.stopped and pool.fallbacks == STOP_AFTER_FAILURES and not pool.in_use
    assert "stopped" in caplog.text.lower()
    before = pool.pids()
    began = time.monotonic()
    assert pool.run(f"{JOBS}:hang", (), "s", lambda: "here") == "here"  # no helper, so no wait for the hung job
    assert time.monotonic() - began < 2
    assert pool.fallbacks == STOP_AFTER_FAILURES, "a job that never went to a helper is not a fallback"
    assert pool.pids() == before


def test_a_helper_that_answers_resets_the_count(pools, tmp_path):
    pool = pools(tmp_path)
    for _ in range(STOP_AFTER_FAILURES - 1):
        pool.run(f"{JOBS}:fail", (), "s", lambda: "here")
    pool.run(f"{JOBS}:who", (), "s", never)
    for _ in range(STOP_AFTER_FAILURES - 1):
        pool.run(f"{JOBS}:fail", (), "s", lambda: "here")
    assert not pool.stopped and pool.fallbacks == 2 * (STOP_AFTER_FAILURES - 1)


def test_changed_settings_give_helpers_another_chance(pools, tmp_path):
    pool = pools(tmp_path)
    for _ in range(STOP_AFTER_FAILURES):
        pool.run(f"{JOBS}:fail", (), "s", lambda: "here")
    assert pool.stopped
    pool.configure(1, 60)
    assert not pool.stopped and pool.in_use
    assert pool.run(f"{JOBS}:who", (), "s", never)[0]  # a helper answers again


def test_the_worker_notes_a_stopped_pool_for_today_and_ends_the_note_when_helpers_are_back(env):
    ws, cfg, store, clock = env
    cfg.steward.packet_helpers = 1
    worker = worker_of(env)
    try:
        pool = worker.packet_pool()
        pool.stopped_for = "ran over its time"
        worker._note_pool(pool)
        found = helper_health.stopped(ws)
        assert found is not None and found[0] == "ran over its time"
        from engine.today_queue import queue

        shown = [line for line in queue(ws, store, cfg, clock()) if line.kind == "slow_work"]
        assert len(shown) == 1 and shown[0].group == "risk"
        pool.configure(1, 60)
        worker._note_pool(pool)
        assert helper_health.stopped(ws) is None
        assert not [line for line in queue(ws, store, cfg, clock()) if line.kind == "slow_work"]
    finally:
        worker.stop()


def test_a_new_start_forgets_a_note_from_the_run_before(env):
    ws, cfg, store, clock = env
    helper_health.note_stopped(ws, "ended without an answer")
    worker = worker_of(env)
    worker.start()
    try:
        assert helper_health.stopped(ws) is None
    finally:
        worker.stop()


def test_three_failed_items_in_a_row_through_the_worker_stop_helpers_and_show_the_line(env, monkeypatch):
    ws, cfg, store, clock = env
    cfg.steward.packet_helpers = 1
    worker = worker_of(env)
    pool = worker.packet_pool()

    def no_answer(*args, **how):
        raise HelperFailed("ended without an answer")

    monkeypatch.setattr(pool, "_ask", no_answer)
    made = []
    try:
        for _ in range(STOP_AFTER_FAILURES):
            set_responder(Scripted(ANSWER))
            made.append(hand(env))
            worker.run_pending()
    finally:
        worker.stop()
    assert pool.stopped and helper_health.stopped(ws) is not None
    assert all(data(env, r)["state"] in ("done", "review") for r in made), "each item was built in the app"


# ---- point 2: the add-on states agree --------------------------------------------------------------------------------


def test_an_add_on_that_fails_in_a_helper_ends_turned_off_in_the_app_with_the_refusal(pack, pools):
    ws, cfg, store = pack
    record = tasks.chapter(pack, "BOOM " + tasks.CHAPTER)
    request = tasks.start(pack, record)
    pool = pools(ws.root)
    outcome = dispatcher.process(ws, store, cfg, Router(cfg, store, env={}), request, now=tasks.NOW, pool=pool)
    asked = store.read().get("request", request).data
    assert outcome is None and asked["state"] == "needs_you"
    assert "turned off" in asked["waiting"]
    assert pool.pids() and pool.fallbacks == 0, "a helper built it and said so"
    assert not store.plugins.active("p05"), "the add-on is off in the app, as the person was told"
    assert "it broke" in (store.plugins.status["p05"].reason or "")


def test_an_add_on_the_app_turned_off_is_off_in_the_helpers_build(pack, pools):
    ws, cfg, store = pack
    record = tasks.chapter(pack)
    request = tasks.start(pack, record)
    pool = pools(ws.root)
    on = pool.run(f"{JOBS}:build_and_report", (request, TODAY, None, None), "s", never)
    assert on == (("built", True), True)
    off = {"p05": "turned off by the app"}
    again = pool.run(f"{JOBS}:build_and_report", (request, TODAY, None, off), "s", never)
    assert again[1] is False, "the helper turned it off before it built"
    assert again[0][0] != "built", "and so it built nothing of the add-on's"


def test_the_dispatcher_sends_what_the_app_has_turned_off_with_the_job(pack):
    ws, cfg, store = pack
    request = tasks.start(pack, tasks.chapter(pack))
    store.plugins.disable("p05", "turned off in the app")
    seen = {}

    class Spy:
        def build(self, request_id, today, stamp, local, cfg=None, off=None):
            seen["off"] = off
            raise PacketRefused("stop here")

    dispatcher.process(ws, store, cfg, Router(cfg, store, env={}), request, now=tasks.NOW, pool=Spy())
    assert seen["off"] == {"p05": "turned off in the app"}


# ---- point 3: the screens' turn is asked for where the work competes -------------------------------------------------


def _worker_with_turns(env, helpers):
    ws, cfg, store, clock = env
    cfg.steward.packet_helpers = helpers
    worker = worker_of(env)
    events: list[str] = []
    worker._screens_first = lambda: events.append("turn")
    return worker, events


def test_with_a_helper_the_build_starts_at_once_and_the_turn_comes_after_the_answer(env, monkeypatch):
    worker, events = _worker_with_turns(env, 1)
    real_build = dispatcher.build_packet

    def build(*args, **how):
        events.append("build")
        return real_build(*args, **how)

    monkeypatch.setattr(dispatcher, "build_packet", build)
    set_responder(lambda task: (events.append("answer"), ANSWER)[1])
    hand(env)
    pool = worker.packet_pool()
    monkeypatch.setattr(
        pool,
        "build",
        lambda request_id, today, stamp, local, cfg=None, off=None: (events.append("helper build"), local())[1],
    )
    try:
        worker.run_pending()
    finally:
        worker.stop()
    assert events[0] == "helper build", "the build is not held back by the screens"
    assert events.index("answer") < events.index("turn"), events
    assert events.count("turn") == 1


def test_with_no_helpers_the_turn_is_asked_for_before_the_step_as_it_always_was(env):
    worker, events = _worker_with_turns(env, 0)
    set_responder(lambda task: (events.append("answer"), ANSWER)[1])
    request = hand(env)
    try:
        worker.run_pending()
    finally:
        worker.stop()
    assert events == ["turn", "answer", "turn"]  # before the item; then, after it, before the loop looks for the next
    assert data(env, request)["state"] in ("done", "review")


def test_a_screen_in_flight_delays_the_checks_and_not_the_build(env, monkeypatch):
    from engine import screen_priority

    ws, cfg, store, clock = env
    cfg.steward.packet_helpers = 1
    cfg.steward.screen_wait_seconds = 5
    worker = worker_of(env)
    pool = worker.packet_pool()
    stamps: dict[str, float] = {}
    monkeypatch.setattr(
        pool,
        "build",
        lambda request_id, today, stamp, local, cfg=None, off=None: (
            stamps.setdefault("build", time.monotonic()),
            local(),
        )[1],
    )
    set_responder(lambda task: (stamps.setdefault("answer", time.monotonic()), ANSWER)[1])
    hand(env)
    with screen_priority.answering():
        began = time.monotonic()
        step = threading.Thread(target=worker.run_pending)
        step.start()
        deadline = time.monotonic() + 30
        while "answer" not in stamps and time.monotonic() < deadline:
            step.join(0.05)
        assert "build" in stamps and "answer" in stamps
        assert stamps["build"] - began < 2, "the build started while the screen was being answered"
        assert step.is_alive(), "the checks and the apply wait for the screen"
    step.join(30)
    worker.stop()
    assert not step.is_alive()


# ---- point 4: the step's timing --------------------------------------------------------------------------------------


def test_a_step_records_its_task_kind_and_the_time_in_each_part(env):
    ws, cfg, store, clock = env
    set_responder(lambda task: (time.sleep(0.2), ANSWER)[1])
    request = hand(env)
    timings: dict = {}
    began = time.monotonic()
    dispatcher.process(ws, store, cfg, Router(cfg, store, env={}, now=clock), request, now=clock(), timings=timings)
    total = time.monotonic() - began
    assert timings["task"] == data(env, request)["task"]
    assert timings["answer_seconds"] >= 0.2 and timings["build_seconds"] > 0 and timings["in_app_seconds"] >= 0
    parts = timings["build_seconds"] + timings["answer_seconds"] + timings["waited_seconds"] + timings["in_app_seconds"]
    assert parts <= total + 0.01


def test_the_step_record_carries_the_workers_timings_in_its_end_line(tmp_path):
    from tools.perf.steps import StepRecord

    now = {"t": 0.0}

    class W:
        last_timings: dict = {}

        def _screens_first(self) -> None:
            pass

        def _step_ended(self) -> None:
            pass

        def run_pending(self) -> int:
            self._screens_first()
            now["t"] += 2.0
            self.last_timings = {"task": "notes", "build_seconds": 0.5}
            self._step_ended()
            return 1

        def run_due_jobs(self) -> int:
            return 0

        def run_due_watches(self) -> int:
            return 0

    record = StepRecord(clock=lambda: now["t"], path=tmp_path / "steps.jsonl")
    worker = W()
    record.attach(worker)
    worker.run_pending()
    assert record.timings == [{"task": "notes", "build_seconds": 0.5}]
    assert '"timings": {"task": "notes", "build_seconds": 0.5}' in (tmp_path / "steps.jsonl").read_text()


# ---- point 3, for what runs in the app from the start: its turn comes first --------------------------------------


def _turns_around(env, monkeypatch, **fields):
    """Run one queued request, changed as `fields` say, with 1 helper; the order of the turn, sorting and `process`."""
    ws, cfg, store, clock = env
    worker, events = _worker_with_turns(env, 1)
    request = hand(env)
    if fields:
        dispatcher._set(store, request, **fields)

    def fake_process(ws_, store_, cfg_, router, request_id, **how):
        events.append(("process", how.get("before_in_app") is not None))
        dispatcher._set(store_, request_id, state="done")

    monkeypatch.setattr("engine.worker.process", fake_process)
    monkeypatch.setattr(
        worker,
        "sort_pending_mail",
        lambda now, ids: (events.append("sort"), dispatcher._set(store, request, state="done")),
    )
    try:
        worker.run_pending()
    finally:
        worker.stop()
    return events


def test_with_a_helper_a_batch_of_mail_to_sort_waits_for_the_screens_before_it_runs(env, monkeypatch):
    events = _turns_around(env, monkeypatch, sort_pending=True)
    assert events.index("turn") < events.index("sort"), events


def test_with_a_helper_a_kept_answer_waits_for_the_screens_before_its_apply(env, monkeypatch):
    events = _turns_around(env, monkeypatch, held_answer={"changeset": {"summary": "", "ops": []}})
    assert events[0] == "turn" and events[1] == ("process", False), events


def test_with_a_helper_a_voice_note_waits_for_the_screens_before_it_starts(env, monkeypatch):
    events = _turns_around(env, monkeypatch, task="transcribe")
    assert events[0] == "turn" and events[1] == ("process", False), events


def test_with_a_helper_an_ordinary_request_starts_with_no_turn_and_asks_for_it_after_the_answer(env, monkeypatch):
    events = _turns_around(env, monkeypatch)
    assert events == [("process", True)], events
