"""Readers for documents, spreadsheets and presentations: each is a zip of XML parts, read with the standard library.

Each reader takes the file's bytes and the most characters to keep, and returns the text it found, in reading order,
with a mark when it stopped at the limit. A file that can't be read raises `ExtractError` with the reason in words.
Markup that declares entities or a document type is refused, so a crafted file can't expand into more than it is.
Elements are matched by their local names, so a file written with another version of the format's namespaces reads the
same.
"""

from __future__ import annotations

import io
import posixpath
import re
import struct
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections.abc import Iterator
from dataclasses import dataclass, replace
from typing import Any
from xml.parsers import expat

from engine.extract.core import Extracted, ExtractError, Text, author_names
from engine.extract.sheet_formats import BUILT_IN, MAX_CODE, shown_as
from engine.html_text import crossed_out

#: The most bytes read from a single part of a file, after unzipping.
MAX_PART_BYTES = 64 * 1024 * 1024

#: The most elements a part read whole may hold. A small file can unzip into millions of tiny elements, each far larger
#: in memory than in the file, so a part past this is refused rather than read; sheets are read as a stream instead.
MAX_TREE_ELEMENTS = 1_000_000

#: The most characters of shared cell text kept for a spreadsheet; strings past it read as empty.
MAX_SHARED_CHARS = 8 * 1024 * 1024

#: The most bytes read from all the parts of one file together, after unzipping. A file can hold many parts that each
#: stay under `MAX_PART_BYTES`; past this the reading stops, so one file can't hold up everything read after it.
MAX_FILE_BYTES = 160 * 1024 * 1024

#: The most elements read from all the parts of one file together. Rows or cells that hold no text add nothing to what
#: is kept, so without a bound a file of empty rows is walked to its end; past this the reading stops.
MAX_FILE_ELEMENTS = 1_500_000

#: The deepest nesting a part may have. Reading text walks what lies below each element it meets, so a part nested
#: past this is refused rather than walked once per level.
MAX_DEPTH = 256

#: The longest namespace name a part may declare. The parser names every element and attribute in a namespace with the
#: namespace's name in full, so each one costs that name's length: a small part declaring a name hundreds of thousands
#: of characters long would take minutes. The names office programs write are under a hundred characters.
MAX_NAMESPACE_CHARS = 256

#: The most elements read of a workbook's styles: past the most cell formats a program writes, each with its parts.
MAX_STYLE_ELEMENTS = 250_000

UNSAFE_MARKUP = "the file holds markup that isn't safe to read"
TOO_LARGE = "a part of the file is too large to read"

WRONG_KIND = "the file is damaged, or it isn't the kind of file its name says"
PART_DAMAGED = "a part of the file is damaged"
PART_LOCKED = "a part of the file can't be unpacked; it may be damaged or locked with a password"

#: What the zip library raises for an archive it finds broken, locked or packed in a way it doesn't know, and what the
#: XML library raises for a part it can't read (one that names an encoding nobody knows among them). They are caught
#: only around those libraries' own calls, so each says the file is broken, never that the app failed.
_ZIP_FAULTS = (
    zipfile.BadZipFile,
    zlib.error,
    struct.error,
    EOFError,
    OSError,
    OverflowError,
    RuntimeError,
    NotImplementedError,
)
_XML_FAULTS = (expat.ExpatError, ET.ParseError, LookupError, ValueError)


def _name(el: ET.Element) -> str:
    """An element's name without its namespace."""
    return el.tag.rsplit("}", 1)[-1]


def _kids(el: ET.Element, name: str) -> list[ET.Element]:
    return [child for child in el if _name(child) == name]


def _kid(el: ET.Element | None, name: str) -> ET.Element | None:
    found = _kids(el, name) if el is not None else []
    return found[0] if found else None


def _all(el: ET.Element, name: str) -> list[ET.Element]:
    return [child for child in el.iter() if _name(child) == name]


def _attribute(el: ET.Element, name: str) -> str | None:
    """An attribute by its local name, whatever namespace it is in."""
    for key, value in el.attrib.items():
        if key.rsplit("}", 1)[-1] == name:
            return value
    return None


