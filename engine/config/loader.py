"""Layered config loading: built-in defaults, then config files, then environment variables, then command-line flags.

Each layer may set any key. The effective value of every key, and the layer it came from, is kept so that
`thimbleby config show` can explain it.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ValidationError
from pydantic.fields import FieldInfo

from engine.config import automatic
from engine.config.fill_ins import CANNOT_USE
from engine.config.schema import CURRENT_VERSIONS, FILES, FileModel
from engine.legacy_names import merged_env, private_dir
from engine.plain_errors import reason_of
from engine.secrets import with_own_kept
from engine.yaml_load import load_yaml

log = logging.getLogger(__name__)

ENV_PREFIX = "THIMBLEBY__"
LAYERS = ("default", "file", "env", "flag")


class ConfigError(Exception):
    """A config file or value can't be used. The message says which file and key, and why; it is for the terminal.
    `plain` says the same without a file name, key or command, for the screen."""

    def __init__(
        self,
        message: str,
        plain: str | None = None,
        reason: str | None = None,
        unknown: list[str] | None = None,
        keys: list[str] | None = None,
    ) -> None:
        super().__init__(message)
        #: Dotted keys of the values a file holds that can't be used; empty when the file as a whole can't be read.
        self.keys = keys or []
        #: Dotted keys a file holds that this version doesn't know (a workspace from a different version); empty when
        #: the problem is anything else. They are refused, never dropped.
        self.unknown = unknown or []
        self.plain = plain or "a setting has a value that isn't allowed"
        #: For a value a setting refused: what is allowed, as one sentence that names no setting (it is shown beside the
        #: setting's own field); None for any other problem.
        self.reason = reason

    @property
    def file(self) -> str | None:
        """The settings file the problem is in ("ui.yaml"), as the message names it; None when it names none."""
        found = re.match(r"(\w+)\.yaml\b", str(self))
        return found.group(0) if found and found.group(1) in FILES else None


@dataclass
class Config:
    """The effective configuration: one validated model per file, plus where each key's value came from."""

    files: dict[str, FileModel]
    sources: dict[str, str] = field(default_factory=dict)
    #: Values found under keys that moved to records (one source of truth), by dotted key; the app moves them at start.
    moved: dict[str, Any] = field(default_factory=dict)
    #: Old setting names still in use (a file, an environment variable or a flag), each with the name that replaces it.
    deprecated: dict[str, str] = field(default_factory=dict)
    #: Keys an earlier version wrote that no longer exist, set aside at load (see `RETIRED_KEYS`), by dotted key.
    retired: list[str] = field(default_factory=list)
    #: Texts a file holds that can't be filled in or used as a pattern, by dotted key, each with why: the default
    #: stands in for each (`engine.config.fill_ins`). A save that would leave one it changed here is refused.
    unusable: dict[str, str] = field(default_factory=dict)

    def __getattr__(self, name: str) -> Any:
        files = self.__dict__.get("files", {})
        if name in files:
            return files[name]
        raise AttributeError(name)

    def value(self, key: str) -> Any:
        """The effective value at a dotted key ("ai.content_levels"), a whole mapping included; None when unset."""
        name, _, rest = key.partition(".")
        model = self.files.get(name)
        if model is None:
            return None
        data: Any = model.model_dump(mode="json")
        for part in rest.split(".") if rest else []:
            if not isinstance(data, Mapping) or part not in data:
                return None
            data = data[part]
        return data

    def flat(self) -> list[tuple[str, Any, str]]:
        """Every key as (dotted path, value, layer), in file order."""
        rows: list[tuple[str, Any, str]] = []
        for name, model in self.files.items():
            for path, value in _flatten(model.model_dump(mode="json"), name):
                rows.append((path, value, self.sources.get(path, "default")))
        return rows


#: Keys whose data now lives on a record (one source of truth): the PM's name and aliases are on their person record.
MOVED_TO_RECORDS = ("workspace.user.full_name", "workspace.user.aliases")

#: Settings that moved to a new name, which may be in another file: an old file, environment variable or flag keeps
#: working for one release, and the value is read under the new name unless that is also set. `Config.deprecated`
#: names each old key found, so the screen can say so.
RENAMED_KEYS = {
    "ui.today.nudge_after_days": "ui.followups.question_after_days",
    "steward.chase_dated_days": "ui.followups.action_due_within_days",
    "steward.chase_undated_days": "ui.followups.undated_after_days",
    "ui.handled_rows_shown": "ui.list_rows",
    "ui.since_rows_shown": "ui.list_rows",
    "ui.open_rows_shown": "ui.list_rows",
}


