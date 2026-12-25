"""Changing one key in a config file's text while keeping its comments and layout.

Keys written in block style (`key: value` on its own line, children indented below) are edited in place: a value is
replaced on its line, a missing key is added at the end of its parent, and a removed key takes its children with it.
A value inside a one-line `{...}` mapping is changed by writing that mapping again. Only what can be done neither way
falls back to rewriting the file from its data, which keeps the values and the lines at the top but no other comment.
The result is always checked by reading it back.

A file may show a setting's default without setting it, as a commented line with no space after the `#`:

    #user:
      # The time zone of your day.
      #timezone: "UTC"

`# ` starts an explanation; `#timezone:` is the default (the lines of a longer one follow as `#  ` or `#- `). Setting
such a key puts its value on the line below its default and takes the `#` from the groups above it; removing it takes
the value away and leaves the default, and a group with no value left is commented again.
"""

from __future__ import annotations

import copy
import itertools
import json
import re
from collections.abc import Callable
from typing import Any

import yaml

from engine.yaml_load import load_yaml

_KEY = re.compile(r"^(?P<indent> *)(?P<key>[A-Za-z0-9_./-]+|\"[^\"]*\"|'[^']*'):(?P<rest>(?: .*)?)$")
#: A default the file shows without setting it: `#key: value`, with no space after the `#`.
_SHOWN = re.compile(r"^(?P<indent> *)#(?P<key>[A-Za-z0-9_./-]+):(?P<rest>(?: .*)?)$")
_MISSING = object()


class _Fallback(Exception):
    pass


def set_key(text: str, path: list[str], value: Any) -> str:
    """The file's text with the key at `path` set to `value`."""
    data = load_yaml(text) or {}
    expected = copy.deepcopy(data)
    _set(expected, path, value)
    # The key itself, or else the nearest mapping around it that can be written again on its own line.
    for depth in range(len(path), 0, -1):
        result = _set_at(text, path[:depth], expected)
        if result is not None:
            return result
    return _rewritten(text, expected)


def remove_key(text: str, path: list[str]) -> str:
    """The file's text without the key at `path` (so it goes back to its default). A missing key changes nothing."""
    data = load_yaml(text) or {}
    expected = copy.deepcopy(data)
    if not _remove(expected, path):
        return text
    result = _checked(lambda: _remove_lines(text.splitlines(), path), *_without_emptied(expected, path))
    if result is not None:
        return result
    for depth in range(len(path) - 1, 0, -1):
        result = _set_at(text, path[:depth], expected)
        if result is not None:
            return result
    return _rewritten(text, expected)


def names_key(text: str, path: list[str]) -> bool:
    """Whether the file names the key at `path`: as a value, or as a default it shows without setting."""
    if has_key(load_yaml(text) or {}, path):
        return True
    lines = text.splitlines()
    start, end, indent = 0, len(lines), 0
    for part in path[:-1]:
        at = _find(lines, start, end, indent, part)
        at = _find_shown(lines, start, end, indent, part) if at is None else at
        if at is None:
            return False
        end = _block_end(lines, at, indent)
        start, indent = at + 1, _child_indent(lines, at + 1, end, indent)
    return _find_shown(lines, start, end, indent, path[-1]) is not None


def show_default(text: str, path: list[str], value: Any) -> str:
    """The file's text naming the key at `path` with its default, without setting it. A key the file already names, or
    a file whose groups can't take a line, is left as it is."""
    if names_key(text, path):
        return text
    data = load_yaml(text) or {}

    def shown() -> list[str]:
        lines = text.splitlines()
        start, end, indent = 0, len(lines), 0
        for part in path[:-1]:
            at = _find(lines, start, end, indent, part)
            at = _find_shown(lines, start, end, indent, part) if at is None else at
            if at is None:
                at = _end_of(lines, start, end)
                lines.insert(at, " " * indent + f"#{_quote(part)}:")
                end += 1
            parsed = _key_of(lines[at])
            if parsed is not None and parsed[2].strip() and not parsed[2].strip().startswith("#"):
                raise _Fallback
            end = _block_end(lines, at, indent)
            start, indent = at + 1, _child_indent(lines, at + 1, end, indent)
        lines.insert(_end_of(lines, start, end), " " * indent + f"#{_quote(path[-1])}: {_value_text(value)}")
        return lines

    return _checked(shown, data) or text


