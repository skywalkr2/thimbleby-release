"""A workspace folder left half-made, or holding only the app's own leftovers, at the installed app's start.

A first start that stopped part-way, or a folder removed while the app ran (the running app then wrote its private
folder and a database back), leaves a folder with no settings that a new workspace can't be made in. Such a folder is
never deleted: what it holds is set aside under a dated name beside it, but for the files this copy holds the folder by,
and a fresh workspace is made in its place. A database in it that holds records may be the person's work, so the person
chooses: use it (its records come into the fresh workspace) or start fresh (it stays set aside). A folder that holds
anything else is not the app's and is left alone.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from engine.legacy_names import HELD_FILES, OLD_PRIVATE_DIR, PRIVATE_DIR, db_file, db_names, private_dir
from engine.state_file import put_in_place

#: Files an operating system puts in any folder on its own, which say nothing about who made the folder.
SYSTEM_FILES = frozenset({".DS_Store", ".localized", "Icon\r", "desktop.ini", "Thumbs.db"})


@dataclass(frozen=True)
class Leftovers:
    """What a folder with no settings holds: `records` the live records its database holds (0 with no database or an
    empty one, None when the database can't be read), and the sides, to-dos and people among them to show."""

    records: int | None
    sides: int = 0
    todos: int = 0
    people: int = 0


def _app_owned(name: str) -> bool:
    return (
        name in (PRIVATE_DIR, OLD_PRIVATE_DIR)
        or name in db_names()
        or name in SYSTEM_FILES
        or name.startswith("._")  # the system's resource-fork files beside copied ones
    )


def leftovers(root: Path) -> Leftovers | None:
    """What the folder holds when it has no settings and everything in it is the app's own (its private folder, its
    database files) or the system's; None when anything else is there, so the folder is not the app's to touch."""
    if (root / "config").exists() or not root.is_dir():
        return None
    if not all(_app_owned(entry.name) for entry in root.iterdir()):
        return None
    database = db_file(root)
    if not database.is_file():
        return Leftovers(0)
    return _read(database)


def _read(database: Path) -> Leftovers:
    """Count the database's live records without changing it. A database with no records table holds none; one that
    can't be read can't be shown to be empty."""
    try:
        db = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    except sqlite3.Error:
        return Leftovers(None)
    try:

        def count(where: str = "", *args: str) -> int:
            query = f"SELECT COUNT(*) FROM records WHERE deleted = 0 {where}"
            return int(db.execute(query, args).fetchone()[0])

        try:
            total = count()
        except sqlite3.OperationalError as err:
            if "no such table" in str(err):
                return Leftovers(0)
            raise
        top = "AND kind = ? AND COALESCE(json_extract(data, '$.parent'), '') = ''"
        return Leftovers(total, count(top, "project"), count("AND kind = ?", "action"), count("AND kind = ?", "person"))
    except sqlite3.Error:
        return Leftovers(None)
    finally:
        db.close()


def set_aside(root: Path, now: datetime | None = None) -> Path:
    """Move what the folder holds to a dated name beside it, nothing removed or changed; returns where it went. The
    files the app that is starting holds there (`HELD_FILES`) stay, so its lock is never let go; when a move fails,
    what was moved is put back."""
    stamp = (now or datetime.now()).strftime("%Y-%m-%d-%H%M%S")
    target = root.with_name(f"{root.name}-left-{stamp}")
    number = 2
    while target.exists():
        target = root.with_name(f"{root.name}-left-{stamp}-{number}")
        number += 1
    private = private_dir(root)
    moves = [(child, target / child.name) for child in root.iterdir() if child != private]
    if private.is_dir():
        aside = target / private.name
        moves += [(p, aside / p.name) for p in private.iterdir() if p.name not in HELD_FILES]
    done: list[tuple[Path, Path]] = []
    try:
        for now_at, to in moves:
            to.parent.mkdir(parents=True, exist_ok=True)
            put_in_place(now_at, to)
            done.append((now_at, to))
    except BaseException:
        for was_at, now_at in reversed(done):
            put_in_place(now_at, was_at)
        raise
    return target


def left_beside(root: Path) -> list[Path]:
    """The folders `set_aside` left beside a workspace, oldest first."""
    dated = re.compile(re.escape(root.name) + r"-left-\d{4}-\d{2}-\d{2}-\d{6}(-\d+)?")
    try:
        return sorted(p for p in root.parent.iterdir() if dated.fullmatch(p.name) and p.is_dir())
    except OSError:
        return []


def bring_records(aside: Path, root: Path) -> None:
    """Copy the set-aside database's records into the fresh workspace's database, through the database's own backup,
    so the copy is whole. The set-aside folder is only read."""
    reading = sqlite3.connect(f"file:{db_file(aside)}?mode=ro", uri=True)
    writing = sqlite3.connect(db_file(root))
    try:
        reading.backup(writing)
    finally:
        writing.close()
        reading.close()
