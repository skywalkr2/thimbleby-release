"""What work on one side is shown in place of words the assistant wrote with another side in view (design 6.18).

A note or an Ask on no side reads the whole workspace, so what it writes into a to-do, a question or a fact can hold
another side's words. Once the item sits on a side, that side's work reads it. Such work is shown the person's own
words instead: the ones the step quoted from their note, else a note of one sentence when they said which side the item
is for. An item that was put on its side without asking them came from a note that may say something of another side
beside it, in the same sentence too, so of that one only the quote is shown, however short. Words the person has written
on the item since are theirs and are shown as they are, and so is everything on the person's own screens.

The same holds for what came of a mail message read for one side and was filed on another, by the project the message is
about (`engine/mail_project.py`) or by the person's hand: the other side's work is shown the words the item rests on and
nothing else of the message.

`shown_to` gives the store those words for as long as a packet is being built or searched, so whatever reads a record
then gets them, an add-on's work included, and nothing that builds a packet has to remember the rule.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from engine.quoted_words import in_whole_words
from engine.storage.store import id_number

#: For each kind a run writes, the one line the person's words take the place of, then the fields shown as they are:
#: ids, days, choices from a list and the quote the item rests on. Every other field can hold words the run wrote, so
#: it is left out (`_detail`), and a field added to a record is left out until it is named here.
_WORDS: dict[str, tuple[str, frozenset[str]]] = {
    "action": (
        "text",
        frozenset(
            {
                "id",
                "stage",
                "project",
                "owners",
                "due",
                "effort_minutes",
                "lead_days",
                "status",
                "secret_left_out",
                "reply_reviewed",
                "reply_owed",
                "replies_to",
                "asker",
                "remind_at",
                "by_kind",
                "told",
                "followed_up",
                "event",
                "series",
                "done_by",
                "reported_by",
                "source",
                "evidence",
                "filed_by",
                "promised_to",
                "basis",
                "said_by",
                "due_check",
                "due_event",
                "cant_wait",
                "proposed_event",
                "due_by_person",
                "repeat",
                "occurrence_of",
                "repeat_day",
            }
        ),
    ),
    "question": (
        "title",
        frozenset(
            {
                "id",
                "stage",
                "to",
                "kind",
                "projects",
                "filed_by",
                "event",
                "series",
                "secret_left_out",
                "needed_by",
                "batch",
                "status",
                "sent_at",
                "followed_up",
                "kept_open_by",
                "source",
                "raised_by",
                "provenance",
                "home_side",
                "added_sides",
                "sides_unknown",
                "sides_allowed",
                "asker",
            }
        ),
    ),
    "fact": (
        "text",
        frozenset(
            {
                "id",
                "stage",
                "project",
                "source",
                "evidence",
                "filed_by",
                "trust",
                "key",
                "as_of",
                "supersedes",
                "basis",
                "said_by",
                "event",
                "series",
                "other_sender",
                "reaches_children",
                "on",
                "on_kind",
                "on_asks",
                "remind_at",
            }
        ),
    ),
}
#: The fields that file an item under a project, which say its side.
_PLACED = ("project", "projects")
#: A quote shorter than this many words says too little on its own, so the note stands in for it.
_QUOTE_WORDS = 4
_CHARS = 300
#: What stands where the person's words can't be told.
_LEFT_OUT = "(left out: it was written with another side in view)"


def _detail(view: Any, kind: str, data: Mapping[str, Any]) -> dict[str, Any]:
    """What each filled-in field of a record that isn't shown as it is stands as instead: its empty value, or, for what
    something waits for, that it waits."""
    line, kept = _WORDS[kind]
    found: dict[str, Any] = {}
    for name, field in view.models[kind].model_fields.items():
        if name == line or name in kept or not data.get(name):
            continue
        if name == "on_hold":
            found[name] = {**data[name], "waiting_for": _LEFT_OUT}
        elif name == "held_for":
            found[name] = {**data[name], "words": None}
        else:
            found[name] = field.get_default(call_default_factory=True)
    return found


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

    for kind, (line, _) in _WORDS.items():
        for record_id, (_, request_id) in view.creations(kind).items():
            if not saw_more(request_id):
                continue
            record = view.get(kind, record_id)
            if record is None:
                continue
            detail = _detail(view, kind, record.data)
            fields = [line, *detail]
            rows = view.ledger(kind=kind, record_id=record_id, fields=fields)
            last = {row["field"]: row for row in rows}
            theirs = {f for f, row in last.items() if row["op"] != "undo" and not saw_more(row.get("request"))}
            wrote = {f: (last.get(f) or {}).get("request") or request_id for f in detail}
            typed = {f for f in detail if _typed(view, f, record.data[f], wrote[f])}
            shown = {f: empty for f, empty in detail.items() if f not in theirs | typed}
            if line not in theirs:
                placed = view.ledger(kind=kind, record_id=record_id, fields=list(_PLACED))
                request = view.get("request", request_id, include_deleted=True)
                shown[line] = _own_words(view, request, rows, picked=picked(placed))
            if shown:
                found[(kind, record_id)] = shown
    _next_ones(view, found)
    return found


def _next_ones(view: Any, found: dict[tuple[str, str], dict[str, Any]]) -> None:
    """A repeating to-do's next occurrence is made with the words of the one before, so a word that is left out there is
    left out here too, until somebody has changed it."""
    chains = {data.get("occurrence_of") or i for i, data in _repeating(view, found)}
    if not chains:
        return
    for chain in chains:
        members = [view.get("action", chain, include_deleted=True), *view.find("action", {"occurrence_of": chain})]
        ones = sorted((m for m in members if m is not None), key=lambda m: id_number(m.id) or 0)
        for at, one in enumerate(ones):
            for before in ones[:at]:
                for field, instead in found.get(("action", before.id), {}).items():
                    if one.data.get(field) == before.data.get(field):
                        found.setdefault(("action", one.id), {}).setdefault(field, instead)


def _repeating(view: Any, found: Mapping[tuple[str, str], Any]) -> Iterator[tuple[str, Mapping[str, Any]]]:
    for kind, record_id in found:
        record = view.get(kind, record_id) if kind == "action" else None
        if record is not None and (record.data.get("repeat") or record.data.get("occurrence_of")):
            yield record_id, record.data


def title_for_its_side(view: Any, cfg: Any, question: Any) -> str:
    """A question's title as work on the question's own side is shown it, for what is written there from it; nothing
    when those words may not be shown there."""
    from engine import provenance

    title = str(question.data["title"])
    if not question.data.get("source") or not provenance.has_sides(view, cfg):
        return title
    own = provenance.sides_of_data(view, cfg, question.data)
    if not own:
        return title
    said = str(_words(view, own).get(("question", question.id), {}).get("title", title))
    return "" if said == _LEFT_OUT else said


#: The fields that hold the exact words an item waits for or is due by, and where in each they stand.
_SAID = {"on_hold": "waiting_for", "held_for": "words", "due_words": None}


def _typed(view: Any, field: str, value: Any, request_id: str | None) -> bool:
    """Whether what a field says stands word for word in the note the person typed for it: they put those words on the
    item themselves, so whoever works on it may read them."""
    if field not in _SAID:
        return False
    request = view.get("request", request_id, include_deleted=True) if request_id else None
    if request is None or request.data.get("origin") != "pm" or _from_mail(view, request):
        return False
    part = _SAID[field]
    words = str((value.get(part) if part else value) or "")
    return bool(words.strip()) and in_whole_words(words, str(request.data.get("note") or ""))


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
    if held.get("bound") and not _from_mail(view, request):
        return False
    return bool(held.get("unknown") or not set(held.get("sides") or []) <= sides)


def _from_mail(view: Any, request: Any) -> bool:
    """Whether a request read a message or another item of a watched source, which stays on its source's side."""
    source = view.get("source", request.data["source"]) if request.data.get("source") else None
    return source is not None and bool((source.data.get("watched") or {}).get("source"))