def comment_defaults(text: str, paths: list[list[str]], shown: dict[tuple[str, ...], list[str]]) -> str:
    """The file's text with each value at `paths` turned into the default it shows. A path in `shown` (a mapping whose
    entries are laid over the shipped ones) is written again: those lines, its whole default, then its entries that
    `paths` doesn't name. A group written on one line becomes a comment when nothing in it stays, and is written again
    with what stays otherwise."""
    expected = load_yaml(text) or {}
    for path in paths:
        _remove(expected, path)
    _prune(expected, [*paths, *[[*key, ""] for key in shown]])
    lines = text.splitlines()
    whole: set[tuple[str, ...]] = set()  # groups on one line, dealt with as a whole
    for path in [*map(list, shown), *paths]:
        group = _one_line_group(lines, path)
        if group is None or tuple(group) in whole or tuple(group) in shown:
            continue  # one in `shown` is written again below, however it stands now
        whole.add(tuple(group))
        if has_key(expected, group):
            lines = _set_lines(lines, group, get_key(expected, group))
        else:
            _comment_out(lines, group)
    settled = lambda path: any(tuple(path[:depth]) in whole for depth in range(1, len(path)))  # noqa: E731
    for key, default in shown.items():
        if settled(key):
            continue
        lines, start, end, indent = _locate_parent(lines, list(key), create=False)
        at = _find(lines, start, end, indent, key[-1])
        if at is None:
            raise ValueError(".".join(key))
        # The whole default as a comment, then only the entries that stay, one to a line.
        kept = get_key(expected, list(key))
        named = (
            [f"  {_quote(str(k))}: {_value_text(v)}" for k, v in kept.items()] if has_key(expected, list(key)) else []
        )
        block = [*default, *([f"{_quote(key[-1])}:", *named] if named else [])]
        lines[at : _content_end(lines, at, _block_end(lines, at, indent))] = [" " * indent + line for line in block]
        _comment_emptied(lines, list(key))
    for path in paths:
        if tuple(path[:-1]) not in shown and not settled(path):
            _comment_out(lines, path)
    result = "\n".join(lines) + "\n"
    if (load_yaml(result) or {}) != expected:
        raise ValueError("the file reads differently once its defaults are comments")
    return result


def _one_line_group(lines: list[str], path: list[str]) -> list[str] | None:
    """The outermost group above `path` whose settings are written after its name (`group: {setting: 1}`)."""
    start, end, indent = 0, len(lines), 0
    for depth, part in enumerate(path[:-1], start=1):
        at = _find(lines, start, end, indent, part)
        if at is None:
            return None
        parsed = _key_of(lines[at])
        if parsed is not None and parsed[2].strip() and not parsed[2].strip().startswith("#"):
            return path[:depth]
        end = _block_end(lines, at, indent)
        start, indent = at + 1, _child_indent(lines, at + 1, end, indent)
    return None


def _comment_out(lines: list[str], path: list[str]) -> None:
    """Turn the key at `path`, with all that is under it, into the default it shows."""
    _, start, end, indent = _locate_parent(lines, path, create=False)
    at = _find(lines, start, end, indent, path[-1])
    if at is None:
        return
    for i in range(at, _content_end(lines, at, _block_end(lines, at, indent))):
        lines[i] = lines[i][:indent] + "#" + lines[i][indent:] if lines[i].strip() else lines[i]
    _comment_emptied(lines, path)


def get_key(data: Any, path: list[str]) -> Any:
    """The value at `path` in loaded data, or a marker for missing (see `has_key`)."""
    for part in path:
        if not isinstance(data, dict) or part not in data:
            return _MISSING
        data = data[part]
    return data


def has_key(data: Any, path: list[str]) -> bool:
    return get_key(data, path) is not _MISSING


# ---- checking ------------------------------------------------------------------------------------------------------


def _checked(edit: Callable[[], list[str]], *expected: Any) -> str | None:
    """The text an edit gives, when it reads back as one of the values `expected`; None otherwise."""
    try:
        result = "\n".join(edit()) + "\n"
        return result if (load_yaml(result) or {}) in expected else None
    except (_Fallback, yaml.YAMLError):
        return None


def _set_at(text: str, path: list[str], expected: Any) -> str | None:
    """The text with the key at `path` written as `expected` holds it, when the whole then reads as `expected`."""
    return _checked(lambda: _set_lines(text.splitlines(), path, get_key(expected, path)), expected)


def _rewritten(text: str, data: Any) -> str:
    """The file written again from its data, under the comment lines it started with."""
    top = list(itertools.takewhile(lambda line: line.startswith("# "), text.splitlines()))
    return "".join(f"{line}\n" for line in top) + yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


def _without_emptied(data: dict[str, Any], path: list[str]) -> list[dict[str, Any]]:
    """`data`, and `data` without each group above `path` that holds nothing any more, one more at a time."""
    found = [data]
    for depth in range(len(path) - 1, 0, -1):
        if get_key(found[-1], path[:depth]) != {}:
            break
        smaller = copy.deepcopy(found[-1])
        _remove(smaller, path[:depth])
        found.append(smaller)
    return found


