"""The performance workload (S-1133, `tools/perf/measure.py`) measures every read Today needs, and says so when it
did not: a run whose set of those reads is incomplete, or whose first call failed, gives no summary of Today."""

import re
from pathlib import Path

import pytest

from tools.perf import measure
from tools.perf.seed import seed_workspace

LIST = Path(__file__).resolve().parents[1] / "docs" / "project" / "phase-5" / "today-required-reads.md"


def _listed() -> set[str]:
    """The reads the browser trace found Today needs (`today-required-reads.md`, the lines of its Required section)."""
    text = LIST.read_text()
    section = text.split("## Required", 1)[1].split("\n## ", 1)[0]
    return set(re.findall(r"^- `(/api/[^`]+)`", section, re.M))


def test_the_workloads_required_set_is_the_list_the_browser_trace_found():
    assert {measure.PATHS[name] for name in measure.TODAY_NAMES} == _listed()


def test_every_required_read_is_a_named_path():
    assert set(measure.PATHS) >= measure.TODAY_NAMES


def _cold(**override):
    cold = {name: {"runs": 1, "call_s_p50": 0.2} for name in measure.TODAY_NAMES}
    cold.update(override)
    return cold


def test_a_run_with_every_read_answered_fast_and_sampled_has_no_gaps():
    assert measure.incomplete_today(_cold(), sorted(measure.TODAY_NAMES), {}) == []


@pytest.mark.parametrize(
    "change, why",
    [
        ({"account_health": None}, "not measured"),
        ({"stage_requests": {"runs": 1, "call_s_p50": None, "stopped": {"error": "boom"}}}, "failed or was stopped"),
        ({"stage_ready": {"runs": 1, "call_s_p50": None}}, "no first call answered"),
        ({"acts_needing_a_look": {"runs": 1, "call_s_p50": 400.0}}, "too slow"),
    ],
)
def test_a_read_that_is_missing_failed_or_too_slow_makes_the_run_incomplete(change, why):
    cold = _cold(**change)
    for name, value in change.items():
        if value is None:
            del cold[name]
    fast = sorted(set(measure.TODAY_NAMES) - set(change))
    gaps = measure.incomplete_today(cold, fast, {})
    assert [g["name"] for g in gaps] == list(change)
    assert why in gaps[0]["why"]


def test_a_read_whose_warm_samples_all_failed_makes_the_run_incomplete():
    gaps = measure.incomplete_today(_cold(), sorted(measure.TODAY_NAMES), {"account_health": "every sample failed"})
    assert [g["name"] for g in gaps] == ["account_health"]


def _result(**extra):
    warm = {n: {"p50_ms": 1, "p95_ms": 2, "n": 3} for n in ("today_back", "today_back_sequential", "status")}
    return {"paths": {"warm_idle": warm}, "today_required": sorted(measure.TODAY_NAMES), **extra}


def test_a_complete_run_is_summarised():
    assert set(measure.summarise(_result(incomplete=[]))) == {"today_back", "today_back_sequential", "status"}


def test_an_incomplete_run_is_refused_with_what_is_missing():
    with pytest.raises(measure.IncompleteWorkload, match=r"incomplete: watch \(not measured\).*No summary"):
        measure.summarise(_result(incomplete=[{"name": "watch", "why": "not measured"}]))


def test_a_run_that_never_checked_its_set_is_refused():
    with pytest.raises(measure.IncompleteWorkload, match="did not check"):
        measure.summarise({"paths": {"warm_idle": {}}})


@pytest.fixture(scope="module")
def small(tmp_path_factory):
    root = tmp_path_factory.mktemp("workload") / "ws"
    seed_workspace(root, "small")
    return root


def test_every_required_read_answers_on_a_seeded_workspace(small):
    app = measure.Measured(small)
    try:
        for name in sorted(measure.TODAY_NAMES):
            assert app.get(measure.PATHS[name]) >= 0, name
    finally:
        app.close()


def test_a_counted_first_call_reports_the_rows_read_the_json_parses_and_the_peak_memory(small):
    one = measure.first_call(small, measure.PATHS["stage_requests"], count=True)
    assert "error" not in one, one
    assert one["rows_read"] >= 0 and one["json_parses"] >= 0 and one["peak_alloc_mb"] > 0
    watch = measure.first_call(small, measure.PATHS["watch"], count=True)
    assert watch["rows_read"] > 0 and watch["json_parses"] > 0


def test_a_launch_sample_times_the_launch_and_every_read_idle_and_with_intake_running(small):
    idle = measure.first_call(small, "today-set")
    busy = measure.first_call(small, "today-set-busy")
    for one in (idle, busy):
        assert "error" not in one, one
        assert one["launch_s"] > 0 and one["call_s"] > 0 and one["from_process_start_s"] >= one["launch_s"]
        assert one["bytes"] > 0
    assert idle["intake_running"] is False


