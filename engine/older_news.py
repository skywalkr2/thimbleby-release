"""What a message read late may change (design 6.7). Mail is read newest first, and an answer in one folder is often
read before the question in another, so a message can say something a newer one has already replaced. What the newest
message says stands: a step from an older one that would put back a to-do's day, its hold or a fact is not made and not
asked about. It stays in the change it came from as said earlier. An older message may still fill what nobody has said,
and one that is only related is read as any other."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from engine import mail_addresses
from engine.mail_threads import normalize_subject
from engine.ops import ActionNewsOp, ActionUnholdOp

#: What a to-do's own words, day and state are kept in: an ending or a hold older than any of them is old news.
_DONE_TO_IT = ("text", "due", "on_hold", "status")


#: The field of a to-do each step sets, and the steps that speak of the to-do as a whole.
_SETS = {"action.move": "due", "action.unhold": "on_hold"}
_SPEAKS_OF_IT = frozenset({"action.hold", "action.close", "action.drop"})


def said_at(view: Any, source_id: str | None) -> datetime | None:
    """When an input said what it says: when a message was sent, or when something handed in was handed in."""
    source = view.get("source", source_id) if source_id else None
    if source is None:
        return None
    sent = source.data.get("sent_at") if source.data.get("watched") else None
    value = sent or source.data.get("received_at")
    try:
        found = datetime.fromisoformat(str(value)) if value else None
    except ValueError:
        return None
    return found.replace(tzinfo=UTC) if found is not None and found.tzinfo is None else found


def input_of(view: Any, row: dict[str, Any]) -> str | None:
    """The saved input a ledger entry rests on: the one its words are quoted from, else the one its request read."""
    quoted = (row.get("evidence") or {}).get("source")
    if quoted and view.get("source", quoted) is not None:
        return str(quoted)
    request = view.get("request", row["request"]) if row.get("request") else None
    return request.data.get("source") if request is not None else None


def last_said(view: Any, kind: str, record_id: str, fields: Iterable[str]) -> tuple[str, datetime] | None:
    """The newest input that wrote any of these fields of a record, and when it was said; None when none did."""
    said = [(source, at) for source, at in _said(view, kind, record_id, fields) if at is not None]
    return max(said, key=lambda found: found[1], default=None)


def _said(view: Any, kind: str, record_id: str, fields: Iterable[str]) -> list[tuple[str, datetime | None]]:
    sources = {input_of(view, row) for row in view.ledger(kind=kind, record_id=record_id, fields=list(fields))}
    return [(source, said_at(view, source)) for source in sources if source]


def _left_empty(row: dict[str, Any]) -> bool:
    """Whether an entry only says that a record was made without this value: nobody has said anything about it yet."""
    return row.get("version", 1) == 1 and row.get("after") in (None, "", [], False)


def set_by(view: Any, kind: str, record_id: str, field: str) -> tuple[str, datetime] | None:
    """The message that gave one field the value it has, and when it was sent; None when
    somebody typed it or set it by hand."""
    rows = view.ledger(kind=kind, record_id=record_id, fields=[field])
    source = input_of(view, rows[-1]) if rows and not _left_empty(rows[-1]) else None
    saved = view.get("source", source) if source else None
    at = said_at(view, source)
    return (source, at) if saved is not None and saved.data.get("watched") and at is not None else None


def days_set(view: Any, kind: str, fields: Iterable[str], ids: Iterable[str]) -> dict[tuple[str, str], datetime]:
    """When the message that gave each of these fields its value was sent, by the record's id and the field, for these
    records. Only for those a watched message gave: a value somebody typed or set by hand has none."""
    found = {}
    for key, row in view.last_inputs(kind, fields, ids).items():
        source = input_of(view, row) if not _left_empty(row) else None
        saved = view.get("source", source) if source else None
        if saved is not None and saved.data.get("watched") and (at := said_at(view, source)) is not None:
            found[key] = at
    return found


def newer(view: Any, op: Any, source_id: str | None) -> str | None:
    """The input that already said something newer about what a step would change; None when the step is the newest
    word. `op` is a step, or one as a change keeps it. A day that isn't a message's (somebody typed it or set it by
    hand) is never old news to a message: changing it stays a question to them."""
    op = op if isinstance(op, dict) else op.model_dump(mode="json", exclude_none=True)
    name, record_id = str(op.get("op") or ""), op.get("id")
    source = view.get("source", source_id) if source_id else None
    watched = (source.data.get("watched") or None) if source is not None else None
    mine = said_at(view, source_id)
    if watched is None or mine is None or not isinstance(record_id, str):
        return None
    field = _SETS.get(name)
    if name == "record.set" and op.get("kind") == "action" and op.get("field") == "due":
        field = "due"
    if field:
        found = set_by(view, "action", record_id, str(field))
    elif name in _SPEAKS_OF_IT:
        found = last_said(view, "action", record_id, _DONE_TO_IT)
        if name == "action.hold":
            # Newer news keeps a to-do off hold, where it is seen. It never answers an ending (`heard_since`).
            told = last_said(view, "action", record_id, ("news",))
            found = max([f for f in (found, told) if f is not None], key=lambda said: said[1], default=None)
    else:
        return None
    return found[0] if found is not None and mine < found[1] else None


def heard_since(view: Any, record_id: str, source_id: str | None) -> bool:
    """Whether the correspondent whose message would end a to-do wrote about it again later. What they wrote may agree
    ("your refund was issued") or not ("they came damaged"), which nothing here can tell: so the ending is asked about,
    never done at once and never dropped."""
    source = view.get("source", source_id) if source_id else None
    watched = (source.data.get("watched") or None) if source is not None else None
    mine = said_at(view, source_id)
    if watched is None or mine is None or watched.get("by_you"):
        return False
    return any(
        at is not None and mine < at and _one_correspondent(view, source_id, told)
        for told, at in _said(view, "action", record_id, ("news",))
    )


def _one_correspondent(view: Any, one: str | None, other: str | None) -> bool:
    """Whether two messages come from one address, or are of one conversation by their subject."""
    first, second = (_message(view, source) for source in (one, other))
    if first is None or second is None:
        return False
    senders = [mail_addresses.one(str(sender or "")).email.casefold() for sender, _ in (first, second)]
    subjects = [normalize_subject(str(subject or "")).casefold() for _, subject in (first, second)]
    return (bool(senders[0]) and senders[0] == senders[1]) or (bool(subjects[0]) and subjects[0] == subjects[1])


def _message(view: Any, source_id: str | None) -> tuple[Any, Any] | None:
    """The sender line and the subject of a watched message, from its snapshot."""
    source = view.get("source", source_id) if source_id else None
    watched = (source.data.get("watched") or {}) if source is not None else {}
    if not watched.get("source"):
        return None
    snap = next(iter(view.find("snapshot", {"source": watched["source"], "key": watched.get("key")})), None)
    return ((snap.data.get("message") or {}).get("sender"), snap.data.get("title")) if snap is not None else None


def ended_before_it_began(view: Any, op: Any) -> Any:
    """A step that takes a to-do off a hold it doesn't have, kept as news about it: the message that says the wait is
    over was read before the one that speaks of the wait, which then doesn't put it on hold."""
    if not isinstance(op, ActionUnholdOp) or op.evidence is None or op.due or op.due_words:
        return op
    found = view.get("action", op.id)
    if found is None or found.data.get("status") != "open" or found.data.get("on_hold"):
        return op
    said = " ".join(op.evidence.quote.split())
    return ActionNewsOp(op="action.news", id=op.id, text=said[:300], evidence=op.evidence)


def front_of(view: Any, fact_id: str | None, source_id: str | None) -> Any | None:
    """The fact a step from an older input goes behind, when the one it would replace was said later: the oldest one of
    that line of facts that is still newer than the input. None when the step is the newest word."""
    mine = said_at(view, source_id)
    found = view.get("fact", fact_id) if fact_id else None
    if mine is None or found is None or not view.get("source", source_id).data.get("watched"):
        return None
    front, seen = None, set()
    while found is not None and found.id not in seen and (at := _fact_said(view, found)) is not None and mine < at:
        front = found
        seen.add(found.id)
        found = view.get("fact", found.data.get("supersedes")) if found.data.get("supersedes") else None
    return front


def _fact_said(view: Any, fact: Any) -> datetime | None:
    """When a fact was said: when its input was, else when it was written down."""
    if (at := said_at(view, fact.data.get("source"))) is not None:
        return at
    rows = view.ledger(kind="fact", record_id=fact.id)
    return datetime.fromisoformat(str(rows[0]["at"])) if rows else None
