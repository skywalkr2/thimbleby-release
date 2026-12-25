"""Whether a question the assistant put to the person about who someone is, or who owes something, still has anything
waiting for its answer. Plain reads over the records."""

from __future__ import annotations

from typing import Any


def waits_on_nothing(view: Any, question: Any) -> bool:
    """Whether nothing waits for a question's answer: a "Pick an owner" question whose action is gone (undone), a
    question about who a name is whose to-dos all ended or are gone, or a question asking what a term means, which only
    adds a glossary term when answered."""
    resolves = question.data.get("resolves") or {}
    if resolves.get("kind") == "term":
        return True
    if resolves.get("kind") == "held-op":
        # Only one asked about to-dos already made can come to nothing: a step still held is waiting for it.
        still = [view.get("action", action_id) for action_id in resolves.get("actions") or []]
        ended = bool(still) and not any(a is not None and a.data["status"] in ("open", "held") for a in still)
        return ended and not held_on(view, question)
    return resolves.get("kind") == "owner" and view.get("action", resolves.get("action")) is None


def held_on(view: Any, question: Any) -> bool:
    """Whether a step of the change that asked who a name is still waits, not made, for the answer."""
    changeset = view.get("changeset", question.data["resolves"].get("changeset"))
    return changeset is not None and any(
        o["status"] == "held" and o.get("question") == question.id for o in changeset.data["ops"]
    )
