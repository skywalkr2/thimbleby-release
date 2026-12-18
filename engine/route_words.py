"""The words of the refusals the routes give the screen (design 7.0): one sentence per wording key in
`engine/defaults/route_words.yaml`, with its places filled in. A route never writes a sentence itself."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

WORDS_FILE = Path(__file__).parent / "defaults" / "route_words.yaml"


@lru_cache(maxsize=1)
def _words() -> dict[str, str]:
    return yaml.safe_load(WORDS_FILE.read_text(encoding="utf-8")) or {}


def said(key: str, /, **values: Any) -> str:
    """The sentence under a wording key with its places filled in; an unknown key is a fault, never an empty line."""
    return _words()[key].format(**values)
