"""The text of a source item as the app reads it: its own words as plain text, with the files it carries read as text
and added after them. This is the one place the text of every watched item passes before it is compared, stored or
handed to the assistant, so markup that came in a part labeled as plain text (or in a description) is turned into text
here (`engine/html_text.py`) and nothing after it ever sees a tag.

A connector hands files as bytes and never parses them; the core reads each with its readers (a plugin's reader for
the type first), cuts the text at the configured size with a mark, and appends it after the item's text, one block per
file. The item's text is what the assistant reads as outside content, so the files' words are marked like the rest.
A file that came by mail is also kept as a file record (untrusted, at the source's data level, recording the person it
came from), once for the same bytes, name and sender; one that can't be kept (a type or size the file limits refuse)
is named after the item's text with the reason.
A file that can't be read is named in its block with the reason and, when its caller doesn't tell the person of it, by
a line on Today that opens the copy kept; a type no reader takes is named the same way, in the item it came with, and is
never a question: nothing is asked of the person about a file they can't do anything with.
Each file is read in a helper process with a time and a memory limit (`engine/extract/bounded.py`); one stopped at a
limit is named as not read and the item is still read. With `mark`, a mark for the item is saved before its files are
read and taken away after: an item whose mark is still there when it is read again stopped the app while its files were
read, so its files are named as not read and the item is read without them, rather than stopping the app at every start.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from engine.connectors import SourceItem
from engine.extract import MESSAGE, NOT_INSTALLED, Unsupported, bounds_of, health, media_type_of
from engine.extract.bounded import read_bounded
from engine.extract.core import ExtractError
from engine.html_text import as_text
from engine.storage import WriteContext

_FLAGGER = WriteContext(actor="watcher", trust="trusted", op="watch.unsupported_file")
_KEEPER = WriteContext(actor="watcher", trust="untrusted", op="file.add")
MB = 1024 * 1024

#: Why the files of an item that stopped the app while they were read are not read again.
STOPPED_BEFORE = "the app stopped while it was reading this file, so it isn't read again"
#: The folder in the workspace's private folder that holds the marks of items whose files are being read.
READING = "reading"


@dataclass(frozen=True)
class FileRead:
    """One file that was read: its name, the hash of its bytes, the kind of file it was ("message" for a whole mail
    message), and the names its own fields say wrote it and last saved it. They are the file's word, so they are never
    added to the item's text. `sent`: when a saved mail says it was sent, as an ISO 8601 date-time."""

    name: str
    digest: str
    kind: str
    authors: tuple[str, ...] = ()
    sent: str | None = None


class _Mark:
    """The mark of an item whose files are being read: a file named for the place and the item, written to disk
    before the reading starts and removed after it."""

    def __init__(self, ws: Any, place: str, key: str) -> None:
        digest = hashlib.sha256(f"{place}\0{key}".encode()).hexdigest()[:40]
        self.path = Path(ws.private_dir) / READING / digest

    def there(self) -> bool:
        return self.path.exists()

    def put(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch()

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)


def with_files_read(
    ws: Any,
    store: Any,
    cfg: Any,
    item: SourceItem,
    where: str,
    *,
    keep_at_level: str | None = None,
    mark: str | None = None,
    unread: list[str] | None = None,
    read_files: list[FileRead] | None = None,
) -> SourceItem:
    """The item with its own text as plain text, its files' text added after it and its files taken out (they are
    read now, once). With `keep_at_level`, the files of a mail message are also kept as file records at that data
    level, recording the person the message came from, so nothing that arrived by mail is lost. With `mark` (the id
    of the place the item was read from), the item is marked while its files are read; an item still marked from an
    earlier read is read without its files, which are named as not read. `unread` is given why each file that couldn't
    be read wasn't, and `read_files` what is known of each file that was."""
    text = as_text(item.text)
    if text != item.text:
        item = replace(item, text=text)
    if not item.files:
        return item
    marked = _Mark(ws, mark, item.key) if mark else None
    stopped_before = marked is not None and marked.there()
    if marked is not None and not stopped_before:
        marked.put()
    try:
        blocks = _blocks(
            ws,
            store,
            cfg,
            item,
            keep_at_level,
            stopped_before,
            unread,
            [] if read_files is None else read_files,
        )
    except Exception:
        # Anything but the app stopping (a failure the read reports and tries again) leaves no mark behind.
        if marked is not None:
            marked.clear()
        raise
    if marked is not None:
        marked.clear()
    text = "\n\n".join(part for part in (item.text.strip(), *blocks) if part)
    return replace(item, text=text, files=())


