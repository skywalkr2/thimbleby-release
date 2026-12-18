"""A conversation on a record (design 6.25, 6.32): the person talks to the assistant from a to-do, question, person,
project or calendar entry, with that record in view, to ask about it or to ask the assistant to do something to it.

It is the ask (`engine.tasks`, the `ask` kind) with one more thing in the request: the record it is `about`. Each
message is its own request, answered by the same packet, estimated and held for the person's go above the configured
amount. Its answer is prose with, when it proposes changes, a changeset the person keeps or drops inline (each op's
Undo, or Keep and Decline for one held for the person). The conversation is kept on the record: the requests that name
it, oldest first. Nothing here writes knowledge or sends anything; the ask's own path does.

What the assistant is sent about the conversation: the record's own fields (`steward.conversation.record_chars`), the
latest `steward.conversation.recent_turns` exchanges word for word, and each older one as a single short line. An
exchange in which the assistant asked the person something, and the person's reply, always stay word for word.

A quick ask the person chose to continue becomes the first turn of a conversation: on the record it was opened from, or,
with none, a thread of asks kept in Ask (`thread` names the first ask). Continuing creates no request and prices
nothing.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from engine.names import PacketPeople, People
from engine.origin import marked_name
from engine.record_page import _HIDDEN, display_name
from engine.storage import StoreError, WriteContext
from engine.untrusted import neutralize

#: The records a conversation can be about: every kind of record that has a page of its own.
KINDS = (
    "action",
    "question",
    "person",
    "organization",
    "team",
    "project",
    "event",
    "series",
    "source",
    "fact",
    "note",
    "rule",
    "lesson",
    "glossary_entry",
)
_ASK = WriteContext(actor="pm", trust="trusted", op="conversation.say")
_PERSON = re.compile(r"^[A-Z]+-\d+$")
#: How much of one answer is repeated to the assistant in a recent exchange.
ANSWER_CHARS = 600


def say(
    store: Any,
    kind: str,
    record_id: str,
    message: str,
    *,
    cfg: Any | None = None,
    attached: list[str] | None = None,
    pictures: list[str] | None = None,
    unused: list[dict[str, str]] | None = None,
) -> str:
    """Queue the person's message about a record as an ask; returns the request's id.

    A message may come with files and pictures the person added (`engine.conversation_attach`): `attached` are the
    saved inputs made from files that were read, which must be on the conversation's side; `pictures` are kept files
    whose reading is queued as the message's own first piece of work, which the message waits for; `unused` are those
    that couldn't be used, each as {name, reason}, named under the message while it still goes."""
    words = message.strip()
    if not words:
        raise StoreError("Say something to ask.")
    if kind not in KINDS:
        raise StoreError("A conversation can be about a record that has a page of its own.")
    attached, pictures = list(dict.fromkeys(attached or [])), list(dict.fromkeys(pictures or []))
    place = None
    if attached or pictures:
        from engine import conversation_attach, conversation_sources, provenance, sides

        if cfg is None:
            raise ValueError("a message with attachments needs the workspace's settings")
        view = store.read()
        mine = conversation_sources.side_of(view, cfg, kind, record_id)
        # Each must sit where this conversation's own attachments are saved: on its side, or on none when it has none.
        expected = frozenset({mine}) if mine is not None else None
        refused = StoreError("One of those attachments isn't one this conversation can use.")
        for source_id in attached:
            if view.get("source", source_id) is None or provenance.sides_of_source(view, cfg, source_id) != expected:
                raise refused
        for file_id in pictures:
            kept = view.get("file", file_id)
            if kept is None or sides.side_of_project(view, cfg, kept.data.get("project")) != mine:
                raise refused
        place = conversation_attach.place_of(store, cfg, kind, record_id)
    now = store.clock()
    with store.transaction() as tx:
        if tx.get(kind, record_id) is None:
            raise StoreError(f"There is no {kind} {record_id}.")
        made = tx.create(
            "request",
            {
                "task": "ask",
                "about": {"kind": kind, "id": record_id},
                "note": words,
                "origin": "pm",
                "state": "queued",
                "waiting": "Reading the picture first" if pictures else "With the assistant, starting now",
                "created_at": now,
                **({"attached": attached} if attached else {}),
                **({"not_attached": [{"name": u["name"], "reason": u["reason"]} for u in unused]} if unused else {}),
            },
            _ASK,
        )
        if pictures and place is not None:
            from engine import conversation_attach

            for file in pictures:
                conversation_attach.queue_picture_reading(
                    tx, made.id, file, project=place[0], level=place[1], now=_moment(now)
                )
    return made.id


