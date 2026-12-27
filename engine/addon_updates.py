"""The newer versions of installed add-ons that Today offers, one offer for each release file.

What a catalog offers is read from the copy the app last kept, never from the network here, and compared with the
version on this computer. An offer goes once that version is installed, or when the person puts it off, which hides that
version and no newer one. Only a file that holds an add-on that is on, and that this app can install here, is offered;
the Add-ons screen lists the rest.
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine import packs
from engine.state_file import changing, write_whole

STATE_FILE = "addon-updates.json"

_lock = threading.Lock()
#: The kept catalogs as last read, with what they were read from, so a screen that asks often doesn't check them again.
_read: tuple[Any, list[packs.Feed]] | None = None


@dataclass(frozen=True)
class Update:
    """One release file with a newer version: the add-ons it updates (`ids`, the first installs the file), their names,
    and the version here and the one offered."""

    ids: tuple[str, ...]
    names: tuple[str, ...]
    have: str
    version: str


def _path(private_dir: Path) -> Path:
    return Path(private_dir) / STATE_FILE


def _put_off(private_dir: Path) -> dict[str, str]:
    try:
        data = json.loads(_path(private_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def _feeds(ws: Any, cfg: Any) -> list[packs.Feed]:
    global _read
    from engine.shipped import product

    facts = product()
    urls = packs.feed_urls(cfg, facts)
    path = Path(ws.private_dir) / packs.CACHE_FILE
    try:
        stat = path.stat()
    except OSError:
        return []
    trust = packs.trust_for(cfg, facts)
    key = (str(path), stat.st_mtime_ns, stat.st_size, tuple((url, trust(url)) for url in urls))
    with _lock:
        if _read is None or _read[0] != key:
            _read = (key, packs.kept_feeds(urls, Path(ws.private_dir), trust))
        return _read[1]


def installs_here(entry: packs.Entry) -> bool:
    """Whether the app can install this entry's file on this computer: it has one, it works with this version of the
    app, and every library it needs has a build that fits."""
    from engine import pack_install
    from engine.plugin_api import PLUGIN_API_VERSION

    if entry.release is None or packs.compatible(entry, PLUGIN_API_VERSION) is False:
        return False
    try:
        pack_install.select(entry.release.libraries)
    except pack_install.InstallError:
        return False
    return True


def offered(ws: Any, cfg: Any) -> list[Update]:
    """Every update there is to offer, put off or not."""
    from engine import pack_install
    from engine.config import ConfigError
    from engine.config.current import load_config_now
    from engine.legacy_names import addon_entry_points
    from engine.plugin_manifest import declared_plugins

    if cfg.server.mode != "local":
        return []
    try:
        now = load_config_now(ws.config_dir, env=dict(os.environ))
    except ConfigError:
        now = cfg
    feeds = _feeds(ws, now)
    if not any(feed.entries for feed in feeds):
        return []
    installed = {ep.name for ep in addon_entry_points(log_old=False)} - pack_install.removed_entries(ws.private_dir)
    on = installed & set(now.workspace.plugins.enabled)
    if not on:
        return []
    have = {m.name: m.version for m in declared_plugins(ws.config_dir, sorted(installed))}
    files: dict[str, list[packs.Entry]] = {}
    for feed in feeds:
        for entry in feed.entries:
            if entry.id in have and packs.newer(entry.version, have[entry.id]) and installs_here(entry):
                assert entry.release is not None
                files.setdefault(entry.release.sha256, []).append(entry)
    return [
        Update(
            ids=tuple(dict.fromkeys(e.id for e in entries)),
            names=tuple(dict.fromkeys(e.name for e in entries)),
            have=have[entries[0].id],
            version=entries[0].version,
        )
        for entries in files.values()
        if any(e.id in on for e in entries)
    ]


def shown(ws: Any, cfg: Any) -> list[Update]:
    """The updates Today offers: those the person hasn't put off."""
    found = offered(ws, cfg)
    later = _put_off(ws.private_dir) if found else {}
    return [update for update in found if later.get(update.ids[0]) != update.version]


def later(private_dir: Path, update: Update, on: bool = True) -> None:
    """Put this version off (a newer one is offered again); with `on` false, offer it again."""
    with changing(_path(private_dir)):
        state = _put_off(private_dir)
        for name in update.ids:
            if on:
                state[name] = update.version
            elif state.get(name) == update.version:
                state.pop(name)
        write_whole(_path(private_dir), json.dumps(state))
