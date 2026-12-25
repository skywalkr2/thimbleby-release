"""What a check of a model has finished and spent, kept as it goes (design 6.16, "A check that is cut off").

A check runs many cases on the person's own money, so nothing it finished is paid for twice: each finished case is
written here at once, and a check that goes on later runs only the cases that are missing. What it spent is written
here too, call by call: a call is noted with its estimate before it is made and with its real cost once it ends, so a
call the app's stop cut off counts as its estimate.

One file per check, in the workspace's private folder, a line for each thing that happened. A last line that a stop
cut short is left out when the file is read. The file goes once the check has finished.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict, fields
from pathlib import Path
from typing import Any

from engine.state_file import write_whole

FOLDER = "ai-checks"


def _digest(case: Mapping[str, Any]) -> str:
    """The case's own words as a short hash, so a result is never taken for a case that has changed since."""
    return hashlib.sha256(json.dumps(case, sort_keys=True, default=str).encode()).hexdigest()[:16]


class Journal:
    """The record of one check. `name` says which check (a model's skill test, or a kind of work's switch); `model` is
    the model id it asks. A record made for another model holds nothing for this one."""

    def __init__(self, private: Path, name: str, model: str) -> None:
        self.path = private / FOLDER / f"{hashlib.sha256(name.encode()).hexdigest()[:24]}.jsonl"
        self.model = model
        self.results: dict[str, dict[str, Any]] = {}
        self.versions: dict[str, str | None] = {}
        self._costs: dict[str, float | None] = {}  # None for a call whose cost nobody knows
        self._cut_short = False  # the last line was never finished, so the next one starts on a line of its own
        self._written = False  # whether this record has put a line in the file
        self._read()

    def _read(self) -> None:
        try:
            text = self.path.read_text(encoding="utf-8")
        except OSError:
            return
        lines, self._cut_short = text.splitlines(), bool(text) and not text.endswith("\n")
        for n, line in enumerate(lines):
            try:
                said = json.loads(line)
            except ValueError:
                continue  # a line a stop cut short
            if n == 0 and (not isinstance(said, dict) or said.get("model") != self.model):
                return
            if "result" in said:
                self.results[said["key"]] = said["result"]
                self.versions.update(said.get("versions") or {})
            elif "call" in said:
                usd = said.get("usd")
                self._costs[said["call"]] = None if usd is None else float(usd)

    def _add(self, said: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.results and not self._costs:
            # The first thing noted starts the record afresh: what an earlier model left is no use to this one.
            write_whole(self.path, json.dumps({"model": self.model}) + "\n")
            self._cut_short = False
        elif self._written and not self.path.exists():
            return  # forgotten while a last call was still out: there is no check left to keep it for
        with self.path.open("a", encoding="utf-8") as file:
            file.write(("\n" if self._cut_short else "") + json.dumps(said, sort_keys=True) + "\n")
        self._cut_short = False
        self._written = True

    # ---- what was spent

    @property
    def spent_usd(self) -> float:
        """What the check has cost so far: the real cost of each call, or its estimate while that isn't known. A call
        whose cost nobody knows adds nothing here (`cost_unknown`)."""
        return sum(usd or 0.0 for usd in self._costs.values())

    @property
    def cost_unknown(self) -> bool:
        """Whether it made a call whose cost nobody knows (a model with no known price), so `spent_usd` isn't all."""
        return any(usd is None for usd in self._costs.values())

    def cost(self, call: str, usd: float | None) -> None:
        """Note what one call costs: its estimate before it is made, then its real cost under the same name. None for
        a cost that isn't known."""
        self._add({"call": call, "usd": usd})
        self._costs[call] = usd

    # ---- what was finished

    @staticmethod
    def _key(kind: str, case: Mapping[str, Any], n: int) -> str:
        return f"{kind}:{case['id']}:{n}:{_digest(case)}"

    def found(self, kind: str, case: Mapping[str, Any], n: int) -> Any | None:
        """The finished run of this case, or None when it is still to be made."""
        from engine.evaluate import RunResult

        kept = self.results.get(self._key(kind, case, n))
        if kept is None:
            return None
        known = {f.name for f in fields(RunResult)}
        return RunResult(**{k: v for k, v in kept.items() if k in known})

    def missing(self, kind: str, cases: list[dict[str, Any]], runs: int) -> int:
        """How many runs of these cases are still to be made."""
        return sum(self._key(kind, c, n) not in self.results for c in cases for n in range(1, runs + 1))

    def finished(self, kind: str, case: Mapping[str, Any], result: Any, versions: Mapping[str, str | None]) -> None:
        """Keep a finished run. One that wasn't made is not kept: it is made when the check goes on."""
        if result.not_run:
            return
        key, kept = self._key(kind, case, result.run), asdict(result)
        self._add({"key": key, "result": kept, "versions": dict(versions)})
        self.results[key] = kept

    def clear(self) -> None:
        """Forget the check: it finished, or it will never go on."""
        self.path.unlink(missing_ok=True)
        self.results, self.versions, self._costs, self._written = {}, {}, {}, False
