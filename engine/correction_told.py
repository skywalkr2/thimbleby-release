"""What came of the corrections the person typed on a to-do, a question, a calendar entry or a fact (design 7.18): each
says that it was taken, whether it is still being worked on, and what it did.

Plain functions over a read of the records, with no AI. A correction starts two pieces of work: the change it asks for
and what is learned from it (`engine/corrections.py`). The change is followed here, from the first try to the one that
stands now; the learning is `engine/learned.py`, and `beside` puts the two together, so no screen has to."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from engine import learned
from engine.catch_up import THEIR_WORDS
from engine.change_rows import bookkeeping_op
from engine.intake import NOTE_KIND
from engine.names import People
from engine.storage import Store
from engine.storage.store import id_number
from engine.today import zone

WORKING, STOPPED, ASKS, CHANGED, UNDONE, NOTHING = "working", "stopped", "asks", "changed", "undone", "nothing"
#: The states of a correction there is nothing left to do about.
OVER = (CHANGED, UNDONE, NOTHING)
#: What a request says it waits for while nothing holds it up.
_ON_ITS_WAY = "With the assistant"


@dataclass(frozen=True)
class Told:
    """One correction: the request it started (`id`), the item it is about, its words (`pasted`: nothing was typed, and
    the words are what was pasted), the try that stands now with its change, and how that stands. `waiting` is what
    holds it up, and `asks` the open questions to the person it ended in."""

    id: str
    about: tuple[str, str]
    said: str
    pasted: bool
    at: str
    request: Any
    state: str
    changeset: Any | None = None
    waiting: str | None = None
    asks: tuple[Any, ...] = ()


def steps(changeset: Any | None) -> list[dict[str, Any]]:
    """What a change did, without the steps that are no news to the person."""
    ops = changeset.data["ops"] if changeset is not None else []
    return [o for o in ops if not bookkeeping_op(o, ops)]


def _open_questions(view: Any, ops: list[dict[str, Any]], person: str | None) -> list[Any]:
    """The questions to the person that these steps ask and nobody has answered yet."""
    ids = []
    for o in ops:
        if o["status"] not in ("applied", "held"):
            continue
        ids += [o["question"]] if o.get("question") else []
        if o["op"].get("op") == "question.add":
            ids += [r["id"] for r in o.get("records") or [] if r["kind"] == "question"]
    found = [view.get("question", i) for i in dict.fromkeys(ids)]
    return [q for q in found if q is not None and q.data["status"] == "open" and q.data.get("to") == person]


def _asked_only(view: Any, o: dict[str, Any], person: str | None) -> bool:
    """Whether a step did nothing but put a question to the person."""
    asked = [view.get("question", r["id"]) for r in o.get("records") or [] if r["kind"] == "question"]
    return o["op"].get("op") == "question.add" and any(q is not None and q.data.get("to") == person for q in asked)


def _stands(view: Any, request: Any, changeset: Any | None, person: str | None) -> tuple[str | None, tuple[Any, ...]]:
    """How a correction's request stands, and the open questions it ended in. None when the person let it go, or when
    all it did was ask something that has been answered since."""
    data = request.data
    if data.get("dismissed"):
        return None, ()
    if data["state"] in ("queued", "running"):
        return WORKING, ()
    if data["state"] in ("needs_you", "failed"):
        return STOPPED, ()
    ops = steps(changeset)
    asks = tuple(_open_questions(view, ops, person))
    if asks or any(o["status"] == "held" for o in ops):
        return ASKS, asks
    applied = [o for o in ops if o["status"] == "applied"]
    if any(not _asked_only(view, o, person) for o in applied):
        return CHANGED, ()
    if applied:
        return None, ()
    return (UNDONE if any(o["status"] == "undone" for o in ops) else NOTHING), ()


def corrections(store: Store, cfg: Any, now: datetime) -> list[Told]:
    """The corrections still of use, newest first. One still worked on or stopped is always here. One that ended is here
    for `watch.handled_keep_days`, and an earlier one about the same item only until the person has seen what it did or
    took it back. One that asks something is here until it is answered (its question, older than those days and seen, is
    found where questions are)."""
    view = store.read()
    person = People(store, cfg).pm
    since = (now.astimezone(zone(cfg)) - timedelta(days=cfg.watch.handled_keep_days)).date().isoformat()
    fields = ("about", "source", "previous", "state", "created_at", "superseded_by")
    rows = {r[0]: dict(zip(fields, r[1:], strict=True)) for r in view.project("request", fields, _THEIR_NOTES)}
    found: list[Told] = []
    tries = [
        i
        for i, row in rows.items()
        if row["about"]
        and row["source"]
        and not row["superseded_by"]
        and (row["state"] != "done" or str(row["created_at"]) >= since)
    ]
    requests = view.get_many("request", tries)
    redone = {r.data["previous"] for r in requests.values() if r.data.get("previous")}
    view.get_many("source", [r.data["source"] for r in requests.values()])
    view.get_many("changeset", [r.data["changeset"] for r in requests.values() if r.data.get("changeset")])
    for request in requests.values():
        source = view.get("source", request.data["source"])
        if request.id in redone or source is None or source.data.get("kind") != f"{NOTE_KIND}change_requested":
            continue
        first = _first_try(view, request)
        changeset = view.get("changeset", request.data["changeset"]) if request.data.get("changeset") else None
        state, asks = _stands(view, request, changeset, person)
        if state is None or (state in OVER and str(request.data["created_at"]) < since):
            continue
        outside = source.data.get("trust") != "trusted"
        typed = first.data.get("note") if outside else None
        waiting = request.data.get("waiting")
        found.append(
            Told(
                id=first.id,
                about=(first.data["about"]["kind"], first.data["about"]["id"]),
                said=" ".join(str(typed or source.data.get("title") or "").split()),
                pasted=outside and not typed,
                at=str(first.data["created_at"]),
                request=request,
                state=state,
                changeset=changeset,
                waiting=None if state in OVER or str(waiting or "").startswith(_ON_ITS_WAY) else waiting,
                asks=asks,
            )
        )
    found.sort(key=lambda c: id_number(c.id) or 0, reverse=True)
    kept: list[Told] = []
    newer: set[tuple[str, str]] = set()
    for one in found:
        seen = one.state == UNDONE or (one.changeset is not None and one.changeset.data["reviewed"])
        if one.about not in newer or one.state not in OVER or not seen:
            kept.append(one)
        newer.add(one.about)
    return kept


#: The requests made of words the person typed on an item or handed in.
_THEIR_NOTES = {"origin": "pm", "task": "notes"}


def _first_try(view: Any, request: Any) -> Any:
    """The request a correction started, from any later try at it."""
    passed = {request.id}
    while (before := request.data.get("previous") or request.data.get("returned_from")) and before not in passed:
        passed.add(before)
        earlier = view.get("request", before)
        if earlier is None or not earlier.data.get("about"):
            break
        request = earlier
    return request


def _changed_it(told: Told) -> bool:
    """Whether a step of what the correction did, not taken back, is about the item that was corrected."""
    kind, record_id = told.about
    return any(
        o["status"] == "applied" and r["kind"] == kind and r["id"] == record_id
        for o in steps(told.changeset)
        for r in o.get("records") or []
    )


@dataclass(frozen=True)
class Learnt:
    """A line of what was learned, with the correction it stands under (None: it stands on its own), whether a later
    correction was made about the same item, and, for one that taught nothing, whether the correction still changed
    something."""

    line: learned.Line
    under: str | None
    earlier: bool
    changed: bool


def beside(view: Any, lines: Sequence[learned.Line], told: Sequence[Told]) -> list[Learnt]:
    """What was learned from each correction, beside what came of it: nothing is said of the learning of a correction
    that is still worked on until something was learned, and that an earlier correction taught nothing is no news once
    there is a later one."""
    last: dict[str, int] = defaultdict(int)
    for signal in view.shared_list("signal"):
        if signal.data["kind"] in THEIR_WORDS:
            for ref in signal.data.get("refs") or []:
                last[ref] = max(last[ref], id_number(signal.id) or 0)
    shown = {c.id: c for c in told}
    out = []
    for line in lines:
        signal = view.get("signal", line.signal)
        mine = shown.get(signal.data.get("request") or "")
        number = id_number(line.signal) or 0
        earlier = any(last[ref] > number for ref in signal.data.get("refs") or [])
        if line.state != learned.LEARNED and mine is not None and mine.state == WORKING:
            continue
        if line.state == learned.NOTHING and earlier:
            continue
        out.append(Learnt(line, mine.id if mine else None, earlier, changed=mine is not None and _changed_it(mine)))
    return out