def _blocks(
    ws: Any,
    store: Any,
    cfg: Any,
    item: SourceItem,
    keep_at_level: str | None,
    stopped_before: bool,
    told: list[str] | None,
    read_files: list[FileRead],
) -> list[str]:
    """One block of text for each of the item's files: its text, or its name with why it wasn't read. `told` is given
    the reason too when the caller tells the person of the file itself; Today does otherwise. `read_files` is given
    what is known of each that was read."""
    limits = cfg.storage.files
    blocks = []
    sender = _sender_person(store, cfg, item) if keep_at_level and item.message is not None else None
    for file in item.files:
        name = " ".join(file.name.split()) or "unnamed file"
        digest = hashlib.sha256(file.data).hexdigest()
        kept = None
        if keep_at_level and item.message is not None:
            kept, why = _keep(store, cfg, file, name, sender, keep_at_level)
            if why:
                blocks.append(f"Not kept as a file: {name} ({why})")
        if stopped_before:
            blocks.append(f"Attached file: {name} (not read: {STOPPED_BEFORE})")
            _tell(told, STOPPED_BEFORE)
            continue
        try:
            read = read_bounded(
                file.data,
                name,
                file.media_type,
                max_chars=limits.read_max_chars,
                max_bytes=int(limits.read_max_mb * MB),
                seconds=limits.read_seconds,
                memory_mb=limits.read_memory_mb,
                plugin=store.plugins.read_with_plugins,
                bounds=bounds_of(limits),
            )
        except Unsupported as err:
            blocks.append(f"Attached file: {name} (not read: {err.reason})")
            _tell(told, err.reason)
            health.flag_unsupported(ws, err.media_type)
        except ExtractError as err:
            blocks.append(f"Attached file: {name} (not read: {err.reason})")
            _tell(told, err.reason)
            if err.kind is not None and (told is None or err.reason == NOT_INSTALLED):
                health.note_unread(ws, digest, err.kind, err.reason, name=name, file=kept)
        else:
            health.note_well_read(ws, digest, read.kind)
            blocks.append(f"Attached file: {name}\n{read.text}\nEnd of attached file: {name}")
            whole_mail = read.kind == "text" and media_type_of(name, file.media_type) == MESSAGE
            read_files.append(FileRead(name, digest, "message" if whole_mail else read.kind, read.authors))
    return blocks


def _tell(told: list[str] | None, reason: str) -> None:
    if told is not None:
        told.append(reason)


def _sender_person(store: Any, cfg: Any, item: SourceItem) -> str | None:
    """The person id the mail came from, when its sender names exactly one known person."""
    from engine.names import People

    sender = (item.message.sender if item.message is not None else None) or item.author
    if not sender:
        return None
    found = People(store, cfg).resolve(sender)
    return found.person if found.status == "ok" else None


def _keep(store: Any, cfg: Any, file: Any, name: str, person: str | None, level: str) -> tuple[str | None, str | None]:
    """Keep one attachment as an untrusted file record (once for the same bytes, name and sender): the record's id, or
    None and why it could not be kept."""
    from engine.files import add_file
    from engine.storage import StoreError

    digest = hashlib.sha256(file.data).hexdigest()
    for kept in store.read().find("file", {"sha256": digest}):
        if kept.data["name"] == name and kept.data["from_person"] == person:
            return kept.id, None
    try:
        made = add_file(
            store,
            cfg,
            file.data,
            name=name,
            media_type=file.media_type.split(";", 1)[0].strip(),
            origin="tool",
            from_person=person,
            data_level=level,
            preserve_generic=True,
            context=_KEEPER,
        )
    except StoreError as err:
        return None, str(err)
    return made.id, None
