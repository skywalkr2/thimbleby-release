"""What sending a reply from here does to the reply owed it answers (design 6.35).

The person approved that exact message and it went out, so the to-do that asked for the reply is done at once, credited
to them. It doesn't wait for their sent mail to be read, which may be minutes later or never: until then its line would
offer to send the same reply a second time. While a reply is on its way, or can't be told to have gone out, the line
stands back too: what became of the message is said on its own line."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from engine import action_reads
from engine.applier import apply_as_person
from engine.storage import StoreError

log = logging.getLogger(__name__)

_REPLIES = ("reply", "reply_all")
_UNSETTLED = ("sending", "uncertain")


def _answers(act: Mapping[str, Any]) -> str | None:
    """The saved message an act replies to; none for anything but a reply."""
    target = act["target"]
    return act.get("in_reply_to") if target["kind"] == "message" and target.get("action") in _REPLIES else None


def endings(view: Any, act_id: str) -> list[dict[str, Any]]:
    """The steps that end each open reply owed to the message an act replies to."""
    act = view.get("act", act_id)
    message = _answers(act.data) if act is not None else None
    if not message:
        return []
    owed = [a for a in action_reads.open_only(view) if a.data.get("reply_owed") and a.data.get("replies_to") == message]
    return [{"op": "action.close", "id": a.id} for a in owed]


def went_out(store: Any, cfg: Any, act_id: str) -> None:
    """End the replies owed that a message just sent answers, as the person's own change with Undo. A to-do that can't
    be ended is left as it is: the message has gone out either way."""
    ops = endings(store.read(), act_id)
    if not ops:
        return
    try:
        apply_as_person(store, cfg, ops, "Sent the reply")
    except (StoreError, ValueError):
        log.exception("the reply owed that act %s answers couldn't be ended", act_id)


def on_the_way(view: Any) -> set[str]:
    """The saved messages a reply is on its way to, or may or may not have reached."""
    acts = [a for status in _UNSETTLED for a in view.find("act", {"status": status})]
    return {message for a in acts if (message := _answers(a.data))}
