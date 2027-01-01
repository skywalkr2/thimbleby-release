"""Where an item came from (design 7.5): the one place that decides what a "where it came from" link opens.

In order of what exists: the original page, when the input the item came from has an address a browser can open; else
the saved text of that input; else the change that created the item, with the request behind it. An item is made from
an input by its `source`; a piece of knowledge names it in its evidence. An item none of those
reach (made by the engine itself, or imported without its history) has no origin, and the screen shows no link. A to-do
the person typed themselves has none either: there is nothing to go back to but their own typing.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from engine.knowledge import KINDS as KNOWLEDGE_KINDS
from engine.untrusted import neutralize
from engine.web_address import openable

LINK, SOURCE, CHANGE = "link", "source", "change"
#: The op a request made by the person's own act on screen is written with (`apply_as_person`).
SCREEN_REQUEST_OP = "screen.request"


def _source_id(kind: str, data: dict[str, Any]) -> str | None:
    """The input a record was made from: its own `source`; for a piece of knowledge, the one its evidence cites. An
    add-on's record may keep something else under that name (a passage it came from), which is no input."""
    found = (data.get("evidence") or {}).get("source") if kind in KNOWLEDGE_KINDS else data.get("source")
    return found if found and isinstance(found, str) else None


def source_origin(source: Any) -> dict[str, Any] | None:
    """The origin an input itself gives: its original page when it has an address a browser can open, else its saved
    text; None for no input. `watch` names the watched source that handed the input in, when one did (the row's
    "Not mine to track" is offered by it)."""
    if source is None:
        return None
    watched = source.data.get("watched")
    watch = watched.get("source") if isinstance(watched, dict) else None
    extra = {"watch": watch} if watch else {}
    if page := openable(source.data.get("url")):
        return {"kind": LINK, "url": page, "source": source.id, **extra}
    return {"kind": SOURCE, "source": source.id, **extra}


def origins(view: Any, kind: str, ids: Iterable[str]) -> dict[str, dict[str, Any] | None]:
    """The origin of each record of `kind` named in `ids`, by id: a dict with `kind` (link, source or change) and the
    address, source, change and request it needs, or None. Reads only."""
    wanted = list(ids)
    if not wanted:
        return {}
    created: dict[str, tuple[str | None, str | None]] | None = None
    typed: dict[str, tuple[str, str]] = view.creators(kind) if kind == "action" else {}
    out: dict[str, dict[str, Any] | None] = {}
    for record_id in wanted:
        record = view.get(kind, record_id, include_deleted=True)
        source_id = _source_id(kind, record.data) if record is not None else None
        source = view.get("source", source_id) if source_id else None
        found = source_origin(source)
        if found is not None:
            out[record_id] = found
            continue
        if typed.get(record_id, ("", ""))[0] == "pm":
            out[record_id] = None
            continue
        if created is None:
            created = view.creations(kind)
        changeset, request = created.get(record_id, (None, None))
        if request and made_on_screen(view, request):
            out[record_id] = None  # the person typed it: there is no input or request behind it to open
        elif changeset and view.get("changeset", changeset) is not None:
            out[record_id] = {"kind": CHANGE, "changeset": changeset, "request": request}
        else:
            out[record_id] = None
    return out


def made_on_screen(view: Any, request_id: str) -> bool:
    """Whether a request was made by the person's own act on screen (a to-do typed, a form saved), which has no input
    and no work behind it: the ledger names the screen as the one that wrote it."""
    first = view.ledger(kind="request", record_id=request_id)
    return bool(first) and first[0].get("op") == SCREEN_REQUEST_OP


def from_outside(view: Any, record: Any, kind: str | None = None) -> bool:
    """Whether a record was made from an input that was not the person's own words (a mail, a page): what it holds, an
    address to open or a sum to pay, is outside content, and the step that acts on it says so. A record with no input is
    not from outside."""
    if record.data.get("trust") == "untrusted":
        return True  # kept from a watched source (a calendar's entries): what it holds came from outside
    source_id = _source_id(kind or record.kind, record.data)
    source = view.get("source", source_id) if source_id else None
    if source is None:
        return False
    return source.data.get("trust") != "trusted" or _worded_from_outside(view, record)


#: The words of each kind of item, which the person may write again by hand.
_ITS_WORDS = {
    "action": ("text", "notes"),
    "question": ("title", "text"),
    "event": ("title", "where"),
    "series": ("title",),
    "fact": ("text",),
    "note": ("text",),
}


