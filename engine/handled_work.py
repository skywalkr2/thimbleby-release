"""What the assistant did (design 7.20): one result for each thing that came in or that the person asked for, on
Handled.

A result is one finished request with a step to show: what it was, what was done in one sentence, when, and how it
stands (`standing`). It is listed under its day, newest first, for `watch.handled_keep_days` (a filter made when the
list is read: no record changes). Opened (`detail`), it names every single step of the change, each with how it stands
now, so a fact, a field, an item, a thing learned and a question asked are all there with their own way back. Reading it
changes nothing; **View source** opens the input the result cites, read-only, at the quote the item rests on.

What the engine settled of what the assistant had learned is listed the same way (`_settled_learning`), and so are the
facts brought together in the one look at what was on file twice (`engine.facts_tidy`), so neither is only in a log.

**Ask to reconsider** starts one rerun of that work, named after it: a new request that redoes the result (as a
send-back does, with the earlier work as its `previous`), recorded as a signal. While that rerun waits for a go, is
queued or is running, asking again queues nothing more; Undo takes the rerun back until it has started.

Nothing here calls AI or reaches a service.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any, Literal

from engine import (
    change_account,
    change_rows,
    facts_tidy,
    knowledge,
    redo,
    reversal,
    said_records,
    sides,
    source_intake,
    to_you,
)
from engine.handled import _expired, _stamp, kept_since, read_part_line
from engine.intake import source_text
from engine.storage import StoreError, WriteContext

#: What an intake item that has not been read yet is called.
NOT_READ = "not_read"

#: How a result stands: `done`; `asks` (a step waits for the person's answer); `part_undone` and `undone` (they took
#: some or all of it back); `not_done` (nothing in it could be recorded).
Standing = Literal["done", "asks", "part_undone", "undone", "not_done"]

#: How a step ended when it is not simply done: a held step the person answered, a question put to someone, or something
#: learned that is no longer used.
Ended = Literal["waiting", "yes", "no", "answered", "dropped", "taken_out", "not_used"]

_LEARNED = frozenset((*knowledge.KINDS, "rule"))

_PM = WriteContext(actor="pm", trust="trusted", op="handled.reconsider")
_UNDO = WriteContext(actor="pm", trust="trusted", op="handled.reconsider.undo")

#: The note on the signal recorded when the person asks for a reconsideration.
ASKED_NOTE = "Asked to reconsider"
#: What a rerun's note tells the assistant: no new instruction, only to look at the work again.
RECONSIDER_NOTE = "The person asked for this work to be reconsidered, with no new instruction. Look at it again."


def _source_of(view: Any, request: dict[str, Any]) -> tuple[Any | None, dict[str, Any]]:
    source = view.get("source", request["source"]) if request.get("source") else None
    return source, (source.data.get("watched") if source is not None else None) or {}


def _title(source: Any | None, changeset: dict[str, Any] | None) -> str:
    topic = " ".join(str((changeset or {}).get("topic") or "").split())
    if source is not None and source.data.get("title"):
        return str(source.data["title"])
    return topic or change_account.title(changeset or {})


def _ended(view: Any, outcome: Mapping[str, Any], ref: Mapping[str, Any] | None) -> tuple[Ended | None, str | None]:
    """How a step ended, and the answer when a question got one; (None, None) for a step that is simply done."""
    asked = any(p.get("severity") == "hold" for p in outcome.get("problems") or [])
    status = outcome.get("status")
    if status == "held":
        return "waiting", None
    if asked and status == "undone":
        return "no", None
    if status != "applied" or ref is None:
        return None, None
    found = view.get(ref["kind"], ref["id"])
    if ref["kind"] in _LEARNED and (found is None or found.data.get("status") != "active"):
        # What was set aside as it was learned was never in use, so it can't have been taken out.
        return ("not_used" if found is not None and not knowledge.was_in_use(found.data) else "taken_out"), None
    if ref["kind"] == "question" and found is not None:
        state = found.data.get("status")
        if state == "answered":
            return "answered", found.data.get("answer") or None
        return ("dropped", None) if state == "dropped" else ("waiting", None)
    return ("yes", None) if asked else (None, None)


def _items(changeset: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Every step of a change that is news to the person, whatever became of it, with the record it made and the exact
    words it rests on, when it has any."""
    ops = changeset.get("ops") or []
    found = []
    for o in ops:
        op = o.get("op") or {}
        if op.get("op") == "answer" or change_rows.bookkeeping_op(o, ops):
            continue
        text = o.get("label") or next(
            (str(op[k]) for k in ("text", "title", "name", "full_name", "answer") if op.get(k)), ""
        )
        ref = next(iter(o.get("records") or []), None)
        quote = (op.get("evidence") or {}).get("quote")
        found.append(
            {
                "index": o["index"],
                "title": " ".join(str(text).split()),
                "status": o.get("status"),
                "kind": ref["kind"] if ref else None,
                "record": ref["id"] if ref else None,
                "quote": quote or None,
            }
        )
    return found


