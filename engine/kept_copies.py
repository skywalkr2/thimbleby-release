"""Every copy of the workspace this computer knows of, for the person who forgets someone (design 5.2): what still holds
them, until when, and a fresh copy that takes the older ones' place.

Beside the dated backups, the workspace is copied aside when a restore replaces it (`before-restore/`), when the synced
folder's copy is taken or passed over (`handover-backups/`) and when an update has to be put back. Those are copies made
before a change that is hard to take back, so they go by the rule of those (`storage.backups.before_keep`), each kind
counted on its own. One is removed only once it is also older than a daily backup ever gets, so none goes before the day
a person was told."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from engine import app_update, backup, restore_in_app, updating
from engine.config.schema import BackupSettings
from engine.folders import remove as remove_folder

DAILY, BEFORE, UNCHECKED, AWAY = "daily", "before", "unchecked", "away"
RESTORE, HANDOVER, UPDATE, WAITING = "restore", "handover", "update", "waiting"


@dataclass(frozen=True)
class Aside:
    """One copy set aside in the workspace's own folder: its kind (restore or handover) and when it was made."""

    kind: str
    path: Path
    made_at: datetime


@dataclass(frozen=True)
class Group:
    """Copies of one kind in one place. `place` is empty for this computer; `until` is the day the last of them goes,
    None when newer ones replace them and nothing says when."""

    kind: str
    place: str
    made: list[str] = field(default_factory=list)
    until: str | None = None


def set_aside(ws: Any) -> list[Aside]:
    """The copies a restore or the synced folder set aside, oldest first. A restore's folder counts once its swap has
    finished; a name with no time in it is left alone."""
    handed = ws.private_dir / "handover-backups"
    found = [(RESTORE, p) for p in restore_in_app.kept_folders(ws)]
    found += [(HANDOVER, p) for p in (handed.iterdir() if handed.is_dir() else [])]
    dated = [Aside(kind, path, at) for kind, path in found if (at := _stamp(path.name)) is not None]
    return sorted(dated, key=lambda a: a.made_at)


def _stamp(name: str) -> datetime | None:
    found = re.match(r"(\d{8}T\d{6})", name)
    try:
        return datetime.strptime(found.group(1), "%Y%m%dT%H%M%S").replace(tzinfo=UTC) if found else None
    except ValueError:
        return None


def _age_out(settings: BackupSettings, keep: int) -> timedelta:
    """How old the oldest of `keep` daily backups gets before it is replaced."""
    return timedelta(hours=keep * settings.every_hours)


def prune(ws: Any, settings: BackupSettings, now: datetime) -> None:
    """Remove the set-aside copies beyond the newest `before_keep` of each kind, once they are older than any daily
    backup is kept."""
    old = now - _age_out(settings, max(settings.keep, settings.local_keep))
    for kind in (RESTORE, HANDOVER):
        mine = [a for a in set_aside(ws) if a.kind == kind]
        for aside in mine[: -settings.before_keep]:
            if aside.made_at < old:
                _remove(aside.path)


def _remove(path: Path) -> bool:
    """Delete a copy; whether it is gone."""
    if path.is_dir() and not path.is_symlink():
        remove_folder(path, ignore_errors=True)
    else:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            return False
    return not path.exists()


def _update_copies(ws: Any) -> list[Path]:
    """The database copied before the last update, and the one an update that was put back left."""
    kept = ws.db_path.with_name(updating.KEPT)
    folder = ws.private_dir / updating.FOLDER
    return [p for p in (folder, kept, Path(f"{kept}-wal")) if p.exists()]


def places(ws: Any, settings: BackupSettings) -> list[tuple[str, str, Path, int]]:
    """Each place backups go once: its key in the status, what it is called (empty for this computer), its folder and
    how many daily copies it keeps."""
    listed = [
        (t.path, backup.folder_label(t.path, t.label), Path(t.path).expanduser(), settings.keep)
        for t in settings.targets
    ]
    listed.append((backup.LOCAL_KEY, "", backup.local_folder(ws, settings), settings.local_keep))
    seen: set[Path] = set()
    return [x for x in listed if not ((real := x[2].resolve()) in seen or seen.add(real))]


def copies_in(ws: Any, base: Path) -> tuple[list[Path], list[Path]] | None:
    """This workspace's own copies in the folder and the ones whose owner can't be checked; None when the folder isn't
    there or doesn't answer."""
    try:
        return backup.owned_copies(base, ws) if base.is_dir() else None
    except OSError:
        return None


def groups(ws: Any, cfg: Any) -> list[Group]:
    """Every kept copy, by place and kind."""
    settings = cfg.storage.backups
    out: list[Group] = []
    for _key, place, base, keep in places(ws, settings):
        if (found := copies_in(ws, base)) is None:
            if place:
                out.append(Group(AWAY, place))
            continue
        mine, unchecked = found
        before = [p for p in mine if backup.made_before_a_change(p)]
        daily = [p for p in mine if p not in before]
        if daily:
            last = _made(daily)[-1:]
            until = (datetime.fromisoformat(last[0]) + _age_out(settings, keep)).isoformat() if last else None
            out.append(Group(DAILY, place, _made(daily), until if settings.automatic else None))
        if before:
            out.append(Group(BEFORE, place, _made(before)))
        if unchecked:
            out.append(Group(UNCHECKED, place, _made(unchecked)))
    aside = set_aside(ws)
    for kind in (RESTORE, HANDOVER):
        if made := [a.made_at.isoformat() for a in aside if a.kind == kind]:
            out.append(Group(kind, "", made))
    if copies := _update_copies(ws):
        times = sorted(datetime.fromtimestamp(p.stat().st_mtime, UTC).isoformat() for p in copies)
        out.append(Group(UPDATE, "", [times[-1]]))
    if (waiting := restore_in_app.pending(ws)) is not None:
        out.append(Group(WAITING, "", [waiting.made_at] if waiting.made_at else []))
    return out


def _made(copies: list[Path]) -> list[str]:
    return [at for p in copies if (at := backup.made_at(p.name)) is not None]


def renew(ws: Any, cfg: Any, now: datetime | None = None) -> list[Group]:
    """Make a fresh copy in every place, then delete the workspace's own older ones where the fresh one was made, and
    the ones set aside once any was. A place whose fresh copy failed or that isn't there keeps its older ones. Returns
    what still holds the workspace as it was before."""
    now = now or datetime.now(UTC)
    settings = cfg.storage.backups
    leave = backup.leaves_copies_made_elsewhere(ws)
    older = {
        key: [p for p in found[0] if not (leave and backup.made_elsewhere(p, ws))]
        for key, _place, base, _keep in places(ws, settings)
        if (found := copies_in(ws, base)) is not None
    }
    aside = [a.path for a in set_aside(ws)]
    if app_update.read_plan(ws) is None:  # an update that waits for its answer may still need its copy
        aside += _update_copies(ws)
    status = backup.run_everywhere(ws, cfg, now)
    fresh = [key for key in older if status.get(key, {}).get("last_success") == now.isoformat()]
    for key in fresh:
        for copy in older[key]:
            _remove(copy)
    if fresh or status.get(backup.LOCAL_KEY, {}).get("last_success") == now.isoformat():
        for path in aside:
            _remove(path)
    made = now.replace(microsecond=0)
    left = [replace(g, made=[m for m in g.made if datetime.fromisoformat(m) < made]) for g in groups(ws, cfg)]
    return [g for g in left if g.made or g.kind in (AWAY, WAITING)]
