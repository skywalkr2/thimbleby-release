"""The release's speed check judges a run's figures (`tools/perf/speed_check.py`): a path that is slower than its bar
allows, was lost or was never measured fails and is named, and nothing else does."""

from __future__ import annotations

import json

import pytest

from tools.perf import speed_check
from tools.perf.normal_day import MINIMUMS, samples_wanted
from tools.perf.normal_day_summary import summarise
from tools.perf.speed_check import FEWEST, PATHS, SLOWEST_ROOM, TYPICAL_ROOM, judge, report

JUDGED = [path for path in PATHS if path.bar_ms is not None]


def a_summary(typical: float = 1.0, slowest: float = 1.0, count: int = 20, only: str | None = None) -> dict:
    """The figures of a run whose paths all sit at their bar, with the path named `only` (or every one) at these
    multiples of its own bar."""
    summary: dict = {"lost": {"launch": 0, "save": 0}}
    for path in PATHS:
        told = only in (None, path.name)
        bar = path.bar_ms or 9000
        figures = {"n": count if told else 20, "p50": bar * (typical if told else 1)}
        figures["p95"] = bar * (slowest if told else 1)
        at = summary
        for key in path.figure[:-1]:
            at = at.setdefault(key, {})
        at[path.figure[-1]] = figures
    return summary


def failing(summary: dict) -> dict[str, str]:
    return {v.name: v.why for v in judge(summary) if v.why}


def test_a_run_within_the_room_its_bars_allow_passes_and_prints_every_paths_figures():
    lines, code = report(judge(a_summary(TYPICAL_ROOM, SLOWEST_ROOM)))
    assert code == 0
    for path in PATHS:
        assert any(path.name in line and "typical" in line and "slowest" in line for line in lines), path.name
    for path in JUDGED:
        assert any(path.name in line and speed_check.seconds(path.bar_ms) in line for line in lines), path.name


@pytest.mark.parametrize("path", JUDGED, ids=lambda path: path.name)
def test_a_slow_path_fails_alone_and_is_named_with_which_figure_is_over(path):
    typical = a_summary(TYPICAL_ROOM + 0.01, SLOWEST_ROOM, only=path.name)
    assert list(failing(typical)) == [path.name] and "typical" in failing(typical)[path.name]
    slowest = a_summary(1.0, SLOWEST_ROOM + 0.01, only=path.name)
    assert list(failing(slowest)) == [path.name] and failing(slowest)[path.name].startswith("slowest")
    lines, code = report(judge(slowest))
    assert code == 1
    assert sum(line.startswith("Speed check failed on") for line in lines) == 1


@pytest.mark.parametrize("path", JUDGED, ids=lambda path: path.name)
def test_a_path_that_was_not_measured_fails(path):
    for figures in ({"n": 0}, {}, None, {"n": 20}):
        summary = a_summary()
        at = summary
        for key in path.figure[:-1]:
            at = at[key]
        at[path.figure[-1]] = figures
        assert "not measured" in failing(summary)[path.name]


def test_a_run_that_measured_nothing_fails_on_every_judged_path():
    assert set(failing({})) == {path.name for path in JUDGED}


def test_too_few_samples_fail_and_just_enough_pass():
    assert set(failing(a_summary(count=FEWEST - 1))) == {path.name for path in JUDGED}
    assert failing(a_summary(count=FEWEST)) == {}


def test_the_figures_that_are_only_reported_never_fail():
    for path in PATHS:
        if path.bar_ms is None:
            assert failing(a_summary(50, 50, only=path.name)) == {}


def test_tries_that_never_finished_fail_past_one_in_twenty():
    summary = a_summary(count=20)
    summary["lost"] = {"launch": 0, "save": 1}
    assert failing(summary) == {}
    summary["lost"] = {"launch": 0, "save": 2}
    assert list(failing(summary)) == ["A save on the screen"]


def test_the_summary_counts_the_tries_that_gave_no_figure(tmp_path):
    kinds = ["save", "save_timeout", "save_error", "launch_error", "refresh_timeout"]
    rows = [{"kind": kind, "start": n, "end": n + 1, "ms": 900} for n, kind in enumerate(kinds)]
    (tmp_path / "samples.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    summary = summarise(tmp_path)
    assert summary["lost"] == {"launch": 1, "save": 2, "refresh": 1, "http_write": 0, "http_refresh": 0}
    assert "never finished" in failing(summary)["A save on the screen"]


def test_a_run_takes_enough_samples_of_the_kinds_it_judges():
    wanted = samples_wanted(speed_check.TAKE)
    assert set(wanted) == {path.kind for path in JUDGED}
    assert min(wanted.values()) > FEWEST  # the first opening after the start is told apart
    assert samples_wanted(None) == MINIMUMS
    with pytest.raises(ValueError):
        samples_wanted("saves=3")


def test_a_measurement_that_stops_fails_the_check(monkeypatch, tmp_path, capsys):
    def stopped(command, **_):
        return speed_check.subprocess.CompletedProcess(command, 1 if "tools.perf.normal_day" in command else 0)

    monkeypatch.setattr(speed_check.subprocess, "run", stopped)
    assert speed_check.run(tmp_path, 8890, None) == 1
    assert "stopped with exit code 1" in capsys.readouterr().out


def test_an_app_that_stood_still_between_the_samples_fails(tmp_path):
    def asked(*rows):
        kept = [{"method": "GET", "path": path, "seconds": seconds} for path, seconds in rows]
        (tmp_path / "requests.jsonl").write_text("".join(json.dumps(r) + "\n" for r in kept), encoding="utf-8")
        return speed_check.longest_answer(tmp_path)

    assert speed_check.longest_answer(tmp_path).why  # nothing kept is no pass
    assert asked(("/api/events", 1790.0), ("/api/status", 1.2)).why == ""
    found = asked(("/api/events", 1790.0), ("/api/status", 1.2), ("/api/brief?form=monday", 158.0))
    assert found.why == "1 of 2 requests took longer" and "158.0 s, GET /api/brief " in found.line
