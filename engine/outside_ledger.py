"""What the app keeps outside the ledger, as one comparable value: the small state files (an account's pause, a step of
setup, an update waiting) and the settings files. `Events.wrote` compares it to know that a change was only to records,
which the ledger names, before it lets the screens read only those (design 6.28)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from engine.storage import quiet_reads

#: State files whose change is no news for a screen: they are written as part of ordinary work (what is out with a
#: service now, who is signed in, that the app is running, what was already told, which stored keys are the workspace's,
#: where the workspace was last opened, the logs). Any other file counts, so
#: a new one is never missed.
NOT_NEWS = frozenset(
    {
        "ai-in-flight.json",
        "ai-settings-seen.json",
        "content.log",
        "export.json",
        "kept-secrets.json",
        "notified.json",
        "notified_mail.json",
        "question-days.json",
        "run_mark.json",
        "running.json",
        "sessions.json",
        "slow-screens-reported.json",
        "thimbleby.log",
        "workspace-id",
        "workspace-place",
    }
)
#: Endings of files that are not the app's state: the store itself (the ledger speaks for it), locks, logs and
#: half-written files.
_NOT_STATE = (".db", ".db-wal", ".db-shm", ".db-journal", ".lock", ".tmp", ".log")


def stamp(*folders: Path) -> frozenset[tuple[Any, ...]]:
    """The files directly in these folders with when and how large each was last written. A folder or file that can't
    be looked at is left out."""
    found: set[tuple[Any, ...]] = set()
    for folder in folders:
        try:
            entries = list(folder.iterdir())
        except OSError:
            continue
        for path in entries:
            if path.name in NOT_NEWS or path.name.endswith(_NOT_STATE) or path.name.startswith("."):
                continue
            try:
                about = path.stat()
            except OSError:
                continue
            found.add((str(path), about.st_mtime_ns, about.st_size, about.st_ino))
    return frozenset(found)


def look(ws: Any, store: Any) -> tuple[int, frozenset[tuple[Any, ...]], str | None]:
    """Where the ledger stands, what the files outside it are, and when a source was last read with nothing new."""
    view = store.read()
    return view.ledger_position(), stamp(ws.private_dir, ws.config_dir), quiet_reads.position(view)
