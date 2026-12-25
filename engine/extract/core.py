"""What every reader shares: the result, the failure, and the collector that stops at the limit."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

#: Said at the end of a text that was cut at the limit.
CUT_MARK = "(cut: the file has more text than is read)"

#: Said at the end of a text whose file holds parts that aren't read: a file is never given as whole when it isn't.
NOT_READ = "(not read: {parts})"

MB = 1024 * 1024
#: The defaults of the bounds on reading a PDF (`storage.files` in the settings): the most content one page may unzip
#: to, counting each drawing it repeats as often as it is drawn; the most content read from the whole file; and how
#: many pages with no text are read before the reading stops. Reading a page's content takes about a second per MB.
PDF_PAGE_MAX_MB = 1.0
PDF_MAX_MB = 2.0
PDF_BLANK_PAGES = 20


@dataclass(frozen=True)
class ReadBounds:
    """How much work reading one file may take, past its size and its text limit, and the character set the place it
    came from says its text is in."""

    pdf_page_max_bytes: int = int(PDF_PAGE_MAX_MB * MB)
    pdf_max_bytes: int = int(PDF_MAX_MB * MB)
    pdf_blank_pages: int = PDF_BLANK_PAGES
    charset: str = ""


#: Why a file wasn't read when the app's own reader failed on it, not the file: never "damaged", which is said only
#: when the reader found the file broken.
COULDNT_READ = "the app couldn't read this file"


class ExtractError(Exception):
    """A file can't be read as text. `reason` is plain words for the person. `kind` says which kind of file (the
    reader's kind) once known. `place` says where in the code the reading failed, when it was an error a reader didn't
    expect: code alone (`engine.app_log.error_place`), never what the file said, for the app to log when the file was
    read in another process."""

    def __init__(self, reason: str, kind: str | None = None, place: str | None = None):
        self.reason = reason
        self.kind = kind
        self.place = place
        super().__init__(reason)


class Unsupported(ExtractError):
    """No reader handles this media type."""

    def __init__(self, media_type: str):
        self.media_type = media_type
        super().__init__("files of this kind can't be read yet")


#: The most characters kept of a name a file says wrote or saved it, and the most names one field is split into.
AUTHOR_MAX_CHARS = 200
AUTHOR_MAX_NAMES = 10


def author_names(values: Iterable[object]) -> tuple[str, ...]:
    """The names in a file's own author fields, each once and in order: a field that lists several, separated by
    semicolons, gives each; one that lists more than `AUTHOR_MAX_NAMES` stays whole, so no name is dropped unseen."""
    found: dict[str, None] = {}
    for value in values:
        if not isinstance(value, str):
            continue
        parts = value.split(";")
        for part in parts if len(parts) <= AUTHOR_MAX_NAMES else [value]:
            name = re.sub(r"[\s\x00-\x1f\x7f-\x9f]+", " ", part).strip()[:AUTHOR_MAX_CHARS].strip()
            if name:
                found.setdefault(name)
    return tuple(found)


@dataclass(frozen=True)
class Extracted:
    """The text of one file. `cut`: it stopped at the limit and `text` ends with the mark. `authors`: the names the
    file's own fields say wrote it and last saved it, as the file wrote them; whoever made the file set them, so they
    are a hint about it, never part of its text."""

    text: str
    cut: bool = False
    authors: tuple[str, ...] = ()


@dataclass
class Text:
    """Collects lines up to a limit of characters, so a reader can stop as soon as it is `full`. `unread` names, once
    each and in plain words, the parts of the file that a reader met and doesn't read."""

    limit: int
    parts: list[str] = field(default_factory=list)
    size: int = 0
    cut: bool = False
    unread: dict[str, None] = field(default_factory=dict)

    @property
    def full(self) -> bool:
        return self.cut

    def line(self, text: str) -> None:
        text = text.strip()
        if not text or self.cut:
            return
        room = self.limit - self.size
        if len(text) + 1 > room:
            self.parts.append(text[: max(room, 0)])
            self.cut = True
            return
        self.parts.append(text)
        self.size += len(text) + 1

    def take(self, other: Text) -> None:
        """Add the lines another collector holds, and what it met and didn't read."""
        for part in other.parts:
            self.line(part)
        self.unread.update(other.unread)

    def result(self) -> Extracted:
        """The text, then one line naming what the file holds that wasn't read. A file with no text at all stays
        empty, so it is still one that couldn't be read."""
        text = "\n".join(p for p in self.parts if p)
        if text and self.unread:
            *most, last = self.unread
            text += "\n" + NOT_READ.format(parts=f"{', '.join(most)} and {last}" if most else last)
        return Extracted(text + "\n" + CUT_MARK if self.cut else text, self.cut)