#: Settings an earlier version wrote that no longer exist and have no replacement: the value is set aside at load, the
#: key is listed in `Config.retired`, and the file is left as it is. This is the only way a key a file holds is not
#: validated; any other key the schema doesn't know is refused (`ConfigError.unknown`). Each change that removes a
#: setting adds it here.
RETIRED_KEYS: tuple[str, ...] = (
    "dispatch.knowledge.corroborate_messages",
    "dispatch.knowledge.proposals_expire_days",
    "language.secrets.adverb_words",
    "language.secrets.after_words",
    "language.secrets.any_words",
    "language.secrets.correction_words",
    "language.secrets.digit_words",
    "language.secrets.doer_words",
    "language.secrets.doubt_words",
    "language.secrets.group_words",
    "language.secrets.into_words",
    "language.secrets.knowing_words",
    "language.secrets.not_giving_words",
    "language.secrets.reason_words",
    "language.secrets.state_words",
    "language.secrets.time_words",
    "language.secrets.with_words",
    "steward.attention.importance.catch_up",
    "steward.attention.importance.learned",
    "steward.attention.new_questions_per_day",
    "steward.questions_lapse_days",
    "ui.handled_groups_shown",
)


def _retire_keys(raw: dict[str, dict[str, Any]]) -> list[str]:
    """Set aside each retired key present in the files' contents `raw`; returns the ones found."""
    found: list[str] = []
    for key in RETIRED_KEYS:
        file, *path = key.split(".")
        holder: Any = raw.get(file)
        for part in path[:-1]:
            holder = holder.get(part) if isinstance(holder, dict) else None
        if isinstance(holder, dict) and path[-1] in holder:
            holder.pop(path[-1])
            found.append(key)
    return found


def _rename_keys(raw: dict[str, dict[str, Any]], deprecated: dict[str, str]) -> None:
    """Move each key in the files' contents `raw` that has a new name to it, unless the new name is set, and note it."""
    for old, new in RENAMED_KEYS.items():
        old_file, *old_path = old.split(".")
        new_file, *new_path = new.split(".")
        holder: Any = raw.get(old_file)
        for part in old_path[:-1]:
            holder = holder.get(part) if isinstance(holder, dict) else None
        if not isinstance(holder, dict) or old_path[-1] not in holder:
            continue
        value = holder.pop(old_path[-1])
        deprecated[old] = new
        target = raw.setdefault(new_file, {})
        for part in new_path[:-1]:
            target = target.setdefault(part, {})
        target.setdefault(new_path[-1], value)


def _current_key(key: str, deprecated: dict[str, str]) -> str:
    """A key as it is named now: an old name set in the environment or by a flag is read under the new one."""
    if key in RENAMED_KEYS:
        deprecated[key] = RENAMED_KEYS[key]
        return RENAMED_KEYS[key]
    return key


def load_config(
    config_dir: Path | None,
    *,
    env: Mapping[str, str] | None = None,
    flags: Mapping[str, Any] | None = None,
) -> Config:
    """Build the effective config. `flags` maps dotted keys (e.g. "server.port") to values from the command line."""
    env = os.environ if env is None else env
    raw: dict[str, dict[str, Any]] = {}
    sources: dict[str, str] = {}

    moved: dict[str, Any] = {}
    for name in FILES:
        data: dict[str, Any] = {}
        if config_dir is not None:
            path = config_dir / f"{name}.yaml"
            if path.exists():
                data = _read_yaml(path)
                _check_version(name, data, path)
                for key in MOVED_TO_RECORDS:
                    file, *rest = key.split(".")
                    holder = data if file == name else None
                    for part in rest[:-1]:
                        holder = holder.get(part) if isinstance(holder, dict) else None
                    if isinstance(holder, dict) and rest[-1] in holder:
                        moved[key] = holder.pop(rest[-1])
                for key, _ in _flatten(data, name):
                    sources[key] = "file"
        raw[name] = data

    deprecated: dict[str, str] = {}
    _rename_keys(raw, deprecated)
    retired = _retire_keys(raw)
    for old, new in deprecated.items():
        sources.pop(old, None)
        sources[new] = "file"

    for key, value in _env_values(env).items():
        key = _current_key(key, deprecated)
        _set_dotted(raw, key, value)
        sources[key] = "env"

    for key, value in (flags or {}).items():
        if value is None:
            continue
        key = _current_key(key, deprecated)
        _set_dotted(raw, key, value)
        sources[key] = "flag"

    if config_dir is not None:
        # A renamed, moved or copied workspace reads its own kept keys, whatever folder they were in when kept.
        kept = private_dir(config_dir.parent)
        raw = {name: with_own_kept(data, kept) for name, data in raw.items()}
    automatic.apply(raw, sources)
    for name, model in FILES.items():
        _lay_over_shipped(raw[name], model())
    files: dict[str, FileModel] = {}
    unusable: dict[str, str] = {}
    for name, model in FILES.items():
        files[name] = _validated(name, model, raw[name], unusable)
    for key in unusable:
        sources = {k: layer for k, layer in sources.items() if k != key and not k.startswith(key + ".")}
        log.warning("%s can't be used, so the default stands: %s", key, unusable[key])
    cfg = Config(files=files, sources=sources, moved=moved, deprecated=deprecated, retired=retired, unusable=unusable)
    from engine.config.stages import validate_declared
    from engine.mailbox_parts import follow

    validate_declared(cfg, config_dir)
    follow(cfg)
    return cfg


