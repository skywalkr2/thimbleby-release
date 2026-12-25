"""Whether the disk has room for a long run, asked before the run starts, so an hour is never lost to one that dies part
way. The gate, the browser runner, the capture tool and the speed tools all ask here.

    uv run python -m tests.free_space "<the run's name>"     exits 4, saying how much to free, when there is too little
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

#: Free space, in GB, each volume a run writes to must have before it starts, when `GATE_MIN_FREE_GB` is unset.
DEFAULT_MIN_FREE_GB = 10

#: What a run that didn't start for want of space exits with.
NO_SPACE = 4

_GB = 1024**3


def volumes(folders: Sequence[Path]) -> list[Path]:
    """One folder on each volume these folders are, or would be made, on."""
    found: list[Path] = []
    seen: set[int] = set()
    for folder in folders:
        probe = folder
        while not probe.exists() and probe != probe.parent:
            probe = probe.parent
        try:
            device = probe.stat().st_dev
        except OSError:
            continue
        if device not in seen:
            seen.add(device)
            found.append(probe)
    return found


def min_free_bytes(env: Mapping[str, str] = os.environ) -> int:
    """The free space a run needs on each volume it writes, in bytes (`GATE_MIN_FREE_GB`, default 10)."""
    try:
        return int(float(env.get("GATE_MIN_FREE_GB", "") or DEFAULT_MIN_FREE_GB) * _GB)
    except ValueError:
        return int(DEFAULT_MIN_FREE_GB * _GB)


def low_space(
    root: Path = REPO,
    need: int | None = None,
    free: Callable[[Path], int] | None = None,
    also: Sequence[Path] = (),
) -> list[str]:
    """One line for each volume the run writes to (the checkout's, the scratch folder's and those of `also`) that has
    less free space than it needs, with how much to free; empty when all have enough."""
    wanted = min_free_bytes() if need is None else need
    look = free or (lambda folder: shutil.disk_usage(folder).free)
    lines = []
    for folder in volumes((root, Path(tempfile.gettempdir()), *also)):
        try:
            left = look(folder)
        except OSError:
            continue
        if left < wanted:
            lines.append(
                f"{folder}: {left / _GB:.1f} GB free, {wanted / _GB:.1f} GB needed: free {(wanted - left) / _GB:.1f} GB"
            )
    return lines


def refuse_when_low(what: str, also: Sequence[Path] = (), free: Callable[[Path], int] | None = None) -> None:
    """Stop before a long run starts when a volume it writes to is nearly full, saying how much to free."""
    short = low_space(also=also, free=free)
    if not short:
        return
    print(f"{what} didn't start: there is too little free space.", file=sys.stderr)
    for line in short:
        print(f"  {line}", file=sys.stderr)
    raise SystemExit(NO_SPACE)


if __name__ == "__main__":
    refuse_when_low(sys.argv[1] if len(sys.argv) > 1 else "The run")
