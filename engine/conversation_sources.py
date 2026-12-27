"""What a conversation drew on (design 6.25): the saved inputs its messages read, were given or cited, each with
where it came from and the side it is on. One place works the list out, for the screen that lists a conversation's
sources and for the step that turns a private discussion into scoped work, so both agree on what it drew on.

A conversation is the messages kept on a record (`engine.conversation.turns`), or the asks of a thread kept in Ask.
Its saved inputs are: the input the record is, the inputs its messages named in `attached`, the parts its messages
pointed at (`pointed`), the ones it carried on (`carries`) and the ones its answers cited. Reading the list reads no
text and calls nobody.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from engine import conversation
from engine.storage import StoreError

#: How a saved input came into the conversation, as the person would say it.
ORIGINS = ("pasted", "file", "picture", "link", "saved")


@dataclass(frozen=True)
class Drew:
    source: str
    title: str
    origin: str
    #: The side it is on (the id of its top project), or None when no side places it.
    side: str | None
    #: Whether it is outside content (not the person's own words).
    outside: bool


def turns_of(view: Any, kind: str, record_id: str | None = None, *, thread: str | None = None) -> list[Any]:
    """The messages of the conversation on a record, or of the thread whose first ask is `thread`, oldest first."""
    if thread is not None:
        return conversation.thread_turns(view, thread)
    if record_id is None:
        raise StoreError("There is no conversation here.")
    return conversation.turns(view, kind, record_id)


def source_ids(view: Any, kind: str, record_id: str | None = None, *, thread: str | None = None) -> list[str]:
    """The saved inputs the conversation drew on, in the order it met them, each once, those still there."""
    found: list[str] = []

    def add(source: Any) -> None:
        if isinstance(source, str) and source and source not in found and view.get("source", source) is not None:
            found.append(source)

    if kind == "source" and record_id:
        add(record_id)
    for turn in turns_of(view, kind, record_id, thread=thread):
        for source in turn.data.get("attached") or []:
            add(source)
        for part in (turn.data.get("pointed") or {}).get("read") or []:
            add(part.get("source"))
        for source in turn.data.get("carries") or []:
            add(source)
        for answer in view.find("answer", {"request": turn.id}):
            for cite in answer.data.get("cites") or []:
                add(cite.get("source"))
    return found


def _head(ws: Any, source: Any) -> str:
    """The first words of a saved input's text, enough to tell how it arrived; empty when the text is gone."""
    try:
        with (ws.sources_dir / f"{source.data['content_hash']}.txt").open(encoding="utf-8") as handle:
            return handle.read(40)
    except OSError:
        return ""


def origin_of(source: Any, text: str = "") -> str:
    """How a saved input arrived: a link when it has an address, a picture or a file when its words begin as the
    hand-in's reading of one does, pasted words otherwise, and anything else (a message, a note) as saved."""
    if source.data.get("url"):
        return "link"
    if text.startswith("Attached picture:"):
        return "picture"
    if text.startswith("Attached file:"):
        return "file"
    return "pasted" if source.data.get("kind") == "pasted" else "saved"


def drew_on(
    ws: Any, store: Any, cfg: Any, kind: str, record_id: str | None = None, *, thread: str | None = None
) -> list[Drew]:
    """Each saved input the conversation drew on, with its origin and side."""
    from engine import provenance
    from engine.origin import whose_words

    view = store.read()
    listed = []
    for source_id in source_ids(view, kind, record_id, thread=thread):
        source = view.get("source", source_id)
        placed = provenance.sides_of_source(view, cfg, source_id)
        head = _head(ws, source)
        listed.append(
            Drew(
                source=source_id,
                title=str(source.data.get("title") or source_id),
                origin=origin_of(source, head),
                side=next(iter(placed)) if placed and len(placed) == 1 else None,
                outside=whose_words(source.data, head) == "outside",
            )
        )
    return listed


def side_of(view: Any, cfg: Any, kind: str, record_id: str) -> str | None:
    """The side a conversation on a record is on: the record's own, or None when it is on none, on several, or on one
    that can't be told."""
    from engine import provenance

    record = view.get(kind, record_id)
    placed = provenance.sides_about(view, cfg, record)[0] if record is not None else frozenset()
    return next(iter(placed)) if len(placed) == 1 else None