def _settled_learning(changeset: Mapping[str, Any]) -> bool:
    """Whether a change is the engine's own settling of what the assistant had learned."""
    touched = [
        ((o.get("op") or {}).get("record") or {}).get("kind")
        for o in changeset.get("ops") or []
        if (o.get("op") or {}).get("op") == "record.edit"
    ]
    return bool(touched) and len(touched) == len(changeset["ops"]) and set(touched) <= _LEARNED


def is_result(
    view: Any, cfg: Any, request: Any, changes: Mapping[str, Any] | None = None
) -> tuple[Any, dict[str, Any]] | None:
    """The request's changeset and the request's data when it is a result: finished work on something that came in or
    that the person handed over or asked for (an edit they made on a screen themselves is not the assistant's work), or
    what the engine settled of what was learned or brought together of what was known twice, with a step to show, that
    What changed would list (`change_rows.hidden`). `changes` holds the changes already read, by id, for a caller that
    read them together."""
    d = request.data
    if d.get("state") not in ("done", "review") or not d.get("changeset") or d.get("dismissed"):
        return None
    cs = changes.get(d["changeset"]) if changes is not None else view.get("changeset", d["changeset"])
    if cs is None or cs.data["status"] == "rejected":
        return None
    origin = d.get("origin")
    if origin == "pm" and not (d.get("source") or cs.data.get("run")):
        return None
    if origin not in ("input", "pm") and d.get("task") != facts_tidy.TASK and not _settled_learning(cs.data):
        return None
    if change_rows.hidden(d, cs.data, cfg) or not _items(cs.data):
        return None
    return cs, d


def standing(changeset: Mapping[str, Any]) -> Standing:
    """How a result stands, from its steps."""
    states = [i["status"] for i in _items(changeset)]
    if "held" in states:
        return "asks"
    if "applied" not in states:
        return "undone" if "undone" in states else "not_done"
    return "part_undone" if changeset.get("status") == "partly_undone" else "done"


def sentence(
    cfg: Any, request: Mapping[str, Any], changeset: Mapping[str, Any], said_to: Callable[[str], str] = str
) -> str:
    """What was taken care of, in words: the change's account (`change_account`), then the line that says the rest of
    the input wasn't read when only its first part was."""
    said = " ".join(change_account.account(cfg, changeset, said_to).split())
    return " ".join(part for part in (said, read_part_line(cfg, request)) if part)