def _worded_from_outside(view: Any, record: Any) -> bool:
    """Whether a record made by the run of a note the person typed holds words that aren't the note's: the run read
    someone else's words beside the note, and what it made was written as outside content. Not once the person has
    written all of those words again by hand."""
    if record.kind in ("source", "request") or record.id not in view.created_untrusted(record.kind):
        return False
    words = [f for f in _ITS_WORDS.get(record.kind, ()) if record.data.get(f)]
    return not words or not all(_rewritten_by_hand(view, record, f) for f in words)


def _rewritten_by_hand(view: Any, record: Any, field: str) -> bool:
    """Whether the last change to a field was one the person made themselves; an Undo only puts back what was there."""
    if view.last_trust(record.kind, record.id, field) == "untrusted":
        return False
    rows = view.ledger(kind=record.kind, record_id=record.id, fields=[field])
    return bool(rows) and rows[-1]["actor"] == "pm" and rows[-1]["op"] != "undo"


def kept_from_calendar(view: Any, record: Any) -> bool:
    """Whether a record is an entry the engine keeps from a calendar the person connected. It is on the person's own
    calendar, and its words may be whoever sent the invitation's."""
    if record.kind != "event" or not record.data.get("key"):
        return False
    source_id = _source_id(record.kind, record.data)
    if source_id and view.get("source", source_id) is not None:
        return False
    return view.creators("event").get(record.id, ("", ""))[0] == "engine"


def written_from_outside(view: Any, record: Any, field: str) -> bool:
    """Whether a field's words were last written by work on outside content. The ledger keeps the trust of every
    write: the field's last write decides, or the record's own creation when the field was never changed since. A
    change the person kept is written by them with the trust it was proposed with, so a mail's words stay outside
    until the person writes the field themselves."""
    return view.last_trust(record.kind, record.id, field) == "untrusted"


def outside_words(view: Any, record: Any, words: str, *fields: str) -> str:
    """A record's words as text a model reads: fenced as outside content when the record came from outside, or when
    any of the fields the words show was last written from outside. The person's own words are as they are. The one
    place the rule for a record's own words lives."""
    if from_outside(view, record) or any(written_from_outside(view, record, f) for f in fields):
        return marked_words(record.id, words)
    return words


def made_by_person(view: Any, record: Any) -> bool:
    """Whether the person made a record themselves: typed on a screen, or read from their own words (a note they
    wrote, or their own work in a watched source, such as mail they sent). A record the assistant made from someone
    else's input, or on its own, is not theirs, and an occurrence of a repeating to-do is whose the first one was. A
    saved input is theirs only when its words are: handing in someone else's mail doesn't make the mail theirs."""
    if record.kind == "source":
        watched = record.data.get("watched")
        return record.data.get("trust") == "trusted" or bool(isinstance(watched, dict) and watched.get("by_you"))
    chain = record.data.get("occurrence_of") if record.kind == "action" else None
    first = view.get("action", chain, include_deleted=True) if chain and chain != record.id else None
    if first is not None and made_by_person(view, first):
        return True
    if first is None and view.creators(record.kind).get(record.id, ("", ""))[0] == "pm":
        return True
    source_id = _source_id(record.kind, record.data)
    source = view.get("source", source_id) if source_id else None
    if source is not None:
        watched = source.data.get("watched")
        if isinstance(watched, dict) and watched.get("by_you"):
            return True
        if source.data.get("trust") == "trusted":
            return not _worded_from_outside(view, record)
    if first is not None:
        return False  # whoever ended the occurrence before it only made the next one of somebody else's
    if kept_from_calendar(view, record):
        return True  # kept from a calendar the person connected: their own entry
    made = view.creations(record.kind).get(record.id)
    if not (made and made[1]):
        return False
    return made_on_screen(view, made[1]) or _from_own_note(view, record, made[1])


def _from_own_note(view: Any, record: Any, request_id: str) -> bool:
    """Whether a record was read from the person's own words with no input behind it (a note they typed in Ask or on
    an item): the request is theirs, relays nothing someone else said, and the first write was trusted."""
    from engine.answer_effect import reads_again
    from engine.intake import is_reported

    request = view.get("request", request_id)
    if request is None or request.data.get("origin") != "pm":
        return False
    source = view.get("source", request.data["source"]) if request.data.get("source") else None
    first = view.ledger(kind=record.kind, record_id=record.id)
    if source is not None and is_reported(source.data):
        return False
    if source is not None and source.data.get("trust") != "trusted":
        # Outside words came with the note (pasted under it, or the item it was typed on): the record is theirs only
        # when what made it quoted the note alone, never the outside words.
        made = [row for row in first if row.get("changeset") == first[0].get("changeset")] if first else []
        quoted = [(row.get("evidence") or {}).get("source") for row in made if row.get("evidence")]
        if reads_again(view, request.data) and not (first and first[0].get("trust") == "trusted"):
            return False  # a message read again with their answer: only what is worded from the answer is theirs
        return bool(quoted) and all(cited == "note" for cited in quoted)
    return bool(first) and first[0].get("trust") == "trusted"