def defaults() -> dict[str, FileModel]:
    """A fresh default model for every config file."""
    return {name: model() for name, model in FILES.items()}


def render_default_file(name: str, values: FileModel | None = None) -> str:
    """The YAML text of a new config file: every setting's description and default as comments, and as values only the
    format version and what `values` holds that differs from the default. A default written as a value would count as
    chosen, so nothing could follow another setting any more."""
    model = FILES[name]
    default = model()
    lines, _ = _render_model(values if values is not None else default, default, "")
    return "\n".join([*file_header(name), *lines]) + "\n"


def file_header(name: str) -> list[str]:
    """The lines a config file starts with: how it shows what was chosen and what is only the default."""
    return [
        f"# {name}.yaml: only what was chosen here is a value. Every other setting is listed with what it does and,",
        '# written "#name: value", the default it had when this file was made. To choose one, take the # away in front',
        "# of its name and in front of the name of each group above it. To go back to a default, delete the value.",
    ]


def shown_default(key: str, value: Any) -> list[str]:
    """A setting's default as the comment lines a config file shows it in."""
    return ["#" + line for line in _value_lines(key, value)]


# ---- internals -------------------------------------------------------------------------------------------------------


def _validated(name: str, model: type[FileModel], raw: dict[str, Any], unusable: dict[str, str]) -> FileModel:
    """The file's settings. A text that can't be filled in or used as a pattern is taken out, so its default stands,
    and noted in `unusable`; any other problem is a ConfigError."""
    try:
        return model.model_validate(raw)
    except ValidationError as err:
        found = [item for item in err.errors() if item["type"] == CANNOT_USE]
        if not found or len(found) < err.error_count():
            raise _describe(name, err) from None
    raw = copy.deepcopy(raw)
    for item in found:
        *parents, last = item["loc"]
        holder: Any = raw
        for part in parents:
            holder = holder[part]
        del holder[last]
        unusable[".".join([name, *(str(part) for part in item["loc"])])] = reason_of(item)
    return _validated(name, model, raw, unusable)


def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        data = load_yaml(path.read_text(encoding="utf-8"))
    except (yaml.YAMLError, UnicodeError) as err:
        raise ConfigError(f"{path.name}: not valid YAML ({err})", "your settings aren't written correctly") from None
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ConfigError(f"{path.name}: the top level must be a set of keys", "your settings aren't laid out right")
    return data


def _check_version(name: str, data: dict[str, Any], path: Path) -> None:
    version = data.get("version", 1)
    if not isinstance(version, int):
        raise ConfigError(f"{path.name}: version must be a whole number", "a setting's version isn't a number")
    if version > CURRENT_VERSIONS[name]:
        raise ConfigError(
            f"{path.name} is version {version}, newer than this program understands "
            f"({CURRENT_VERSIONS[name]}). Upgrade the program before using this workspace.",
            "your settings are from a newer version of the app; update the app before using this workspace",
        )


def _env_values(env: Mapping[str, str]) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for key, text in merged_env(env).items():
        if not key.startswith(ENV_PREFIX):
            continue
        parts = [p.lower() for p in key[len(ENV_PREFIX) :].split("__") if p]
        if len(parts) < 2 or parts[0] not in FILES:
            continue
        values[".".join(parts)] = load_yaml(text) if text != "" else ""
    return values


def _set_dotted(raw: dict[str, dict[str, Any]], dotted: str, value: Any) -> None:
    name, *path = dotted.split(".")
    if name not in raw:
        raise ConfigError(f"unknown config file in {dotted!r}")
    node = raw[name]
    for part in path[:-1]:
        child = node.get(part)
        if not isinstance(child, dict):
            child = {}
            node[part] = child
        node = child
    node[path[-1]] = value


def _flatten(data: Mapping[str, Any], prefix: str) -> list[tuple[str, Any]]:
    rows: list[tuple[str, Any]] = []
    for key, value in data.items():
        path = f"{prefix}.{key}"
        if isinstance(value, Mapping) and value:
            rows += _flatten(value, path)
        else:
            rows.append((path, value))
    return rows


def plain_label(description: str) -> str:
    """What to call a setting on screen: the first sentence of its description, minus any parenthetical."""
    first = re.split(r"(?<=[.!?])\s+", description.strip())[0].rstrip(".!?")
    return re.sub(r"\s*\([^)]*\)", "", first).strip()


