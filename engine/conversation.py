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

An earlier answer is repeated only where everything its run could read is on the sides the conversation is on now
(`provenance.answer_stays_apart`). Otherwise the person's question stays, and a line says the answer was left out.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from engine import provenance
from engine.names import PacketPeople, People
from engine.origin import marked_name, outside_words
from engine.record_page import _HIDDEN, display_name
from engine.storage import StoreError, WriteContext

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


def typed_before(view: Any, request: Any) -> tuple[list[str], list[str]]:
    """What the person typed earlier in this conversation: the messages this one completes, as their reply to what the
    assistant asked back about them, and the others. Each newest first."""
    before = [r for r in _before(view, request) if r.data.get("origin") == "pm"]
    completed: list[str] = []
    while before and _asks_of(view, before[-1].id):
        completed.append(str(before.pop().data.get("note") or ""))
    return completed, [str(r.data.get("note") or "") for r in reversed(before)]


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
    carries the saved inputs the ask read or cited that the conversation may read, never one from another side, and its
    answer is repeated to the assistant only where the ask itself kept to the record's sides (`earlier`). No request is
    made and nothing is priced; continuing again changes nothing."""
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
    chars = cfg.steward.conversation.record_chars
    lead = f"{kind} {record_id}: "

    def headed(words: str) -> str:
        return marked_name(view, found, words) if names else outside_words(view, found, words, "text", "title")

    # The head line is shortened before it is fenced, never after, so an outside-content mark it opens is always
    # closed: what is left of the record's room, less what the mark itself takes.
    words = display_name(found.data)
    head = headed(words)
    while len(lead) + len(head) > chars and words:
        over = len(lead) + len(head) - chars
        words = words[: max(len(words) - over - 1, 0)].rstrip()
        head = headed(words + "…" if words else "")
    lines = [f"{lead}{head}"]
    for key, value in found.data.items():
        if key in _HIDDEN or value in (None, "", [], {}) or key in ("text", "title", "name", "full_name"):
            continue
        if names and key == "aliases" and isinstance(value, list):
            lines.append(f"{key}: " + ", ".join(marked_name(view, found, str(a)) for a in value))
            continue
        # A field read from someone's mail or page is fenced as outside content, as on every packet's lists.
        lines.append(f"{key}: {outside_words(view, found, _short(_value(view, people, value), 300), key)}")
    return _cut_lines(lines, chars)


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
    #: The words shown and where each is from, so a quote opens the input it is from and outside words start nothing.
    found: tuple[Any, ...] = ()


def history(ws: Any, store: Any, cfg: Any, request: Any, kind: str, record_id: str, level: str) -> History | None:
    """What the workspace already holds that matches what the person said about this record, as evidence for the answer:
    the core's own search over facts, past inputs, records and what has been learned, at the privacy level the answering
    accounts may see, on the sides the request may read, limited to what a draft about the record may draw on (its
    area), without the record itself or the saved input it is. At most `steward.conversation.history_results`; None
    when that is zero."""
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
    enough = min(2, len(workspace_search.terms_of(words, cfg)))
    found_all = workspace_search.search(
        ws,
        store,
        query,
        limit=limit * 3 + 1,
        level=level,
        exclude_sources=[record_id] if kind == "source" else (),
        sides=provenance.search_sides(store, cfg, request.data),
    )
    hits = [h for h in found_all if (h.record_kind, h.id) != (kind, record_id) and h.matched >= enough][:limit]
    entry = {
        "words": words,
        "kinds": list(query.kinds),
        "projects": list(query.projects),
        "results": len(hits),
        "sent": [h.id for h in hits],
    }
    lines = [workspace_search.line_of(h) for h in hits]
    if found_all.no_words:
        lines.append("(Nothing older was looked for: the message has only everyday words.)")
    elif found_all.unsearched:
        # A question the older inputs might answer is never told that there is nothing.
        lines += [f"({said})" for said in found_all.caveats(bool(hits))]
    return History("\n".join(lines), any(h.untrusted for h in hits), entry, workspace_search.shown_words(hits))


def matching(ws: Any, store: Any, cfg: Any, request: Any, level: str) -> History | None:
    """What the workspace already holds that matches a question that is about no one record, as evidence for the
    answer: the core's own search, on the sides the request may read and at the privacy level the answering accounts
    may see, each line with its day and the newest first, since the question is what holds now. Half of the places go
    to the best matches and the rest to the newest, so a long history never hides its last word. At most
    `dispatch.ask.older_results` lines and `dispatch.ask.older_chars` characters. None when the setting is zero, the
    question has only everyday words, or nothing matches."""
    from engine import search as workspace_search

    rules = cfg.dispatch.ask
    words = str(request.data.get("note") or "").strip()
    if not rules.older_results or not workspace_search.terms_of(words, cfg):
        return None
    query = workspace_search.Query(words=words)
    found = workspace_search.search(
        ws,
        store,
        query,
        limit=max(rules.older_results * 10, 60),
        level=level,
        # What the question points at is already in front of the assistant.
        exclude_sources=[str(p["source"]) for p in (request.data.get("pointed") or {}).get("read", [])],
        sides=provenance.search_sides(store, cfg, request.data),
    )
    # What holds two of the question's words, or one when nothing holds more. A fact something newer replaced that this
    # question may not see is left out whole: it no longer holds, and saying so would tell of the newer one.
    known = [h for h in found if h.discarded != workspace_search.OUT_OF_DATE]
    enough = min(2, max((h.matched for h in known), default=0))
    hits = [h for h in known if h.matched >= enough]
    days = {(h.record_kind, h.id): workspace_search.day_of_hit(store, h) for h in hits}

    def newest(hit: Any) -> tuple[str, str]:
        return days[(hit.record_kind, hit.id)]

    best = hits[: (rules.older_results + 1) // 2]
    rest = sorted(hits[len(best) :], key=newest, reverse=True)
    lines, sent, used = [], [], 0
    for hit in sorted([*best, *rest[: rules.older_results - len(best)]], key=newest, reverse=True):
        line = workspace_search.line_of(hit, newest(hit)[0])
        # A line is never cut through, so an outside-content mark it opens is always closed.
        if used + len(line) + 1 > rules.older_chars:
            continue
        used += len(line) + 1
        lines.append(line)
        sent.append(hit)
    if not sent:
        return None
    # A question the older inputs might answer is never told that there is nothing more.
    lines += [said for said in (f"({c})" for c in found.caveats()) if used + len(said) + 1 <= rules.older_chars]
    entry = {
        "words": words,
        "kinds": list(query.kinds),
        "projects": [],
        "results": len(sent),
        "sent": [h.id for h in sent],
    }
    return History("\n".join(lines), any(h.untrusted for h in sent), entry, workspace_search.shown_words(sent))


def _cut_lines(lines: list[str], chars: int) -> str:
    """Whole lines up to `chars` characters, then a line that says the rest isn't shown: a line is never cut through,
    so an outside-content mark it holds keeps its close. The first line is always kept."""
    kept = lines[:1]
    used = len(kept[0]) if kept else 0
    for line in lines[1:]:
        used += 1 + len(line)
        if used > chars:
            return "\n".join(kept) + "\n(cut: the rest isn't shown)"
        kept.append(line)
    return "\n".join(kept)


def _cut(text: str, chars: int) -> str:
    return text if len(text) <= chars else text[:chars].rstrip() + "\n(cut: the rest isn't shown)"


def _kept_apart(store: Any, cfg: Any, request: Any, before: list[Any]) -> set[str]:
    """The ids of the earlier messages whose answers this message's packet must not repeat: those whose run could read
    more than this one may. An answer from before earlier answers were held to this rule goes with the ones it was
    shown."""
    view = store.read()
    apart: set[str] = set()
    allowed = provenance.request_sides(store, cfg, request.data)
    for r in before:
        answers = view.find("answer", {"request": r.id})
        if not answers:
            continue
        cited = [str(c["source"]) for a in answers for c in a.data.get("cites") or [] if c.get("source")]
        shown_one = bool(apart) and not (r.data.get("provenance") or {}).get("earlier_checked")
        if shown_one or provenance.answer_stays_apart(view, cfg, r.data, allowed, cited):
            apart.add(r.id)
    return apart


#: What stands in the place of an earlier answer that isn't repeated.
LEFT_OUT = "(left out: that answer may hold words from another side. Don't guess what it said)"


def earlier(store: Any, cfg: Any, request: Any) -> str:
    """The conversation before this message: the latest exchanges word for word and each older one as a short line,
    except that a question the assistant put to the person, with the person's reply, is always word for word. An answer
    whose run could read more than this message may is left out, with a line that says so; the person's own words
    stay. Empty for the first message, and for an ask that is in no conversation."""
    view = store.read()
    rules = cfg.steward.conversation
    before = _before(view, request)
    if not before:
        return ""
    split = len(before) - rules.recent_turns if rules.recent_turns else len(before)
    split = max(split, 0)
    apart = _kept_apart(store, cfg, request, before)
    asked_back = {i for i, r in enumerate(before) if _asks_of(view, r.id)}
    whole = set(range(split, len(before))) | asked_back | {i + 1 for i in asked_back}
    parts = []
    for i, r in enumerate(before):
        words = r.data.get("note") or ""
        if i not in whole:
            parts.append(f"- You were asked earlier: {_short(words, rules.older_turn_chars)}")
            continue
        answers = view.find("answer", {"request": r.id})
        answer = answers[-1] if answers else None
        # An earlier answer written by a run on outside content carries outside words on: it stays marked as outside,
        # shortened before it is marked so the mark is never cut off.
        said = (
            outside_words(view, answer, _short(str(answer.data["text"]), ANSWER_CHARS), "text")
            if answer is not None and answer.data.get("text")
            else "(no answer was given)"
        )
        if r.id in apart:
            said = LEFT_OUT
        lead = "Their reply to your question" if i - 1 in asked_back else "Asked"
        lines = [f"- {lead}: {words}", f"  You answered: {said}"]
        if i in asked_back and answer is not None and r.id not in apart:
            lines.append(f"  You asked them: {outside_words(view, answer, str(answer.data.get('asks') or ''), 'asks')}")
        parts.append("\n".join(lines))
    if len(before) - 1 in asked_back:
        gone = ", which isn't shown here" if before[-1].id in apart else ""
        parts.append(f"- The message below is their reply to your last question{gone}.")
    return "\n".join(parts)


def unanswered(view: Any, request: Any) -> str | None:
    """Why a question that has ended has no answer to read, or None when it has one or is still under way: the answer's
    quotes stood nowhere in the material (`not_backed`), the person took the answer back with the rest (`taken_back`),
    something was changed without a word of answer (`changed`), or nothing came of it (`nothing`)."""
    data = request.data
    if data.get("task") != "ask" or data.get("state") not in ("review", "done"):
        return None
    if any(view.find(kind, {"request": request.id}) for kind in ("answer", "setting_proposal", "report")):
        return None
    changeset = view.get("changeset", data["changeset"]) if data.get("changeset") else None
    ops = changeset.data["ops"] if changeset is not None else []
    if answers := [o for o in ops if (o.get("op") or {}).get("op") == "answer"]:
        return (
            "taken_back" if any(o.get("status") == "undone" and not o.get("lapsed") for o in answers) else "not_backed"
        )
    return "changed" if any(o.get("status") in ("applied", "held", "undone") for o in ops) else "nothing"
