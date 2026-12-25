"""Reading a file the person hands in (design 6.32), in the one place Hand in and a conversation both read it: the
words it holds as outside content, or, when no reader can take it, the file kept in the person's files with a plain
reason. No AI account is involved and nothing is queued; what the words become is the caller's."""

from __future__ import annotations

import hashlib
from typing import Any

from engine import document_author
from engine.config import Config
from engine.connectors import SourceItem
from engine.connectors.mailbox import saved_message
from engine.extract import GENERIC, MESSAGE, bounds_of, media_type_of
from engine.extract.attached import FileRead, with_files_read
from engine.extract.bounded import read_bounded
from engine.extract.core import ExtractError
from engine.files import add_file
from engine.storage import Store
from engine.workspace import Workspace


def read_text(ws: Workspace, store: Store, cfg: Config, data: bytes, name: str, media_type: str) -> str:
    """The words in a handed-in file, a saved mail message included. Raises `ExtractError` (with a plain `reason`) when
    no reader can take it or it holds no text."""
    return read_whole(ws, store, cfg, data, name, media_type)[0]


def read_whole(
    ws: Workspace, store: Store, cfg: Config, data: bytes, name: str, media_type: str
) -> tuple[str, FileRead]:
    """The words in a handed-in file, as `read_text` gives them, with what is known of the file itself (the names its
    own fields say wrote it). A saved mail message starts with its own header lines, and what is known of it is when it
    was sent and who its From line names."""
    limits = cfg.storage.files
    digest = hashlib.sha256(data).hexdigest()
    if name.lower().endswith(".eml") or media_type == MESSAGE:
        saved = saved_message(data)
        if saved.empty:
            raise ExtractError("the message has no text in it")
        item = SourceItem(name, name, saved.text, files=saved.files)
        text = with_files_read(ws, store, cfg, item, f"handed-in file {name}").text
        return text, FileRead(name, digest, "message", document_author.named_in(store, cfg, saved.sender), saved.sent)
    read = read_bounded(
        data,
        name,
        media_type,
        max_chars=limits.read_max_chars,
        max_bytes=int(limits.read_max_mb * 1024 * 1024),
        seconds=limits.read_seconds,
        memory_mb=limits.read_memory_mb,
        plugin=store.plugins.read_with_plugins,
        bounds=bounds_of(limits),
    )
    return read.text, FileRead(name, digest, read.kind, read.authors)


def as_source(name: str, text: str, file: FileRead) -> str:
    """The text of the source a file handed in on its own becomes: a mail stands as it is, so its header lines are the
    first lines, and any other file between two lines that name it."""
    return text if file.kind == "message" else f"Attached file: {name}\n{text}\nEnd of attached file: {name}"


def keep_unread(
    store: Store,
    cfg: Config,
    data: bytes,
    *,
    name: str,
    media_type: str,
    project: str | None = None,
    from_person: str | None = None,
    data_level: str | None = None,
) -> Any:
    """Keep a file no reader could take in the person's files, as an opaque download when its type isn't one the app
    keeps by name. Returns the kept file's record."""
    stored_type, keep_generic = kept_type(cfg, name, media_type)
    return add_file(
        store,
        cfg,
        data,
        name=name,
        media_type=stored_type,
        project=project,
        from_person=from_person,
        data_level=data_level,
        preserve_generic=keep_generic,
    )


def kept_type(cfg: Config, name: str, media_type: str) -> tuple[str, bool]:
    """The type a file no reader could take is kept as, and whether that is an opaque download."""
    stored_type = media_type_of(name, media_type)
    if stored_type in GENERIC or stored_type not in cfg.storage.files.accepted_types:
        return "application/octet-stream", True
    return stored_type, False