def _relation_id(el: ET.Element) -> str | None:
    """The id of the relationship an element points to: its attribute named `id` that has a namespace (an element
    may also have a plain `id` of its own)."""
    for key, value in el.attrib.items():
        if key.startswith("{") and key.rsplit("}", 1)[-1] == "id":
            return value
    return None


class _Archive(zipfile.ZipFile):
    """An office file's archive, with what has been read from all its parts so far."""

    unzipped = 0
    elements = 0


class _Spent(ExtractError):
    """What one file may cost to read is used up: a reader that can keep what it has stops there and says the text
    was cut; any other refuses the file as too large."""

    def __init__(self) -> None:
        super().__init__(TOO_LARGE)


def _open(data: bytes) -> _Archive:
    try:
        return _Archive(io.BytesIO(data))
    except (*_ZIP_FAULTS, LookupError, ValueError):
        raise ExtractError(WRONG_KIND) from None


def _counted(archive: zipfile.ZipFile, elements: int = 0, unzipped: int = 0) -> None:
    """Adds to what the file has cost to read, and stops the reading once either bound is passed."""
    if not isinstance(archive, _Archive):
        return
    archive.elements += elements
    archive.unzipped += unzipped
    if archive.elements > MAX_FILE_ELEMENTS or archive.unzipped > MAX_FILE_BYTES:
        raise _Spent


#: The declarations a part may not make, as bytes in each encoding the parser reads.
_MARKERS = tuple(
    word.encode(encoding) for word in ("<!ENTITY", "<!DOCTYPE") for encoding in ("utf-8", "utf-16-le", "utf-16-be")
)


class _Bounded(io.RawIOBase):
    """A part's bytes as the parser reads them: at most `MAX_PART_BYTES`, and refused when they declare entities or a
    document type, in UTF-8 or in either UTF-16 byte order (the encodings the parser reads), so a crafted part can't
    expand into more than it is."""

    def __init__(self, handle: io.BufferedIOBase, archive: zipfile.ZipFile) -> None:
        self._handle = handle
        self._archive = archive
        self._read = 0
        self._tail = b""

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: bytearray | memoryview) -> int:  # type: ignore[override]
        chunk = self._handle.read(len(buffer))
        self._read += len(chunk)
        if self._read > MAX_PART_BYTES:
            raise ExtractError(TOO_LARGE)
        _counted(self._archive, unzipped=len(chunk))
        seen = self._tail + chunk
        if any(marker in seen for marker in _MARKERS):
            raise ExtractError(UNSAFE_MARKUP)
        self._tail = seen[-32:]
        buffer[: len(chunk)] = chunk
        return len(chunk)


#: The compression methods an office file's parts use; any other method is refused before it is opened.
_METHODS = (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)