def _moment(stamp: str) -> Any:
    from datetime import datetime

    return datetime.fromisoformat(stamp)


def about(request: Any) -> tuple[str, str] | None:
    """The record a conversation request is about, or None for an ask that is about nothing in particular."""
    named = request.data.get("about") or {}
    if request.data.get("task") == "ask" and named.get("kind") in KINDS and named.get("id"):
        return str(named["kind"]), str(named["id"])
    return None


def _asks(view: Any) -> list[Any]:
    """Every ask, matched in the database: a conversation and a thread are only ever asks, and the requests for other
    work are never parsed."""
    return view.find("request", {"task": "ask"})


def turns(view: Any, kind: str, record_id: str, *, before: str | None = None) -> list[Any]:
    """The requests of a conversation on a record, oldest first, each one a message and what came of it; with `before`,
    only those made before the request with that id."""
    found = [r for r in _asks(view) if about(r) == (kind, record_id) and not r.data.get("dismissed")]
    found.sort(key=lambda r: (str(r.data.get("created_at", "")), _number(r.id)))
    if before is not None:
        found = [r for r in found if _number(r.id) < _number(before)]
    return found


def _number(request_id: str) -> int:
    tail = request_id.rpartition("-")[2]
    return int(tail) if tail.isdigit() else 0


def thread_of(request: Any) -> str | None:
    """The id of the first ask of the thread an ask belongs to, or None for an ask that is not in a thread."""
    found = request.data.get("thread")
    return str(found) if request.data.get("task") == "ask" and found else None


def thread_turns(view: Any, head: str, *, before: str | None = None) -> list[Any]:
    """The asks of a thread kept in Ask, oldest first; with `before`, only those made before the ask with that id."""
    # Reading an answer marks its ask dismissed (its Today line is done); that never takes a message out of its thread.
    found = [r for r in _asks(view) if thread_of(r) == head]
    found.sort(key=lambda r: (str(r.data.get("created_at", "")), _number(r.id)))
    if before is not None:
        found = [r for r in found if _number(r.id) < _number(before)]
    return found


def _before(view: Any, request: Any) -> list[Any]:
    """The asks that came before this one in its conversation: on its record, or in its thread."""
    place = about(request)
    if place is not None:
        return turns(view, place[0], place[1], before=request.id)
    head = thread_of(request)
    return thread_turns(view, head, before=request.id) if head else []


def _answer_of(view: Any, request_id: str) -> str:
    answers = view.find("answer", {"request": request_id})
    return str(answers[-1].data["text"]) if answers else ""


def _asks_of(view: Any, request_id: str) -> str:
    """What the assistant's answer asked the person, or empty."""
    answers = view.find("answer", {"request": request_id})
    return str(answers[-1].data.get("asks") or "") if answers else ""


def carried_ids(view: Any, request: Any) -> list[str]:
    """The saved inputs the conversation's first ask read or cited, which the person chose to carry on, in order.
    Whether the request may read each is decided again when the packet is built."""
    found: list[str] = []
    for r in _before(view, request):
        for source in r.data.get("carries") or []:
            if source not in found:
                found.append(str(source))
    return found


