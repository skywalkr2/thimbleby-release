"""Is this version quick enough on a year of use? Seeds the year, runs a quiet normal day on it, judges it, and exits 1
with one line for each path that is too slow. The release repository runs it on every push to its main branch.

    npm --prefix web run build && uv run python -m tools.perf.speed_check [--out <new folder>] [--seeded <folder>]

It needs the built screens (`web/dist`) and Playwright's browser. The workspace is made by `tools/perf/seed.py` in a
temporary folder that is removed afterwards; `--seeded` works on a copy of one already made. The run's files (every
sample, the app's log, `summary.json`) stay in the `--out` folder.

A path is too slow when its typical time is over one and a half times its bar, or its slowest (the 95th percentile) over
twice its bar: the room a shared computer needs. A figure that is missing, or comes from too few samples, fails too: a
run that measured nothing never passes. Nothing else may be running, or the figures say nothing about the app."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tests.free_space import refuse_when_low
from tools.perf.normal_day_summary import summarise

REPO = Path(__file__).resolve().parents[2]
#: How far over its bar a path's typical time and its slowest (95th percentile) may be on a shared computer.
TYPICAL_ROOM = 1.5
SLOWEST_ROOM = 2.0
#: The fewest samples a judged figure may come from.
FEWEST = 12
#: What one run takes: 25 openings (the first after the start is told apart) and 20 saves.
TAKE = "launch=25,save=20"
#: The longest any one request may take, in seconds: past it the app had stopped answering, however good the samples.
LONGEST_ANSWER_S = 20
#: The longest the samples after the first openings may take, in minutes, and the wait for the worker before them.
MAX_MINUTES = 30
WORKER_WAIT_S = 60


@dataclass(frozen=True)
class Waited:
    """One thing a person waits for: its name, where the summary holds its figures, the kind of sample they come from
    and its bar in milliseconds (none: reported and never judged)."""

    name: str
    figure: tuple[str, ...]
    kind: str
    bar_ms: float | None = None


PATHS = (
    Waited("Today's lines on the screen", ("opening_no_page_reads_overlapped", "launchDrawnMs"), "launch", 2000),
    Waited("Back to Today", ("opening_no_page_reads_overlapped", "backReadyMs"), "launch", 750),
    Waited("A save on the screen", ("save", "all", "ms"), "save", 1500),
    Waited("The whole screen", ("opening_no_page_reads_overlapped", "launchReadyMs"), "launch"),
    Waited("Today's lines while the app was reading", ("opening_page_reads_overlapped", "launchDrawnMs"), "launch"),
    Waited("Today's lines, first opening after the start", ("opening_first_after_start", "launchDrawnMs"), "launch"),
)


@dataclass(frozen=True)
class Verdict:
    """What the run says of one path: its figures as one line, and why it fails (empty: it passed or isn't judged)."""

    name: str
    line: str
    why: str = ""


def seconds(ms: float) -> str:
    return f"{ms / 1000:.2f} s"


def times(count: int) -> str:
    return "once" if count == 1 else f"{count} times"


def judge(summary: dict[str, Any], paths: tuple[Waited, ...] = PATHS) -> list[Verdict]:
    """One verdict for each path, from the figures of `normal_day_summary.summarise`."""
    out = []
    for path in paths:
        found: Any = summary
        for key in path.figure:
            found = found.get(key) if isinstance(found, dict) else None
        figures = found if isinstance(found, dict) else {}
        count, typical, slowest = figures.get("n") or 0, figures.get("p50"), figures.get("p95")
        measured = bool(count) and typical is not None and slowest is not None
        said = "not measured"
        if measured:
            said = f"typical {seconds(typical)}, slowest {seconds(slowest)}, measured {times(count)}"
        if path.bar_ms is None:
            out.append(Verdict(path.name, f"{said} (reported, not judged)"))
            continue
        most_typical, most_slowest = path.bar_ms * TYPICAL_ROOM, path.bar_ms * SLOWEST_ROOM
        said += f" (bar {seconds(path.bar_ms)}: typical at most {seconds(most_typical)}, "
        said += f"slowest at most {seconds(most_slowest)})"
        lost = (summary.get("lost") or {}).get(path.kind, 0)
        why = []
        if not measured:
            why.append("it was not measured")
        else:
            if count < FEWEST:
                why.append(f"it was measured {times(count)}, and {FEWEST} are needed")
            if typical > most_typical:
                why.append(f"typical {seconds(typical)} is over {seconds(most_typical)}")
            if slowest > most_slowest:
                why.append(f"slowest {seconds(slowest)} is over {seconds(most_slowest)}")
        if lost * 20 > count + lost:  # more than the one in twenty the 95th percentile leaves out
            why.append(f"{lost} of {count + lost} tries never finished")
        out.append(Verdict(path.name, said, "; ".join(why)))
    return out


def longest_answer(out: Path) -> Verdict:
    """The request that took longest in the whole run, whatever the app was doing besides. The samples alone don't show
    an app that stands still between them. The live stream is open for as long as the page is, so it isn't one."""
    name, rows = "The longest answer", []
    if (kept := out / "requests.jsonl").is_file():
        rows = [json.loads(line) for line in kept.read_text(encoding="utf-8").splitlines()]
    asked = [row for row in rows if not row["path"].startswith("/api/events")]
    if not asked:
        return Verdict(name, "not measured", "it was not measured")
    slow = max(asked, key=lambda row: row["seconds"])
    said = f"{slow['seconds']:.1f} s, {slow['method']} {slow['path'].partition('?')[0]} (at most {LONGEST_ANSWER_S} s)"
    over = sum(row["seconds"] > LONGEST_ANSWER_S for row in asked)
    return Verdict(name, said, f"{over} of {len(asked)} requests took longer" if over else "")


def report(verdicts: list[Verdict], annotate: bool = False) -> tuple[list[str], int]:
    """The lines to print and the exit code: every path's figures, then one line for each path that fails."""
    lines = [f"{'FAILED' if v.why else 'ok':<7} {v.name}: {v.line}" for v in verdicts]
    failed = [f"Speed check failed on {v.name}: {v.why}." for v in verdicts if v.why]
    lines += [f"::error::{line}" if annotate else line for line in failed]
    if not failed:
        lines.append("Speed check passed.")
    return lines, 1 if failed else 0


def run(out: Path, port: int, seeded: Path | None) -> int:
    """Seed (or copy) the year, run the quiet day on it, and judge it."""
    with tempfile.TemporaryDirectory(prefix="speed-check-") as folder:
        year = Path(folder) / "year"  # the app keeps its own backups beside it, so they go with the folder
        if seeded:
            shutil.copytree(seeded, year)
        else:
            subprocess.run([sys.executable, "-m", "tools.perf.seed", "year", str(year)], cwd=REPO, check=True)
        took = [sys.executable, "-m", "tools.perf.normal_day", str(year), str(port), "--out", str(out)]
        took += ["--minutes", "0", "--max-minutes", str(MAX_MINUTES)]
        took += ["--take", TAKE, "--worker-wait", str(WORKER_WAIT_S)]
        ended = subprocess.run(took, cwd=REPO).returncode
    if ended != 0:
        print(f"Speed check failed: the measurement stopped with exit code {ended}. Its files are in {out}.")
        return 1
    about = json.loads((out / "run.json").read_text(encoding="utf-8"))
    print(f"A year of use, {about['cores']} cores, load {about['load_start'][0]:.1f} at the start. Files: {out}")
    lines, code = report([*judge(summarise(out)), longest_answer(out)], annotate=bool(os.environ.get("GITHUB_ACTIONS")))
    print("\n".join(lines))
    return code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, help="a new folder for the run's files (default: a temporary one, kept)")
    parser.add_argument("--port", type=int, default=8890, help="the port the measured app listens on")
    parser.add_argument("--seeded", type=Path, help="a year already made by tools/perf/seed.py; a copy of it is used")
    args = parser.parse_args(argv)
    if not (REPO / "web" / "dist" / "index.html").is_file():
        parser.error("the screens are not built: run `npm --prefix web run build` first")
    out = (args.out or Path(tempfile.mkdtemp(prefix="speed-check-out-"))).resolve()
    if out.exists() and any(out.iterdir()):
        parser.error(f"{out} has files in it: a run adds to its samples, so each needs a new folder")
    refuse_when_low("The speed check", also=(out,))
    return run(out, args.port, args.seeded.resolve() if args.seeded else None)


if __name__ == "__main__":
    raise SystemExit(main())
