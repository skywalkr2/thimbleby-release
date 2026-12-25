"""A tag is refused unless its commit's own checks on the main branch are green (`deploy/commit_checks.py`)."""

from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "commit_checks", Path(__file__).resolve().parents[1] / "deploy" / "commit_checks.py"
)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


def a_run(number: int = 1, status: str = "completed", conclusion: str | None = "success") -> dict:
    url = f"the run numbered {number}"
    return {"id": number, "run_number": number, "status": status, "conclusion": conclusion, "html_url": url}


GREEN = [{"name": "web", "conclusion": "success"}, {"name": tool.SPEED_JOB, "conclusion": "success"}]


def test_a_commit_whose_checks_are_green_may_be_tagged():
    assert tool.refusal([a_run()], GREEN) == ""
    assert (
        tool.refusal([a_run(1, conclusion="failure"), a_run(2)], GREEN) == ""
    )  # the newest run is the one that counts


@pytest.mark.parametrize(
    ("runs", "jobs", "said"),
    [
        ([], [], "never ran"),
        ([a_run(status="in_progress", conclusion=None)], [], "still running"),
        ([a_run(conclusion="failure")], [GREEN[0], {**GREEN[1], "conclusion": "failure"}], tool.SPEED_JOB),
        ([a_run(conclusion="cancelled")], [], "cancelled"),
        ([a_run(1), a_run(2, conclusion="failure")], [{"name": "web", "conclusion": "failure"}], "web"),
        ([a_run()], [GREEN[0]], "without the speed check"),
        ([a_run()], [GREEN[0], {**GREEN[1], "conclusion": "skipped"}], "without the speed check"),
    ],
)
def test_a_commit_whose_checks_are_not_green_is_refused_and_told_why(runs, jobs, said):
    assert said in tool.refusal(runs, jobs)


def test_the_command_asks_about_the_tagged_commit_on_the_main_branch_and_stops_the_tag(monkeypatch, capsys):
    asked = []

    def answer(command, **_):
        asked.append(command[-1])
        body = {"workflow_runs": [a_run(7, conclusion="failure")]} if "head_sha" in command[-1] else {"jobs": GREEN[:1]}
        return subprocess.CompletedProcess(command, 0, stdout=json.dumps(body))

    monkeypatch.setattr(tool.subprocess, "run", answer)
    monkeypatch.setenv("GITHUB_REPOSITORY", "example/app")
    monkeypatch.setenv("GITHUB_SHA", "abc123")
    assert tool.main() == 1
    assert "head_sha=abc123" in asked[0] and "branch=main" in asked[0] and "/runs/7/jobs" in asked[1]
    assert "not green" in capsys.readouterr().out
