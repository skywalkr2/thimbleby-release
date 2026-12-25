"""Reading files as text (design 6.2): documents, spreadsheets, presentations, PDFs and plain text, each by a plain
function from bytes to text with a limit, so a run never asks the person to paste what a file already holds.

`read_file` picks the reader by media type (the file's name decides when the type is only generic), asks plugins'
readers first when the caller passes them, never returns an empty text (a file with nothing to read is a failure with
a reason), and cuts the text at the configured size with a mark. A type nothing reads is `Unsupported`.
"""

from __future__ import annotations

import logging
import posixpath
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

from engine.extract.core import COULDNT_READ, CUT_MARK, MB, Extracted, ExtractError, ReadBounds, Unsupported

log = logging.getLogger(__name__)

DOCUMENT = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
SPREADSHEET = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PRESENTATION = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
PDF = "application/pdf"
#: A whole mail message, saved or attached to another (how mail programs forward as an attachment).
MESSAGE = "message/rfc822"

#: What a file's ending says its type is, for files that arrive with no type or a generic one.
EXTENSIONS = {
    ".docx": DOCUMENT,
    ".xlsx": SPREADSHEET,
    ".pptx": PRESENTATION,
    ".pdf": PDF,
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".csv": "text/csv",
    ".ics": "text/calendar",
    ".html": "text/html",
    ".htm": "text/html",
    ".eml": MESSAGE,
}
#: What a sound file's ending says its type is. Sound is not read as text; it is turned into text by an account that
#: takes speech (`engine/transcribe.py`), so these are for naming a file's type only.
AUDIO_EXTENSIONS = {
    ".m4a": "audio/mp4",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".opus": "audio/ogg",
    ".webm": "audio/webm",
    ".flac": "audio/flac",
    ".aac": "audio/aac",
}
#: A type some computers give a plain table of text because the program that opens it owns the ending.
_TABLES = {".csv": "application/vnd.ms-excel"}
GENERIC = ("", "application/octet-stream", "binary/octet-stream", "application/x-download")

#: Why a file wasn't read when the reader itself isn't there: a fault of the app, whatever the file.
NOT_INSTALLED = "the part of the app that reads this kind of file isn't installed"
#: What a reader says when a file has no text in it, by kind.
NO_TEXT = {
    "pdf": "the PDF has no text in it; it may be pictures of pages",
    "document": "the document has no text in it",
    "spreadsheet": "the spreadsheet has no filled cells",
    "presentation": "the presentation has no text in it",
}


@dataclass(frozen=True)
class Reader:
    """A core reader: `kind` is what the screens call this kind of file, `media_types` the types it reads."""

    kind: str
    media_types: tuple[str, ...]
    read: Callable[[bytes, int, ReadBounds], Extracted]


def _document(data: bytes, limit: int, bounds: ReadBounds) -> Extracted:
    from engine.extract.office import read_document

    return read_document(data, limit)


def _spreadsheet(data: bytes, limit: int, bounds: ReadBounds) -> Extracted:
    from engine.extract.office import read_spreadsheet

    return read_spreadsheet(data, limit)


def _presentation(data: bytes, limit: int, bounds: ReadBounds) -> Extracted:
    from engine.extract.office import read_presentation

    return read_presentation(data, limit)


def _pdf(data: bytes, limit: int, bounds: ReadBounds) -> Extracted:
    from engine.extract.pdf import read_pdf

    return read_pdf(data, limit, bounds)


def _text(data: bytes, limit: int, bounds: ReadBounds) -> Extracted:
    return _decoded(data, bounds.charset)


def _html(data: bytes, limit: int, bounds: ReadBounds) -> Extracted:
    from engine.connectors.feed import plain
    from engine.extract.decoding import declared_in

    return Extracted(plain(_decoded(data, bounds.charset or declared_in(data)).text))


def _xml(data: bytes, limit: int, bounds: ReadBounds) -> Extracted:
    from engine.extract.decoding import declared_in

    return _decoded(data, bounds.charset or declared_in(data))


def _decoded(data: bytes, charset: str) -> Extracted:
    from engine.extract.decoding import decoded

    text = decoded(data, charset)
    if text is None:
        raise ExtractError("the file isn't text in an encoding that can be read")
    return Extracted(text)


def _message(data: bytes, limit: int, bounds: ReadBounds) -> Extracted:
    from engine.connectors.mailbox import message_text

    return Extracted(message_text(data))