def typed_alone(view: Any, note: Any, language: Any) -> bool:
    """Whether a note kept from a hand-in that also held somebody else's words is what the person typed beside them, so
    no screen says their words were pasted. A note quotes nothing, so its own words say it: each is one they typed."""
    from engine.typed_note import drawn_from

    made = view.creations(note.kind).get(note.id)
    request = view.get("request", made[1]) if made and made[1] else None
    if request is None or request.data.get("origin") != "pm" or not request.data.get("note"):
        return False
    return drawn_from(str(note.data.get("text") or ""), str(request.data["note"]), language)


def read_from_note_alone(request: dict[str, Any], changeset: dict[str, Any] | None) -> bool:
    """Whether every step of a change quotes words the person typed beside what they handed in, so the change was read
    from their note and not from the outside words that came with it."""
    if request.get("origin") != "pm" or not request.get("note") or request.get("answers"):
        return (
            False  # what stands beside a reply handed in as an answer is the app's own sentence, not a note of theirs
        )
    typed = " ".join(str(request["note"]).split()).casefold()
    quoted = [((o.get("op") or {}).get("evidence") or {}).get("quote") for o in (changeset or {}).get("ops") or []]
    return bool(quoted) and all(q and " ".join(str(q).split()).casefold() in typed for q in quoted)


def whose_words(source: dict[str, Any] | None, text: str = "") -> str:
    """Whose words an input holds, for the mark a screen puts beside it: `own` (the person's, typed or in mail proven
    to be theirs), `own_quoting` (their mail, with somebody else's message quoted below, which alone is from outside),
    `pasted` (words the person pasted in) or `outside`. `text` is the input's saved text, or its beginning: a file
    handed in is kept like pasted words, and only its first line says it is a file. It is only said: how the text is
    treated is its trust's."""
    from engine.reply_split import split_message

    if source is None:
        return "outside"
    if (source.get("watched") or {}).get("by_you"):
        return "own_quoting" if split_message(_body(text)).quoted.strip() else "own"
    if source.get("trust") == "trusted":
        return "own"
    return "pasted" if source.get("kind") == "pasted" and not text.startswith(_HANDED_FILES) else "outside"


_HANDED_FILES = ("Attached file:", "Attached picture:")


def _body(text: str) -> str:
    """A message's words after the header lines its text starts with."""
    from engine.reply_lines import leading_headers

    found = leading_headers(text)
    return found[1] if found is not None else text


def name_from_outside(view: Any, record: Any) -> bool:
    """Whether the name of a person or project (and the other names it goes by) was read from an input that wasn't the
    person's own words: the record was made by work on a mail or page, whether or not the person let it in, and the
    person hasn't given the spelling. A record the person made, or one with no work behind it, is not from outside."""
    if record.data.get("name_verified"):
        return False
    made = view.creations(record.kind).get(record.id)
    if made is None or not made[1]:
        return False
    if view.creators(record.kind).get(record.id, ("", ""))[0] == "pm":
        # The person's own, unless it is one they only let in: its names are the mail's until they write them again.
        names = [f for f in ("full_name", "name", "aliases") if record.data.get(f)]
        return any(written_from_outside(view, record, f) for f in names)
    request = view.get("request", made[1])
    if request is None:
        return False
    return from_outside(view, request) or bool(request.data.get("source") and _worded_from_outside(view, record))


UNTRUSTED_OPEN = '<untrusted source="'


def has_marked_words(text: str) -> bool:
    """Whether text holds words fenced as outside content."""
    return UNTRUSTED_OPEN in text


def marked_words(record_id: str, words: str) -> str:
    """Words read from outside, fenced as outside content (neutralized, with the record they belong to)."""
    flat = " ".join(str(words).split())  # a line break inside the words can't start a line of its own
    return f'{UNTRUSTED_OPEN}{record_id}">{neutralize(flat)}</untrusted>'


def marked_name(view: Any, record: Any, words: str) -> str:
    """A name of a person or project (or an alias or role of one) as text a model reads: marked as outside content when
    `name_from_outside` holds, so a name can't carry an instruction. The person's own and confirmed names are as they
    are. The one place the rule for writing a name into model-read text lives."""
    return marked_words(record.id, words) if name_from_outside(view, record) else words
