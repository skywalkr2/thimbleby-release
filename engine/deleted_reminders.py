"""No reminder comes of mail the person deleted (design 6.32).

Deleted mail is read for the schedule and for learning only. A reminder set from it would bring back what the person
threw away, so none is set: not by the assistant's answer, and not by the rules that give a dated fact its reminder.
The exceptions are what the person still has coming: a booking or an appointment (a fact tied to a calendar entry) and
a delivery. `settle` takes off, once, the reminders an earlier version set from such mail: one change with Undo. A
reminder the person set or moved themselves, or brought back with Undo, is theirs and stays."""

from __future__ import annotations

from typing import Any

from engine.sides import word

VIA = "deleted_reminders"

KINDS = ("fact", "action")


def refused(request: dict[str, Any], record: dict[str, Any] | None) -> bool:
    """Whether a reminder on this record, set by a run on this request, comes of deleted mail and isn't for a booking,
    an appointment or a delivery."""
    if request.get("source_role") != "deleted" or request.get("mail_kind") == "delivery":
        return False
    return not ((record or {}).get("event") or (record or {}).get("series"))


def _set_from_deleted(view: Any, kind: str, record: Any) -> bool:
    rows = [r for r in view.ledger(kind=kind, record_id=record.id, fields=("remind_at",)) if r.get("field")]
    last = rows[-1] if rows else None
    if last is None or last["actor"] == "pm" or not last.get("request"):
        return False
    request = view.get("request", last["request"])
    return request is not None and refused(request.data, record.data)


def _waiting(view: Any) -> list[tuple[str, Any]]:
    return [
        (kind, record)
        for kind in KINDS
        for record in view.shared_having(kind, ("remind_at",))
        if record.data.get("remind_at") and _set_from_deleted(view, kind, record)
    ]


def upkeep(store: Any, op: dict[str, Any]) -> bool:
    """Whether this op only takes such a reminder off, so the engine may do it on its own."""
    if op["op"] != "record.edit" or op["record"]["kind"] not in KINDS or op.get("fields") != {"remind_at": None}:
        return False
    view = store.read()
    record = view.get(op["record"]["kind"], op["record"]["id"])
    return record is not None and _set_from_deleted(view, op["record"]["kind"], record)


def settle(store: Any, cfg: Any) -> str | None:
    """Take off the reminders set from deleted mail. Returns the change's id, or None when there is none."""
    from engine.applier import apply_as_engine

    found = _waiting(store.read())
    if not found:
        return None
    ops = [
        {
            "op": "record.edit",
            "record": {"kind": kind, "id": record.id},
            "fields": {"remind_at": None},
            "read_version": record.version,
        }
        for kind, record in found
    ]
    said = word(cfg, "deleted.reminders_off.one" if len(ops) == 1 else "deleted.reminders_off.other")
    return apply_as_engine(store, cfg, ops, said.format(count=len(ops)), via=VIA)