def results(
    ws: Any,
    store: Any,
    cfg: Any,
    now: datetime | None = None,
    side: str | None = None,
    query: str = "",
) -> list[dict[str, Any]]:
    """Every result, newest first, left out when it is older than `watch.handled_keep_days`. With a `side`, only what
    came from a source serving that side (`sides.watch_source_in_side`) or is about a project on it; `query` keeps the
    results whose words (title, sentence, source, items) hold every word of it."""
    now = now or datetime.now(UTC)
    view = store.read()
    cutoff = kept_since(cfg, now)
    labels = {s.id: s.label or s.id for s in cfg.watch.sources}
    words = query.lower().split()
    out: list[dict[str, Any]] = []
    # A result is listed for `watch.handled_keep_days` only, so the requests to look at are the ones made within that
    # window (found by the day they were made, a day either side of the edge being checked exactly below), and only
    # those that have a change; their changes and sources are read together.
    first_day = (cutoff - timedelta(days=2)).date().isoformat()
    asked = [
        r
        for r in view.since("request", "created_at", first_day)
        if r.data.get("state") in ("done", "review")
        and not r.data.get("dismissed")
        and r.data.get("changeset")
        and not _expired(r.data["created_at"], cutoff)
    ]
    changes = view.get_many("changeset", {r.data["changeset"] for r in asked})
    sources = view.get_many("source", {r.data["source"] for r in asked if r.data.get("source")})
    to_them = to_you.speaker(view, cfg)
    side_of: dict[str | None, Any] = {}
    for request in asked:
        found = is_result(view, cfg, request, changes)
        if found is None:
            continue
        cs, d = found
        source = sources.get(d["source"]) if d.get("source") else None
        watched = (source.data.get("watched") if source is not None else None) or {}
        source_id = watched.get("source")
        # What no input brought is on the side of the project it is about.
        own_side = (
            sides.side_of_project(view, cfg, d["about"]["id"])
            if d["task"] == facts_tidy.TASK and d.get("about")
            else None
        )
        if side is not None and own_side != side and not sides.watch_source_in_side(view, cfg, source_id, side):
            continue
        items = _items(cs.data)
        if source_id and source_id not in side_of:
            side_of[source_id] = sides.watch_source_side(view, cfg, source_id)
        message = partial(source_text, ws, store, d.get("source"))
        told = said_records.of_change(store, cfg, sentence(cfg, d, cs.data, to_them), cs.data, message)
        title = _title(source, cs.data)
        row = {
            "id": request.id,
            "changeset": cs.id,
            # A subject is the message's own words; only a name the assistant gave can hold a number of ours.
            "title": title
            if source is not None and source.data.get("title")
            else said_records.of_change(store, cfg, title, cs.data, message).text,
            "sentence": told.text,
            "named": [asdict(n) for n in told.named],
            "source": labels.get(source_id or "", source_id or ""),
            "source_id": source_id,
            "side": side_of[source_id] if source_id else own_side,
            "at": str(d["created_at"]),
            "steps": len(items),
            "standing": standing(cs.data),
            "came": came(d),
            "done_at": str(cs.data["created_at"]),
        }
        hay = " ".join([row["title"], row["sentence"], row["source"], *(i["title"] for i in items)]).lower()
        if all(w in hay for w in words):
            out.append(row)
    out.sort(key=lambda r: (_stamp(r["at"]) or datetime.min.replace(tzinfo=UTC), r["id"]), reverse=True)
    return out


def came(request: Mapping[str, Any]) -> Literal["in", "asked", "own"]:
    """Where a result's work came from: something that came in, something the person asked for or handed over, or the
    engine's own settling."""
    return {"input": "in", "pm": "asked"}.get(str(request.get("origin")), "own")  # type: ignore[return-value]


def new_count(ws: Any, store: Any, cfg: Any, now: datetime | None = None, side: str | None = None) -> int:
    """How many results were done since the person last opened Handled (all of them when they never have): the number
    the home screen's way to the list carries."""
    from engine.names import People
    from engine.waiting import looked_at

    since = looked_at(store.read(), People(store, cfg).pm, "handled")
    found = results(ws, store, cfg, now, side)
    return sum(1 for r in found if since is None or (at := _stamp(r["done_at"])) is None or at > since)


def unread(ws: Any, store: Any, cfg: Any, now: datetime | None = None, side: str | None = None) -> list[dict[str, Any]]:
    """The intake items of a source that are not read yet (waiting for their turn, running or waiting for a go), each
    as the item it is, newest first: what a source's first read has still to do."""
    view = store.read()
    labels = {s.id: s.label or s.id for s in cfg.watch.sources}
    out: list[dict[str, Any]] = []
    for request in view.marked("request", "intake"):
        d = request.data
        if not d.get("intake") or d.get("dismissed") or not source_intake.unfinished(d):
            continue
        source, watched = _source_of(view, d)
        source_id = watched.get("source") or d["intake"]
        if side is not None and not sides.watch_source_in_side(view, cfg, source_id, side):
            continue
        out.append(
            {
                "id": request.id,
                "title": _title(source, None),
                "source": labels.get(source_id, source_id),
                "source_id": source_id,
                "side": sides.watch_source_side(view, cfg, source_id),
                "at": str(d["created_at"]),
                "reading": NOT_READ,
            }
        )
    out.sort(key=lambda r: (_stamp(r["at"]) or datetime.min.replace(tzinfo=UTC), r["id"]), reverse=True)
    return out


