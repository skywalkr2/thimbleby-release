"""What a change says it did, as the screens show it (design 7.6): the assistant's own sentence, and after it what of it
hasn't happened.

The sentence is written with the answer, before the applier decides which steps go in and which wait for the person, so
it can call done what is still waiting. What waits, and what the person said no to, is said from the change itself, as
it stands when it is shown: the words go as each step is answered."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from engine import change_rows, held_lapse
from engine.sides import word

#: How many steps are named; the rest are counted.
MOST_NAMED = 3


def _named(outcome: Mapping[str, Any]) -> str:
    """A step in its own words, as every screen names it."""
    op = outcome.get("op") or {}
    said = outcome.get("label") or next((op[k] for k in ("text", "title", "name", "full_name") if op.get(k)), "")
    return " ".join(str(said).split()).rstrip(" .;,:")


def _line(cfg: Any, key: str, outcomes: list[Mapping[str, Any]]) -> str:
    named = [n for o in outcomes if (n := _named(o))][:MOST_NAMED]
    more = len(outcomes) - len(named)
    if not outcomes:
        return ""
    if not named:
        return word(cfg, f"{key}.count").format(count=len(outcomes))
    listed = "; ".join(named)
    return word(cfg, f"{key}.more" if more else key).format(what=listed, count=more)


def account(cfg: Any, changeset: Mapping[str, Any], said_to: Callable[[str], str] = str) -> str:
    """The change's sentence, then what still waits for the person and what they said no to. A change with no sentence
    says nothing that could be wrong, and stays empty. `said_to` says the assistant's sentence to the person
    (`engine/to_you.py`)."""
    said = " ".join(said_to(str(changeset.get("summary") or "")).split())
    if not said:
        return ""
    ops = changeset.get("ops") or []
    steps = [o for o in ops if not change_rows.bookkeeping_op(o, ops)]
    waits = [o for o in steps if o.get("status") == "held"]
    refused = [o for o in steps if o.get("status") == "undone" and o.get("reason") == held_lapse.DECLINED_REASON]
    lines = (_line(cfg, "account.waits", waits), _line(cfg, "account.declined", refused))
    if not any(lines):
        return said_to(str(changeset.get("summary") or ""))
    said = said if said[-1] in ".!?…" else f"{said}."
    return " ".join(part for part in (said, *lines) if part)


def title(changeset: Mapping[str, Any]) -> str:
    """What names a change that has nothing else to be called by: its sentence, or, while a step of it waits, that step
    itself, since the sentence may call it done."""
    waits = next((o for o in changeset.get("ops") or [] if o.get("status") == "held" and _named(o)), None)
    return _named(waits) if waits is not None else " ".join(str(changeset.get("summary") or "").split())
