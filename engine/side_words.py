"""What work on one side is shown in place of words the assistant wrote with another side in view (design 6.18).

A note or an Ask on no side reads the whole workspace, so what it writes into a to-do, a question or a fact can hold
another side's words. Once the item sits on a side, that side's work reads it. Such work is shown the person's own
words instead: the ones the step quoted from their note, else a note of one sentence when they said which side the item
is for. An item that was put on its side without asking them came from a note that may say something of another side
beside it, in the same sentence too, so of that one only the quote is shown, however short. Words the person has written
on the item since are theirs and are shown as they are, and so is everything on the person's own screens.

`shown_to` gives the store those words for as long as a packet is being built or searched, so whatever reads a record
then gets them, an add-on's work included, and nothing that builds a packet has to remember the rule.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

#: The words of each kind that a run writes itself: the one line the person's words take the place of, then the detail
#: that is left out with it (each with its empty value).
_WORDS: dict[str, tuple[str, dict[str, Any]]] = {
    "action": ("text", {"notes": None, "reply": None, "work": None}),
    "question": ("title", {"text": "", "options": [], "matters_for": None, "would_change": None}),
    "fact": ("text", {}),
}
#: The fields that file an item under a project, which say its side.
_PLACED = ("project", "projects")
#: A quote shorter than this many words says too little on its own, so the note stands in for it.
_QUOTE_WORDS = 4
_CHARS = 300
#: What stands where the person's words can't be told.
_LEFT_OUT = "(left out: it was written with another side in view)"


@contextmanager
def shown_to(store: Any, sides: frozenset[str] | None) -> Iterator[None]:
    """Records read on this thread inside the block are as work on `sides` may see them. None is work that reads every
    side, which sees them as they are."""
    if sides is None:
        yield
        return
    with store.showing(_words(store.read(), sides)):
        yield


def _words(view: Any, sides: frozenset[str]) -> dict[tuple[str, str], dict[str, Any]]:
    """The words to show in place of its own, by (kind, id), for each record whose words saw a side outside `sides`."""
    found: dict[tuple[str, str], dict[str, Any]] = {}
    saw: dict[str, bool] = {}

    def saw_more(request_id: str | None) -> bool:
        if not request_id:
            return False
        if request_id not in saw:
            saw[request_id] = _saw_more(view, view.get("request", request_id, include_deleted=True), sides)
        return saw[request_id]

    for kind, (line, detail) in _WORDS.items():
        for record_id, (_, request_id) in view.creations(kind).items():
            if not saw_more(request_id):
                continue
            record = view.get(kind, record_id)
            if record is None:
                continue
            fields = [line, *(f for f in detail if record.data.get(f))]
            rows = view.ledger(kind=kind, record_id=record_id, fields=fields)
            last = {row["field"]: row for row in rows}
            theirs = {f for f, row in last.items() if row["op"] != "undo" and not saw_more(row.get("request"))}
            shown = {f: detail[f] for f in fields if f != line and f not in theirs}
            if line not in theirs:
                placed = view.ledger(kind=kind, record_id=record_id, fields=list(_PLACED))
                request = view.get("request", request_id, include_deleted=True)
                shown[line] = _own_words(view, request, rows, picked=_picked(placed))
            if shown:
                found[(kind, record_id)] = shown
    return found


def _saw_more(view: Any, request: Any, sides: frozenset[str]) -> bool:
    """Whether a request's run read the whole workspace and held something from a side outside `sides`, by what its
    packet carried. One that kept no such account is taken to have, when
    nothing it was attached to limited it and it had a run."""
    from engine.origin import made_on_screen
    from engine.provenance import ASKS_FOR_SIDE

    if request is None or request.data.get("task") not in ASKS_FOR_SIDE:
        return False
    held = request.data.get("provenance")
    if held is None:
        attached = any(request.data.get(f) for f in ("project", "side", "about"))
        return not attached and not made_on_screen(view, request.id)  # what the person did themselves had no run
    return not held.get("bound") and bool(held.get("unknown") or not set(held.get("sides") or []) <= sides)


def _picked(placed: list[Mapping[str, Any]]) -> bool:
    """Whether the person said which project an item is filed under: the last entry that set it is theirs and not an
    Undo."""
    return bool(placed) and placed[-1].get("actor") == "pm" and placed[-1]["op"] != "undo"


def _own_words(view: Any, request: Any, rows: list[Mapping[str, Any]], *, picked: bool) -> str:
    """The person's words an item was made from: those its step quoted from their note, else the note, on one line. The
    note counts only when it is one sentence and the person said which side the item is for."""
    from engine.sure import sentences

    source = view.get("source", request.data["source"]) if request.data.get("source") else None
    trusted = source is not None and source.data.get("trust") == "trusted"
    theirs = {"note", *([source.id] if trusted else [])}
    quotes = [e for row in rows if (e := row.get("evidence")) and e.get("source") in theirs]
    quote = " ".join(str(quotes[0].get("quote") or "").split()) if quotes else ""
    note = " ".join(str(request.data.get("note") or "").split()) if request.data.get("origin") == "pm" else ""
    title = " ".join(str(source.data.get("title") or "").split()) if trusted else ""
    if not picked or len(sentences(str(request.data.get("note") or ""))) > 1:
        note = title = ""
    words = quote if len(quote.split()) >= _QUOTE_WORDS else note or quote or title or _LEFT_OUT
    return words if len(words) <= _CHARS else words[:_CHARS].rstrip() + "..."