READERS: tuple[Reader, ...] = (
    Reader("document", (DOCUMENT,), _document),
    Reader("spreadsheet", (SPREADSHEET,), _spreadsheet),
    Reader("presentation", (PRESENTATION,), _presentation),
    Reader("pdf", (PDF,), _pdf),
    Reader("text", ("text/html",), _html),
    Reader("text", ("text/xml",), _xml),
    Reader("text", (MESSAGE,), _message),
)
#: Any other `text/*` type is read as it is.
TEXT = Reader("text", (), _text)


def media_type_of(name: str, declared: str | None) -> str:
    """The media type to read a file as: the declared one without its parameters, in lower case; when it is missing
    or generic, the one its name's ending says (the declared one stays when the ending says nothing)."""
    declared = (declared or "").split(";", 1)[0].strip().lower()
    ending = posixpath.splitext(name)[1].lower()
    if declared in GENERIC or declared == _TABLES.get(ending):
        return EXTENSIONS.get(ending) or AUDIO_EXTENSIONS.get(ending) or declared
    return declared


def charset_of(declared: str | None) -> str:
    """The character set a declared media type names in its parameters, or "" when it names none."""
    found = re.search(r""";\s*charset\s*=\s*"?([^\s;"]+)""", declared or "", re.IGNORECASE)
    return found.group(1) if found else ""


def reader_for(media_type: str) -> Reader | None:
    for reader in READERS:
        if media_type in reader.media_types:
            return reader
    return TEXT if media_type.startswith("text/") else None


def kinds() -> list[str]:
    """The kinds of file the core reads, in a fixed order."""
    return list(dict.fromkeys([*(r.kind for r in READERS), TEXT.kind]))


@dataclass(frozen=True)
class Read:
    """What reading one file gave: its text (cut when `cut`), the kind of file it was and the names its own author
    fields hold (`Extracted.authors`)."""

    text: str
    cut: bool
    kind: str
    authors: tuple[str, ...] = ()


def bounds_of(limits: Any) -> ReadBounds:
    """The bounds on reading a file, from the `storage.files` settings."""
    return ReadBounds(
        pdf_page_max_bytes=int(limits.read_pdf_page_max_mb * MB),
        pdf_max_bytes=int(limits.read_pdf_max_mb * MB),
        pdf_blank_pages=limits.read_pdf_blank_pages,
    )


def read_file(
    data: bytes,
    name: str,
    media_type: str | None,
    *,
    max_chars: int,
    max_bytes: int,
    plugin: Callable[[str, bytes, str], tuple[str, str] | None] | None = None,
    bounds: ReadBounds | None = None,
) -> Read:
    """The text of one file. `plugin(media_type, data, name)` is asked first, and returns (kind, text) when a
    plugin's reader took the file, or None; the core's own reader follows. Raises `ExtractError` (with its `kind` once
    known) when the file is too large, can't be read, or has no text, and `Unsupported` when nothing reads its type.
    `bounds` limits the work a reader may take on one file (the defaults when not given)."""
    media = media_type_of(name, media_type)
    if len(data) > max_bytes:
        raise ExtractError(f"it is larger than {max_bytes / (1024 * 1024):g} MB, the most that is read")
    taken = plugin(media, data, name) if plugin is not None else None
    if taken is not None:
        kind, text = taken
        cut = len(text) > max_chars
        result = Extracted(text[:max_chars] + "\n" + CUT_MARK if cut else text, cut)
    else:
        reader = reader_for(media)
        if reader is None:
            raise Unsupported(media)
        kind = reader.kind
        try:
            within, charset = bounds or ReadBounds(), charset_of(media_type)
            result = reader.read(data, max_chars, replace(within, charset=charset) if charset else within)
        except ExtractError as err:
            raise ExtractError(err.reason, kind, err.place) from None
        except ImportError:
            raise ExtractError(NOT_INSTALLED, kind) from None
        except Exception as err:  # a reader never stops the caller; a file it can't take is a failure with a reason
            # The reader's own fault, not the file's: where it failed is logged (never what the file said), and the
            # person is told the app couldn't read it, never that a file that may be fine is damaged.
            from engine.app_log import error_place, log_place

            log_place(log, "A file reader failed", err)
            raise ExtractError(COULDNT_READ, kind, error_place(err)) from err
        if not result.cut and len(result.text) > max_chars:
            result = Extracted(result.text[:max_chars] + "\n" + CUT_MARK, True, result.authors)
    if not result.text.strip():
        raise ExtractError(NO_TEXT.get(kind, "the file has no text in it"), kind)
    return Read(result.text, result.cut, kind, result.authors)
