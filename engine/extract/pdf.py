"""The PDF reader: the text layer of each page, in page order, read with a pure-Python library.

Reading a page's content takes time in line with its unzipped size, and a few kilobytes of a PDF can unzip to tens of
megabytes, or draw one large drawing thousands of times. So before a page is read, its content is unzipped only as far
as the page's bound and its size is counted with every drawing it repeats as often as it is drawn: a page past the
bound is skipped, unread, named in its place, and the text is marked as cut. The reading stops, keeping what it
found and saying the text was cut, once the pages read together pass the file's bound or once a set number of pages
had no text.
"""

from __future__ import annotations

import io
import logging
import re
import zlib
from collections import Counter
from dataclasses import replace
from typing import Any

from engine.extract.core import COULDNT_READ, Extracted, ExtractError, ReadBounds, Text, author_names

# The reader reports a file's small faults as log warnings. With no handler on its logger Python prints them to the
# terminal; a null handler keeps them off it while they still reach the app's own log, when one is set up.
logging.getLogger("pypdf").addHandler(logging.NullHandler())
log = logging.getLogger(__name__)

DAMAGED = "the PDF is damaged or can't be read"
TOO_LARGE = "the PDF's pages hold more than can be read"
#: Why a page past its own bound isn't read, said in its place, so the text never reads as if the page wasn't there.
PAGE_NOT_READ = "the page holds more than is read"

#: A drawing named in a page's content and drawn there (`/Name Do`).
_DRAWN = re.compile(rb"/([^\s/\[\]()<>{}%]+)\s*Do(?![^\s/\[\]()<>{}%])")
_FLATE = ("/FlateDecode", "/Fl")


#: How many drawings deep, one drawn inside another, a page's content is counted; one nested deeper counts as past the
#: page's bound.
MAX_NESTED = 100


def _found(value: Any) -> Any:
    """What a value of the file stands for: the object a reference points to, else the value itself."""
    return value.get_object() if hasattr(value, "get_object") else value


def _entries(value: Any) -> dict[Any, Any]:
    """The entries of a value that should be a set of named entries; none when the file holds anything else there, as
    a wrongly made one may."""
    found = _found(value)
    return found if isinstance(found, dict) else {}


def _streams(contents: Any) -> list[Any]:
    contents = _found(contents)
    parts = [_found(part) for part in contents] if isinstance(contents, list) else [contents]
    return [part for part in parts if isinstance(part, dict) and hasattr(part, "get_data")]


def _unzipped(stream: Any, most: int) -> bytes:
    """A content stream's data, unzipped no further than `most` + 1 bytes when it is only zipped (the usual case);
    any other encoding is decoded by the library, whose own bounds apply."""
    filters = _found(stream.get("/Filter"))
    filters = [] if filters is None else [str(f) for f in filters] if isinstance(filters, list) else [str(filters)]
    raw = getattr(stream, "_data", None)
    if not filters and isinstance(raw, bytes):
        return raw[: most + 1]
    if len(filters) == 1 and filters[0] in _FLATE and "/DecodeParms" not in stream and isinstance(raw, bytes):
        try:
            return zlib.decompressobj().decompress(raw, most + 1)
        except zlib.error:
            pass  # a damaged stream: the library's own reading recovers what it can
    return stream.get_data()


def _work(streams: list[Any], resources: Any, most: int, drawing: set[int], sizes: dict[int, int]) -> int:
    """How much content reading these streams takes: their unzipped size, plus each drawing they draw times how often
    they draw it. Counting stops once it passes `most`."""
    total = 0
    for stream in streams:
        data = _unzipped(stream, most - total)
        total += len(data)
        if total > most:
            return total
        drawn = Counter(_DRAWN.findall(data))
        if not drawn:
            continue
        named = _entries(_entries(resources).get("/XObject"))
        for name, times in drawn.items():
            form = _entries(named.get("/" + name.decode("latin-1")))
            if form.get("/Subtype") != "/Form" or not hasattr(form, "get_data") or id(form) in drawing:
                continue
            if len(drawing) >= MAX_NESTED:
                return most + 1
            if id(form) not in sizes:
                drawing.add(id(form))
                sizes[id(form)] = _work([form], form.get("/Resources") or resources, most, drawing, sizes)
                drawing.discard(id(form))
            total += times * sizes[id(form)]
            if total > most:
                return total
    return total


def _authors(reader: Any) -> tuple[str, ...]:
    """Who the PDF's own field says wrote it; none when it can't be read, since the text stands without it."""
    try:
        found = reader.metadata
        return author_names([str(found.author)]) if found is not None and found.author else ()
    except Exception:
        return ()


def read_pdf(data: bytes, limit: int, bounds: ReadBounds | None = None) -> Extracted:
    from pypdf import PdfReader

    bounds = bounds or ReadBounds()
    out = Text(limit)
    read = blank = skipped = texts = 0
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted and not reader.decrypt(""):
            raise ExtractError("the PDF is locked with a password")
        pages = reader.pages
        for number, page in enumerate(pages, 1):
            if out.full:
                break
            if blank >= bounds.pdf_blank_pages or read >= bounds.pdf_max_bytes:
                out.cut = bool(out.parts)
                break
            most = min(bounds.pdf_page_max_bytes, bounds.pdf_max_bytes - read)
            work = _work(_streams(page.get("/Contents")), page.get("/Resources"), most, set(), {})
            if work > bounds.pdf_page_max_bytes:
                skipped += 1  # a page past its own bound is skipped, unread, and named
                blank += 1
                out.line(f"Page {number}: (not read: {PAGE_NOT_READ})")
                continue
            if work > most:
                skipped += 1  # the file's bound is reached on this page
                out.cut = bool(out.parts)
                break
            read += work
            text = (page.extract_text() or "").strip()
            if text:
                texts += 1
                out.line(f"Page {number}:")
                out.line(text)
            else:
                blank += 1
    except ExtractError:
        raise
    except Exception as err:  # the library raises many kinds of error for a malformed file
        from engine.app_log import error_place, log_place, raised_in_own_code

        # Where it failed is logged, never what the file said. "Damaged" only when the library found the file
        # broken; a fault in the app's own reading code is the app's, not the file's.
        log_place(log, "The PDF reader failed", err)
        reason = COULDNT_READ if raised_in_own_code(err) else DAMAGED
        raise ExtractError(reason, place=error_place(err)) from err
    if skipped and not texts:
        raise ExtractError(TOO_LARGE)
    if skipped:
        out.cut = True  # what was read is not all the file holds
    return replace(out.result(), authors=_authors(reader))