def picked(placed: list[Mapping[str, Any]]) -> bool:
    """Whether the person said which project an item is filed under: the last entry that set it is theirs and not an
    Undo."""
    return bool(placed) and placed[-1].get("actor") == "pm" and placed[-1]["op"] != "undo"


def _own_words(view: Any, request: Any, rows: list[Mapping[str, Any]], *, picked: bool) -> str:
    """The person's words an item was made from: those its step quoted from their note, else the note, on one line. The
    note counts only when it is one sentence and the person said which side the item is for."""
    from engine.sure import sentences

    source = view.get("source", request.data["source"]) if request.data.get("source") else None
    trusted = source is not None and source.data.get("trust") == "trusted"
    theirs = {"note", *([source.id] if source is not None and (trusted or _from_mail(view, request)) else [])}
    quotes = [e for row in rows if (e := row.get("evidence")) and e.get("source") in theirs]
    quote = " ".join(str(quotes[0].get("quote") or "").split()) if quotes else ""
    note = " ".join(str(request.data.get("note") or "").split()) if request.data.get("origin") == "pm" else ""
    title = " ".join(str(source.data.get("title") or "").split()) if trusted else ""
    if not picked or len(sentences(str(request.data.get("note") or ""))) > 1:
        note = title = ""
    words = quote if len(quote.split()) >= _QUOTE_WORDS else note or quote or title or _LEFT_OUT
    return words if len(words) <= _CHARS else words[:_CHARS].rstrip() + "..."
