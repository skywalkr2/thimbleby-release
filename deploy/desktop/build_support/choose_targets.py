"""Choose the installers a release run builds, from `targets.json`, and print them as the job's matrix.

A tag builds every target. A run by hand builds every target that is not `tag_only`, or the one it names in `ONLY`,
which may be a `tag_only` one, so a platform being fixed can be built without a tag. Standard library only: it runs
before the job's packages are installed.

Usage: TAGGED=true|false ONLY=<target or all> python choose_targets.py >> $GITHUB_OUTPUT"""

from __future__ import annotations

import json
import os
from pathlib import Path

TARGETS = Path(__file__).resolve().parent / "targets.json"


def choose(targets: list[dict], tagged: bool, only: str) -> list[dict]:
    """The targets to build: all of them for a tag; by hand, the one named, or all but the tag-only ones."""
    if tagged:
        return list(targets)
    if only != "all":
        return [t for t in targets if t["target"] == only]
    return [t for t in targets if not t.get("tag_only")]


def main() -> None:
    wanted = json.loads(TARGETS.read_text(encoding="utf-8"))["include"]
    chosen = choose(wanted, os.environ.get("TAGGED") == "true", os.environ.get("ONLY") or "all")
    print("matrix=" + json.dumps({"include": chosen}))


if __name__ == "__main__":
    main()