def continue_ask(ws: Any, store: Any, cfg: Any, request_id: str) -> tuple[str, str] | None:
    """The person chose Continue in a conversation on an answered ask. The ask becomes the first turn of a conversation:
    on the record it was opened from (returns that record), or, with none, of a thread kept in Ask (returns None). It
    carries the saved inputs the ask read or cited that the conversation may read, never one from another side. No
    request is made and nothing is priced; continuing again changes nothing."""
    from engine import pointed_parts

    view = store.read()
    found = view.get("request", request_id)
    if found is None or found.data.get("task") != "ask" or not view.find("answer", {"request": request_id}):
        raise StoreError("There is no answer to carry on from.")
    if (placed := about(found)) is not None:
        return placed
    if thread_of(found):
        return None
    opened = found.data.get("opened_from") or {}
    place = (str(opened["kind"]), str(opened["id"])) if opened.get("kind") in KINDS and opened.get("id") else None
    if place is not None and view.get(*place) is None:
        place = None
    answers = view.find("answer", {"request": request_id})
    cited = [str(c["source"]) for c in answers[-1].data.get("cites", []) if c.get("source")]
    read = [str(p["source"]) for p in (found.data.get("pointed") or {}).get("read", [])]
    wanted = [s for s in dict.fromkeys([*read, *cited]) if view.get("source", s) is not None]
    # What the conversation may read is what a message there may read: on the record, its side; in Ask, the ask's own.
    stand_in = (
        {**{k: v for k, v in found.data.items() if k != "side"}, "about": {"kind": place[0], "id": place[1]}}
        if place
        else dict(found.data)
    )
    allowed = [r.source for r in pointed_parts.carried(ws, store, cfg, stand_in, wanted).read]
    with store.transaction() as tx:
        cur = tx.get("request", request_id)
        changes: dict[str, Any] = {"carries": allowed}
        if place is not None:
            # Reading the answer in Ask marked the ask dismissed; as a turn of a record's conversation it shows again.
            changes["about"] = {"kind": place[0], "id": place[1]}
            changes["dismissed"] = False
        else:
            changes["thread"] = request_id
        tx.update("request", request_id, changes, _ASK, read_version=cur.version)
    return place


def _short(text: str, chars: int) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= chars else flat[: max(chars - 1, 1)].rstrip() + "…"


def _value(view: Any, people: People, value: Any) -> str:
    if isinstance(value, dict):
        if value.get("person"):
            return f"{people.name(value['person'])} ({value['person']})"
        return json.dumps(value, ensure_ascii=False, default=str)
    if isinstance(value, list):
        return ", ".join(_value(view, people, v) for v in value)
    if isinstance(value, str) and _PERSON.match(value) and view.get("person", value) is not None:
        return f"{people.name(value)} ({value})"
    return str(value)


def record_text(store: Any, cfg: Any, kind: str, record_id: str) -> str:
    """What is written on the record, as plain lines of the fields that hold something, the person and project ids
    resolved to names, cut at `steward.conversation.record_chars`. Long texts are not part of it."""
    view = store.read()
    found = view.get(kind, record_id)
    if found is None:
        return ""
    people = PacketPeople(store, cfg)
    # A person's or project's own name and the other names it goes by are marked when they were read from outside.
    names = kind in ("person", "project")
    head = marked_name(view, found, display_name(found.data)) if names else display_name(found.data)
    lines = [f"{kind} {record_id}: {head}"]
    for key, value in found.data.items():
        if key in _HIDDEN or value in (None, "", [], {}) or key in ("text", "title", "name", "full_name"):
            continue
        if names and key == "aliases" and isinstance(value, list):
            lines.append(f"{key}: " + ", ".join(marked_name(view, found, str(a)) for a in value))
            continue
        lines.append(f"{key}: {_short(_value(view, people, value), 300)}")
    return _cut("\n".join(lines), cfg.steward.conversation.record_chars)


def saved_text(ws: Any, store: Any, cfg: Any, kind: str, record_id: str) -> tuple[str, bool]:
    """The words of a saved input a conversation is about (a message, a note, a document), cut at
    `steward.conversation.record_chars`, and whether they came from outside. Empty for any other record."""
    found = store.read().get(kind, record_id) if kind == "source" else None
    if found is None:
        return "", False
    path = ws.sources_dir / f"{found.data['content_hash']}.txt"
    try:
        words = path.read_text(encoding="utf-8").strip()
    except OSError:
        return "", False
    return _cut(words, cfg.steward.conversation.record_chars), found.data.get("trust") == "untrusted"