def _prune(data: dict[str, Any], paths: list[list[str]]) -> None:
    """Drop the groups above `paths` that hold nothing any more."""
    for path in paths:
        for depth in range(len(path) - 1, 0, -1):
            if get_key(data, path[:depth]) == {}:
                _remove(data, path[:depth])


# ---- data ------------------------------------------------------------------------------------------------------------


def _set(data: dict[str, Any], path: list[str], value: Any) -> None:
    for part in path[:-1]:
        child = data.get(part)
        if not isinstance(child, dict):
            child = {}
            data[part] = child
        data = child
    data[path[-1]] = value


def _remove(data: dict[str, Any], path: list[str]) -> bool:
    for part in path[:-1]:
        if not isinstance(data.get(part), dict):
            return False
        data = data[part]
    if path[-1] not in data:
        return False
    del data[path[-1]]
    return True


# ---- lines -----------------------------------------------------------------------------------------------------------


def _significant(line: str) -> bool:
    stripped = line.strip()
    return bool(stripped) and not stripped.startswith("#")


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _key_of(line: str) -> tuple[int, str, str] | None:
    match = _KEY.match(line)
    if match is None:
        return None
    key = match["key"]
    if key[0] in "\"'":
        key = key[1:-1]
    return len(match["indent"]), key, match["rest"]


def _shown_key(line: str) -> tuple[int, str, str] | None:
    """The indent, key and rest of a line that shows a default without setting it."""
    match = _SHOWN.match(line)
    return (len(match["indent"]), match["key"], match["rest"]) if match else None


def _shown_end(lines: list[str], at: int) -> int:
    """One past the last line of the default shown at `at`: a longer one goes on in `#  ` and `#- ` lines."""
    pad = " " * _indent(lines[at]) + "#"
    end = at + 1
    while end < len(lines) and (lines[end].startswith((pad + "  ", pad + "- ")) or lines[end] == pad + "-"):
        end += 1
    return end


def _shown_group(lines: list[str], at: int) -> bool:
    """Whether the commented line at `at` is a group's name, whose settings are the lines below it."""
    shown = _shown_key(lines[at])
    return shown is not None and not shown[2].strip() and _shown_end(lines, at) == at + 1


def _shown_above(lines: list[str], start: int, at: int, indent: int, key: str) -> bool:
    """Whether the lines right above `at` are the default of `key`."""
    found = _find_shown(lines, start, at, indent, key)
    return found is not None and not _shown_group(lines, found) and _shown_end(lines, found) == at


def _structural(line: str) -> bool:
    return _significant(line) or _shown_key(line) is not None


def _end_of(lines: list[str], start: int, end: int) -> int:
    """Where a new line goes at the end of the block in [start, end): after its last value or shown default, so
    trailing comments stay where they are."""
    last = start
    for i in range(start, end):
        if _significant(lines[i]):
            last = i + 1
        elif _shown_key(lines[i]) is not None:
            last = _shown_end(lines, i)
    return last


def _block_end(lines: list[str], start: int, indent: int) -> int:
    """The first line after `start` that holds or shows a key and is indented `indent` or less (the end of its block). A
    list item at the key's own indent (`key:` then `- item` below it, as many writers lay lists out) is in the block."""
    for i in range(start + 1, len(lines)):
        line = lines[i]
        if not _structural(line) or _indent(line) > indent:
            continue
        if _indent(line) == indent and line.lstrip(" ").startswith(("- ", "-\t")) or line.strip() == "-":
            continue
        return i
    return len(lines)


def _content_end(lines: list[str], start: int, end: int) -> int:
    """One past the last significant line in [start, end): blank lines and comments after a block stay put."""
    last = max((i for i in range(start, end) if _significant(lines[i])), default=start - 1)
    return last + 1


def _child_indent(lines: list[str], start: int, end: int, indent: int) -> int:
    """The indent of the keys in the block between start and end, held or shown; two more than `indent` when it has
    none."""
    return next((_indent(lines[i]) for i in range(start, end) if _structural(lines[i])), indent + 2)


def _find_shown(lines: list[str], start: int, end: int, indent: int, key: str) -> int | None:
    for i in range(start, end):
        shown = _shown_key(lines[i])
        if shown is not None and shown[0] == indent and shown[1] == key:
            return i
    return None


def _find(lines: list[str], start: int, end: int, indent: int, key: str) -> int | None:
    for i in range(start, end):
        if not _significant(lines[i]) or _indent(lines[i]) != indent:
            continue
        parsed = _key_of(lines[i])
        if parsed is not None and parsed[1] == key:
            return i
    return None


