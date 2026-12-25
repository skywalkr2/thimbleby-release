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


#: The failure codes of a write that is refused for a reason the person can act on, and the wording key of each.
REFUSAL_KEYS = {
    "missing_record": "routes.record_gone",
    "stale_version": "routes.record_changed",
    "act_cant_go_out": "routes.act_cant_go_out",
    "act_cant_be_taken_back": "routes.act_cant_be_taken_back",
}


def needs_headers(err: BaseException) -> dict[str, str] | None:
    """The header that tells the screen what to offer beside a refusal that says what it needs, or None."""
    needs = getattr(err, "needs", None)
    return {"X-Cockpit-Needs": needs} if needs else None


def refusal_words(err: BaseException) -> str:
    """What the screen shows for a refused write: the wording sheet's sentence for a failure with a known code, the
    refusal's own words otherwise. A lookup that found nothing (a bare key) never shows the key."""
    key = REFUSAL_KEYS.get(str(getattr(err, "code", "") or ""))
    if key is None and isinstance(err, KeyError):
        key = "routes.record_gone"
    return said(key) if key else str(err)
