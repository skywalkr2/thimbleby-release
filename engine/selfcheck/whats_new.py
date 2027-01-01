"""The highlights of each version, which the app shows once after an upgrade, are what the changelog says and keep to
its form (`engine/whats_new.py`)."""

from __future__ import annotations

from pathlib import Path

from engine import whats_new
from engine.selfcheck.scans import REPO, Finding


def check_whats_new(root: Path = REPO) -> list[Finding]:
    found = [Finding("what's new", whats_new.CHANGELOG, line, message) for line, message in whats_new.problems(root)]
    shipped = root / whats_new.SHIPPED.relative_to(whats_new.REPO)
    want = whats_new.build((root / whats_new.CHANGELOG).read_text(encoding="utf-8"))
    if not shipped.is_file() or shipped.read_text(encoding="utf-8") != want:
        where = shipped.relative_to(root).as_posix()
        found.append(Finding("what's new", where, 0, "is stale: run `uv run python -m engine.whats_new`"))
    return found
