"""Whether a message is on a conversation the person has sent mail in (design 6.5, 7.7). Such a message may be the
answer somebody waits for, so it is always read, whatever its subject, its sender's address or its bulk marks suggest;
only the person's own rules keep it out. What it says is judged when it is read, never here."""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from datetime import datetime, timedelta
from typing import Any

from engine.mail_addresses import name_and_address
from engine.mail_threads import is_answer, normalize_subject

#: A help desk's own number in brackets at either end of a subject ("[#4521] Re: The lamp").
_TICKET = re.compile(r"^\[[^\[\]]*\d[^\[\]]*\]\s*:?\s*|\s*\[[^\[\]]*\d[^\[\]]*\]$")


def _bare(title: str) -> tuple[str, bool]:
    """A subject without the marks of an answer and a number in brackets, and whether it had either."""
    rest, marked = " ".join(title.split()), False
    while True:
        plain = normalize_subject(_TICKET.sub("", rest))
        marked = marked or is_answer(rest) or _TICKET.search(rest) is not None
        if plain == rest:
            return plain.casefold(), marked
        rest = plain


def _answer_to(title: str) -> str | None:
    """The subject a message answers, without the marks of an answer and a help desk's number, either of which shows
    it is one; None for a subject with neither. What the person wrote may hold such a number too ("[PO 4521] The
    lamp"), so the two are compared bare."""
    subject, marked = _bare(title)
    return subject if marked else None


def sending(cfg: Any) -> set[str]:
    """The sources that read the person's sent mail."""
    return {s.id for s in cfg.watch.sources if getattr(s, "role", None) == "sent"}


def is_theirs(data: Mapping[str, Any], sent_mail: Collection[str]) -> bool:
    """Whether a message, as its snapshot or a change holds it, is one the person sent: it was read from their sent
    mail, or a copy stands there."""
    return data["source"] in sent_mail or (data.get("message") or {}).get("in_sent") is True


def earlier(view: Any, cfg: Any, data: Mapping[str, Any]) -> list[Any]:
    """The saved messages of one's conversation, as far as its header names them: those it follows, and those that
    follow the same first message. For an answer whose header names none, the messages with its subject that the person
    sent to its sender in the days a conversation takes."""
    title, message = str(data.get("title") or ""), data.get("message") or {}
    if follows := _follows(message):
        return [*(s for one in follows for s in view.snapshots_of_message(one)), *view.snapshots_after(follows[:1])]
    subject, sender = _answer_to(title), name_and_address(str(message.get("sender") or ""))[1].casefold()
    if not (subject and sender and message.get("received")):
        return []
    from engine.correspondents import same_place

    at, sent_mail = datetime.fromisoformat(str(message["received"])), sending(cfg)
    span = [(at + timedelta(days=n)).date().isoformat() for n in (-cfg.steward.reply_thread_days, 1)]
    return [
        s
        for s in view.titled_since(subject, *span)
        if is_theirs(s.data, sent_mail)
        and subject == _bare(str(s.data.get("title") or ""))[0]
        and any(same_place(cfg, sender, to) for to in _written_to(s.data))
    ]


def _follows(message: Mapping[str, Any]) -> list[str]:
    return list(dict.fromkeys(str(r) for r in message.get("references") or [] if r))


def wrote_in(view: Any, cfg: Any, data: Mapping[str, Any]) -> bool:
    """Whether the person sent this message, as its snapshot or a change holds it, or one of its conversation, from
    their mailbox or from here."""
    sent_mail = sending(cfg)
    if is_theirs(data, sent_mail) or any(is_theirs(s.data, sent_mail) for s in earlier(view, cfg, data)):
        return True
    return any(view.find("act", {"service_id": one, "status": "sent"}) for one in _follows(data.get("message") or {}))


def oldest_waiting(view: Any, cfg: Any, request: Any, waiting: Mapping[str, Any]) -> Any:
    """Of the requests waiting to be read (by id), the one to take in this one's place: the oldest message of its
    conversation, so a question is read before its answer whichever arrived here first; the request itself when it is
    no message, is the oldest, or is one the person asked for."""
    from engine.older_news import said_by

    if request.data.get("origin") == "pm":
        return request
    source = view.get("source", request.data.get("source") or "")
    watched = (source.data.get("watched") or {}) if source is not None else {}
    if not watched.get("source"):
        return request
    snap = next(iter(view.find("snapshot", {"source": watched["source"], "key": watched.get("key")})), None)
    if snap is None or not snap.data.get("message"):
        return request
    others = view.requests_of_watched({(s.data["source"], s.data["key"]) for s in earlier(view, cfg, snap.data)})
    found = [request, *(waiting[r.id] for made in others.values() for r in made if r.id in waiting)]
    said = {r.id: said_by(view, r.data.get("source")) for r in found}
    return min((r for r in found if said[r.id] is not None), key=lambda r: said[r.id], default=request)


def _written_to(data: Mapping[str, Any]) -> set[str]:
    return {name_and_address(str(p))[1].casefold() for p in (data.get("message") or {}).get("participants") or []}


def answers(asked: Mapping[str, Any], given: Mapping[str, Any]) -> bool:
    """Whether a message comes from the very address another one was written to, and answers it by its header, or by
    its subject where the header names none. Both as their snapshots hold them."""
    message, first = given.get("message") or {}, asked.get("message") or {}
    if name_and_address(str(message.get("sender") or ""))[1].casefold() not in _written_to(asked) - {""}:
        return False
    if message.get("references"):
        return bool(first.get("message_id")) and first["message_id"] in message["references"]
    return _answer_to(str(given.get("title") or "")) == _bare(str(asked.get("title") or ""))[0]


#: What a run is told of a message on such a conversation that a program sent, by its kind.
_NOTES = {
    "auto_reply": "notes-automatic-reply",
    "bounce": "notes-not-delivered",
    "generated": "notes-sent-by-a-program",
}


def packet_note(view: Any, cfg: Any, header: Mapping[str, Any]) -> str | None:
    """The prompt that tells a run it reads mail on such a conversation, or what a program sent there; None for any
    other message."""
    message = header.get("message")
    if not message or not wrote_in(view, cfg, header):
        return None
    return _NOTES.get(str(message.get("automatic") or ""), "notes-answers-yours")