def test_the_busy_phase_reports_each_path_idle_and_with_intake_running_and_counts_the_emptied_memos(small):
    result = measure._busy_phase(small, 1, ["status", "today_queue"])
    for half in ("idle", "busy"):
        assert {"status", "today_queue", "today_back", "write_to_visible_refetch", "reconnect_after_burst"} <= set(
            result[half]
        )
        assert result[half]["status"]["n"] == 1
    assert set(result["memo"]) == {"memo_lookups", "emptied_on_the_worker_thread", "emptied_on_a_read_thread"}
    assert result["memo"]["memo_lookups"] > 0


def test_a_memo_emptied_by_a_write_on_a_thread_is_counted_on_that_threads_kind():
    from engine.storage.store import ReadMemo

    writes = {"n": 0}
    memo = ReadMemo(lambda: writes["n"])
    with measure.MemoWatch() as watch:
        memo.table()
        writes["n"] += 1
        memo.table()
    assert watch.summary() == {"memo_lookups": 2, "emptied_on_the_worker_thread": 0, "emptied_on_a_read_thread": 1}
    assert ReadMemo.table.__name__ == "table" and ReadMemo.table.__qualname__.startswith("ReadMemo")


def test_the_changes_phase_stops_requests_into_one_line_and_times_the_three_change_reads(small, tmp_path):
    import shutil

    copy = tmp_path / "ws"
    shutil.copytree(small, copy)
    ids = measure.stop_requests(copy, 2)
    assert len(ids) == 2
    out = measure._changes_phase(copy, 2)
    assert out["queue_line_with_members"] >= 0
    for name in ("changes_any", "changes_one", "changes_stopped_line_total", "changes_asking_unnamed"):
        assert out["idle"][name]["n"] == 2 and out["idle"][name]["errors"] == 0


def test_a_copy_of_the_workspace_is_given_changes_waiting_for_the_person_as_the_worker_leaves_them(small, tmp_path):
    import shutil

    copy = tmp_path / "ws"
    shutil.copytree(small, copy)
    ids = measure.wait_for_person(copy, 3)
    assert len(ids) == 3
    app = measure.Measured(copy)
    try:
        view = app.store.read()
        for request_id in ids:
            request = view.get("request", request_id)
            change = view.get("changeset", request.data["changeset"])
            assert request.data["state"] == "review" and not change.data["reviewed"]
        listed = {row["id"] for row in app.client.get("/api/changes").json()}
        assert set(ids) <= listed
    finally:
        app.close()


def test_a_spaced_pass_pauses_four_to_eight_seconds_before_each_sample_and_counts_the_steps_that_overlapped():
    from tools.perf.steps import StepRecord

    now = {"t": 100.0}
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        now["t"] += seconds

    record = StepRecord(clock=lambda: now["t"])
    spacer = measure.Spacer(seed=7, sleep=sleep)
    calls = {"n": 0}

    def read() -> None:
        calls["n"] += 1
        if calls["n"] in (2, 4):  # a worker step runs through the second and fourth sample
            record.begin()
            now["t"] += 0.5
            record.end()
        else:
            now["t"] += 0.1

    series = measure.sample(read, 5, spacer=spacer, record=record)
    assert len(slept) == 5 and all(4.0 <= s <= 8.0 for s in slept)
    assert series.steps_overlapped == [0, 1, 0, 1, 0]
    summary = series.summary()
    assert summary["spaced"] is True and summary["steps_overlapped"]["samples_with_a_step"] == 2
    # the same seed pauses the same way, so a run can be repeated
    again: list[float] = []
    twin = measure.Spacer(seed=7, sleep=again.append)
    for _ in range(5):
        twin.wait()
    assert again == slept
    # back to back is still the default: no pause, nothing recorded
    plain = measure.sample(lambda: None, 3)
    assert plain.pauses_s == [] and plain.steps_overlapped == [] and "spaced" not in plain.summary()


def test_the_step_record_wraps_the_workers_turn_and_passes_without_touching_the_engine():
    from tools.perf.steps import StepRecord

    now = {"t": 0.0}

    class W:
        def _screens_first(self) -> None:
            now["t"] += 1.0  # waited for a screen

        def run_pending(self) -> int:
            for _ in range(2):
                self._screens_first()
                now["t"] += 2.0  # the step
            return 2

        def run_due_jobs(self) -> int:
            return 0

        def run_due_watches(self) -> int:
            return 0

    record = StepRecord(clock=lambda: now["t"])
    worker = W()
    record.attach(worker)
    assert worker.run_pending() == 2
    assert record.steps == [(1.0, 3.0), (4.0, 6.0)]  # each step runs from its turn to the next turn or the pass's end
    assert record.overlapping(3.2, 3.9) == 0 and record.overlapping(2.0, 4.5) == 2


