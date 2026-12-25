"""Texts the settings hold that the app fills in (`Hi {first_name},`) or uses as a pattern (design 4.0).

One is checked when it is saved, with a refusal that says what it may use. One already kept in a file from before the
check, or written in by hand, never fails a page or stops the start: the loader sets it aside and the default stands
(`CANNOT_USE` marks the refusals this holds for).
"""

from __future__ import annotations

import re
import string
from collections.abc import Collection
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic_core import PydanticCustomError

#: The kind of a refusal whose stored value falls back to the default instead of stopping the start.
CANNOT_USE = "cannot_use"

#: What a blank is tried with: a number where the app fills in a number, a word everywhere else.
_NUMBERS = frozenset({"count", "days", "limit"})


def fits(text: str, blanks: Collection[str]) -> bool:
    """Whether the text can be filled in with these blanks and no others."""
    try:
        parts = list(string.Formatter().parse(text))
        if any(
            name is not None and (name not in blanks or re.search(r"\d{3}|\{", spec or ""))
            for _, name, spec, _ in parts
        ):
            return False
        text.format(**{blank: 1 if blank in _NUMBERS else "x" for blank in blanks})
    except (KeyError, IndexError, ValueError, AttributeError):
        return False
    return True


def check(text: str, blanks: Collection[str], what: str) -> str:
    """The text, when it can be filled in; refused in plain words otherwise."""
    if fits(text, blanks):
        return text
    names = [f"{{{blank}}}" for blank in blanks]
    if not names:
        raise PydanticCustomError(CANNOT_USE, "{reason}", {"reason": f"{what} can't use {{ or }}"})
    listed = " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)
    raise PydanticCustomError(CANNOT_USE, "{reason}", {"reason": f"{what} can only use {listed}"})


def check_date_format(value: str) -> str:
    try:
        datetime(2026, 1, 2, 3, 4).strftime(value)
    except ValueError:
        raise PydanticCustomError(
            CANNOT_USE, "a date can't be written that way; pick one of the ways offered"
        ) from None
    return value


def check_patterns(patterns: list[str] | None) -> list[str] | None:
    """The patterns, when each is a regular expression."""
    for pattern in patterns or []:
        try:
            re.compile(pattern)
        except re.error as err:
            reason = f"{pattern!r} is not a regular expression: {err}"
            raise PydanticCustomError(CANNOT_USE, "{reason}", {"reason": reason}) from None
    return patterns


def own_words(text: str, shipped: str) -> str:
    """The person's own wording of a text the app may fill in: when it can't be filled, the shipped wording is."""
    return _Fillable(text, shipped) if "{" in text or "}" in text else text


def own_sheet(wording: dict[str, str]) -> dict[str, str]:
    """The person's own words over the wording sheet: a line the engine fills in keeps the shipped line behind it."""
    if not any("{" in text or "}" in text for text in wording.values()):
        return wording
    shipped = _shipped_sheet()
    return {key: own_words(text, str(shipped[key])) if key in shipped else text for key, text in wording.items()}


@lru_cache(maxsize=1)
def _shipped_sheet() -> dict[str, Any]:
    sheet = Path(__file__).parents[1] / "defaults" / "words.yaml"
    return yaml.safe_load(sheet.read_text(encoding="utf-8")) or {}


class _Fillable(str):
    shipped: str

    def __new__(cls, text: str, shipped: str) -> _Fillable:
        found = super().__new__(cls, text)
        found.shipped = shipped
        return found

    def strip(self, chars: str | None = None) -> str:
        kept = super().strip(chars)
        return _Fillable(kept, self.shipped) if kept else ""

    def format(self, *args: Any, **values: Any) -> str:
        try:
            return super().format(*args, **values)
        except (KeyError, IndexError, ValueError, AttributeError):
            return self.shipped.format(*args, **values)


# Written to a settings file as any other text is.
yaml.SafeDumper.add_representer(_Fillable, yaml.representer.SafeRepresenter.represent_str)
