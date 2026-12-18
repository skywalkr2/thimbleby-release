"""What the Follow-ups screen keeps when the person copies a message, for tests that attest a message as sent.

A message is marked sent only with the Copy that matches it (design 6.12): the words copied and what they were bound
to. These build that from a section as the API returns it."""

from __future__ import annotations

from typing import Any


def copy_of(section: dict[str, Any]) -> dict[str, Any]:
    """The `held` a first message's Copy keeps: each item to send with its version, the words and the basis."""
    return {
        "questions": [{"id": q["id"], "version": q["version"]} for q in section["questions"] if q["status"] == "open"],
        "actions": [{"id": a["id"], "version": a["version"]} for a in section["actions"] if a["to_send"]],
        "message": section["message"],
        "copied_text": section["message"],
        "copy_basis": section["copy_basis"],
    }


def chase_of(section: dict[str, Any], **more: Any) -> dict[str, Any]:
    """The body a chase's Copy sends with Mark sent: what it lists, its words as copied and the basis."""
    nudge = section["nudge"]
    return {
        "text": nudge["text"],
        "question_ids": nudge["question_ids"],
        "action_ids": nudge["action_ids"],
        "held": {
            "questions": [
                {"id": q["id"], "version": q["version"]}
                for q in section["questions"]
                if q["id"] in nudge["question_ids"]
            ],
            "actions": [
                {"id": a["id"], "version": a["version"]} for a in section["actions"] if a["id"] in nudge["action_ids"]
            ],
            "copied_text": nudge["text"],
            "copy_basis": nudge["copy_basis"],
        },
        **more,
    }
