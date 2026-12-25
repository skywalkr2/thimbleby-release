"""The archive folder the person picks where an Archive was refused for want of one (design 6.12): kept as that
mailbox's own setting, so the next Archive goes there too."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from engine import settings as config_screens
from engine.config.current import load_config_now

SETTING = "watch.sources"


def keep(ws: Any, cfg: Any, store: Any, source: str, folder: str, env: Mapping[str, str]) -> None:
    """Set a mailbox source's `archive_folder`, starting from its settings as the files hold them now."""
    read = config_screens.fingerprint(ws.config_dir)
    sources = [s.model_dump(mode="json") for s in load_config_now(ws.config_dir, env=env).watch.sources]
    entry = next(s for s in sources if s["id"] == source)
    if entry["settings"].get("archive_folder") == folder:
        return
    entry["settings"] = {**entry["settings"], "archive_folder": folder}
    config_screens.save(
        ws,
        cfg,
        store,
        changes={SETTING: sources},
        reset=[],
        read_fingerprint=read,
        env=dict(env),
        allow=(SETTING,),
    )
