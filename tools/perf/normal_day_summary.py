"""The figures of one normal-day run (S-1205): p50 and p95 of each, from the files `normal_day.py` wrote.

    uv run python -m tools.perf.normal_day_summary <run folder>        writes <run folder>/summary.json and prints it

The opening is reported as the batch (the first opening after the start apart, then the twelve after it), and as every
opening after the first (the batch and those taken in the loop). With arrivals every figure is given "during" an arrival
and "between" arrivals."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from tools.perf.normal_day import OPENING, classify, figures

#: Each kind of sample and the figures it carries.
FIGURES: dict[str, tuple[str, ...]] = {
    "launch": OPENING,
    "save": ("ms", "answer_ms", "after_answer_ms"),
    "refresh": ("ms", "from_answered_ms", "answer_ms"),
    "http_write": ("write_ms", "refetch_ms", "ms"),
    "http_refresh": ("ms", "queue_ms"),
}


def read_lines(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()] if path.exists() else []


def windows_of(arrivals: list[dict[str, Any]]) -> list[tuple[float, float]]:
    return [(a["window"][0], a["window"][1]) for a in arrivals if a.get("window")]


def table(rows: list[dict[str, Any]], names: tuple[str, ...]) -> dict[str, Any]:
    return {n: figures([r[n] for r in rows if r.get(n) is not None]) for n in names}


def summarise(folder: Path) -> dict[str, Any]:
    samples = read_lines(folder / "samples.jsonl")
    arrivals = (
        json.loads((folder / "arrivals.json").read_text(encoding="utf-8"))
        if (folder / "arrivals.json").exists()
        else []
    )
    windows = windows_of(arrivals)
    out: dict[str, Any] = {"arrivals": len(arrivals), "windows": len(windows)}
    for s in samples:
        s["class"] = classify(s, windows)
    batch = [s for s in samples if s["kind"] == "launch" and s.get("tag") == "batch"]
    out["opening_first_after_start"] = table(batch[:1], OPENING)
    out["opening_batch_after_first"] = table(batch[1:], OPENING)
    for kind, names in FIGURES.items():
        rows = [
            s
            for s in samples
            if s["kind"] == kind and not (kind == "launch" and s.get("tag") == "batch" and s is batch[0])
        ]
        out[kind] = {"all": table(rows, names)}
        if windows:
            for which in ("during", "between"):
                out[kind][which] = table([s for s in rows if s["class"] == which], names)
    # Tries that gave no figure: a save that never showed, an opening whose browser stopped. They are counted, so a run
    # that lost its slowest tries never looks quick.
    out["lost"] = {
        kind: sum(1 for s in samples if s["kind"] in (f"{kind}_timeout", f"{kind}_error")) for kind in FIGURES
    }
    dump = folder / "pages-dump.json"
    if dump.exists():
        # The page kept open reads too when something changes; an opening that overlapped such a read is set apart.
        reads = [(r["start"] / 1000, r["end"] / 1000) for r in json.loads(dump.read_text(encoding="utf-8"))["today"]]
        launches = [s for s in samples if s["kind"] == "launch" and s is not (batch[0] if batch else None)]
        busy = [s for s in launches if any(a <= s["end"] and b >= s["start"] for a, b in reads)]
        alone = [s for s in launches if s not in busy]
        out["opening_page_reads_overlapped"] = table(busy, OPENING)
        out["opening_no_page_reads_overlapped"] = table(alone, OPENING)
    if arrivals:
        out["arrival_refresh"] = {
            "list_refreshed_after_ms": figures(
                [a["list_refreshed_after_ms"] for a in arrivals if "list_refreshed_after_ms" in a]
            ),
            "list_changed_after_ms": figures(
                [a["list_changed_after_ms"] for a in arrivals if "list_changed_after_ms" in a]
            ),
        }
        out["arrival_timings_s"] = {
            "taken_in (read asked to answered)": figures(
                [(a["read_answered"] - a["read_sent"]) * 1000 for a in arrivals]
            ),
            "request finished after taken in": figures(
                [(a["request_done"] - a["read_answered"]) * 1000 for a in arrivals if a.get("request_done")]
            ),
            "page settled after request finished": figures(
                [(a["page_settled"] - a["request_done"]) * 1000 for a in arrivals if a.get("page_settled")]
            ),
        }
    (folder / "summary.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    return out


if __name__ == "__main__":
    print(json.dumps(summarise(Path(sys.argv[1])), indent=1))
