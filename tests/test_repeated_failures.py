"""A background step that fails on every pass (S-1843): logged once per failure with its traceback only now and then,
kept as one grouped problem line that leaves room for every other kind, and a line on Today once it has failed the set
number of times in a row; one pass that works ends it. The line is its own (S-1932): the rest of the work goes on, so it
is never told as an app that stopped, and never offers a restart."""

from __future__ import annotations

import json
import logging
from datetime import timedelta

import pytest

from engine import app_log, failing_steps, problems, report_send
from tests.test_problems import NOW, api, home  # noqa: F401


def _fail() -> None:
    raise OSError("the step fails every time")


def test_a_step_that_fails_on_every_pass_is_logged_sparingly_grouped_and_a_today_line(api):  # noqa: F811
    client, store, worker, ws, cfg, _name = api
    handler = app_log.install(ws, cfg, store)
    try:
        # One other failure first, which the repeats must not push out of the report.
        problems.note(ws, store, cfg, "a route", ValueError("once"), now=worker.now() - timedelta(minutes=5))
        every = cfg.steward.background_failing_after
        passes = every * 2 + 2
        told_after: list[bool] = []
        for _ in range(passes):
            worker._guarded("jobs", "a forced step", _fail)
            told_after.append(failing_steps.failing(ws) is not None)
        for h in logging.getLogger().handlers:
            h.flush()
        text = app_log.log_path(ws).read_text(encoding="utf-8")
    finally:
        app_log.remove(handler)

    # The traceback the first time and every `every` times after; one line with the place in between; never twice.
    assert text.count("Unexpected error in a forced step\nTraceback (most recent call last)") == 1 + passes // every
    assert text.count("Unexpected error in a forced step") == passes
    assert text.count("Unexpected error in a forced step again: OSError at ") == passes - 1 - passes // every
    assert "The background work failed in" not in text

    lines = [json.loads(x) for x in (ws.private_dir / problems.FILE).read_text(encoding="utf-8").splitlines()]
    forced = [x for x in lines if x["where"] == "a forced step"]
    assert len(forced) == 1 and forced[0]["count"] == passes and forced[0]["first"] <= forced[0]["at"]

    offered = problems.recent(ws, store, cfg, worker.now())
    assert {p.what for p in offered} >= {"a forced step", "a route"}
    [repeat] = [p for p in offered if p.what == "a forced step"]
    assert repeat.count == passes and repeat.first is not None

    # Today says so once it has failed the set number of times in a row, on a line of its own; nothing is stalled.
    assert told_after.index(True) == every - 1
    assert worker.stuck_since() is None
    assert client.get("/api/status").json()["assistant"]["loop_stuck_since"] is None
    assert "stuck" not in {x["kind"] for x in client.get("/api/today/queue").json()}
    [line] = _failing_lines(client)
    assert (line["names"], line["count"]) == (["other"], 1) and line["waiting_since"]
    worker._guarded("jobs", "a forced step", lambda: None)
    assert _failing_lines(client) == []


def _failing_lines(client) -> list[dict]:
    return [x for x in client.get("/api/today/queue").json() if x["kind"] == "failing_step"]


def _keep_failing(worker, *steps: str) -> None:
    for step in steps:
        for _ in range(worker.cfg.steward.background_failing_after):
            worker._step(step, _fail)


def test_steps_that_keep_failing_are_one_line_naming_their_parts_and_the_notices_count_it_once(api):  # noqa: F811
    from engine import notifications

    client, store, worker, ws, cfg, _name = api
    before = notifications.decide_keys(ws, store, cfg, worker.now())
    _keep_failing(worker, "scheduled backup failed", "reading watched sources failed", "asking about a meeting failed")
    [line] = _failing_lines(client)
    assert (line["names"], line["count"]) == (["backup", "other", "reading"], 3)
    keys = notifications.decide_keys(ws, store, cfg, worker.now())
    assert set(keys) - set(before) == {"failing_step"} and "stuck" not in keys


def test_the_line_goes_with_not_now_and_comes_back_only_when_the_step_has_worked_and_fails_again(api):  # noqa: F811
    client, _store, worker, ws, _cfg, _name = api
    _keep_failing(worker, "scheduled backup failed")
    assert client.post("/api/report/failing/seen").status_code == 200
    assert _failing_lines(client) == []
    _keep_failing(worker, "scheduled backup failed")
    assert _failing_lines(client) == [], "set aside, however often it fails again"
    _keep_failing(worker, "sending a notice failed")
    assert [x["names"] for x in _failing_lines(client)] == [["notices"]], "another step that fails is told"
    worker._step("sending a notice failed", lambda: None)
    worker._step("scheduled backup failed", lambda: None)
    _keep_failing(worker, "scheduled backup failed")
    assert [x["names"] for x in _failing_lines(client)] == [["backup"]]
    failing_steps.clear(ws)  # as each start does
    assert _failing_lines(client) == []


@pytest.mark.parametrize("went", [True, False])
def test_the_line_goes_once_a_report_went_and_stays_when_it_couldnt(api, monkeypatch, went):  # noqa: F811
    client, _store, worker, _ws, _cfg, _name = api
    outcome = report_send.Outcome(ok=went, why=None if went else "offline")
    monkeypatch.setattr(report_send, "address", lambda *_a, **_k: "http://127.0.0.1/report")
    monkeypatch.setattr(report_send, "send", lambda *_a, **_k: outcome)
    _keep_failing(worker, "scheduled backup failed")
    sent = client.post("/api/report/send", json={"words": "It keeps failing"})
    assert sent.status_code == 200 and sent.json()["ok"] is went
    assert len(_failing_lines(client)) == (0 if went else 1)


def test_every_part_with_words_of_its_own_is_a_step_the_worker_has():
    from pathlib import Path

    from engine import worker

    source = Path(worker.__file__).read_text(encoding="utf-8")
    assert [step for step in failing_steps._PARTS if f'"{step}"' not in source] == []


def test_the_report_offers_each_kind_of_failure_once_with_its_count(api):  # noqa: F811
    _client, store, worker, ws, cfg, _name = api
    for n in range(30):
        problems.note(ws, store, cfg, "reading the mail", RuntimeError("refused"), now=NOW + timedelta(seconds=n))
    problems.note(ws, store, cfg, "reading a source", KeyError("x"), now=NOW - timedelta(hours=1))
    offered = problems.recent(ws, store, cfg, NOW + timedelta(minutes=1))
    assert [(p.what, p.count) for p in offered] == [("reading the mail", 30), ("reading a source", 1)]
    assert offered[0].first == NOW and offered[0].at == NOW + timedelta(seconds=29)
