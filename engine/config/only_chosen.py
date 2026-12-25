"""Once, for a workspace whose settings files hold every default as a value: only what was chosen stays a value.

A file made by an earlier version named every setting with its default, so everything counted as chosen: nothing
followed another setting, and a default improved later never arrived. At the first start on this version each value
that equals the default becomes the comment that shows the default (`yaml_edit`), unless the history of changes shows
the person chose it. A value that differs from the default is never touched, and neither is a file someone wrote by
hand: one that keeps comments of its own, or names only some of the settings. Each file is cleaned on its own. It is
kept as it was in the workspace's private folder first, and it is left alone unless the settings then read the same,
apart from those that now follow another (`automatic`); one that can't be cleaned holds back no other.
"""

from __future__ import annotations

import logging
import shutil
import tempfile
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from engine.config import automatic
from engine.config.loader import (
    MOVED_TO_RECORDS,
    RENAMED_KEYS,
    RETIRED_KEYS,
    Config,
    file_header,
    is_laid_over,
    load_config,
    shown_default,
)
from engine.config.schema import FILES
from engine.config.yaml_edit import comment_defaults, get_key, has_key, remove_key
from engine.state_file import write_whole
from engine.yaml_load import load_yaml

log = logging.getLogger(__name__)

#: Where the files as they were are kept, in the workspace's private folder.
KEPT = "settings-before"


def run(ws: Any, cfg: Config, store: Any, env: Mapping[str, str]) -> list[str]:
    """Clean the files that still hold every default, one by one, and take the result into `cfg`. Returns the names of
    the files changed; a file is changed once, because what marks it is gone afterwards."""
    held = {name: ws.config_dir / f"{name}.yaml" for name in FILES}
    before = {name: path.read_text(encoding="utf-8") for name, path in held.items() if path.exists()}
    waiting = {name: text for name, text in before.items() if _holds_every_default(name, text)}
    if not waiting:
        return []
    picked = chosen(change.data for change in store.read().list("setting_change"))
    kept = ws.private_dir / KEPT / datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    done: list[str] = []
    with tempfile.TemporaryDirectory(prefix="thimbleby-settings-") as folder:
        # Both readings are of the copy, so nothing that depends on where the workspace is can differ between them.
        trial = Path(folder) / "config"
        shutil.copytree(ws.config_dir, trial)
        was = now = load_config(trial, env=env)
        for name, text in waiting.items():
            try:
                clean = cleaned(name, text, picked)
                write_whole(trial / f"{name}.yaml", clean)
                read = load_config(trial, env=env)
                if unexpected := sorted(_changed(was, read) - automatic.followers()):
                    raise ValueError(f"these settings would read differently: {', '.join(unexpected)}")
                kept.mkdir(parents=True, exist_ok=True)
                write_whole(kept / f"{name}.yaml", text, mode=0o600)
                write_whole(held[name], clean)
            except Exception as err:  # this file stays as it was, and the others are still cleaned
                write_whole(trial / f"{name}.yaml", text)
                log.warning("Couldn't take the defaults out of %s.yaml; it is as it was: %s", name, err)
                continue
            now = read
            done.append(name)
    if done:
        changed = _changed(was, now)
        _take_in(cfg, now, changed)
        log.info(
            "Settings files now hold only what was chosen: %s; as they were: %s. Now following: %s",
            sorted(done), kept, sorted(changed),
        )  # fmt: skip
    return sorted(done)


def _changed(was: Config, now: Config) -> set[str]:
    """The settings that read differently."""
    old, new = ({k: v for k, v, _ in found.flat()} for found in (was, now))
    return {k for k in old.keys() | new.keys() if old.get(k) != new.get(k)}


def chosen(changes: Iterable[Mapping[str, Any]]) -> set[str]:
    """The settings the history of changes shows the person set and didn't put back to the default, by dotted key. A
    whole map saved at once counts for the entries that changed."""
    found: set[str] = set()
    for change in sorted(changes, key=lambda c: str(c.get("at") or "")):
        key = RENAMED_KEYS.get(str(change["key"]), str(change["key"]))
        before, after = change.get("before"), change.get("after")
        if change.get("is_default"):
            found = {k for k in found if k != key and not k.startswith(key + ".")}
        elif isinstance(after, Mapping):
            earlier = before if isinstance(before, Mapping) else {}
            found |= {f"{key}.{k}" for k, v in after.items() if k not in earlier or earlier[k] != v}
        else:
            found.add(key)
    return found


