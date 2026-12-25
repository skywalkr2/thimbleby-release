"""Whether the readers work, and which files couldn't be read, kept in the workspace's private folder so Today can say
so.

Each core reader reads a tiny made-up file of its kind when the app starts (`self_test`); one that fails is a problem
until a later check or a later real file of that kind reads well. So is a reader that isn't there when a real file
needs it. A file that couldn't be read for a cause of its own (no text in it, a password on it) says nothing about its
reader: the person is told of that one file on Today, can open it, and puts the line away, and is not asked for the
file's text. A file is known by its bytes, so one put away stays away however often what it came with is read again. Its
name stays on the kept file's own record and is only written here when no copy of it was kept. Media types nothing
reads are remembered, so each is flagged to the person once, however many files of it arrive.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from engine.extract import NOT_INSTALLED, read_file
from engine.extract.core import ExtractError
from engine.extract.fixtures import CHECKS
from engine.state_file import write_whole

log = logging.getLogger(__name__)

STATE_FILE = "extractors.json"
_LOCK = threading.Lock()

#: A check file is tiny; these only keep a broken reader from running away.
CHECK_CHARS = 20_000
CHECK_BYTES = 10 * 1024 * 1024
#: How many files that couldn't be read have a line of their own on Today; one more line says how many more there are.
NAMED = 3
#: How many files put away are remembered, the latest first.
AWAY_KEPT = 1000


@dataclass(frozen=True)
class Problem:
    """A kind of file that isn't being read. `reason` is plain words; `since` an ISO time."""

    kind: str
    reason: str
    since: str


@dataclass(frozen=True)
class UnreadOne:
    """One file that couldn't be read. `key` names its bytes, `name` what the person knows it by, `file` the kept copy
    (None when none was kept), `kind` its kind, `reason` why in plain words, `since` an ISO time."""

    key: str
    name: str
    file: str | None
    kind: str
    reason: str
    since: str


def check_readers() -> dict[str, str | None]:
    """Each core reader on its own check file, by kind: None when it read the file and found its words, else why not."""
    found: dict[str, str | None] = {}
    for kind, (media_type, build, phrases) in CHECKS.items():
        try:
            read = read_file(build(), "check", media_type, max_chars=CHECK_CHARS, max_bytes=CHECK_BYTES)
        except ExtractError as err:
            found[kind] = f"its own check file didn't read: {err.reason}"
            continue
        except Exception as err:
            from engine.app_log import log_place

            log_place(log, f"The {kind} reader stopped on its own check file", err)
            found[kind] = "it stopped on its own check file"
            continue
        missing = [p for p in phrases if p not in read.text]
        found[kind] = "it read its own check file but missed some of the words in it" if missing else None
    return found


def self_test(ws: Any, now: datetime | None = None) -> list[Problem]:
    """Run every reader's check and keep the result: a failing reader becomes a problem, a passing one ends a problem
    its own check raised. Returns the problems now."""
    results = check_readers()
    stamp = (now or datetime.now(UTC)).isoformat()
    with _LOCK:
        state = _load(ws)
        shown = state["problems"]
        before = json.dumps(shown, sort_keys=True)
        for kind, reason in results.items():
            held = shown.get(kind)
            if reason:
                since = held["since"] if held and held["reason"] == reason else stamp
                shown[kind] = {"reason": reason, "since": since, "from": "check"}
            elif held:
                del shown[kind]
        if json.dumps(shown, sort_keys=True) != before:
            _save(ws, state)
    return problems(ws)


def note_read(ws: Any, kind: str, reason: str | None, now: datetime | None = None) -> None:
    """A real file of this kind was read (`reason` None: it worked, which ends a problem), or its reader isn't there."""
    with _LOCK:
        state = _load(ws)
        shown = state["problems"]
        if reason is None:
            if shown.pop(kind, None) is not None:
                _save(ws, state)
            return
        held = shown.get(kind)
        if held and held["reason"] == reason:
            return
        shown[kind] = {"reason": reason, "since": (now or datetime.now(UTC)).isoformat(), "from": "missing"}
        _save(ws, state)


