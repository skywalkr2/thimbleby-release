"""Refuses a tag whose commit didn't pass the repository's own checks, the speed check among them.

    GH_TOKEN=... GITHUB_REPOSITORY=owner/name GITHUB_SHA=<commit> python3 deploy/commit_checks.py

It asks the repository (through the `gh` program) for the newest run of `checks.yml` on that commit on the main branch,
and exits 1, saying why, unless that run ended with every job green and its speed job ran. A tag's own run of the checks
isn't asked: it has only just started. Once the checks are green, the refused job is started again; the tag stays."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Any

WORKFLOW = "checks.yml"
BRANCH = "main"
#: The speed job's name in `checks.yml`.
SPEED_JOB = "performance"


def refusal(runs: list[dict[str, Any]], jobs: list[dict[str, Any]]) -> str:
    """Why a tag on this commit is refused, from the commit's runs of the checks on the main branch and the newest
    one's jobs; empty when its checks are green."""
    if not runs:
        return "This commit's checks never ran on the main branch. Push it there first, and tag it once they are green."
    run = newest(runs)
    where = run.get("html_url", "")
    if run.get("status") != "completed":
        return f"This commit's checks are still running: {where}"
    red = [job["name"] for job in jobs if job.get("conclusion") not in ("success", "skipped")]
    if red:
        return f"This commit's checks are not green ({', '.join(red)}): {where}"
    if run.get("conclusion") != "success":
        return f"This commit's checks are not green ({run.get('conclusion')}): {where}"
    if not any(job.get("name") == SPEED_JOB and job.get("conclusion") == "success" for job in jobs):
        return f"This commit's checks ran without the speed check ({SPEED_JOB}): {where}"
    return ""


def newest(runs: list[dict[str, Any]]) -> dict[str, Any]:
    return max(runs, key=lambda run: run["run_number"])


def ask(path: str) -> dict[str, Any]:
    return json.loads(subprocess.run(["gh", "api", path], check=True, capture_output=True, text=True).stdout)


def main() -> int:
    repository, commit = os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_SHA"]
    found = ask(f"repos/{repository}/actions/workflows/{WORKFLOW}/runs?head_sha={commit}&branch={BRANCH}&per_page=100")
    runs = found["workflow_runs"]
    jobs = ask(f"repos/{repository}/actions/runs/{newest(runs)['id']}/jobs?per_page=100")["jobs"] if runs else []
    why = refusal(runs, jobs)
    if why:
        print(f"::error::{why}")
        return 1
    print(f"This commit's checks are green: {newest(runs)['html_url']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