def _value_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _comment(rest: str) -> str:
    """A trailing ` # comment` after a plain or quoted scalar, kept when the value changes."""
    quote = None
    for i, ch in enumerate(rest):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == "#" and i > 0 and rest[i - 1] == " ":
            return "   " + rest[i:].strip()
    return ""


def _locate_parent(lines: list[str], path: list[str], create: bool) -> tuple[list[str], int, int, int]:
    """The line range of the mapping that holds the last key in `path`, and the indent its keys use; parents that are
    missing are added when `create` is set."""
    start, end, indent = 0, len(lines), 0
    for part in path[:-1]:
        at = _find(lines, start, end, indent, part)
        if at is None:
            if not create:
                raise _Fallback
            shown = _find_shown(lines, start, end, indent, part)
            if shown is not None and _shown_group(lines, shown):
                at = shown
                lines[at] = " " * indent + f"{_quote(part)}:"
            else:
                at = _shown_end(lines, shown) if shown is not None else _end_of(lines, start, end)
                lines.insert(at, " " * indent + f"{_quote(part)}:")
        parsed = _key_of(lines[at])
        assert parsed is not None
        rest = parsed[2].strip()
        if rest and not rest.startswith("#"):
            if rest.split("#", 1)[0].strip() in ("{}", "null", "~") and create:
                lines[at] = " " * indent + f"{_quote(part)}:"
            else:
                raise _Fallback  # the parent's value is written on its own line; edit the data instead
        block_end = _block_end(lines, at, indent)
        start, end = at + 1, block_end
        indent = _child_indent(lines, start, end, indent)
    return lines, start, end, indent


def _quote(key: str) -> str:
    return key if re.fullmatch(r"[A-Za-z0-9_./-]+", key) else json.dumps(key)


def _set_lines(lines: list[str], path: list[str], value: Any) -> list[str]:
    lines = list(lines)
    lines, start, end, indent = _locate_parent(lines, path, create=True)
    at = _find(lines, start, end, indent, path[-1])
    rendered = " " * indent + f"{_quote(path[-1])}: {_value_text(value)}"
    if at is None:
        shown = _find_shown(lines, start, end, indent, path[-1])
        if shown is not None and _shown_group(lines, shown):
            raise _Fallback
        lines.insert(_shown_end(lines, shown) if shown is not None else _end_of(lines, start, end), rendered)
        return lines
    parsed = _key_of(lines[at])
    assert parsed is not None
    rest = parsed[2]
    block_end = _block_end(lines, at, indent)
    has_children = any(_significant(lines[i]) for i in range(at + 1, block_end))
    lines[at] = rendered + ("" if has_children else _comment(rest))
    if has_children:
        del lines[at + 1 : _content_end(lines, at + 1, block_end)]
    return lines


def _remove_lines(lines: list[str], path: list[str]) -> list[str]:
    lines = list(lines)
    lines, start, end, indent = _locate_parent(lines, path, create=False)
    at = _find(lines, start, end, indent, path[-1])
    if at is None:
        raise _Fallback
    block_end = _content_end(lines, at, _block_end(lines, at, indent))
    # Comment lines directly above the key describe it, so they go with it; the default it shows and that default's
    # description stay, and so do the lines of another key's default.
    first = at
    if not _shown_above(lines, start, at, indent, path[-1]):
        shown_lines = {j for i in range(start, at) if _shown_key(lines[i]) for j in range(i, _shown_end(lines, i))}
        while (
            first > start
            and first - 1 not in shown_lines
            and lines[first - 1].strip().startswith("#")
            and _indent(lines[first - 1]) == indent
        ):
            first -= 1
    del lines[first:block_end]
    _comment_emptied(lines, path)
    return lines


def _comment_emptied(lines: list[str], path: list[str]) -> None:
    """After the key at `path` lost its value: a group above it that holds no value any more is commented when it shows
    defaults, goes when its own default is shown above it, and is written as empty otherwise."""
    for depth in range(len(path) - 1, 0, -1):
        _, start, end, indent = _locate_parent(lines, path[:depth], create=False)
        at = _find(lines, start, end, indent, path[depth - 1])
        if at is None:
            return
        inside = range(at + 1, _block_end(lines, at, indent))
        if any(_significant(lines[i]) for i in inside):
            return
        if _shown_above(lines, start, at, indent, path[depth - 1]):
            del lines[at]
        elif any(_shown_key(lines[i]) for i in inside):
            lines[at] = " " * indent + f"#{_quote(path[depth - 1])}:"
        else:
            lines[at] = " " * indent + f"{_quote(path[depth - 1])}: {{}}"
            return
