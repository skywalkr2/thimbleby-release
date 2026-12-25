"""Batch 1B's packaged evidence: a long queue worked through by the frozen app, sampled as it runs. Usage, from the
repository root, on a frozen Linux build (`build_linux.sh`):

    uv run python deploy/desktop/proof/batch_1b.py <frozen executable> <port> <output folder> [minutes] [--before]

The workspace's deadlines are set to their shortest (a pass is long after 1 minute; a step that hasn't moved on for 2
minutes is a stall), so a drain of a few minutes is many deadlines long, as a half-hour drain is at the defaults. Notes
are handed in through the app's own route and done by the stand-in account (no AI call, no charge). Every few seconds
the proof samples the status (queue, what is running, the loops' state, any stall) and the app's open files, while
another thread polls the screens; then it quits through the menu, opens the app again and counts the requests, so none
was lost or run twice. `--before` is for a build from before Batch 1B, which has no turn setting. Writes `report.json`.
"""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent))

from packaged import Packaged  # noqa: E402

SAMPLE_SECONDS = 5
NOTES_AT_START = 3000
NOTES_PER_MINUTE = 300


def configure(app: Packaged, before: bool) -> None:
    """The stand-in account for all the work (allowed the person's material, which notes are), no first go to wait for,
    and the shortest deadlines."""
    ai = yaml.safe_load(app.settings("ai").read_text(encoding="utf-8")) or {}
    ai.setdefault("providers", {})["standin"] = {
        "adapter": "stub",
        "models": {"everyday": "x"},
        "allowed_data": ["open", "internal", "restricted"],
    }
    tiers = ai.setdefault("tiers", {})
    for tier in ("routine", "deep"):
        tiers.setdefault(tier, {})["use"] = "standin/everyday"
    ai.setdefault("budgets", {})["first_go"] = False
    app.settings("ai").write_text(yaml.safe_dump(ai, sort_keys=False), encoding="utf-8")
    steward = yaml.safe_load(app.settings("steward").read_text(encoding="utf-8")) or {}
    steward.update({"job_deadline_minutes": 1, "background_stuck_after_minutes": 2})
    if not before:
        steward["requests_turn_seconds"] = 10
    app.settings("steward").write_text(yaml.safe_dump(steward, sort_keys=False), encoding="utf-8")


def hand_in(app: Packaged, number: int) -> bool:
    status, _ = app.call(
        "POST", "/api/handin", {"pasted": f"Synthetic note {number}: ring the printer about proof {number}."}
    )
    return status == 200


def requests_by_state(app: Packaged) -> dict[str, int]:
    _, status = app.call("GET", "/api/status")
    return dict(status.get("requests") or {}) if isinstance(status, dict) else {}


def main(executable: str, port: int, out: Path, minutes: float, before: bool) -> dict:
    app = Packaged(executable, port, out)
    report: dict = {"minutes": minutes, "before": before}
    handed = 0
    try:
        app.start()
        named, _ = app.call("POST", "/api/me", {"full_name": "Rowan Example"})  # as the setup's first step does
        report["named"] = named
        report["quit_first"] = app.quit()
        configure(app, before)
        app.start()
        report["handles_at_launch"] = app.handles()
        began_backlog = time.time()
        for _ in range(NOTES_AT_START):  # a backlog well ahead of the work
            handed += hand_in(app, handed)
        report["backlog_handed_in_seconds"] = round(time.time() - began_backlog)
        stop_polling = threading.Event()
        polled = {"calls": 0, "not_200": 0}

        def poll_screens() -> None:  # the screens a person has open, asking again and again
            paths = ("/api/status", "/api/today/todo", "/api/today/agenda", "/api/ai/accounts")
            while not stop_polling.is_set():
                for path in paths:
                    code, _ = app.call("GET", path)
                    polled["calls"] += 1
                    polled["not_200"] += code != 200
                stop_polling.wait(0.5)

        poller = threading.Thread(target=poll_screens, daemon=True)
        poller.start()
        samples = []
        began = time.time()
        next_note = began
        while time.time() - began < minutes * 60:
            while time.time() >= next_note:  # a steady stream of new work while the queue drains
                handed += hand_in(app, handed)
                next_note += 60.0 / NOTES_PER_MINUTE
            _, status = app.call("GET", "/api/status")
            assistant = status.get("assistant", {}) if isinstance(status, dict) else {}
            loops = {loop["loop"]: loop for loop in assistant.get("background") or []}
            requests = loops.get("requests", {})
            samples.append(
                {
                    "at": round(time.time() - began),
                    "queued": assistant.get("queued"),
                    "working_on": assistant.get("working_on"),
                    "stuck_since": assistant.get("loop_stuck_since"),
                    "requests_pass_seconds": requests.get("pass_seconds"),
                    "requests_step_seconds": requests.get("step_seconds"),
                    "requests_over_deadline": requests.get("over_deadline"),
                    "stalled": [name for name, loop in loops.items() if loop.get("stalled")],
                    **app.handles(),
                }
            )
            time.sleep(SAMPLE_SECONDS)
        stop_polling.set()
        poller.join(10)
        report["samples"] = samples
        report["polled"] = polled
        report["handed_in"] = handed
        report["requests_before_quit"] = requests_by_state(app)
        report["quit"] = app.quit()
        app.start()
        report["requests_after_reopen"] = requests_by_state(app)
        report["handles_after_reopen"] = app.handles()
        report["quit_last"] = app.quit()
        stuck = [s for s in samples if s["stuck_since"] or s["stalled"]]
        passes = [s["requests_pass_seconds"] for s in samples if s["requests_pass_seconds"] is not None]
        report["summary"] = {
            "samples": len(samples),
            "samples_showing_stuck": len(stuck),
            "first_stuck_at_seconds": stuck[0]["at"] if stuck else None,
            "longest_requests_pass_seconds": max(passes) if passes else None,
            "queue_first_last": [samples[0]["queued"], samples[-1]["queued"]] if samples else None,
            "db_files_min_max": [min(s["db"] for s in samples), max(s["db"] for s in samples)] if samples else None,
            "wal_files_min_max": [min(s["wal"] for s in samples), max(s["wal"] for s in samples)] if samples else None,
            "fds_first_last": [samples[0]["fds"], samples[-1]["fds"]] if samples else None,
        }
    finally:
        (out / "report.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        app.close()
    return report


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--before"]
    if len(args) not in (3, 4):
        raise SystemExit(__doc__)
    found = main(
        args[0], int(args[1]), Path(args[2]), float(args[3]) if len(args) == 4 else 12.0, "--before" in sys.argv
    )
    print(json.dumps(found.get("summary", found), indent=2, default=str))
