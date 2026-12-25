"""Which optional request fields each account's service takes (design 6.16), learned from its own answers.

A service may refuse a field that only says how the answer is sent (`OPTIONAL_FIELDS`). The adapter then sends the
request once more without it and says so; what it found is kept here, beside the account's checks, so no later request
carries the field. Once a model of the account has answered, or has refused a request with every such field left out
too, a refusal from it is about something else and is not sent again. A check of the account always tries. What is
kept belongs to the service: an account moved to another address starts over. The account's own settings (`stream`,
`stream_usage`) still turn a field off by hand.
"""

from __future__ import annotations

import contextlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.state_file import changing, write_whole

FIELDS_FILE = "ai-sent-fields.json"
#: The account setting that sends each optional field.
SETTING_OF = {"stream_options": "stream_usage", "stream": "stream"}


@dataclass(frozen=True)
class Kept:
    """What an account's service showed: the fields it refused, and the models that settled the question."""

    off: tuple[str, ...] = ()
    settled: tuple[str, ...] = ()


def _service(settings: Any) -> list[str]:
    return [str(getattr(settings, "adapter", "")), str(getattr(settings, "base_url", None) or "")]


def _read(private: Path) -> dict[str, Any]:
    try:
        data = json.loads((private / FIELDS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def kept(private: Path, account: str, settings: Any) -> Kept:
    """What was learned about the account's service, at the address it has now."""
    found = _read(private).get(account)
    if not isinstance(found, dict) or found.get("service") != _service(settings):
        return Kept()
    return Kept(
        tuple(f for f in found.get("off") or [] if f in SETTING_OF),
        tuple(str(m) for m in found.get("settled") or []),
    )


def as_taken(settings: Any, known: Kept) -> Any:
    """The account's settings without the fields its service refused."""
    if not known.off:
        return settings
    return settings.model_copy(update={SETTING_OF[f]: False for f in known.off})


def learn(private: Path, account: str, settings: Any, model: str, left_out: tuple[str, ...] = ()) -> None:
    """Keep that this model settled the question, and the fields the service refused. Written only when it is new."""
    if not getattr(settings, "base_url", None):
        return  # a program, or an account with no service of its own to learn about
    before = kept(private, account, settings)
    if model in before.settled and set(left_out) <= set(before.off):
        return
    with changing(private / FIELDS_FILE):
        every = _read(private)
        now = kept(private, account, settings)
        every[account] = {
            "service": _service(settings),
            "off": sorted({*now.off, *left_out}),
            "settled": sorted({*now.settled, model}),
        }
        with contextlib.suppress(OSError):
            write_whole(private / FIELDS_FILE, json.dumps(every, sort_keys=True))