def test_a_step_that_spans_a_sample_and_ends_after_its_result_is_counted_once(tmp_path):
    from tools.perf.steps import StepRecord, count_overlapping, read_steps

    now = {"t": 100.0}
    path = tmp_path / "steps.jsonl"
    record = StepRecord(clock=lambda: now["t"], path=path)
    now["t"] = 101.0
    record.begin()  # a step begins before the sample
    sample = (102.0, 103.0)  # the browser's result is printed at 103
    now["t"] = 105.0
    assert count_overlapping(read_steps(path, now=103.5), *sample) == 1  # still running at the count: no end line yet
    record.end()  # it ends after the result was printed
    steps = read_steps(path, now=106.0)
    assert steps == [(101.0, 105.0)] and count_overlapping(steps, *sample) == 1
    assert count_overlapping(steps, 106.0, 107.0) == 0


def test_the_look_over_presses_looks_good_on_each_change_that_waits_the_way_the_screen_does():
    from tools.perf.look_over import look_over

    items = [
        {"state": "review", "review": "unchecked", "changeset": {"id": "CS-1"}},
        {"state": "done", "review": "unchecked", "changeset": {"id": "CS-2"}},
        {"state": "done", "review": "checked", "changeset": {"id": "CS-3"}},
        {"state": "review", "review": "not_done", "changeset": {"id": "CS-4"}},
        {"state": "queued", "review": None, "changeset": None},
    ]
    posted: list[str] = []
    result = look_over(lambda path: items, posted.append)
    assert posted == ["/api/changesets/CS-1/looks-good", "/api/changesets/CS-2/looks-good"]
    assert result == {"items": 5, "waiting": 2, "marked": 2}


def test_the_drain_rate_is_the_fall_in_queued_requests_per_minute():
    from tools.perf.drain_rate import rate

    counts = iter([600, 480])
    clock = iter([0.0, 120.0])
    out = rate(lambda: next(counts), 2, sleep=lambda s: None, clock=lambda: next(clock))
    assert out["drained"] == 120 and out["per_minute"] == 60.0


def test_a_pass_on_another_thread_never_closes_the_request_loops_open_step(tmp_path):
    import json
    import threading

    from tools.perf.steps import StepRecord

    now = {"t": 10.0}
    path = tmp_path / "steps.jsonl"
    record = StepRecord(clock=lambda: now["t"], path=path)
    record.begin()  # the request loop's item begins on this thread
    now["t"] = 12.0
    other = threading.Thread(target=lambda: (record.begin(), record.end()), name="cockpit-jobs")
    other.start()
    other.join()  # a jobs pass begins and ends while the item is still open
    assert record.open_for(threading.current_thread().name) == 10.0
    now["t"] = 30.0
    record.end({"task": "notes", "in_app_seconds": 15.0})
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    ended = [r for r in rows if "end" in r]
    mine = [r for r in ended if r["thread"] == threading.current_thread().name]
    assert len(mine) == 1 and mine[0]["start"] == 10.0 and mine[0]["end"] == 30.0
    assert mine[0]["timings"]["task"] == "notes"
    assert [r["thread"] for r in ended if r is not mine[0]] == ["cockpit-jobs"]


def test_a_read_scope_opened_inside_another_is_counted_once(monkeypatch):
    import time
    from contextlib import contextmanager

    from tools.perf import serve_seeded

    calls = iter([0.0, 5.0])
    seen = []
    monkeypatch.setattr(time, "thread_time", lambda: seen.append(1) or next(calls))

    class Store:
        @contextmanager
        def read_scope(self):
            yield

    store = Store()
    serve_seeded.count_read_cpu(store)
    box = {"cpu": 0.0}
    token = serve_seeded._READ_CPU.set(box)
    try:
        with (
            store.read_scope(),
            store.read_scope(),
        ):  # the inner one is a scope some code opens inside the endpoint's own
            pass
    finally:
        serve_seeded._READ_CPU.reset(token)
    assert box["cpu"] == 5.0 and len(seen) == 2


def test_a_collection_forced_while_the_timer_writes_never_hangs(tmp_path):
    import gc
    import json
    import threading

    from tools.perf import serve_seeded

    path = tmp_path / "gc.jsonl"
    stop = serve_seeded.time_collections(path, every=0.01, long_ms=0.0)
    try:
        finished = threading.Event()

        def churn() -> None:
            for _ in range(200):
                [{"n": i} for i in range(200)]
                gc.collect(0)
            gc.collect()
            finished.set()

        worker = threading.Thread(target=churn, daemon=True)
        worker.start()
        assert finished.wait(30), "a collection hung while the timer was writing"
    finally:
        stop()
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert sum(r["by_gen"]["0"][0] + r["by_gen"]["2"][0] for r in rows) > 0