def _rerun_of(view: Any, request_id: str) -> Any | None:
    """The rerun of a request that has not finished and has not been taken back (one asked for here, or a send-back),
    or None."""
    for other in view.list("request"):
        d = other.data
        if (
            d.get("previous") == request_id
            and not d.get("dismissed")
            and d["state"] in ("queued", "running", "needs_you")
        ):
            return other
    return None


def detail(ws: Any, store: Any, cfg: Any, request_id: str) -> dict[str, Any] | None:
    """One result opened: what was done in one sentence, every step with how it stands now, the saved input it came from
    and the words of the first item that rests on one (`quote`), where View source opens it, and the rerun already
    started, if any. None when the request is not a result."""
    view = store.read()
    request = view.get("request", request_id)
    found = is_result(view, cfg, request) if request is not None else None
    if found is None:
        return None
    cs, d = found
    source, watched = _source_of(view, d)
    items = _items(cs.data)
    outcomes = {o["index"]: o for o in cs.data["ops"]}
    opened = []
    for item in items:
        ref = {"kind": item["kind"], "id": item["record"]} if item["record"] else None
        ended, answer = _ended(view, outcomes[item["index"]], ref)
        entry = item["status"] == "applied" and item["kind"] in _LEARNED
        known = view.get(ref["kind"], ref["id"]) if entry and ref else None
        version = known.version if known is not None else None
        opened.append({**item, "learned": entry, "version": version, "ended": ended, "answer": answer})
    cited = next((i for i in items if i["quote"]), None)
    rerun = _rerun_of(view, request_id)
    return {
        "id": request.id,
        "changeset": cs.id,
        "title": _title(source, cs.data),
        "sentence": sentence(cfg, d, cs.data, to_you.speaker(view, cfg)),
        "at": str(d["created_at"]),
        "standing": standing(cs.data),
        "came": came(d),
        "items": opened,
        "source": source.id if source is not None else None,
        "quote": cited["quote"] if cited else None,
        "reconsidering": rerun.id if rerun is not None else None,
        "can_reconsider": came(d) != "own",
    }


def reconsider(store: Any, cfg: Any, request_id: str, now: datetime | None = None) -> tuple[str, bool]:
    """Ask for a result's work to be done again: one new request that redoes it, with the earlier work as its
    `previous`, and a signal that the person asked. The earlier result stays as it is until the new one replaces it.
    Asking while a rerun (this one, or a send-back) has not finished returns that one (`True` as the second value) and
    queues nothing more, however many times or from however many places it is asked. Returns the
    request and whether it was already there. Raises `StoreError` for a request that is not a result."""
    from engine.dispatcher import signal_in

    now = now or datetime.now(UTC)
    with store.transaction() as tx:
        start = tx.ledger_position()
        old = tx.get("request", request_id)
        if old is None or is_result(tx, cfg, old) is None:
            raise StoreError("That isn't work the assistant took care of.")
        for other in tx.find("request", {"previous": request_id}):
            d = other.data
            if not d.get("dismissed") and d["state"] in ("queued", "running", "needs_you"):
                return other.id, True
        made = redo.again_in(tx, old, RECONSIDER_NOTE, _PM, now, previous=request_id)
        changeset = old.data["changeset"]
        signal_in(tx, cfg, "pulled_back", [request_id], ASKED_NOTE, now, changeset=changeset, from_entry=start)
    return made, False


def take_back_reconsider(store: Any, request_id: str) -> None:
    """Undo `reconsider` while the rerun has not started: it is set aside without running, and the correction is taken
    back. Raises `StoreError` once the assistant has started on it, or when it is not a rerun asked for here."""
    with store.transaction() as tx:
        rerun = tx.get("request", request_id)
        if rerun is None or not str(rerun.data.get("note") or "").endswith(RECONSIDER_NOTE):
            raise StoreError("That isn't a reconsideration that was asked for.")
        asked = reversal.signal_of(tx, ("pulled_back",), "request", request_id)
        if asked is None:
            raise StoreError(reversal.NOTHING if rerun.data.get("dismissed") else reversal.STARTED)
        after = reversal.take_back_in(store, tx, asked, _UNDO)
    after()
