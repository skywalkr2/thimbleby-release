"""Whether a question for someone else has gone out (design 6.8). A question is written first and waits in Follow-ups
until the person sends it, so nothing says it was asked before then. Every screen and packet that says who was asked
what reads this one rule."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

#: `waits`: written, and in Follow-ups for the person to send. `never`: dropped or taken back without being sent.
Unsent = Literal["waits", "never"]


def unsent(question: Mapping[str, Any], pm: str | None, *, undone: bool = False) -> Unsent | None:
    """How a question that hasn't gone out stands; None for one to the person themself, which is asked by being shown,
    and for one that was sent or answered. `undone`: the change that made it was taken back."""
    if question.get("to") == pm or question.get("sent_at") or question.get("status") in ("sent", "answered"):
        return None
    return "never" if undone or question.get("status") == "dropped" else "waits"
