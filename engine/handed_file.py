"""Reading a file the person hands in (design 6.32), in the one place Hand in and a conversation both read it: the
words it holds as outside content, or, when no reader can take it, the file kept in the person's files with a plain
reason. No AI account is involved and nothing is queued; what the words become is the caller's."""

from __future__ import annotations

from email import policy
from email.parser import BytesParser
from typing import Any

from engine.config import Config
from engine.connectors import SourceItem
from engine.connectors.mailbox import attachments, body_text
from engine.extract import GENERIC, media_type_of, read_file
from engine.extract.attached import with_files_read
from engine.extract.core import ExtractError
from engine.files import add_file
from engine.storage import Store
from engine.workspace import Workspace


def read_text(ws: Workspace, store: Store, cfg: Config, data: bytes, name: str, media_type: str) -> str:
    """The words in a handed-in file, a saved mail message included. Raises `ExtractError` (with a plain `reason`) when
    no reader can take it or it holds no text."""
    limits = cfg.storage.files
    if name.lower().endswith(".eml") or media_type == "message/rfc822":
        message = BytesParser(policy=policy.default).parsebytes(data)
        mail_text = "\n".join(
            part for part in (f"Subject: {message.get('Subject') or ''}".strip(), body_text(message)) if part
        )
        item = SourceItem(name, name, mail_text, files=attachments(message))
        text = with_files_read(ws, store, cfg, item, f"handed-in file {name}").text
        if not text.strip():
            raise ExtractError("the message has no text in it")
        return text
    return read_file(
        data,
        name,
        media_type,
        max_chars=limits.read_max_chars,
        max_bytes=int(limits.read_max_mb * 1024 * 1024),
        plugin=store.plugins.read_with_plugins,
    ).text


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
    stored_type = media_type_of(name, media_type)
    keep_generic = stored_type in GENERIC or stored_type not in cfg.storage.files.accepted_types
    if keep_generic:
        stored_type = "application/octet-stream"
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
