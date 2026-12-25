"""File names that work on every computer.

macOS and Windows usually treat names that differ only in capital letters as one name; Linux does not. Two such files
can't both be checked out there, and for the web code an import without its extension ("./Sheet") can open the other
file ("./sheet.ts" before "./Sheet.tsx"). Both fail only on those computers, so the check runs everywhere.
"""

from __future__ import annotations

from pathlib import Path

from engine.selfcheck.scans import REPO, Finding

# Folders that are made, not written (and hidden folders, which hold tools' own files).
SKIP = {"node_modules", "dist", "build", "__pycache__", "test-results", "playwright-report"}
MODULE_SUFFIXES = (".d.ts", ".tsx", ".ts", ".jsx", ".js", ".mjs", ".cjs")


def _stem(name: str) -> str:
    for suffix in MODULE_SUFFIXES:
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def check_name_case(root: Path = REPO) -> list[Finding]:
    findings: list[Finding] = []
    stack = [root]
    while stack:
        folder = stack.pop()
        try:
            entries = sorted(folder.iterdir(), key=lambda entry: entry.name)
        except OSError:
            continue
        seen: dict[str, str] = {}
        modules: dict[str, str] = {}
        for entry in entries:
            name = entry.name
            if entry.is_dir() and not entry.is_symlink() and name not in SKIP and not name.startswith("."):
                stack.append(entry)
            rel = (folder / name).relative_to(root).as_posix()
            other = seen.setdefault(name.lower(), name)
            if other != name:
                findings.append(Finding("names", rel, 0, f"differs from {other!r} only in capital letters"))
                continue
            stem = _stem(name)
            if stem == name or entry.is_dir():
                continue
            other = modules.setdefault(stem.lower(), stem)
            if other != stem:
                findings.append(
                    Finding("names", rel, 0, f"an import of {stem!r} can open {other!r} where capitals don't count")
                )
    return findings


CONFLICT = ("<<<<<<< ", ">>>>>>> ")
TEXT_SUFFIXES = {".md", ".py", ".ts", ".tsx", ".css", ".json", ".yaml", ".yml", ".toml", ".html", ".sh"}


def check_conflict_markers(root: Path = REPO) -> list[Finding]:
    """A merge left unresolved: a line that opens or closes a conflict, in any text file of the repository."""
    findings: list[Finding] = []
    stack = [root]
    while stack:
        folder = stack.pop()
        try:
            entries = sorted(folder.iterdir(), key=lambda entry: entry.name)
        except OSError:
            continue
        for entry in entries:
            if entry.is_dir() and not entry.is_symlink():
                if entry.name not in SKIP and not entry.name.startswith("."):
                    stack.append(entry)
                continue
            if entry.suffix not in TEXT_SUFFIXES:
                continue
            try:
                lines = entry.read_text(encoding="utf-8").splitlines()
            except (OSError, UnicodeDecodeError):
                continue
            for number, line in enumerate(lines, 1):
                if line.startswith(CONFLICT):
                    rel = entry.relative_to(root).as_posix()
                    findings.append(Finding("conflicts", rel, number, "an unresolved merge conflict"))
    return findings
