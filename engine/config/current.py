"""The settings as the files hold them now, read again only when something they depend on changed.

Reading them parses every settings file and finds the installed add-ons, which is most of what a screen's answer
costs on a slow computer, and one answer asks several times. A read is kept while the files' contents, the
environment variables that override a setting and the workspace's own add-on manifests are as they were. Every
`KEEP_SECONDS` the installed add-ons are looked at again, so one installed meanwhile is found; the files are parsed
again only if the add-ons are not the same. A settings problem is never kept."""

from __future__ import annotations

import contextlib
import hashlib
import os
import threading
import time
from collections.abc import Mapping
from pathlib import Path

from engine.config.loader import Config, load_config
from engine.legacy_names import ENV_PREFIX, OLD_ENV_PREFIX

#: How long a read is kept at most when nothing it depends on changed.
KEEP_SECONDS = 5.0

_lock = threading.Lock()
_kept: dict[str, tuple[str, float, Config, tuple[str, ...]]] = {}
#: One lock per folder, held while its settings are read, so reads that arrive together after a read has expired wait
#: for the one that is building them and share it, instead of each reading every file again at once.
_building: dict[str, threading.Lock] = {}


def _signature(config_dir: Path, env: Mapping[str, str]) -> str:
    digest = hashlib.sha256()
    for path in sorted(config_dir.rglob("*.yaml")):
        digest.update(str(path.relative_to(config_dir)).encode())
        try:
            digest.update(path.read_bytes())
        except OSError:
            digest.update(b"-")
    for key in sorted(k for k in env if k.startswith((ENV_PREFIX, OLD_ENV_PREFIX))):
        digest.update(f"{key}={env[key]}".encode())
    for path in sorted((config_dir.parent / "plugins").glob("*/plugin.yaml")):
        try:
            stat = path.stat()
        except OSError:
            continue
        digest.update(f"{path.parent.name}:{stat.st_mtime_ns}:{stat.st_size}".encode())
    return digest.hexdigest()


def _installed() -> tuple[str, ...]:
    """The installed add-ons as they are named and versioned now (what the check of declared plugins reads)."""
    from engine.legacy_names import addon_entry_points

    return tuple(
        sorted(
            f"{ep.name}={ep.value}@{getattr(getattr(ep, 'dist', None), 'version', '')}"
            for ep in addon_entry_points(log_old=False)
        )
    )


def load_config_now(config_dir: Path, *, env: Mapping[str, str]) -> Config:
    """The effective settings, as `load_config` builds them, without building them again for an unchanged folder.
    Callers that find nothing kept at the same moment build them once between them."""
    key = str(config_dir)
    with _lock:
        building = _building.setdefault(key, threading.Lock())
    with building:
        signature = _signature(config_dir, env)
        now = time.monotonic()
        with _lock:
            held = _kept.get(key)
        if held and held[0] == signature:
            if now - held[1] < KEEP_SECONDS:
                return held[2]
            installed = _installed()
            if installed == held[3]:  # the files and the add-ons are as they were: the same settings, looked at again
                with _lock:
                    _kept[key] = (signature, time.monotonic(), held[2], installed)
                return held[2]
        installed = _installed()
        cfg = load_config(config_dir, env=dict(env))
        with _lock:
            _kept[key] = (signature, time.monotonic(), cfg, installed)
        return cfg


def warm(config_dir: Path) -> None:
    """Read the settings once as a start finishes, so the first screen a person opens is not the one that pays for it. A
    settings problem is left for the first read to report."""
    # Whatever is wrong with them is reported by the read that needs them.
    with contextlib.suppress(Exception):
        load_config_now(config_dir, env=os.environ)