def _screen(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> None:
    """Run a part once through the bare parser, with no element handlers, before it is parsed into elements: a
    namespace name longer than `MAX_NAMESPACE_CHARS` is refused as too large, and any document type as unsafe. The
    bare parser stops at the declaration itself, before any element in that namespace costs anything. The screen stops
    quietly at `MAX_PART_BYTES`: the element reader reads through the same bound and refuses a part that reaches it."""

    def namespace(prefix: str | None, uri: str | None) -> None:
        if uri is not None and len(uri) > MAX_NAMESPACE_CHARS:
            raise ExtractError(TOO_LARGE)

    def document_type(*_: object) -> None:
        raise ExtractError(UNSAFE_MARKUP)

    parser = expat.ParserCreate(namespace_separator=" ")
    parser.StartNamespaceDeclHandler = namespace
    parser.StartDoctypeDeclHandler = document_type
    read = 0
    try:
        with archive.open(info) as handle:
            while chunk := handle.read(64 * 1024):
                read += len(chunk)
                if read > MAX_PART_BYTES:
                    # The element reader refuses a part this large if it reads that far; one whose text is full
                    # before then is read and cut as usual.
                    return
                parser.Parse(chunk, False)
            parser.Parse(b"", True)
    except _ZIP_FAULTS:
        raise ExtractError(PART_LOCKED) from None
    except _XML_FAULTS:
        raise ExtractError(PART_DAMAGED) from None


def _events(archive: zipfile.ZipFile, name: str, *, required: bool) -> Iterator[tuple[str, ET.Element]] | None:
    """The parse events of one XML part, read as a stream; None when it isn't there and isn't required."""
    try:
        info = archive.getinfo(name)
    except KeyError:
        if required:
            raise ExtractError(WRONG_KIND) from None
        return None
    if info.compress_type not in _METHODS:
        raise ExtractError(WRONG_KIND)
    try:
        handle = archive.open(info)
    except KeyError:
        if required:
            raise ExtractError(WRONG_KIND) from None
        return None
    except (*_ZIP_FAULTS, ValueError):
        raise ExtractError(PART_LOCKED) from None

    def events() -> Iterator[tuple[str, ET.Element]]:
        with handle:
            _screen(archive, info)
            depth = 0
            try:
                source = io.BufferedReader(_Bounded(handle, archive))
                for event, el in ET.iterparse(source, events=("start", "end")):
                    depth += 1 if event == "start" else -1
                    if depth > MAX_DEPTH:
                        raise ExtractError(TOO_LARGE)
                    yield event, el
            except _ZIP_FAULTS:
                raise ExtractError(PART_LOCKED) from None
            except _XML_FAULTS:
                raise ExtractError(PART_DAMAGED) from None

    return events()


#: The part that says who made an office file and who saved it last, and the most of it that is read.
_PROPERTIES = "docProps/core.xml"
_PROPERTIES_MAX_BYTES = 256 * 1024


def _authors(data: bytes) -> tuple[str, ...]:
    """Who the file's own fields say wrote it and saved it last. It is read apart from the text, on its own count of
    what reading may cost, and a file whose fields can't be read only has none: its text stands."""
    try:
        with _open(data) as archive:
            if archive.getinfo(_PROPERTIES).file_size > _PROPERTIES_MAX_BYTES:
                return ()
            part = _part(archive, _PROPERTIES, required=False)
            if part is None:
                return ()
            fields = [*_kids(part, "creator"), *_kids(part, "lastModifiedBy")]
            return author_names("".join(el.itertext()) for el in fields)
    except Exception:  # whatever is wrong with these fields, the file's text was read
        return ()


def _part(
    archive: zipfile.ZipFile, name: str, *, required: bool = True, most: int = MAX_TREE_ELEMENTS
) -> ET.Element | None:
    """One XML part of the archive, parsed whole; None when it isn't there and isn't required. A part with more than
    `most` elements is refused."""
    stream = _events(archive, name, required=required)
    if stream is None:
        return None
    root: ET.Element | None = None
    count = 0
    for event, el in stream:
        if event == "start":
            count += 1
            if count > most:
                raise ExtractError(TOO_LARGE)
            _counted(archive, elements=1)
            if root is None:
                root = el
    if root is None:
        raise ExtractError(PART_DAMAGED)
    return root


def _beside(
    archive: zipfile.ZipFile, path: str, called: str, out: Text, most: int = MAX_TREE_ELEMENTS
) -> ET.Element | None:
    """A part beside the main one (notes, a header, the cell formats). One that is damaged or too large is named in
    `out` as not read, and the rest of the file stands; when the file's reading budget runs out the text is cut there.
    Unsafe markup refuses the file, wherever it is."""
    try:
        return _part(archive, path, required=False, most=most)
    except _Spent:
        out.cut = True
    except ExtractError as err:
        if err.reason == UNSAFE_MARKUP:
            raise
        out.unread[called] = None
    return None


def _streamed(archive: zipfile.ZipFile, name: str, tag: str) -> Iterator[ET.Element]:
    """Each element of a tag in one part, in order, read as a stream: an element is cleared once the caller has it, so
    memory stays small whatever the part's size. Nothing when the part isn't there."""
    stream = _events(archive, name, required=False)
    if stream is None:
        return
    root: ET.Element | None = None
    for event, el in stream:
        if event == "start":
            _counted(archive, elements=1)
            if root is None:
                root = el
            continue
        if _name(el) == tag:
            yield el
            el.clear()
            if root is not None:
                root.clear()


def _relations(archive: zipfile.ZipFile, owner: str) -> dict[str, tuple[str, str]]:
    """The relationships of a part: id -> (type, the target's path in the archive)."""
    folder, name = posixpath.split(owner)
    root = _part(archive, posixpath.join(folder, "_rels", name + ".rels"), required=False)
    found: dict[str, tuple[str, str]] = {}
    for rel in root if root is not None else []:
        target = rel.get("Target") or ""
        path = target[1:] if target.startswith("/") else posixpath.normpath(posixpath.join(folder, target))
        found[rel.get("Id") or ""] = (rel.get("Type") or "", path)
    return found


def _related(archive: zipfile.ZipFile, owner: str, kind: str) -> list[str]:
    """The paths of the parts of one relationship kind (the last word of its type) that a part points to."""
    return [path for type_, path in _relations(archive, owner).values() if type_.rsplit("/", 1)[-1] == kind]


def _kinds_beside(archive: zipfile.ZipFile, owner: str) -> set[str]:
    """What kinds of part a part points to, by the last word of each relationship's type."""
    return {type_.rsplit("/", 1)[-1] for type_, _ in _relations(archive, owner).values()}


def _name_unread(kinds: set[str], names: tuple[tuple[str, str], ...], out: Text) -> None:
    for kind, called in names:
        if kind in kinds:
            out.unread[called] = None


def _branch(el: ET.Element) -> ET.Element | None:
    """The one form of a thing written in two (`AlternateContent`: a newer form, and an older one for programs that
    don't know it): the newer when it is there, so its words are read once."""
    chosen = _kid(el, "Choice")
    return chosen if chosen is not None else _kid(el, "Fallback")


def _row(cells: list[str], out: Text) -> None:
    if any(cell.strip() for cell in cells):
        out.line(" | ".join(cells))


# ---- documents -------------------------------------------------------------------------------------------------------


def _struck(run: ET.Element) -> bool:
    """Whether a run's properties cross its text out (a strike or a double strike, unless switched off)."""
    props = _kid(run, "rPr")
    for name in ("strike", "dstrike"):
        found = _kid(props, name)
        if found is not None and (_attribute(found, "val") or "true").lower() not in ("0", "false", "off"):
            return True
    return False


#: The elements that only wrap what a paragraph, a table or a row holds: a content control, a tracked insertion, a link.
_WRAPPERS = ("ins", "moveTo", "sdt", "sdtContent", "smartTag", "customXml")
_INLINE_WRAPPERS = (*_WRAPPERS, "hyperlink", "fldSimple", "dir", "bdo")
#: Kinds of part a document points to that aren't read, and what each is called.
_DOCUMENT_UNREAD = (
    ("image", "pictures"),
    ("chart", "charts"),
    ("chartEx", "charts"),
    ("diagramData", "diagrams"),
    ("oleObject", "files placed in it"),
    ("package", "files placed in it"),
    ("aFChunk", "documents placed in it"),
    ("subDocument", "documents placed in it"),
)


def _choice_made(choices: ET.Element) -> str:
    """What an older form's list of choices is set to; its words stand nowhere else in the text."""
    entries = [_attribute(e, "val") or "" for e in _kids(choices, "listEntry")]
    chosen = _kid(choices, "result")
    chosen = chosen if chosen is not None else _kid(choices, "default")
    at = (_attribute(chosen, "val") if chosen is not None else None) or "0"
    return entries[int(at)] if re.fullmatch(r"[0-9]{1,4}", at) and int(at) < len(entries) else ""


def _run(run: ET.Element, boxes: Text) -> str:
    """The text of a run, walked once however deep it goes. A text box in it is no part of its line: its lines go to
    `boxes`, after the paragraph that holds it."""
    text: list[str] = []
    stack = [iter(run)]
    while stack:
        el = next(stack[-1], None)
        if el is None:
            stack.pop()
            continue
        kind = _name(el)
        if kind in ("t", "delText"):
            text.append(el.text or "")
        elif kind == "tab":
            text.append("\t")
        elif kind in ("br", "cr"):
            text.append("\n")
        elif kind == "ddList":
            text.append(_choice_made(el))
        elif kind == "textpath":  # words drawn as a shape, such as a watermark
            boxes.line(_attribute(el, "string") or "")
        elif kind == "txbxContent":
            _blocks(el, boxes)
        elif kind == "AlternateContent":
            if (branch := _branch(el)) is not None:
                stack.append(iter(branch))
        else:
            stack.append(iter(el))
    return "".join(text)


def _runs(parent: ET.Element, out: list[str], boxes: Text, *, deleted: bool = False) -> None:
    """The text under a paragraph or one of its wrappers, in order. Text a run crosses out and text inside a tracked
    deletion are written as crossed out, so it is read as taken back, never as current."""
    for el in parent:
        name = _name(el)
        if name == "r":
            joined = _run(el, boxes)
            out.append(crossed_out(joined) if (deleted or _struck(el)) and joined.strip() else joined)
        elif name in ("del", "moveFrom"):
            _runs(el, out, boxes, deleted=True)
        elif name in _INLINE_WRAPPERS:
            _runs(el, out, boxes, deleted=deleted)
        elif name == "AlternateContent":
            if (branch := _branch(el)) is not None:
                _runs(branch, out, boxes, deleted=deleted)
        elif name in ("oMath", "oMathPara"):
            boxes.unread["equations"] = None


def _paragraph(p: ET.Element, room: int) -> tuple[str, Text]:
    """A paragraph's own text, and the lines of the text boxes in it, `room` characters of them at most."""
    out: list[str] = []
    boxes = Text(max(room, 0))
    _runs(p, out, boxes)
    return "".join(out), boxes


def _cell(tc: ET.Element, limit: int, unread: dict[str, None] | None = None) -> str:
    """The text of a table cell, a comment, a note or a header: each paragraph below it in order, joined by spaces. A
    paragraph's text already holds everything below it, so the walk never goes below a paragraph it has read (text in
    paragraphs nested inside runs is taken once, not once per level), and it stops once the text passes `limit`
    characters. `unread` is given what was met and isn't read."""
    found: list[str] = []
    size = 0
    stack = [iter(tc)]
    while stack and size <= limit:
        el = next(stack[-1], None)
        if el is None:
            stack.pop()
        elif _name(el) == "p":
            own, boxes = _paragraph(el, limit - size + 1)
            if unread is not None:
                unread.update(boxes.unread)
            for text in (own.strip(), *boxes.parts):
                if text:
                    found.append(text)
                    size += len(text) + 1
        elif _name(el) == "AlternateContent":
            if (branch := _branch(el)) is not None:
                stack.append(iter(branch))
        else:
            stack.append(iter(el))
    return " ".join(found)[: limit + 1]


def _inside(parent: ET.Element, name: str) -> Iterator[ET.Element]:
    """The elements of this name that are a table's or a row's own, in order: its children, and those inside the
    elements that only wrap them. The walk goes below nothing else."""
    stack = [iter(parent)]
    while stack:
        el = next(stack[-1], None)
        if el is None:
            stack.pop()
        elif _name(el) == name:
            yield el
        elif _name(el) in _WRAPPERS:
            stack.append(iter(el))


def _cells(tr: ET.Element, out: Text) -> list[str]:
    """A row's cells, built until their text fills what `out` has room for."""
    cells: list[str] = []
    room = out.limit - out.size
    for tc in _inside(tr, "tc"):
        cells.append(_cell(tc, max(room, 0), out.unread))
        room -= len(cells[-1]) + 3
        if room < 0:
            break
    return cells


def _blocks(parent: ET.Element, out: Text) -> None:
    for el in parent:
        if out.full:
            return
        name = _name(el)
        if name == "p":
            text, boxes = _paragraph(el, out.limit - out.size + 1)
            out.line(text)
            out.take(boxes)
        elif name == "tbl":
            for tr in _inside(el, "tr"):
                if out.full:
                    return
                _row(_cells(tr, out), out)
        elif name in _WRAPPERS:
            _blocks(el, out)
        elif name == "AlternateContent":
            if (branch := _branch(el)) is not None:
                _blocks(branch, out)


def _notes(archive: zipfile.ZipFile, path: str, tag: str, out: Text) -> None:
    """A document's footnotes or endnotes, numbered in the order the file keeps them. The lines a program draws above
    its notes are kept among them, marked with a type, and are no notes."""
    called = f"{tag}s"
    root = _beside(archive, path, called, out)
    number = 0
    for note in _kids(root, tag) if root is not None else []:
        if (_attribute(note, "type") or "normal") != "normal":
            continue
        if out.full:
            return
        number += 1
        if said := _cell(note, max(out.limit - out.size, 0), out.unread):
            out.line(f"{tag.capitalize()} {number}: {said}")


def _margins(archive: zipfile.ZipFile, kind: str, called: str, out: Text) -> None:
    """A document's headers or footers, each text once: the first page's, the even pages' and the others' are often
    the same."""
    told: set[str] = set()
    for path in dict.fromkeys(_related(archive, _DOCUMENT, kind)):
        if out.full:
            return
        root = _beside(archive, path, f"{called.lower()}s", out)
        if root is None:
            continue
        said = _cell(root, max(out.limit - out.size, 0), out.unread)
        if said and said not in told:
            told.add(said)
            out.line(f"{called}: {said}")


_DOCUMENT = "word/document.xml"


def read_document(data: bytes, limit: int) -> Extracted:
    """A word-processing document: its paragraphs and tables in order, then its comments, its notes, and its headers
    and footers, each under its own name, and a line naming what it holds that isn't read."""
    archive = _open(data)
    body = _part(archive, _DOCUMENT)
    out = Text(limit)
    holder = _kid(body, "body")
    if holder is not None:
        _blocks(holder, out)
    comments = _part(archive, "word/comments.xml", required=False)
    for comment in _kids(comments, "comment") if comments is not None else []:
        author = (_attribute(comment, "author") or "").strip()
        if out.full:
            break
        said = _cell(comment, max(out.limit - out.size, 0), out.unread)
        if said:
            out.line(f"Comment by {author}: {said}" if author else f"Comment: {said}")
    if not out.full:
        _notes(archive, "word/footnotes.xml", "footnote", out)
    if not out.full:
        _notes(archive, "word/endnotes.xml", "endnote", out)
    try:
        _margins(archive, "header", "Header", out)
        _margins(archive, "footer", "Footer", out)
        _name_unread(_kinds_beside(archive, _DOCUMENT), _DOCUMENT_UNREAD, out)
    except _Spent:
        out.cut = True
    except ExtractError as err:  # the list of what the document points to
        if err.reason == UNSAFE_MARKUP:
            raise
        out.unread["headers and footers"] = None
    return replace(out.result(), authors=_authors(data))


# ---- spreadsheets ----------------------------------------------------------------------------------------------------


def _shared_strings(archive: zipfile.ZipFile, limit: int) -> tuple[list[str], bool]:
    """The workbook's shared cell text, read as a stream, each string stripped once and cut at `limit` characters. Past
    `MAX_SHARED_CHARS` in all, or when the file's reading budget runs out, the strings read so far are kept and later
    ones read as empty. Also whether the reading stopped before the end."""
    found: list[str] = []
    kept = 0
    before = getattr(archive, "elements", 0)
    try:
        for si in _streamed(archive, "xl/sharedStrings.xml", "si"):
            if kept >= MAX_SHARED_CHARS:
                return found, True
            runs = [t.text or "" for t in _kids(si, "t")] + [
                t.text or "" for r in _kids(si, "r") for t in _kids(r, "t")
            ]
            text = "".join(runs)[: limit + 1].strip()
            kept += len(text)
            found.append(text)
    except _Spent:
        # The strings cost the file's element budget; give back what they used so the sheets can still be read.
        if isinstance(archive, _Archive):
            archive.elements = before
        return found, True
    return found, False


@dataclass(frozen=True)
class _Formats:
    """How a workbook's cells show their numbers: the code of each cell style's number format, by the style's place in
    the list, and whether the workbook counts its days from 1904."""

    codes: tuple[str, ...] = ()
    from_1904: bool = False

    def shown(self, value: str, style: str | None) -> str:
        at = style or "0"
        code = self.codes[int(at)] if re.fullmatch(r"[0-9]{1,6}", at) and int(at) < len(self.codes) else ""
        return (shown_as(value, code, from_1904=self.from_1904) if code else None) or value


#: What the text says when the cell formats couldn't be read.
_FORMATS = "how its cells show dates, times and percentages, so those stand as plain numbers"
#: Kinds of part a sheet points to that aren't read, and what each is called.
_SHEET_UNREAD = (("drawing", "charts, pictures and shapes on its sheets"), ("oleObject", "files placed in it"))


def _formats(archive: zipfile.ZipFile, workbook: ET.Element | None, relations: Any, out: Text) -> _Formats:
    counts = _kid(workbook, "workbookPr")
    from_1904 = counts is not None and (_attribute(counts, "date1904") or "0").lower() in ("1", "true", "on")
    path = next((path for type_, path in relations.values() if type_.rsplit("/", 1)[-1] == "styles"), None)
    root = _beside(archive, path, _FORMATS, out, MAX_STYLE_ELEMENTS) if path else None
    out.cut = False  # a budget spent here cuts the cells below, which say so themselves
    if root is None:
        return _Formats(from_1904=from_1904)
    codes = {str(number): code for number, code in BUILT_IN.items()}
    written = _kid(root, "numFmts")
    for fmt in written if written is not None else []:
        codes[fmt.get("numFmtId") or ""] = (fmt.get("formatCode") or "")[:MAX_CODE]
    styles = _kid(root, "cellXfs")
    listed = _kids(styles, "xf") if styles is not None else []
    return _Formats(tuple(codes.get(xf.get("numFmtId") or "", "") for xf in listed), from_1904)


def _cell_text(cell: ET.Element, shared: list[str], formats: _Formats) -> str:
    kind = cell.get("t")
    if kind == "inlineStr":
        return "".join(t.text or "" for t in _all(cell, "t"))
    raw = _kid(cell, "v")
    value = (raw.text or "") if raw is not None else ""
    if kind == "s":
        try:
            return shared[int(value)]
        except (ValueError, IndexError):
            return ""
    if kind == "b":
        return "TRUE" if value == "1" else "FALSE"
    if kind in (None, "n") and value:
        return formats.shown(value.strip(), cell.get("s"))
    if kind == "d":  # a day or a time written out, as some programs keep it
        return value.removesuffix("Z").removesuffix("T00:00:00").replace("T", " ")
    return value


def _sheet_comments(archive: zipfile.ZipFile, sheet: str, out: Text) -> None:
    for path in _related(archive, sheet, "comments"):
        root = _part(archive, path, required=False)
        if root is None:
            continue
        authors = [(a.text or "").strip() for a in _all(root, "author")]
        for comment in _all(root, "comment"):
            index = comment.get("authorId") or ""
            # The author's place in the list, as plain digits; the file may write anything there.
            at = int(index) if re.fullmatch(r"[0-9]{1,9}", index) else len(authors)
            author = authors[at] if at < len(authors) else ""
            said = "".join(t.text or "" for t in _all(comment, "t")).strip()
            if said:
                out.line(f"Comment on {comment.get('ref')}" + (f" by {author}" if author else "") + f": {said}")


def read_spreadsheet(data: bytes, limit: int) -> Extracted:
    """A spreadsheet: for each sheet its name, marked when the sheet is hidden, then each row's filled cells as
    `A1: value`, a day, a time or a percentage written as one, then its comments, and at the end a line naming what
    the sheets hold that isn't read."""
    archive = _open(data)
    workbook = _part(archive, "xl/workbook.xml")
    relations = _relations(archive, "xl/workbook.xml")
    out = Text(limit)
    formats = _formats(archive, workbook, relations, out)
    shared, shared_cut = _shared_strings(archive, limit)
    sheets = _kid(workbook, "sheets")
    for sheet in sheets if sheets is not None else []:
        if out.full:
            break
        target = relations.get(_relation_id(sheet) or "")
        if target is None:
            continue
        hidden = " (hidden)" if (sheet.get("state") or "").lower() in ("hidden", "veryhidden") else ""
        out.line(f"Sheet: {sheet.get('name') or ''}{hidden}")
        try:
            for row in _streamed(archive, target[1], "row"):
                if out.full:
                    break
                cells: list[str] = []
                room = limit - out.size
                for c in _kids(row, "c"):
                    if text := _cell_text(c, shared, formats).strip():
                        cells.append(f"{c.get('r')}: {text}")
                        room -= len(cells[-1]) + 3
                        if room < 0:
                            break
                if cells:
                    out.line(" | ".join(cells))
            _sheet_comments(archive, target[1], out)
            _name_unread(_kinds_beside(archive, target[1]), _SHEET_UNREAD, out)
        except _Spent:
            out.cut = True
            break
    if shared_cut:
        out.cut = True
    return replace(out.result(), authors=_authors(data))


# ---- presentations ---------------------------------------------------------------------------------------------------


def _drawn_paragraph(p: ET.Element) -> str:
    out = []
    for el in p:
        name = _name(el)
        if name == "r":
            out.append("".join(t.text or "" for t in _kids(el, "t")))
        elif name == "br":
            out.append("\n")
        elif name == "fld" and not (el.get("type") or "").startswith("slidenum"):
            out.append("".join(t.text or "" for t in _kids(el, "t")))
    return "".join(out)


def _drawn_cell(tc: ET.Element) -> str:
    return " ".join(t for p in _all(tc, "p") if (t := _drawn_paragraph(p).strip()))


def _shapes(el: ET.Element, out: Text) -> None:
    for child in el:
        if out.full:
            return
        name = _name(child)
        if name == "tbl":
            for tr in _kids(child, "tr"):
                _row([_drawn_cell(tc) for tc in _kids(tr, "tc")], out)
        elif name == "p":
            out.line(_drawn_paragraph(child))
        elif name == "AlternateContent":
            if (branch := _branch(child)) is not None:
                _shapes(branch, out)
        else:
            _shapes(child, out)


#: Kinds of part a slide points to that aren't read, and what each is called.
_SLIDE_UNREAD = (
    ("image", "pictures"),
    ("chart", "charts"),
    ("chartEx", "charts"),
    ("diagramData", "diagrams"),
    ("oleObject", "files placed in it"),
    ("package", "files placed in it"),
    ("comments", "comments"),
)


def read_presentation(data: bytes, limit: int) -> Extracted:
    """A presentation: for each slide in order its text and tables, then its speaker notes, a hidden slide marked as
    hidden, and at the end a line naming what the slides hold that isn't read."""
    archive = _open(data)
    presentation = _part(archive, "ppt/presentation.xml")
    relations = _relations(archive, "ppt/presentation.xml")
    listed = _kid(presentation, "sldIdLst")
    slides = [
        relations[rid][1] for s in (listed if listed is not None else []) if (rid := _relation_id(s)) in relations
    ]
    out = Text(limit)
    for number, path in enumerate(slides, 1):
        if out.full:
            break
        try:
            root = _part(archive, path, required=False)
            hidden = root is not None and (root.get("show") or "1").lower() in ("0", "false", "off")
            out.line(f"Slide {number} (hidden):" if hidden else f"Slide {number}:")
            if root is not None:
                _shapes(root, out)
            _name_unread(_kinds_beside(archive, path), _SLIDE_UNREAD, out)
            for notes_path in _related(archive, path, "notesSlide"):
                notes = _part(archive, notes_path, required=False)
                held = Text(max(0, limit - out.size))
                if notes is not None:
                    _shapes(notes, held)
                if held.parts:
                    out.line("Speaker notes:")
                    for line in held.parts:
                        out.line(line)
        except _Spent:
            out.cut = True
            break
    return replace(out.result(), authors=_authors(data))