def cleaned(name: str, text: str, picked: set[str]) -> str:
    """One file's text with each value nobody chose, and that equals the default, shown as the default it is."""
    for old, new in RENAMED_KEYS.items():
        # A default kept under a setting's old name would still count as chosen for the new one.
        file, *path = old.split(".")
        new_file, *new_path = new.split(".")
        data = load_yaml(text) or {}
        default = get_key(FILES[new_file]().model_dump(mode="json"), new_path)
        if file == name and new not in picked and has_key(data, path) and get_key(data, path) == default:
            text = remove_key(text, path)
    raw = load_yaml(text) or {}
    data = raw
    for key in (*MOVED_TO_RECORDS, *RETIRED_KEYS, *RENAMED_KEYS):
        file, *path = key.split(".")
        if file == name:
            data = _without(data, path)
    paths: list[list[str]] = []
    shown: dict[tuple[str, ...], list[str]] = {}
    _defaults_in(raw, FILES[name].model_validate(data), FILES[name](), [name], picked, paths, shown)
    lines = comment_defaults(text, paths, shown).splitlines()
    if lines and lines[0].startswith("# ") and _OLD_HEADER in lines[0]:
        del lines[0]
    return "\n".join([*file_header(name), *lines]) + "\n"


#: What the first line of a file that holds every default says.
_OLD_HEADER = "every key has a default; delete a key to go back to it"


def _holds_every_default(name: str, text: str) -> bool:
    """Whether the app wrote this file with every default as a value: its first line says so, or it lost every comment
    when it was written again and still names most of its settings."""
    first = text.split("\n", 1)[0]
    if first.startswith(f"# {name}.yaml:"):
        return _OLD_HEADER in first
    if any(line.lstrip().startswith("#") for line in text.splitlines()):
        return False
    data = load_yaml(text)
    settings = _paths(FILES[name]())
    return isinstance(data, dict) and 2 * sum(has_key(data, path) for path in settings) > len(settings)


def _paths(default: BaseModel) -> list[list[str]]:
    found: list[list[str]] = []
    for key in type(default).model_fields:
        inner = getattr(default, key)
        found += [[key, *path] for path in _paths(inner)] if isinstance(inner, BaseModel) else [[key]]
    return found


def _without(data: dict[str, Any], path: list[str]) -> dict[str, Any]:
    if path[0] not in data:
        return data
    if len(path) == 1:
        return {k: v for k, v in data.items() if k != path[0]}
    inner = data[path[0]]
    return {**data, path[0]: _without(inner, path[1:])} if isinstance(inner, dict) else data


def _defaults_in(
    raw: Any,
    held: BaseModel,
    default: BaseModel,
    at: list[str],
    picked: set[str],
    paths: list[list[str]],
    shown: dict[tuple[str, ...], list[str]],
) -> None:
    """Collect the values in `raw` that equal the default and that nobody chose: whole settings, and single entries of
    a map laid over the shipped one (whose default is then shown whole)."""
    values, defaults = held.model_dump(mode="json"), default.model_dump(mode="json")
    for key, info in type(default).model_fields.items():
        if not isinstance(raw, dict) or key not in raw or (key == "version" and len(at) == 1):
            continue
        here = [*at, key]
        dotted = ".".join(here)
        inner, inner_default = getattr(held, key), getattr(default, key)
        if isinstance(inner, BaseModel) and isinstance(inner_default, BaseModel):
            _defaults_in(raw[key], inner, inner_default, here, picked, paths, shown)
        elif is_laid_over(info) and isinstance(raw[key], dict):
            mine = {k for k in picked if k == dotted or k.startswith(dotted + ".")}
            equal = [
                entry
                for entry in raw[key]
                if entry in defaults[key]
                and values[key].get(entry) == defaults[key][entry]
                and not any(k == dotted or f"{k}.".startswith(f"{dotted}.{entry}.") for k in mine)
            ]
            if raw[key] and len(equal) == len(defaults[key]) == len(raw[key]):
                paths.append(here[1:])
            elif equal:
                shown[tuple(here[1:])] = shown_default(key, defaults[key])
                paths += [[*here[1:], entry] for entry in equal]
        elif values[key] == defaults[key] and not any(k == dotted or k.startswith(dotted + ".") for k in picked):
            paths.append(here[1:])


def _take_in(cfg: Config, now: Config, changed: set[str]) -> None:
    """The settings in use as the cleaned files give them: only what follows another changed, and a setting given by a
    flag stays as it was started with."""
    for key in changed:
        if cfg.sources.get(key) == "flag":
            continue
        name, *path = key.split(".")
        holder, fresh = cfg.files[name], now.files[name]
        for part in path[:-1]:
            holder, fresh = getattr(holder, part), getattr(fresh, part)
        setattr(holder, path[-1], getattr(fresh, path[-1]))
    for key in [k for k, layer in cfg.sources.items() if layer == "file" and k not in now.sources]:
        del cfg.sources[key]