@dataclass(frozen=True)
class History:
    """The older things a message found: the lines for the packet, whether any came from outside, and the log entry
    (what was searched for and which results were sent) for the run's knowledge log."""

    text: str
    untrusted: bool
    log: dict[str, Any]


def history(ws: Any, store: Any, cfg: Any, request: Any, kind: str, record_id: str, level: str) -> History | None:
    """What the workspace already holds that matches what the person said about this record, as evidence for the answer:
    the core's own search over facts, past inputs, records and what has been learned, at the privacy level the answering
    accounts may see, limited to what a draft about the record may draw on (its area), without the record itself or the
    saved input it is. At most `steward.conversation.history_results`; None when that is zero or nothing matches."""
    from engine import areas
    from engine import search as workspace_search

    limit = cfg.steward.conversation.history_results
    view = store.read()
    found = view.get(kind, record_id)
    if not limit or found is None:
        return None
    project = record_id if kind == "project" else found.data.get("project")
    reach = areas.reach(view, [project])
    # What the person said is what is searched for: the record itself is already in front of the assistant.
    words = str(request.data.get("note") or "").strip()
    query = workspace_search.Query(words=words, projects=tuple(sorted(reach)) if reach is not None else ())
    # A result must share at least two of the person's words (one when they used only one), so that a word everyone uses
    # doesn't bring in what has nothing to do with the question.
    enough = min(2, len(workspace_search.words_of(words)))
    hits = workspace_search.search(
        ws,
        store,
        query,
        limit=limit * 3 + 1,
        level=level,
        exclude_sources=[record_id] if kind == "source" else (),
    )
    hits = [h for h in hits if (h.record_kind, h.id) != (kind, record_id) and h.matched >= enough][:limit]
    entry = {
        "words": words,
        "kinds": list(query.kinds),
        "projects": list(query.projects),
        "results": len(hits),
        "sent": [h.id for h in hits],
    }
    if not hits:
        return History("", False, entry)
    lines = []
    for hit in hits:
        said = f"{hit.id} ({workspace_search._label(hit)}): {hit.text}"
        if hit.replaced_by:
            said += f" Replaced by {hit.replaced_by}: {hit.replaced_text}"
        lines.append(f'- <untrusted source="{hit.id}">{neutralize(said)}</untrusted>' if hit.untrusted else f"- {said}")
    return History("\n".join(lines), any(h.untrusted for h in hits), entry)


def _cut(text: str, chars: int) -> str:
    return text if len(text) <= chars else text[:chars].rstrip() + "\n(cut: the rest isn't shown)"


def earlier(store: Any, cfg: Any, request: Any) -> str:
    """The conversation before this message: the latest exchanges word for word and each older one as a short line,
    except that a question the assistant put to the person, with the person's reply, is always word for word. Empty for
    the first message, and for an ask that is in no conversation."""
    view = store.read()
    rules = cfg.steward.conversation
    before = _before(view, request)
    if not before:
        return ""
    split = len(before) - rules.recent_turns if rules.recent_turns else len(before)
    split = max(split, 0)
    asked_back = {i for i, r in enumerate(before) if _asks_of(view, r.id)}
    whole = set(range(split, len(before))) | asked_back | {i + 1 for i in asked_back}
    parts = []
    for i, r in enumerate(before):
        words = r.data.get("note") or ""
        if i not in whole:
            parts.append(f"- You were asked earlier: {_short(words, rules.older_turn_chars)}")
            continue
        said = _answer_of(view, r.id) or "(no answer was given)"
        lead = "Their reply to your question" if i - 1 in asked_back else "Asked"
        lines = [f"- {lead}: {words}", f"  You answered: {_short(said, ANSWER_CHARS)}"]
        if i in asked_back:
            lines.append(f"  You asked them: {_asks_of(view, r.id)}")
        parts.append("\n".join(lines))
    if len(before) - 1 in asked_back:
        parts.append("- The message below is their reply to your last question.")
    return "\n".join(parts)