def field_label(model: type[BaseModel], loc: Iterable[Any]) -> str | None:
    """The plain label of the setting a validation error points at (the innermost field known by name), or None."""
    current: Any = model
    label = None
    for part in loc:
        fields = getattr(current, "model_fields", None)
        if not fields or part not in fields:
            break
        info = fields[part]
        label = plain_label(info.description) if info.description else label
        current = info.annotation
    return label or None


def refusal_parts(model: type[BaseModel], err: ValidationError) -> tuple[str | None, str]:
    """The setting a validation error points at, as it is labelled, and what is allowed for it."""
    first = err.errors()[0]
    return field_label(model, first["loc"]), reason_of(first)


def refusal_text(model: type[BaseModel], err: ValidationError) -> str:
    """A validation error as one sentence for the screen: which setting, and what is wrong with its value."""
    label, reason = refusal_parts(model, err)
    more = f" ({len(err.errors()) - 1} more)" if len(err.errors()) > 1 else ""
    return (f"“{label}” isn't allowed: {reason}" if label else f"a setting isn't allowed: {reason}") + more


def _describe(name: str, err: ValidationError) -> ConfigError:
    problems = []
    unknown = []
    for item in err.errors():
        where = ".".join(str(p) for p in item["loc"]) or "(file)"
        problems.append(f"{name}.{where}: {item['msg']}")
        if item["type"] == "extra_forbidden":
            unknown.append(f"{name}.{where}")
    return ConfigError(
        f"{name}.yaml has problems:\n  " + "\n  ".join(problems),
        plain=refusal_text(FILES[name], err),
        reason=refusal_parts(FILES[name], err)[1],
        unknown=unknown if len(unknown) == len(problems) else [],
        keys=[p.split(": ", 1)[0] for p in problems],
    )


def _render_model(instance: BaseModel, default: BaseModel, pad: str) -> tuple[list[str], bool]:
    """The lines of a group of settings, and whether any of them is a value rather than a shown default."""
    lines: list[str] = []
    chosen = False
    held, plain = instance.model_dump(mode="json"), default.model_dump(mode="json")
    for key, info in type(default).model_fields.items():
        if info.description:
            lines.append(f"{pad}# {info.description}")
        inner, inner_default = getattr(instance, key), getattr(default, key)
        if isinstance(inner, BaseModel) and isinstance(inner_default, BaseModel):
            inside, here = _render_model(inner, inner_default, pad + "  ")
            lines += [f"{pad}{'' if here else '#'}{key}:", *inside]
        elif key == "version" and not pad:
            here = True
            lines.append(f"{key}: {held[key]}")
        else:
            here = held[key] != plain[key]
            value = held[key]
            if here and is_laid_over(info):
                value = {k: v for k, v in value.items() if k not in plain[key] or v != plain[key][k]}
            lines += [pad + line for line in shown_default(key, plain[key])]
            lines += [pad + line for line in _value_lines(key, value)] if here else []
        chosen = chosen or here
    return lines, chosen


def _value_lines(key: str, value: Any) -> list[str]:
    if isinstance(value, (dict, list)) and value:
        return yaml.safe_dump({key: value}, sort_keys=False, default_flow_style=None).rstrip("\n").splitlines()
    return [f"{key}: {json.dumps(value, ensure_ascii=False)}"]


def is_laid_over(info: FieldInfo) -> bool:
    """Whether a map's entries are laid over the shipped ones, so a file that names one leaves the others as they are
    (`json_schema_extra={"laid_over": True}`)."""
    return isinstance(info.json_schema_extra, dict) and info.json_schema_extra.get("laid_over") is True


def _lay_over_shipped(raw: Any, default: BaseModel) -> None:
    """Fill, in the maps the schema marks so, each shipped entry (or part of one) the layers don't name: a check, a
    limit or a tier is off or gone only where a file says so, never because another one was changed."""
    if not isinstance(raw, dict):
        return
    for key, info in type(default).model_fields.items():
        if key not in raw:
            continue
        inner = getattr(default, key)
        if isinstance(inner, BaseModel):
            _lay_over_shipped(raw[key], inner)
        elif is_laid_over(info) and isinstance(raw[key], dict):
            raw[key] = _over(default.model_dump(mode="json")[key], raw[key])


def _over(shipped: dict[str, Any], named: Mapping[str, Any]) -> dict[str, Any]:
    """`named` laid over `shipped`, entry by entry; an entry that is itself a mapping, part by part."""
    found = dict(shipped)
    for key, value in named.items():
        held = found.get(key)
        found[key] = _over(held, value) if isinstance(held, dict) and isinstance(value, Mapping) else value
    return found
