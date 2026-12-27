"""What a change made for the person to open: each draft the assistant wrote, each reply it drafted on a to-do, each
message it drafted to somebody and each file a program wrote, read from the records a change's applied ops touched
(design 6.7, 7.3). A change's card links them without opening its details."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from engine.id_words import kind_words

#: Record fields that name a record, in the order they are tried.
_NAME_FIELDS = ("title", "name", "full_name", "text")


@dataclass(frozen=True)
class Made:
    kind: Literal["draft", "file", "reply", "message"]
    id: str  # the draft's version, the file, the to-do that carries the reply, or the message
    label: str  # what it is for: the name of the draft's record, the file's name, the to-do's words or the subject
    record: tuple[str, str]  # (kind, id) of the record the person opens to see it


def _name_of(record: Any, kind: str) -> str:
    for key in _NAME_FIELDS:
        value = record.data.get(key)
        if isinstance(value, str) and value.strip():
            return " ".join(value.split())[:120]
    # A record with no words of its own is named by its kind in words, never by its id.
    return kind_words(kind)


def made_by(view: Any, outcomes: list[dict[str, Any]]) -> list[Made]:
    """The drafts, files, drafted replies and drafted messages that the applied ops of a change made and that still
    exist, in the order they were made, each once. A reply counts while the to-do that carries it is open, and a message
    until it is taken back. A draft the person set aside, and anything an op that was held, refused or undone would have
    made, is not listed."""
    found: list[Made] = []
    seen: set[tuple[str, str]] = set()
    for outcome in outcomes:
        if outcome.get("status") != "applied":
            continue
        for ref in outcome.get("records") or []:
            key = (ref["kind"], ref["id"])
            if key in seen:
                continue
            record = view.get(*key)
            if record is None:
                continue
            if (
                ref["kind"] == "text_version"
                and record.data["source"] == "draft"
                and record.data["status"] != "discarded"
            ):
                owner_kind = record.data["owner_kind"]
                owner = view.get(owner_kind, record.data["owner_id"])
                label = _name_of(owner, owner_kind) if owner is not None else kind_words(owner_kind)
                found.append(Made("draft", record.id, label, (owner_kind, record.data["owner_id"])))
            elif ref["kind"] == "file":
                found.append(Made("file", record.id, record.data["name"], ("file", record.id)))
            elif (
                ref["kind"] == "action"
                and record.data.get("reply_owed")
                and record.data.get("reply")
                and record.data.get("status") == "open"
            ):
                found.append(Made("reply", record.id, _name_of(record, "action"), ("action", record.id)))
            elif (
                ref["kind"] == "act"
                and (outcome.get("op") or {}).get("op") == "act.draft"
                and record.data.get("status") != "withdrawn"
            ):
                subject = str((record.data.get("parts") or {}).get("subject") or "").strip()
                found.append(Made("message", record.id, subject or kind_words("act"), ("act", record.id)))
            else:
                continue
            seen.add(key)
    return found