def note_unread(
    ws: Any, digest: str, kind: str, reason: str, *, name: str, file: str | None, now: datetime | None = None
) -> None:
    """A file couldn't be read for this reason: a fault of the reader when that isn't there, and the file's own cause
    otherwise. `digest` is the hash of its bytes; `file` is the copy kept of it, whose record holds its name."""
    if reason == NOT_INSTALLED:
        return note_read(ws, kind, reason, now)
    with _LOCK:
        state = _load(ws)
        held = state["files"].get(digest)
        if held is not None and (held.get("away") or (held.get("reason") == reason and held.get("file") == file)):
            return
        state["files"][digest] = {
            "kind": kind,
            "reason": reason,
            "since": held["since"] if held is not None else (now or datetime.now(UTC)).isoformat(),
            **({"file": file} if file else {"name": name}),
        }
        _save(ws, state)


def note_well_read(ws: Any, digest: str, kind: str) -> None:
    """A file of this kind was read: its reader works, and these bytes are no longer a file that can't be read."""
    note_read(ws, kind, None)
    with _LOCK:
        state = _load(ws)
        if state["files"].pop(digest, None) is not None:
            _save(ws, state)


def unread_files(ws: Any, view: Any) -> list[UnreadOne]:
    """The files that couldn't be read and haven't been put away, the latest first. One whose kept copy the person
    removed is left out."""
    with _LOCK:
        files = _load(ws)["files"]
    found = []
    for key, held in files.items():
        if held.get("away"):
            continue
        kept = held.get("file")
        record = view.get("file", kept) if kept else None
        name = record.data["name"] if record is not None else held.get("name")
        if name:
            found.append(UnreadOne(key, name, kept, held["kind"], held["reason"], held["since"]))
    return sorted(found, key=lambda f: (f.since, f.key), reverse=True)


def put_away(ws: Any, keys: Iterable[str], *, on: bool = True) -> None:
    """Put the lines about these files away, or bring them back (`on` False)."""
    with _LOCK:
        state = _load(ws)
        files = state["files"]
        for key in keys:
            if key in files:
                files[key]["away"] = on
        away = sorted((k for k, held in files.items() if held.get("away")), key=lambda k: files[k]["since"])
        for key in away[:-AWAY_KEPT]:
            del files[key]
        _save(ws, state)


def forget_names(ws: Any) -> None:
    """Take out every file written down by its name here, as someone is forgotten: a name can say whose it was, and
    there is no record it is known to belong to."""
    with _LOCK:
        state = _load(ws)
        kept = {key: held for key, held in state["files"].items() if held.get("file")}
        if len(kept) != len(state["files"]):
            state["files"] = kept
            _save(ws, state)


def problems(ws: Any) -> list[Problem]:
    """The kinds of file that aren't being read, oldest first."""
    with _LOCK:
        shown = _load(ws)["problems"]
    return sorted(
        (Problem(kind, v["reason"], v["since"]) for kind, v in shown.items()), key=lambda p: (p.since, p.kind)
    )


def flag_unsupported(ws: Any, media_type: str) -> bool:
    """Note that files of this media type can't be read. True the first time only, so the person is told once."""
    with _LOCK:
        state = _load(ws)
        if media_type in state["unsupported"]:
            return False
        state["unsupported"].append(media_type)
        _save(ws, state)
        return True


def _load(ws: Any) -> dict[str, Any]:
    try:
        data = json.loads((ws.private_dir / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data = data if isinstance(data, dict) else {}
    problems_ = data.get("problems")
    unsupported = data.get("unsupported")
    files = data.get("files")
    return {
        # An earlier version blamed the whole reader for one file ("file"); that was never known of the reader.
        "problems": {k: v for k, v in problems_.items() if v.get("from") != "file"}
        if isinstance(problems_, dict)
        else {},
        "files": files if isinstance(files, dict) else {},
        "unsupported": unsupported if isinstance(unsupported, list) else [],
    }


def _save(ws: Any, state: dict[str, Any]) -> None:
    write_whole(ws.private_dir / STATE_FILE, json.dumps(state, indent=2, sort_keys=True) + "\n")
