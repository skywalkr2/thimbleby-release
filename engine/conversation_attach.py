"""Files and pictures in a conversation (design 6.25, "Attachments in a conversation").

Adding one to a conversation only stages it on the screen; nothing is saved or read until the person sends the message.
On send each is saved as an input bound to the conversation's side, the way Hand in saves one (`engine.handed_file`),
with its reading and its refusals, and the message names them (`attached`). A document is read as words at once, with
no AI. A picture is kept and read by an account that takes pictures, which is the message's own first piece of work: the
message waits for that reading (or for it to stop) and then runs with the reading as outside text. One that can't be
used is named under the message, and the message still goes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from engine import conversation_sources, handed_file, read_image
from engine.ai.router import CannotReadImages, NoProvider
from engine.extract.core import ExtractError
from engine.files import add_file
from engine.intake import IntakeError, save_pasted
from engine.storage import WriteContext

_PM = WriteContext(actor="pm", trust="trusted", op="conversation.attach")


@dataclass(frozen=True)
class Attached:
    name: str
    #: read: words saved as an input (`source`). picture: kept, to be read once the message is sent (`file`).
    #: kept: kept in the person's files, not used (`file`, `reason`).
    status: Literal["read", "picture", "kept"]
    source: str | None = None
    file: str | None = None
    reason: str | None = None


def place_of(store: Any, cfg: Any, kind: str, record_id: str) -> tuple[str | None, str]:
    """The project an attachment to a conversation on this record is filed under (the record's own project, else its
    side), and the data level it carries."""
    from engine.dispatcher import _data_level

    view = store.read()
    record = view.get(kind, record_id)
    project = record_id if kind == "project" else (record.data.get("project") if record is not None else None)
    if not isinstance(project, str) or view.get("project", project) is None:
        project = conversation_sources.side_of(view, cfg, kind, record_id)
    level = _data_level(store, {"task": "ask", "about": {"kind": kind, "id": record_id}})
    return project, level


def attach(
    ws: Any,
    store: Any,
    cfg: Any,
    router: Any,
    kind: str,
    record_id: str,
    data: bytes,
    *,
    name: str,
    media_type: str,
    now: datetime,
) -> Attached:
    """Save one file or picture the person sent with a message, bound to the conversation's side. No AI is called and
    no request is made here."""
    project, level = place_of(store, cfg, kind, record_id)
    found = read_image.image_type(name, media_type)
    if found is not None:
        if len(data) > cfg.storage.files.max_file_mb * 1024 * 1024:
            raise IntakeError(f"{name} is larger than {cfg.storage.files.max_file_mb:g} MB, so it was not added.")
        readable = True
        try:
            router.image_readers(read_image.TASK, level)
        except (CannotReadImages, NoProvider):
            readable = False
        stored = add_file(
            store, cfg, data, name=name, media_type=found, project=project, data_level=level, origin="upload", now=now
        )
        if readable:
            return Attached(name, "picture", file=stored.id)
        return Attached(name, "kept", file=stored.id, reason=read_image._KEPT)
    try:
        text, read = handed_file.read_whole(ws, store, cfg, data, name, media_type)
    except ExtractError as err:
        record = handed_file.keep_unread(
            store, cfg, data, name=name, media_type=media_type, project=project, data_level=level
        )
        return Attached(name, "kept", file=record.id, reason=err.reason)
    with store.transaction() as tx:
        source = save_pasted(
            ws,
            tx,
            handed_file.as_source(name, text, read),
            now=now,
            data_level=level,
            projects=[project] if project else None,
            title=name,
            sent=read.sent,
        )
    return Attached(name, "read", source=source)


def queue_picture_reading(tx: Any, message: str, file: str, *, project: str | None, level: str, now: datetime) -> str:
    """Inside the transaction that makes the message: queue the reading of a kept picture as that message's own first
    piece of work. Returns the reading request's id."""
    stored = tx.get("file", file)
    if stored is None or stored.data.get("media_type") not in read_image.IMAGE_TYPES:
        raise IntakeError("That picture is gone, so it can't be read.")
    return tx.create(
        "request",
        {
            "task": read_image.TASK,
            "about": {"kind": "file", "id": file},
            "origin": "pm",
            "state": "queued",
            "waiting": "With the assistant, starting now",
            "created_at": now.isoformat(),
            "for_message": message,
            "sensitivity": level,
            **({"project": project} if project else {}),
        },
        _PM,
    ).id
