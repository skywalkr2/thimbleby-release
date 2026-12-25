"""Batch 1C's packaged evidence: a genuine stall, made outside the app, and its recovery. Usage, from the repository
root, on a frozen Linux build (`build_linux.sh`):

    uv run python deploy/desktop/proof/batch_1c.py <frozen executable> <port> <output folder>

The fault is in a fake command-line agent the proof installs, never in the app: its first and second calls hang past
the shortest stall limit (2 minutes), then it answers at once. A: the hung call shows as stalled on the status, and
the stall clears by itself when the call ends. B: a second hang, then the menu's Quit while it is stalled, then the
app opened again: the request is back in the queue once, and the cut-off call is recorded as a run that did no work and
may have been charged. No paid call is made. Writes `report.json`.
"""

from __future__ import annotations

import json
import sqlite3
import sys
import time
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent))

from packaged import Packaged  # noqa: E402

from engine.legacy_names import db_file  # noqa: E402
from engine.setup import known_endpoints  # noqa: E402

HANG_SECONDS = 200  # past the 2-minute stall limit, short of the agent's own timeout and the AI step deadline
SAMPLE_SECONDS = 5


def fake_hanging_agent(home: Path, program: str, python: str) -> None:
    """An agent whose first two prompts hang `HANG_SECONDS` and then fail; later ones answer at once (not in the shape
    asked, so the request stops for the person: the proof is about the stall, not the answer)."""
    folder = home / ".local" / "bin"
    folder.mkdir(parents=True, exist_ok=True)
    counter = home / ".fake-agent-calls"
    agent = folder / program
    agent.write_text(
        f"#!{python}\n"
        "import json, sys, time, pathlib\n"
        f"counter = pathlib.Path({str(counter)!r})\n"
        "args = sys.argv[1:]\n"
        'if args == ["--version"]:\n'
        '    print("fake-agent 9.9.9"); sys.exit(0)\n'
        'if args == ["whoami"]:\n'
        '    print(json.dumps({"account": "rowan@example.com"})); sys.exit(0)\n'
        "sys.stdin.read()\n"
        "calls = int(counter.read_text()) if counter.exists() else 0\n"
        "counter.write_text(str(calls + 1))\n"
        "if calls < 2:\n"
        f"    time.sleep({HANG_SECONDS}); sys.exit(1)\n"
        'print(json.dumps({"result": "not the shape asked"}))\n',
        encoding="utf-8",
    )
    agent.chmod(0o755)


def configure(app: Packaged, program: str) -> None:
    ai = yaml.safe_load(app.settings("ai").read_text(encoding="utf-8")) or {}
    ai.setdefault("providers", {})["fakeagent"] = {
        "adapter": "cli-agent",
        "models": {"default": "default"},
        "allowed_data": ["open", "internal", "restricted"],
        "accepted_unchecked": True,
        "timeout_seconds": 600,
        "agent": {
            "command": [program, "-p"],
            "output_json": True,
            "output_fields": {"text": "result"},
            "version_command": [program, "--version"],
            "identity_command": [program, "whoami"],
            "identity_field": "account",
        },
    }
    for tier in ("routine", "deep"):
        ai.setdefault("tiers", {}).setdefault(tier, {})["use"] = "fakeagent/default"
    ai.setdefault("budgets", {})["first_go"] = False
    app.settings("ai").write_text(yaml.safe_dump(ai, sort_keys=False), encoding="utf-8")
    steward = yaml.safe_load(app.settings("steward").read_text(encoding="utf-8")) or {}
    steward.update({"background_stuck_after_minutes": 2, "ai_step_deadline_minutes": 10})
    app.settings("steward").write_text(yaml.safe_dump(steward, sort_keys=False), encoding="utf-8")


def sample(app: Packaged, began: float) -> dict:
    _, status = app.call("GET", "/api/status")
    assistant = status.get("assistant", {}) if isinstance(status, dict) else {}
    loops = {loop["loop"]: loop for loop in assistant.get("background") or []}
    requests = loops.get("requests", {})
    return {
        "at": round(time.time() - began),
        "stuck_since": assistant.get("loop_stuck_since"),
        "requests_stalled": requests.get("stalled"),
        "requests_step_seconds": requests.get("step_seconds"),
        "doing": requests.get("doing"),
        "requests": status.get("requests") if isinstance(status, dict) else None,
    }


def main(executable: str, port: int, out: Path) -> dict:
    app = Packaged(executable, port, out)
    program = sorted(e["program"] for e in known_endpoints() if e["program"])[-1]  # read from the catalog
    fake_hanging_agent(app.home, program, sys.executable)
    report: dict = {}
    try:
        app.start()
        report["named"] = app.call("POST", "/api/me", {"full_name": "Rowan Example"})[0]
        report["quit_setup"] = app.quit()
        configure(app, program)

        # A: a hang past the stall limit shows as stalled, and clears when the call ends.
        app.start()
        report["A_handed"] = app.call("POST", "/api/handin", {"pasted": "Synthetic note A: ring the printer."})[0]
        began, samples = time.time(), []
        while time.time() - began < HANG_SECONDS + 60:
            samples.append(sample(app, began))
            time.sleep(SAMPLE_SECONDS)
        report["A_samples"] = samples
        stalled = [s for s in samples if s["requests_stalled"]]
        report["A_summary"] = {
            "first_stalled_at": stalled[0]["at"] if stalled else None,
            "last_stalled_at": stalled[-1]["at"] if stalled else None,
            "stalled_samples": len(stalled),
            "stalled_at_the_end": bool(samples and samples[-1]["requests_stalled"]),
        }

        # B: a second hang, the menu's Quit while stalled, then the app opened again.
        report["B_handed"] = app.call("POST", "/api/handin", {"pasted": "Synthetic note B: book the venue."})[0]
        began, samples = time.time(), []
        while time.time() - began < HANG_SECONDS:
            samples.append(sample(app, began))
            if samples[-1]["requests_stalled"]:
                break
            time.sleep(SAMPLE_SECONDS)
        report["B_before_quit"] = samples[-1] if samples else None
        report["B_quit"] = app.quit()
        app.start()
        time.sleep(3)
        report["B_after_reopen"] = sample(app, time.time())
        report["B_quit_last"] = app.quit()
        with sqlite3.connect(f"file:{db_file(app.workspace)}?mode=ro", uri=True) as db:
            runs = [json.loads(r[0]) for r in db.execute("SELECT data FROM records WHERE kind='run' AND deleted=0")]
            requests = [
                json.loads(r[0]) for r in db.execute("SELECT data FROM records WHERE kind='request' AND deleted=0")
            ]
        report["B_runs"] = [
            {k: r.get(k) for k in ("outcome", "error_kind", "no_work", "cost_basis", "cost_usd", "provider", "request")}
            for r in runs
        ]
        report["B_requests"] = [{k: r.get(k) for k in ("state", "waiting", "task")} for r in requests]
    finally:
        (out / "report.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        app.close()
    return report


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    found = main(sys.argv[1], int(sys.argv[2]), Path(sys.argv[3]))
    print(json.dumps({k: v for k, v in found.items() if not k.endswith("_samples")}, indent=2, default=str))
