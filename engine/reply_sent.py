"""What sending a reply from here does to the reply owed it answers (design 6.35).

The person approved that exact message and it went out, so the to-do that asked for the reply is done at once, credited
to them. It doesn't wait for their sent mail to be read, which may be minutes later or never: until then its line would
offer to send the same reply a second time. While a reply is on its way, or can't be told to have gone out, the line
stands back too: what became of the message is said on its own line. When the sent message is read later, the assistant
says whether it answered or only held the asker off (`engine/reply_lines.py`).

Two things a sent reply never ends: a to-do whose asker the message didn't go to, when its recipients were changed, and
a to-do of the person's own that a reply was joined with. The second only stops asking for the reply."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from engine import action_reads, reply_lines
from engine.applier import apply_as_person
from engine.origin import made_by_person
from engine.reply_ended import message_of
from engine.storage import WriteContext
from engine.workspace import Workspace

log = logging.getLogger(__name__)

_UNSETTLED = ("sending", "uncertain")


_PM = WriteContext(actor="pm", trust="trusted", op="reply.sent")


def _reached(ws: Any, view: Any, act: Any, action: Any) -> bool:
    """Whether a reply went to whoever asked for it: one of its recipients is the asker, by person or by address. One
    that names no recipient answers the message itself, and so does one whose asker has no address to compare."""
    recipients = act.data["target"].get("recipients") or []
    owed = next(iter(reply_lines.plan(ws, view, ended=[action])), None)
    if not recipients or owed is None or (owed.asker and owed.asker in {r.get("person") for r in recipients}):
        return True
    asked_from = reply_lines.asker_addresses(view, owed)
    return not asked_from or bool(asked_from & {str(r["address"]).casefold() for r in recipients})


def _joined_with(view: Any, action: Any) -> bool:
    """Whether the reply was joined with a to-do of the person's own, which has more to it than the reply."""
    asked = [r for r in view.ledger(kind="action", record_id=action.id, fields=["replies_to"]) if r["after"]]
    return bool(asked) and asked[0]["version"] > 1 and made_by_person(view, action)


def _answered(ws: Any, view: Any, act_id: str) -> tuple[list[Any], list[Any]]:
    """The open to-dos whose reply an act is: those it ends, and those it only answers the reply of."""
    act = view.get("act", act_id)
    message = message_of(act.data) if act is not None else None
    if not message:
        return [], []
    owed = [
        a
        for a in action_reads.open_only(view)
        if a.data.get("reply_owed") and a.data.get("replies_to") == message and _reached(ws, view, act, a)
    ]
    own = [a for a in owed if _joined_with(view, a)]
    return [a for a in owed if a not in own], own


def endings(ws: Any, view: Any, act_id: str) -> list[dict[str, Any]]:
    """The steps that end each open reply owed to the message an act replies to."""
    return [{"op": "action.close", "id": a.id} for a in _answered(ws, view, act_id)[0]]


def went_out(store: Any, cfg: Any, act_id: str) -> None:
    """End the replies owed that a message just sent answers, as the person's own change with Undo. A to-do that can't
    be ended is left as it is: the message has gone out either way, so nothing that fails here is the sending's."""
    try:
        done, own = _answered(Workspace(store.path.parent), store.read(), act_id)
        if done:
            ops = [{"op": "action.close", "id": a.id} for a in done]
            apply_as_person(store, cfg, ops, "Sent the reply", about={"kind": "act", "id": act_id})
        if own:
            with store.transaction() as tx:
                for a in own:
                    said = {"reply_owed": False, "reply": None, "reply_reviewed": False}
                    tx.update("action", a.id, said, _PM, read_version=a.version)
    except Exception:
        log.exception("the reply owed that act %s answers couldn't be ended", act_id)


def catch_up(store: Any, cfg: Any) -> int:
    """End the replies owed whose reply went out and was recorded, when the app stopped before it ended them. One whose
    status anything has changed since it was made is left alone. Returns how many acts were caught up."""
    view, found = store.read(), []
    for action in action_reads.open_only(view):
        message = action.data.get("replies_to") if action.data.get("reply_owed") else None
        rows = view.ledger(kind="action", record_id=action.id, fields=["status"]) if message else []
        if len(rows) != 1:
            continue
        made = datetime.fromisoformat(str(rows[0]["at"]))
        for act in view.find("act", {"in_reply_to": message, "status": "sent"}):
            went = act.data.get("sent_at")
            if went and message_of(act.data) and datetime.fromisoformat(str(went)) > made and act.id not in found:
                found.append(act.id)
    for act_id in found:
        went_out(store, cfg, act_id)
    return len(found)


def on_the_way(view: Any) -> set[str]:
    """The saved messages a reply is on its way to, or may or may not have reached."""
    acts = [a for status in _UNSETTLED for a in view.find("act", {"status": status})]
    return {message for a in acts if (message := message_of(a.data))}
