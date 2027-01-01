"""The replies owed that sending a message from here ended (design 6.35), read from what is saved: which they are, and
which of them the person has since taken back into their own hands. Ending them is `engine/reply_sent.py`'s."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from engine.triage import sender_address

_REPLIES = ("reply", "reply_all")
#: The op the ledger names an Undo by; its entries carry the change that was undone.
UNDO = "undo"
_LONG_AGO = datetime.min.replace(tzinfo=UTC)


@dataclass(frozen=True)
class Ended:
    """What sending one act did to the replies owed to its message. `still` are those done by it and by nothing since,
    and `change` the change that ended them; `theirs` are the ones it ended that someone changed after: undone,
    reopened, closed again or brought back."""

    still: tuple[Any, ...] = ()
    change: str | None = None
    theirs: frozenset[str] = frozenset()


def message_of(act: Mapping[str, Any]) -> str | None:
    """The saved message an act replies to; none for anything but a reply."""
    target = act["target"]
    return act.get("in_reply_to") if target["kind"] == "message" and target.get("action") in _REPLIES else None


def _made_by(view: Any, change_id: str | None, act_id: str) -> bool:
    """Whether a change is the one that recorded an act as gone out: made for it, or holding the person's answer that
    it was sent."""
    change = view.get("changeset", change_id) if change_id else None
    if change is None:
        return False
    request = view.get("request", change.data["request"])
    if request is not None and request.data.get("about") == {"kind": "act", "id": act_id}:
        return True
    ops = (o["op"] for o in change.data["ops"])
    return any(op.get("op") == "act.confirm_sent" and op.get("id") == act_id for op in ops)


def by_sending(view: Any, act_id: str | None) -> Ended:
    """The replies owed that sending an act ended, as they stand now."""
    act = view.get("act", act_id) if act_id else None
    message = message_of(act.data) if act is not None else None
    return _ended(view, message, (act_id,)) if message else Ended()


def by_replies(view: Any, act_id: str | None) -> Ended:
    """The replies owed that a sent act, read later, has a say in: when several replies went to one message, only the
    last says whether it was answered, for all that they ended. What an earlier one ended is out of its hands, as if
    somebody had changed it since. One sent only to somebody else says nothing to whoever asked, so it isn't the last
    (`_to_the_asker`)."""
    act = view.get("act", act_id) if act_id else None
    message = message_of(act.data) if act is not None else None
    if not message or act is None:
        return Ended()
    sent = [
        a
        for a in view.find("act", {"in_reply_to": message, "status": "sent"})
        if message_of(a.data) == message and (a.id == act_id or _to_the_asker(view, a, message))
    ]
    if not _to_the_asker(view, act, message):
        return Ended()
    went = sorted(sent, key=lambda a: (_when(a.data.get("sent_at") or act.data.get("sent_at") or _LONG_AGO), a.id))
    ended = _ended(view, message, tuple(a.id for a in went) or (act_id,))
    if went and went[-1].id != act_id:
        return Ended(theirs=ended.theirs | {a.id for a in ended.still})
    return ended


def _to_the_asker(view: Any, act: Any, message: str) -> bool:
    """Whether a reply went to somebody it was owed to, by person or by address. One that names no recipient answers the
    message itself, and so does one to a message whose asker has no address to compare."""
    recipients = act.data["target"].get("recipients") or []
    askers = {a.data["asker"] for a in view.find("action", {"replies_to": message}) if a.data.get("asker")}
    if not recipients or askers & {r.get("person") for r in recipients}:
        return True
    known = [p for i in askers if (p := view.get("person", i)) is not None]
    wrote = sender_address({"message": dict(_message(view, view.get("source", message)))})
    at = {e.casefold() for p in known for e in (p.data.get("how_to_reach") or {}).get("email") or []}
    at |= {wrote} - {""}
    return not at or bool(at & {str(r["address"]).casefold() for r in recipients})


def _ended(view: Any, message: str, acts: tuple[str | None, ...]) -> Ended:
    """The replies owed to a message that sending any of these acts ended."""
    still, theirs, change = [], set(), None
    for action in view.find("action", {"replies_to": message}):
        rows = view.ledger(kind="action", record_id=action.id, fields=["status"])
        ends = [r for r in rows if r["op"] != UNDO and any(_made_by(view, r["changeset"], a) for a in acts)]
        if not ends:
            continue
        # What was undone never happened: the change before it is the one that stands.
        undone = {r["changeset"] for r in rows if r["op"] == UNDO}
        stands = [r for r in rows if r["changeset"] is None or r["changeset"] not in undone]
        if action.data["status"] == "done" and stands and stands[-1]["seq"] == ends[-1]["seq"]:
            still.append(action)
            change = ends[-1]["changeset"]
        else:
            theirs.add(action.id)
    return Ended(tuple(sorted(still, key=lambda a: a.id)), change, frozenset(theirs))


def _message(view: Any, source: Any) -> Mapping[str, Any]:
    """What a watched message's own headers gave when it was read."""
    watched = (source.data.get("watched") if source is not None else None) or {}
    if not watched.get("source") or not watched.get("key"):
        return {}
    snapshot = next(iter(view.find("snapshot", {"source": watched["source"], "key": watched["key"]})), None)
    return (snapshot.data.get("message") if snapshot is not None else None) or {}


def _when(value: Any) -> datetime:
    at = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def act_of(view: Any, source: Any) -> str | None:
    """The act a message from the person's own sent mail is, when it was sent from here: the service's id for it, or
    its Message-ID, is the one the act was sent under. A reply the person said had gone has no such id: it is the
    message that answers the same one and went before they said so."""
    watched = (source.data.get("watched") if source is not None else None) or {}
    if not watched.get("by_you") or not watched.get("key"):
        return None
    message = _message(view, source)
    for name in dict.fromkeys(filter(None, (watched["key"], message.get("message_id")))):
        found = next(iter(view.find("act", {"service_id": name, "status": "sent"})), None)
        if found is not None:
            return found.id
    answers = set(message.get("references") or ())
    went = _when(source.data.get("sent_at") or source.data["received_at"])
    for act in view.find("act", {"status": "sent", "sent_by": "person"}) if answers else ():
        asked = message_of(act.data)
        if asked is None or act.data.get("service_id") or went > _when(act.data["sent_at"]):
            continue
        if _message(view, view.get("source", asked)).get("message_id") in answers:
            return act.id
    return None


def owed_again(view: Any, source: Any, offered: list[str]) -> Any | None:
    """The reply owed that a message sent from here ended and may only have held off, when it was `offered` to the
    assistant with the message and nobody has touched it since; the one waiting longest when there are several."""
    if not offered or source is None:
        return None
    return next((a for a in by_replies(view, act_of(view, source)).still if a.id in offered), None)
