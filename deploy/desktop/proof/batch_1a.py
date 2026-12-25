"""Batch 1A's packaged evidence on a frozen Linux build (`build_linux.sh`). Usage, from the repository root:

    uv run python deploy/desktop/proof/batch_1a.py <frozen executable> <port> <output folder>

A: a script agent found and started through its interpreter under the restricted path.
B: open database and log files at launch, through sustained concurrent work, after the menu's Quit and on reopening.
C: the skill check's states (eligible, none eligible, no resources) and a stand-in account's whole measuring.
Writes `report.json` in the output folder. No paid call: the only accounts are a fake local agent and the stand-in.
"""

from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent))

from packaged import Packaged, fake_agent  # noqa: E402

from engine.config.loader import load_config  # noqa: E402
from engine.setup import known_endpoints  # noqa: E402

MEASURE_WAIT_SECONDS = 2400


def main(executable: str, port: int, out: Path) -> dict:
    app = Packaged(executable, port, out)
    program = sorted(e["program"] for e in known_endpoints() if e["program"])[-1]  # read from the catalog
    fake_agent(app.home, program, sys.executable)
    report: dict = {}
    try:
        app.start()
        report["B_launch_first"] = app.handles()
        _, endpoints = app.call("GET", "/api/ai/endpoints?recheck=true")
        report["A_found_under_restricted_path"] = [e.get("installed") for e in endpoints if e.get("program") == program]
        report["first_quit"] = app.quit()

        settings = app.settings("ai")
        data = yaml.safe_load(settings.read_text(encoding="utf-8")) or {}
        providers = data.setdefault("providers", {})
        providers["fakeagent"] = {
            "adapter": "cli-agent",
            "models": {"default": "default"},
            "agent": {
                "command": [program, "-p"],
                "output_json": True,
                "output_fields": {"text": "result"},
                "version_command": [program, "--version"],
                "identity_command": [program, "whoami"],
                "identity_field": "account",
            },
        }
        providers["standin"] = {"adapter": "stub", "models": {"everyday": "x"}, "allowed_data": ["open", "internal"]}
        providers["nothingallowed"] = {"adapter": "stub", "models": {"everyday": "x"}, "allowed_data": []}
        data.setdefault("tiers", {}).setdefault("routine", {})["use"] = "fakeagent/default"
        settings.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
        load_config(app.workspace / "config")  # the settings are valid before the app reads them

        app.start()
        report["B_launch_second"] = app.handles()
        _, tested = app.call("POST", "/api/ai/accounts/fakeagent/test", timeout=300)
        report["A_test"] = tested
        _, rows = app.call("GET", "/api/ai/accounts")
        row = next(r for r in rows if r.get("name") == "fakeagent")
        report["A_row"] = {k: row.get(k) for k in ("runs_as", "answered_at", "check_failed_for", "readiness")}

        for name in ("standin", "nothingallowed"):
            _, estimate = app.call("POST", f"/api/ai/skills/{name}/estimate")
            report[f"C_estimate_{name}"] = {k: estimate.get(k) for k in ("state", "state_text", "cases", "skipped")}
        app.call("POST", "/api/ai/skills/standin/measure", timeout=600)
        began = time.time()
        models: list = []
        while time.time() - began < MEASURE_WAIT_SECONDS:
            _, skills = app.call("GET", "/api/ai/skills")
            models = [m for a in skills.get("accounts", []) if a.get("name") == "standin" for m in a.get("models", [])]
            if models and all(m.get("measure") not in ("waiting", "measuring") for m in models):
                break
            time.sleep(5)
        report["C_measure_seconds"] = round(time.time() - began)
        report["C_measured"] = [
            {
                "measure": m.get("measure"),
                "why": m.get("measure_why"),
                "skills_measured": sum(1 for k in m.get("skills", []) if k.get("measured")),
                "runs": sum(k.get("runs", 0) for k in m.get("skills", [])),
            }
            for m in models
        ]

        paths = ("/api/status", "/api/ai/accounts", "/api/today/todo", "/api/today/agenda")
        rounds = []
        for number in range(8):
            with ThreadPoolExecutor(12) as pool:
                codes = list(pool.map(lambda i: app.call("GET", paths[i % len(paths)])[0], range(96)))
            rounds.append({"round": number + 1, **app.handles(), "not_200": sum(c != 200 for c in codes)})
        report["B_sustained"] = rounds
        time.sleep(15)  # the server's idle worker threads may retire
        report["B_after_idle"] = app.handles()
        report["B_quit"] = app.quit()
        report["B_log_files_left"] = sorted(str(p.relative_to(app.workspace)) for p in app.workspace.rglob("*.db-wal"))

        app.start()
        report["B_reopen"] = app.handles()
        report["reopen_quit"] = app.quit()

        internal = Path(executable).parent / "_internal"
        corpus = next(internal.rglob("evaluation-corpus"))
        aside = corpus.with_name("evaluation-corpus.aside")
        corpus.rename(aside)
        try:
            app.start()
            _, estimate = app.call("POST", "/api/ai/skills/standin/estimate")
            report["C_without_resources"] = {k: estimate.get(k) for k in ("state", "state_text", "cases")}
            report["last_quit"] = app.quit()
        finally:
            aside.rename(corpus)
    finally:
        (out / "report.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        app.close()
    return report


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    print(json.dumps(main(sys.argv[1], int(sys.argv[2]), Path(sys.argv[3])), indent=2, default=str))
